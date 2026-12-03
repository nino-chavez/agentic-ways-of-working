#!/usr/bin/env python3
"""Process-argv guard — deny commands that print other processes' argv, launchd's environment, the live Codex config, or a secret read from 1Password or the Keychain.

Local dev servers take secrets as arguments: `wrangler pages dev ... --binding
ANTHROPIC_API_KEY=...`. Any local user can read a process's argv, which is
a local exposure. A command that prints it into a session turns that into a
stored and shipped one: the transcript is persisted, ingested by Recall,
indexed, and archived to R2.

Measured 2026-10-07: two sessions about an hour apart each ran `pgrep -fl
...` during closeout and printed roughly seven live credentials from another
worktree's wrangler servers. A prose rule (a feedback memory) existed before
the second leak and did not prevent it, because that session had loaded its
memory index before the rule was written. A prose rule cannot reach a session
that is already running; a hook can.

Two more sources were added on 2026-12-02, after one live token was found in
four transcripts (2026-11-06, 11-24, 11-30, 12-02): three reads of the live
Codex config with `grep -A` or `sed`, and one `launchctl print`.

Secret readers were added the same day, after two more leaks: a bare `with-secret`,
and `with-secret ... 2>&1 >/dev/null | head`, which looked silent and was not.

What is denied, per pipeline:
  pgrep  with -l / -a in any short-option cluster (-fl, -lf, -la), --list-full,
         --list-name.  Bare `pgrep -f` prints pids only and passes.
  ps     unless its columns are restricted to ones without arguments: `-o` /
         `-O` columns that avoid args/command/cmd, or macOS `-c` (executable
         name only). An allowlist, not a flag blocklist: plain `ps -p <pid>`
         prints the full command line on macOS (verified 2026-10-07), and no
         list of bad flags catches that. Environment display (`e` / `-E`) is
         always denied.
  /proc/<pid>/cmdline or /environ read by any command or redirection.
  pstree and procs, which print full command lines by default (neither is
         installed here as of 2026-10-07; one brew install would open the hole).
  launchctl print and dumpstate, which list launchd's environment with values
         (the token was in `print` of one job and of a whole gui domain), and
         procinfo, which needs root and was not measured. `launchctl getenv`
         for any name: a name filter misses DATABASE_URL and `getenv "$k"`.
         `launchctl list <label>` holds no environment and passes.
  ~/.codex/config.toml, its copies beside it (config.toml.bak...) and the ones
         under ~/.local/state, read by a command that prints file contents
         (READERS below), by `grep -r` over ~/.codex, or by the Read and Grep
         tools. The file is a materialized 1Password template, so its header
         values are live. Commands that only write it or name it pass.
  Secret readers, when the value would reach the session: `with-secret` without
         --as; `op read`; `op inject` and `op document get` without -o; `op item
         get` with --reveal, --fields or --format json; `op item create` and
         `edit` with --format json, which print the item back; `mcp-op-headers`
         and `mcp-auth-headers.py`; `security find-generic-password` and
         `find-internet-password` with -w or -g.

What makes a pipeline safe: a last stage whose stdout goes to /dev/null, or a
later stage that is `wc`, `grep -c`/`-q`, or the filter for that source. Only the
last stage, because the Bash tool runs zsh: `cmd >/dev/null | head` there sends
the output to both (MULTIOS; the tests run it). The filters differ because the formats do. REDACTOR blanks
NAME=value and nothing else: launchd prints `NAME => value` and the config has
`Name = "value"`, and both come through it untouched (the tests run it). So
launchd output needs LAUNCHD_FILTER, and the config has no filter: a TOML value
can span lines. Output sent to a file is not safe; it is one `cat` away.

Secret readers are judged by where the value goes, because using one is the
normal case. These pass: captured in `$(...)` for an assignment, a comparison or
a command that does not print its arguments; written to a file; read on stdin by
a command that is not a text filter (wrangler, gh, python3, shasum); a field that
holds no secret (PLAIN_FIELDS); item JSON through a jq program that prints names
or lengths. `head -c 8` is denied: the start of a key is part of the key.

Replayed on 2026-12-02 over 168,095 commands from transcripts since July:
3,390 distinct ones name a secret reader and 62 of them are denied. 25 of the 62
printed a value or the start of one. 37 were harmless: labelled jq strings, custom
fields such as a site id, `{ ...; } > file`, and lengths counted with awk. Each
has a form that passes. The /dev/null change denied nothing new.

Parsing, not substring matching: commands are split with shlex after heredoc
bodies are dropped, so a commit message, an echo, or a heredoc documenting the
rule passes (browse-profile-guard learned this on 2026-08-27). Wrappers are
stripped (sudo, env, xargs, timeout, watch, VAR=...), and `sh|bash|zsh -c`,
`eval`, `$(...)`, `<(...)`, backticks and a heredoc fed to a shell (`bash <<EOF`)
are analysed as commands of their own. A config path is followed through `cd`,
`F=path` and `for f in path` inside the same command. Codex's
code-mode `exec` tool (`tools.exec_command({cmd: ...})`) is read too; the
Codex adapter runs this file with `check`.

This is a guardrail against the reflexive check, not a sandbox: a python
heredoc calling subprocess or opening the config, `ssh host ps aux`, a copy of
the config under another name, a shell function that reads "$1", or a
deliberately obfuscated command gets through. For secret readers, a variable is
not followed (`K=$(op read x); echo "$K"`), nor is what an interpreter prints:
2 of the 137 `op item get --format json | python3` commands in the replay leaked.

Always deny, never deny-once: the measured failure is an agent that had the
rule in context and ran the command anyway, so the retry must not pass. The
way through is a safe form or the redactor.

Fail-open: unparseable payload, non-dict shapes, any exception => exit 0.
Escape hatch:
  touch ~/.claude/cache/process-argv-guard/.guard-off

Creating an override for these guards is denied as a speed bump, not a sandbox.
It catches simple shell forms only; a person may still use the documented escape
hatch after deciding the block is wrong.
"""
from __future__ import annotations

import datetime
import fcntl
import fnmatch
import json
import os
import re
import shlex
import stat
import sys
from pathlib import Path

OVERRIDE_FILE = Path.home() / ".claude" / "cache" / "process-argv-guard" / ".guard-off"
FAILURE_LOG = Path.home() / ".claude" / "cache" / "guard-failures.log"
FAILURE_LOG_MAX = 256 * 1024
GUARD_NAME = "process-argv-guard"

# Blank the value of every NAME=value. The narrower redactor first proposed
# (--binding [A-Z_]+= and *KEY|TOKEN|SECRET=) left R2_ACCESS_KEY_ID=,
# DATABASE_URL=postgres://u:pw@... and PASSWORD= in clear text, verified on
# fake input 2026-10-07 (commit review of c7dc75f). No space inside the
# expression, so it survives the crude fallback's whitespace split.
REDACTOR_CORE = r"s/([A-Za-z0-9_.-]+=)[^[:space:]]+/\1REDACTED/g"
REDACTOR = f"sed -E '{REDACTOR_CORE}'"

# Drops every `... {` block of `NAME => value` lines, through its closing brace,
# so a value that spans lines goes too. Keeps state, pid, runs, last exit code.
# Checked 2026-12-02 against real `launchctl print` and `dumpstate` output held
# in memory: the live token was in the input and not in what came out.
LAUNCHD_FILTER_CORE = "/=>/,/}/d"
LAUNCHD_FILTER = f"sed '{LAUNCHD_FILTER_CORE}'"

# What a leak prints; picks the filter that clears it and the message.
ARGV, LAUNCHD, GETENV, CONFIG, SECRET, OVERRIDE = "argv", "launchd", "launchd-value", "codex-config", "secret", "guard-override"
Hit = tuple[str, str]  # (source, headline)

MAX_DEPTH = 4
OPS = ";&|()<>\n"
HEREDOC = re.compile(r"((?<!<)<<-?\s*['\"]?(\w+)['\"]?)([^\n]*)\n(.*?)\n\s*\2\b", re.S)
SUBST = re.compile(r"\$\(([^()]*)\)|`([^`]*)`")
SINGLE_QUOTED = re.compile(r"'[^']*'")
# Stands in for a substitution that was cut out and analysed on its own: a
# private-use character, which no path holds.
CUT = "\ue000"
HELD = "\ue001"  # the same, for a substitution whose output is a secret
TO_DEV_NULL = "\0stdout-to-dev-null"  # a word no command line can hold
# These two count for SECRET only, see secret_leak.
TO_FILE = "\0stdout-to-file"
TO_SESSION = "\0stdout-to-stderr-or-terminal"
MARKS = {TO_DEV_NULL, TO_FILE, TO_SESSION}
SHOWN = re.compile(r"/dev/(std(out|err)|tty|fd/)")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
PROC_PATH = re.compile(r"^<?/proc/[^/\s]+/(cmdline|environ)$")
GUARD_OFF_PATH = re.compile(r"(?:^|/)(?:process-argv-guard|read-guard|\.claude-sessions)/\.guard-off$")
WRITES_ANY_PATH = {"touch", "tee"}
WRITES_LAST_PATH = {"cp", "mv", "ln", "install"}

# Wrappers whose remaining words are the real command, with the options that
# take a separate value (so the value is not read as the command word).
WRAPPERS = {
    "sudo": {"-u", "-g", "-C", "-h", "-p", "-U", "-r", "-t"},
    "env": {"-u", "-P", "-S", "-C"},
    "xargs": {"-I", "-J", "-n", "-L", "-P", "-s", "-E", "-R", "-S", "-d", "-a"},
    "watch": {"-n", "-d"},
    "nice": {"-n"},
    "stdbuf": {"-i", "-o", "-e"},
    "command": set(), "exec": set(), "nohup": set(), "time": set(),
    "caffeinate": set(), "q": set(), "builtin": set(),
}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
SHELL_KEYWORDS = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "}"}

ARG_COLUMNS = {"args", "command", "cmd"}
# ps short options that take a value (macOS and procps); the value may be attached.
PS_VALUE_OPTS = set("GgMNOopqtUu")
# pgrep short options that take a value.
PGREP_VALUE_OPTS = set("dFGgJMNPstUu")

LAUNCHCTL_LEAKS = {
    "print": "launchctl print lists launchd's environment, values included",
    "dumpstate": "launchctl dumpstate lists every job's environment, values included",
    "procinfo": "launchctl procinfo prints a process's arguments and environment",
}

GREPS = {"grep", "egrep", "fgrep", "zgrep", "ugrep", "ug", "rg", "ag", "ack"}
# Commands that print the contents of a file they are given. A blocklist, unlike
# ps above: a path argument is usually a write or a name (cp, chmod, stat,
# op inject -o, render-home.py), and denying those would break dotfiles-sync.
READERS = GREPS | {
    "cat", "tac", "bat", "batcat", "less", "more", "most", "head", "tail", "sed", "gsed", "awk",
    "gawk", "mawk", "perl", "ruby", "cut", "sort", "uniq", "nl", "tr", "rev", "fold", "fmt", "pr",
    "column", "paste", "comm", "join", "expand", "strings", "od", "xxd", "hexdump", "base64",
    "diff", "gdiff", "sdiff", "colordiff", "delta", "difft", "jq", "yq", "tomlq", "dasel", "taplo",
    "done",  # while read ...; done < file
}
# Short options that take a value, so a letter inside the value is not an option.
GREP_VALUE_OPTS = {"rg": set("ABCEMTdefgjmrt")}
GREP_VALUE_OPTS_DEFAULT = set("ABCDdefm")

# Codex code mode: `tools.exec_command({cmd:"..."})` inside an `exec` call.
JS_CMD = re.compile(r"""(?:\bcmd|["']cmd["'])\s*:\s*(["'`])((?:\\.|(?!\1).)*)\1""", re.S)
JS_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\n": ""}


def base(word: str) -> str:
    return word.rsplit("/", 1)[-1]


# --- parsing ---------------------------------------------------------------

def after_quote(s: str, i: int) -> int:
    """Index after the single-quoted string whose opening quote is at i."""
    return s.index("'", i + 1) + 1


def after_paren(s: str, i: int) -> int:
    """Index after the `)` that closes the `(` before i. ValueError when none does."""
    depth, quoted = 1, False
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
        elif c == "'" and not quoted:
            i = after_quote(s, i)
        elif s.startswith("$(", i) and quoted:  # has its own quoting inside "..."
            i = after_paren(s, i + 2)
        else:
            if c == '"':
                quoted = not quoted
            elif c == "(" and not quoted:
                depth += 1
            elif c == ")" and not quoted:
                depth -= 1
                if not depth:
                    return i + 1
            i += 1
    raise ValueError("unbalanced parenthesis")


def cut_substitutions(s: str, heredoc: bool = False) -> tuple[str, list[str]]:
    """Split a command into itself with every `$(...)`, backtick pair, `<(...)`
    and `>(...)` replaced by CUT, and the commands that were inside. Single
    quotes are data, an escaped `\\$(` or backtick is literal, and comments are
    dropped. A heredoc body has no quoting of its own. ValueError when a quote
    or parenthesis never closes.

    Cutting matters for what is left: in `launchctl print gui/$(id -u)/x | wc -l`
    the parentheses otherwise end the pipeline before `wc` is seen."""
    out: list[str] = []
    inner: list[str] = []
    quoted = heredoc
    i = 0
    while i < len(s):
        c = s[i]
        if c == "\\":
            out.append(s[i:i + 2])
            i += 2
            continue
        if c == "'" and not quoted:
            end = after_quote(s, i)
            out.append(s[i:end])
            i = end
            continue
        if c == "#" and not quoted and (i == 0 or s[i - 1] in " \t\n;&|()"):
            while i < len(s) and s[i] != "\n":
                i += 1
            continue
        if s.startswith("$(", i) or (not quoted and s[i:i + 2] in ("<(", ">(")):
            end = after_paren(s, i + 2)
            inner.append(s[i + 2:end - 1])
            out.append(CUT)
            i = end
            continue
        if c == "`":
            end = i + 1
            while end < len(s) and s[end] != "`":
                end += 2 if s[end] == "\\" else 1
            if end >= len(s):
                raise ValueError("unbalanced backtick")
            inner.append(s[i + 1:end].replace("\\`", "`"))
            out.append(CUT)
            i = end + 1
            continue
        if c == '"' and not heredoc:
            quoted = not quoted
        out.append(c)
        i += 1
    return "".join(out), inner


def pipelines(command: str) -> list[list[list[str]]]:
    """Pipelines -> stages -> words. Redirection operators and their targets are
    dropped, except that an input redirection target stays as a `<path` word so
    a /proc read through `<` is still seen, and a stage whose stdout is redirected
    carries the mark for where it goes."""
    lex = shlex.shlex(command, posix=True, punctuation_chars=OPS)
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""
    toks = list(lex)  # ValueError on an unbalanced quote

    out: list[list[list[str]]] = []
    stages: list[list[str]] = []
    cur: list[str] = []
    i = 0
    while i < len(toks):
        t = toks[i]
        is_op = bool(t) and all(c in OPS for c in t)
        if not is_op:
            cur.append(t)  # comments are gone; a quoted "# heading" is a word
            i += 1
            continue
        if "<" in t or ">" in t:
            target = toks[i + 1] if i + 1 < len(toks) else ""
            if t == "<<<" and target:
                cur.append("<<<" + target)  # a here-string is read as input
            elif "<" in t and target:
                cur.append("<" + target)
            else:
                # shlex splits `2>` into "2" and ">". A lone digit here is taken as
                # the descriptor, so `head -n 2 >/dev/null` is denied, not passed.
                fd = cur.pop() if cur and re.fullmatch(r"\d", cur[-1]) and "&>" not in t else "1"
                if fd == "1":  # the last redirection of stdout wins
                    cur = [w for w in cur if w not in (TO_DEV_NULL, TO_FILE)]
                    if target == "/dev/null":
                        cur.append(TO_DEV_NULL)
                    elif SHOWN.match(target) or (t.endswith("&") and re.fullmatch(r"[02-9]", target)):
                        cur.append(TO_SESSION)
                    elif CUT not in target and not (t.endswith("&") and target in ("1", "-")):
                        cur.append(TO_FILE)
            i += 2
            continue
        # A line break after `|` continues the pipeline. shlex merges an operator
        # run, so it arrives as "|\n", or as a lone "\n" when a space separates them.
        if t.strip("\n") == "" and i > 0 and toks[i - 1].replace("\n", "") in ("|", "|&"):
            i += 1
            continue
        if t.replace("\n", "") in ("|", "|&"):
            stages.append(cur)
        else:
            stages.append(cur)
            out.append(stages)
            stages = []
        cur = []
        i += 1
    stages.append(cur)
    out.append(stages)
    return [[s for s in p if s] for p in out if any(p)]


def crude_pipelines(command: str) -> list[list[list[str]]]:
    """Fallback for a command shlex cannot parse (an apostrophe in a comment, an
    unbalanced quote): lines and `;`/`&&`/`||` split pipelines, `|` splits stages."""
    out = []
    for chunk in re.split(r"\n|;|&&|\|\|", command):
        stages = [s.split() for s in re.split(r"\|", chunk)]
        stages = [s for s in stages if s and not s[0].startswith("#")]
        if stages:
            out.append(stages)
    return out


def parse(flat: str) -> list[list[list[str]]]:
    try:
        return pipelines(flat)
    except ValueError:
        stripped = re.sub(r"(?m)(^|\s)#.*$", r"\1", flat)
        try:
            return pipelines(stripped)
        except ValueError:
            return crude_pipelines(stripped)


def unwrap(words: list[str]) -> list[str]:
    while words:
        w = words[0]
        if ASSIGNMENT.match(w) or w in SHELL_KEYWORDS:
            words = words[1:]
            continue
        name = base(w)
        if name in WRAPPERS:
            takes_value = WRAPPERS[name]
            words = words[1:]
            while words and words[0].startswith("-") and words[0] != "-":
                opt = words[0]
                words = words[1:]
                if opt in takes_value and words:
                    words = words[1:]
            continue
        if name == "timeout":
            words = words[1:]
            while words and words[0].startswith("-"):
                words = words[1:]
            words = words[1:]  # the duration
            continue
        if name == "script":  # script [-flags] [file [command ...]]
            words = words[1:]
            while words and words[0].startswith("-"):
                words = words[1:]
            words = words[1:]  # the typescript file
            continue
        break
    return words


# --- the live Codex config ---------------------------------------------------

def bounded(values: list[str]) -> list[str]:
    """At most 64 different values, the ones that can name the live config first."""
    return sorted(dict.fromkeys(values), key=lambda v: not re.search(r"\.codex|config\.toml", v))[:64]


class Scope:
    """Where a relative path and a variable can point, as far as one command says.

    Folders and values are only ever added. Which one holds at a given word depends
    on subshells, branches, `case` patterns and child shells, and a wrong answer
    there lets a read through (reviews of 0a28ecb and f6d6c97). Keeping them all
    costs a denial when one line both visits ~/.codex and reads another folder's
    config.toml by relative path; an absolute path clears it."""

    def __init__(self, cwd: object = "") -> None:
        self.home = str(Path.home())
        self.codex = os.path.join(self.home, ".codex")
        self.cwds = [cwd if isinstance(cwd, str) else ""]
        self.vars = {"HOME": [self.home], "CODEX_HOME": [self.codex]}

    def expand(self, word: str) -> list[str]:
        """The values a word can take. An unknown variable stays as written."""
        values = [re.sub(r"^~(?=/|$)", lambda _: self.home, word)]
        for name, known in self.vars.items():
            ref = re.compile(r"\$(?:%s\b|\{%s\})" % (name, name))
            if any(ref.search(v) for v in values):
                values = bounded([ref.sub(lambda _, k=k: k, v) for v in values for k in known])
        return values

    def note(self, words: list[str]) -> None:
        """Remember `F=path`, `for f in paths` and `cd dir` for the commands after it."""
        while words and words[0] in SHELL_KEYWORDS:
            words = words[1:]
        if words[:1] == ["for"] and words[2:3] == ["in"]:
            self.add(words[1], [v for w in words[3:] for v in self.expand(w)])
        elif words[:1] == ["cd"]:
            for w in words[1:]:
                if not w.startswith("-"):
                    went = [os.path.normpath(os.path.join(c, v)) for c in self.cwds for v in self.expand(w)]
                    self.cwds = bounded(went + self.cwds)
                    break
        else:
            for w in words[1:] if words[:1] in (["export"], ["local"], ["readonly"]) else words:
                name, eq, value = w.partition("=")
                if not (eq and name.isidentifier()):
                    break
                self.add(name, self.expand(value))

    def add(self, name: str, values: list[str]) -> None:
        self.vars[name] = bounded(values + self.vars.get(name, [])) or [""]

    def paths(self, word: str) -> list[str]:
        word = word.strip("\"'")
        word = re.sub(r"\{[^{}]*\bconfig\.toml\b[^{}]*\}", "config.toml", word)  # {a,config.toml}
        return [os.path.normpath(os.path.join(c, v)) for v in self.expand(word) if v for c in self.cwds]

    def is_live_config(self, word: str) -> bool:
        for path in self.paths(word):
            folder, name = os.path.split(path)
            if name == "config.toml.opvault":
                continue
            if not (name.startswith("config.toml")
                    or (re.search(r"[*?\[]", name) and fnmatch.fnmatch("config.toml", name))):
                continue
            if folder == self.codex:
                return True
            if re.search(r"(^|/)\.codex\}?$", folder):
                # Copies that bootstrap backs up, or a folder only the shell knows.
                if folder.startswith(os.path.join(self.home, ".local", "state") + os.sep):
                    return True
                if "$" in folder or CUT in folder:
                    return True
        return False

    def is_codex_folder(self, word: str) -> bool:
        return self.codex in self.paths(word)


# The live file and the backup names seen beside it: same tokens, and a filter on
# `config.toml` or on the toml type leaves the backups in.
CONFIG_NAMES = ("config.toml", "config.toml.bak.20260822-073812", "config.toml.pre-fix-20260822")


def covers_config(globs: list[str], types: list[str]) -> bool:
    """Whether a folder search with these name filters still opens the live
    config or a backup of it. A leading `!` leaves names out."""
    def matches(glob: str, name: str) -> bool:
        group = re.search(r"\{([^{}]*)\}", glob)
        if group:
            return any(matches(glob[:group.start()] + part + glob[group.end():], name)
                       for part in group.group(1).split(","))
        return fnmatch.fnmatch(name, re.sub(r"^/|^(\*\*/)+", "", glob))

    wanted = [g for g in globs if not g.startswith("!")]
    if wanted:
        return any(matches(g, name) for g in wanted for name in CONFIG_NAMES)
    if all(any(matches(g[1:], name) for g in globs) for name in CONFIG_NAMES):
        return False
    chosen = [t for t in types if not t.startswith("!")]
    return not chosen or bool({"toml", "all"} & set(chosen))


# Long options that take a separate value, and what the value is. An unknown one
# would make its value look like the pattern, and the pattern like a path.
GREP_LONG_VALUES = {
    "--regexp": "pattern", "--file": "pattern",
    "--include": "glob", "--glob": "glob", "--iglob": "glob", "--exclude": "!glob",
    "--type": "type", "--type-not": "!type",
    **dict.fromkeys((
        "--after-context", "--before-context", "--context", "--max-count",
        "--binary-files", "--devices", "--directories", "--exclude-dir", "--exclude-from", "--label",
    ), ""),
}
RG_LONG_VALUES = GREP_LONG_VALUES | dict.fromkeys((  # from `rg --help`
    "--color", "--colors", "--context-separator", "--dfa-size-limit", "--encoding", "--engine",
    "--field-context-separator", "--field-match-separator", "--generate", "--hostname-bin",
    "--hyperlink-format", "--ignore-file", "--max-columns", "--max-depth", "--max-filesize",
    "--path-separator", "--pre", "--pre-glob", "--regex-size-limit", "--replace", "--sort",
    "--sortr", "--threads", "--type-add", "--type-clear"), "")


def grep_args(name: str, args: list[str]) -> tuple[bool, bool, list[str]]:
    """(prints no matching text, a folder search that opens the config, file operands)"""
    takes_value = GREP_VALUE_OPTS.get(name, GREP_VALUE_OPTS_DEFAULT)
    long_values = RG_LONG_VALUES if name == "rg" else GREP_LONG_VALUES
    # ripgrep's -L is --follow: it still prints matching lines.
    silent_opts = "cql" if name == "rg" else "cqlL"
    silent = has_pattern = False
    recursive = name in ("rg", "ag", "ack")
    globs: list[str] = []
    types: list[str] = []
    operands: list[str] = []

    def value(kind: str, text: str) -> None:
        nonlocal has_pattern
        has_pattern |= kind == "pattern"
        if kind.endswith("glob"):
            globs.append(kind[:-4] + text)
        elif kind.endswith("type"):
            types.append(kind[:-4] + text)

    i = 0
    while i < len(args):
        a = args[i]
        following = args[i + 1] if i + 1 < len(args) else ""
        i += 1
        if a == "--":
            operands += args[i:]
            break
        if a.startswith("--"):
            opt, eq, text = a.partition("=")
            silent |= opt in ("--count", "--quiet", "--silent", "--files-with-matches",
                              "--files-without-match", "--files")
            recursive |= opt in ("--recursive", "--dereference-recursive")
            if opt in long_values:
                value(long_values[opt], text if eq else following)
                i += 0 if eq else 1
        elif a.startswith("-") and len(a) > 1:
            for j, ch in enumerate(a[1:], 1):
                if ch in takes_value:
                    kind = {"e": "pattern", "f": "pattern", "g": "glob", "t": "type", "T": "!type"}.get(ch, "")
                    value(kind, a[j + 1:] or following)
                    i += 0 if a[j + 1:] else 1
                    break
                silent |= ch in silent_opts
                recursive |= ch in "rR"
        else:
            operands.append(a)
    if not has_pattern:
        operands = operands[1:]  # the pattern; it may well be the config's path
    return silent, recursive and covers_config(globs, types), operands


def config_leak(name: str, args: list[str], scope: Scope, piped: bool = False) -> Hit | None:
    files = [a[1:] for a in args if a.startswith("<") and not a.startswith("<<")]
    operands = [a for a in args if not a.startswith("<")]
    if name in GREPS:
        silent, recursive, operands = grep_args(name, operands)
        if silent:
            return None
        if recursive and not operands and not files and not piped:
            operands = ["."]  # no path: the current directory
        if recursive and any(scope.is_codex_folder(a) for a in operands):
            return CONFIG, f"{name} over ~/.codex prints lines of config.toml"
    elif name == "git" and "--no-index" in args:
        pass
    elif name not in READERS:
        return None
    elif name in ("sed", "gsed") and any(
            re.match(r"-[Enrsuzla]*[iI]|--in-place", a) for a in operands):
        return None
    elif name in ("perl", "ruby") and any(re.match(r"-[0-9pnlaw]*i", a) for a in operands):
        return None
    elif name in ("diff", "gdiff") and any(a in ("-q", "--brief") for a in operands):
        return None
    if any(scope.is_live_config(f) for f in files + operands):
        return CONFIG, f"{name} on the live Codex config"
    return None


# --- per-command decisions --------------------------------------------------

def split_cols(spec: str) -> list[str]:
    return [c.split("=", 1)[0].lower() for c in re.split(r"[,\s]+", spec) if c]


def ps_leak(args: list[str]) -> str | None:
    cols: list[str] = []
    env = names_only = has_o = adds_default = False
    i = 0
    while i < len(args):
        a = args[i]
        nxt = args[i + 1] if i + 1 < len(args) else ""
        if a.startswith("--"):
            name, eq, val = a[2:].partition("=")
            if name in ("format", "o"):
                if not eq:
                    val, i = nxt, i + 1
                cols += split_cols(val)
                has_o = True
        elif a.startswith("-") and len(a) > 1:
            cluster = a[1:]
            for j, ch in enumerate(cluster):
                if ch == "E":
                    env = True
                elif ch == "c":
                    names_only = True
                elif ch in "jlvfF":  # format sets appended to -o, each with COMMAND
                    adds_default = True
                elif ch in PS_VALUE_OPTS:
                    val = cluster[j + 1:]
                    if not val:
                        val, i = nxt, i + 1
                    if ch in "oO":
                        cols += split_cols(val)
                        has_o = has_o or ch == "o"
                        adds_default = adds_default or ch == "O"
                    break
        elif re.fullmatch(r"[A-Za-z]+", a):  # BSD-style cluster: aux, eww, axo
            for j, ch in enumerate(a):
                if ch == "e":
                    env = True
                elif ch == "c":
                    names_only = True
                elif ch in "jluv":
                    adds_default = True
                elif ch in "oO":
                    val = a[j + 1:]
                    if not val:
                        val, i = nxt, i + 1
                    cols += split_cols(val)
                    has_o = has_o or ch == "o"
                    adds_default = adds_default or ch == "O"
                    break
        i += 1
    if env:
        return "ps showing process environments"
    if ARG_COLUMNS & set(cols):
        return "ps printing the args/command column"
    if names_only:
        return None
    # -j/-l/-v/-f/u/-O append a COMMAND column to any -o list on macOS
    # (verified on header rows 2026-10-07, commit review of c7dc75f).
    if has_o and not adds_default:
        return None
    return "ps printing full command lines"


def pgrep_leak(args: list[str]) -> str | None:
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("--list-full", "--list-name"):
            return f"pgrep {a}"
        if a.startswith("-") and not a.startswith("--") and len(a) > 1:
            cluster = a[1:]
            for j, ch in enumerate(cluster):
                if ch in "la":
                    return f"pgrep -{ch} prints process names or arguments"
                if ch in PGREP_VALUE_OPTS:
                    if not cluster[j + 1:]:
                        i += 1
                    break
        i += 1
    return None


def sanitizes(words: list[str], source: str) -> bool:
    words = [w for w in unwrap(words) if w != TO_DEV_NULL]
    if not words:
        return False
    name = base(words[0])
    if name == "wc":
        return True
    if name == "sed":
        # Only the canonical filter for this source, alone: a sed that merely says
        # REDACTED is not one, and `-e p` / `-n` before it would print lines as
        # they are.
        args = words[1:]
        if source == LAUNCHD:  # exact: `s/=>/:/;/=>/,/}/d` holds it and drops nothing
            return [w.strip("\"'") for w in args if w not in ("-E", "-r", "-e")] == [LAUNCHD_FILTER_CORE]
        return (source == ARGV and any(REDACTOR_CORE in w for w in args)
                and all(w in ("-E", "-r", "-e") or REDACTOR_CORE in w for w in args))
    if name in ("grep", "egrep", "rg"):
        return grep_args(name, words[1:])[0]
    return False


def stage_leak(words: list[str], depth: int, scope: Scope, piped: bool) -> Hit | None:
    if any(PROC_PATH.match(w) for w in words):
        return ARGV, "reading /proc/<pid>/cmdline or environ"
    words = [w for w in unwrap(words) if w != TO_DEV_NULL]
    if not words:
        return None
    if words[0].startswith("<"):  # no command: $(<file), or `< file` in zsh
        return config_leak("cat", words, scope)
    name = base(words[0])
    args = words[1:]
    if name == "ps":
        headline = ps_leak(args)
        return (ARGV, headline) if headline else None
    if name == "pgrep":
        headline = pgrep_leak(args)
        return (ARGV, headline) if headline else None
    if name in ("pstree", "procs"):  # both print full command lines by default
        return ARGV, f"{name} printing full command lines"
    if name == "launchctl":
        if args[:1] == ["getenv"]:  # a bare value: no filter can tell it from text
            return GETENV, "launchctl getenv prints the value"
        headline = LAUNCHCTL_LEAKS.get(args[0]) if args else None
        return (LAUNCHD, headline) if headline else None
    if name in SHELLS or name == "eval":
        return analyze(nested_command(name, args), depth + 1, scope)
    return config_leak(name, args, scope, piped)


def nested_command(name: str, args: list[str]) -> str:
    """The command text a shell or `eval` is given in its arguments, or ""."""
    if name == "eval":
        return " ".join(args)
    for a in args:
        if a.startswith("<<<"):  # bash <<< 'ps aux'
            return a[3:]
    for k, a in enumerate(args):
        if a.startswith("-") and not a.startswith("--") and "c" in a[1:]:
            return args[k + 1] if k + 1 < len(args) else ""
    return ""


# --- commands that print a secret -------------------------------------------
#
# The sources above hold secrets among other things, so for them only a few
# filters count as safe. A secret reader is run to use the value, hundreds of
# times a month, so the question here is where its output goes.

# What carries text on to its own output, whole or in part. Everything else that
# reads a secret on stdin (wrangler, gh, python3, shasum) is taken to use it.
PASSES_ON = READERS | {"echo", "printf", "print", "tee", "base32", "iconv", "vis"}
PRINTS_ARGUMENTS = {"echo", "printf", "print"}
OP_GLOBAL_VALUES = {"--account", "--config", "--encoding", "--format", "--session"}
KEYCHAIN_READS = {"find-generic-password", "find-internet-password"}
KEYCHAIN_VALUE_OPTS = set("acCdDGjlprst")
# The fields of 1Password's API Credential template that hold no secret. Reading
# one is the commonest use of a bare `op read`.
PLAIN_FIELDS = {"notesPlain", "username", "type", "filename", "valid from", "validFrom", "expires", "hostname"}
PLAIN = "\ue002"  # in a jq program, a select(...) that keeps plain fields only
KEPT = "\ue003"  # any other select(...)
TEXT = "\ue004"  # a string, or a value that is safe to print
PLAIN_TEST = r"\s*\.(?:label|id)\s*==\s*\"([^\"]*)\"\s*"
# Which kind of text it is: one value; a 1Password item as JSON; the item a write
# prints back, of which a caller needs the id at most; or a password on stderr,
# which neither `$(...)` nor `>/dev/null` keeps out of the session.
VALUE, ITEM, WRITTEN, ON_STDERR = "value", "item", "written item", "stderr"


def has_option(args: list[str], *names: str) -> bool:
    return any(a == n or a.startswith(n + "=") for a in args for n in names)


def op_leak(args: list[str]) -> tuple[str, str] | None:
    command: list[str] = []
    rest = iter(args)
    for a in rest:
        if a in OP_GLOBAL_VALUES:
            next(rest, None)
        elif not a.startswith("-"):
            command.append(a)
    if has_option(args, "--help", "-h"):
        return None
    to_file = has_option(args, "--out-file") or any(re.match(r"-[a-z]*o", a) for a in args)
    if command[:1] == ["read"] and not to_file:
        if command[1:] and command[1].rsplit("/", 1)[-1] in PLAIN_FIELDS:
            return None
        return "op read prints the value", VALUE
    if command[:1] == ["inject"] and not to_file:
        return "op inject without -o prints the filled-in template", VALUE
    if command[:2] == ["document", "get"] and not to_file:
        return "op document get prints the file", VALUE
    if command[:1] == ["item"] and command[1:2] in (["get"], ["create"], ["edit"]):
        # Concealed fields are concealed in the human-readable output only.
        as_json = "--format=json" in args or any(
            a == "--format" and b == "json" for a, b in zip(args, args[1:]))
        what = f"op item {command[1]}"
        fields = [b for a, b in zip(args, args[1:]) if a == "--fields"]
        fields += [a.partition("=")[2] for a in args if a.startswith("--fields=")]
        names = {re.sub(r"^label=", "", f.strip()) for value in fields for f in value.split(",")}
        if names and names <= PLAIN_FIELDS:
            return None
        if as_json:
            return f"{what} --format json prints every field value", ITEM if command[1] == "get" else WRITTEN
        if names or has_option(args, "--reveal"):
            return f"{what} with --reveal or --fields prints the value", VALUE
    return None


def secret_reader(name: str, args: list[str]) -> tuple[str, str] | None:
    """(headline, kind) when this command prints a secret."""
    if re.fullmatch(r"python[\d.]*", name):
        while args and re.fullmatch(r"-[A-Za-bd-ln-z]+", args[0]):  # -u, -I, but not -c or -m
            args = args[1:]
        name, args = (base(args[0]), args[1:]) if args else ("", [])
    if name == "with-secret":
        own = args[:args.index("--")] if "--" in args else args
        if own and "--as" not in own and "--help" not in own:
            return "with-secret without --as prints the value", VALUE
    elif name in ("op", "opw", "opw-agent"):
        return op_leak(args)
    elif name == "mcp-op-headers":
        if any(not a.startswith("-") for a in args) and "--clear-cache" not in args and "--list" not in args:
            return "mcp-op-headers prints the key", VALUE
    elif name == "mcp-auth-headers.py":
        if "--clear-cache" not in args:
            return "mcp-auth-headers.py prints the key", VALUE
    elif name == "security":
        start = next((i for i, a in enumerate(args) if a in KEYCHAIN_READS), len(args))
        rest = iter(args[start + 1:])
        for a in rest:
            for j, ch in enumerate(a[1:] if a.startswith("-") else ""):
                if ch == "g":
                    return "security -g prints the password on stderr; use -w", ON_STDERR
                if ch == "w":
                    return "security -w prints the password", VALUE
                if ch in KEYCHAIN_VALUE_OPTS:
                    if not a[j + 2:]:
                        next(rest, None)
                    break
    return None


def jq_program(args: list[str]) -> str:
    """The program among jq's arguments; "." (print it all) when it is in a file."""
    rest = iter(args)
    for a in rest:
        if a in ("--arg", "--argjson", "--slurpfile", "--rawfile"):
            next(rest, None), next(rest, None)
        elif a == "--indent":
            next(rest, None)
        elif a == "--from-file" or re.fullmatch(r"-[A-Za-z]*f[A-Za-z]*", a):
            return "."
        elif not a.startswith("-"):
            return a
    return "."


def jq_without_text(program: str) -> str:
    r"""Each string becomes TEXT and what it interpolates: `"\(.label): x"` -> `TEXT(.label)`.
    ValueError when a quote or parenthesis never closes."""
    out, i, quoted = [], 0, False
    while i < len(program):
        if quoted and program.startswith("\\(", i):
            end = after_paren(program, i + 2)
            out.append("(" + jq_without_text(program[i + 2:end - 1]) + ")")
            i = end
        elif quoted and program[i] == "\\":
            i += 2
        else:
            if program[i] == '"':
                quoted = not quoted
                out.append(TEXT if quoted else "")
            elif not quoted:
                out.append(program[i])
            i += 1
    if quoted:
        raise ValueError("unbalanced quote")
    return "".join(out)


# A jq program is judged by a small vocabulary, because the ways to print a whole
# item have no end (`del(.id)`, `.title = "x"`, `.id as $i | .`, `to_entries`). Any
# other word, operator or variable counts as printing values. Checked 2026-12-02
# by running jq on a made-up item: of 1.9 million generated programs, none of the
# 56,000 this allowed printed the value.
JQ_WORDS = {
    "id", "title", "label", "type", "name", "href", "section", "category", "version", "created_at",
    "updated_at", "purpose", "vault", "urls", "state", "tags", "files", "size", "fields", "notesPlain",
    "length", "join", "map", "keys", "sort", "unique", "null", "empty", "true", "false"}
JQ_SYMBOLS = re.compile(rf"[A-Za-z_\s.,:|?+/()\[\]{{}}{TEXT}]*")  # no digit, so no index
JQ_OUTPUT_KEY = re.compile(r"[A-Za-z_]\w*\s*:")
JQ_SLICE = re.compile(r"\|\s*\.\[\d*:\d*\]")  # what it cuts is judged without it
# Exact, because jq quotes the value in the error when something else takes it:
# `.value | length, keys` and `{a} + .value | length`.
JQ_VALUE_LENGTH = re.compile(
    rf"(^|[(\[|:,])\s*(?:\(\s*\.value\s*//\s*{TEXT}\s*\)|\.value(?:\s*//\s*{TEXT})?)"
    r"\s*\|\s*length\b(?=\s*(?:[)}\]|]|$))")
# Where an expression begins, its input may still be the whole item or a whole
# field, so it has to pick something out of it.
JQ_BEGINS = re.compile(r"(?:^|[(\[,:+]|//)\s*(?=\S)")
JQ_PICKS = re.compile(rf"\.[A-Za-z_]|[\[({{)\]}}{TEXT}]|(?:length|keys|null|true|false|empty)\b"
                      r"|(?!(?:sort|unique|map|join)\b)[A-Za-z_]\w*\s*[,}:]")  # an object's key
JQ_FIELDS = re.compile(r"\.fields\b(?:\[\])?\??|\bfields(?=\s*[,}])")
JQ_FIELDS_PICKED = re.compile(
    rf"\.[A-Za-z_]|\s*\|\s*(?:\[|\(|map\()*\s*(?:\.[A-Za-z_]|[{{{TEXT}]|length\b)")


def jq_prints_values(args: list[str]) -> bool:
    """False only when a jq program run on a 1Password item plainly prints names,
    lengths or plain fields. What `select(...)` tests is not printed."""
    program = jq_program(args)
    try:
        while start := re.search(r"\bselect\(", program):
            end = after_paren(program, start.end())
            test = program[start.end():end - 1]
            plain = (re.fullmatch(f"{PLAIN_TEST}(?:or{PLAIN_TEST})*", test)
                     and set(re.findall(PLAIN_TEST, test)) <= PLAIN_FIELDS)
            program = program[:start.start()] + (PLAIN if plain else KEPT) + program[end:]
        if re.search(r'"(value|fields)"', program):  # a string can be a key: {"value"}
            return True
        program = jq_without_text(program)
    except ValueError:
        return True
    program = re.sub(PLAIN + r"\s*\|\s*\.value\b", TEXT, program).replace(PLAIN, KEPT)
    program = JQ_SLICE.sub("", JQ_VALUE_LENGTH.sub(rf"\1 {TEXT}", program))
    program = re.sub(rf"\bmap\(\s*{KEPT}\s*\)", KEPT, program)
    program = re.sub(rf"\|\s*{KEPT}", "", program).replace(KEPT, ".")
    words = set(re.findall(r"[A-Za-z_]\w*", JQ_OUTPUT_KEY.sub(":", program)))
    return not (words <= JQ_WORDS and JQ_SYMBOLS.fullmatch(program)
                and not re.search(r"\.\.|\.\s*(?:$|[|,)}\]])", program)
                and all(JQ_PICKS.match(program, m.end()) for m in JQ_BEGINS.finditer(program))
                and all(JQ_FIELDS_PICKED.match(program, m.end()) for m in JQ_FIELDS.finditer(program)))


def passes_on(words: list[str], kind: str) -> bool:
    words = [w for w in unwrap(words) if w not in MARKS]
    if not words:
        return True  # a bare xargs echoes
    name = base(words[0])
    if name in GREPS:
        return not grep_args(name, words[1:])[0]
    if name == "jq" and kind in (ITEM, WRITTEN):
        return jq_prints_values(words[1:])
    return name in PASSES_ON or (kind == WRITTEN and name != "wc")


def reaches_session(stages: list[list[str]], kind: str) -> bool:
    """Whether the secret that the first stage prints is shown: by the last stage,
    or on the way by `>&2` or `tee /dev/stderr`, which a later `wc` does not undo."""
    for i, words in enumerate(stages):
        if i and not passes_on(words, kind):
            return False
        if TO_SESSION in words or ("tee" in map(base, words) and any(map(SHOWN.match, words))):
            return True
    return not {TO_DEV_NULL, TO_FILE} & set(stages[-1])


def secret_stage(words: list[str], depth: int) -> tuple[str, str] | None:
    words = [w for w in unwrap(words) if w not in MARKS]
    if not words:
        return None
    name, args = base(words[0]), words[1:]
    if name in SHELLS or name == "eval":
        return secret_leak(nested_command(name, args), depth + 1)
    held = [a for a in args if HELD in a]
    # A text filter prints what it is given as input: `cat <(...)`, `cat <<< "..."`.
    if name in PASSES_ON - PRINTS_ARGUMENTS:
        held = [a for a in held if a.startswith("<<<") or a.lstrip("<") == HELD]
    elif name not in PRINTS_ARGUMENTS:
        held = []
    if held and not (name in GREPS and grep_args(name, args)[0]):
        return f"{name} of a secret read in a substitution", VALUE
    return secret_reader(name, args)


def hold_secrets(text: str, depth: int, heredoc: bool = False) -> tuple[str, tuple[str, str] | None]:
    """The text with its substitutions cut out, HELD in place of each one that
    captures a secret; and the hit for one whose secret is not captured."""
    flat, cut = substitutions(text, heredoc)
    hits = [secret_leak(inner, depth + 1) for inner in cut]
    marks = iter([HELD if hit else CUT for hit in hits])
    return (re.sub(CUT, lambda _: next(marks, CUT), flat),
            next((hit for hit in hits if hit and hit[1] == ON_STDERR), None))


def secret_leak(command: str, depth: int = 0) -> tuple[str, str] | None:
    """(headline, kind) when the command's output holds a secret. A secret that
    is captured in `$(...)`, written to a file, or read by a command that uses it
    is not printed. A variable is not followed: `K=$(op read x); echo "$K"` passes."""
    if depth > MAX_DEPTH or not command.strip():
        return None
    command = re.sub(r"\\\r?\n", " ", command)
    found: list[tuple[str, str] | None] = []

    def heredoc(m: re.Match) -> str:
        if heredoc_to_shell(command, m):
            found.append(secret_leak(m.group(4), depth + 1))
        elif not re.search(r"['\"]", m.group(1)):
            body, hit = hold_secrets(m.group(4), depth, heredoc=True)
            found.append(hit)
            if HELD in body:
                return f"<<<{HELD} {m.group(3)}"
        return m.group(1) + m.group(3)

    flat, hit = hold_secrets(HEREDOC.sub(heredoc, command), depth)
    found.append(hit)
    for stages in parse(flat):
        for k, words in enumerate(stages):
            hit = secret_stage(words, depth)
            if hit and (hit[1] == ON_STDERR or reaches_session(stages[k:], hit[1])):
                found.append(hit)
    return next((hit for hit in found if hit), None)


def heredoc_to_shell(command: str, m: re.Match) -> bool:
    """True when the heredoc's operator line feeds a shell (`bash <<EOF`,
    `cat <<EOF | sh`): then the body is the command being run, not prose."""
    line = command[command.rfind("\n", 0, m.start()) + 1:m.start()] + " " + m.group(3)
    try:
        parsed = pipelines(line)
    except ValueError:
        parsed = crude_pipelines(line)
    for stages in parsed:
        for words in stages:
            words = unwrap(words)
            if words and base(words[0]) in SHELLS and not any(
                    w.startswith("-") and not w.startswith("--") and "c" in w for w in words[1:]):
                return True
    return False


def substitutions(command: str, heredoc: bool = False) -> tuple[str, list[str]]:
    """Command substitutions run even inside double quotes; single quotes are data.
    An escaped backtick or \\$( is literal text, not a substitution: a commit
    message quoting `ps aux | grep` in double quotes was denied (2026-10-07)."""
    try:
        return cut_substitutions(command, heredoc)
    except ValueError:  # a quote or parenthesis never closes: take what can be found
        scan = re.sub(r"\\[`$]", "", SINGLE_QUOTED.sub("''", command))
        return (re.sub(r"(?<!\\)`", " ; ", command),
                [m.group(1) or m.group(2) or "" for m in SUBST.finditer(scan)])


def analyze(command: str, depth: int, scope: Scope) -> Hit | None:
    if depth > MAX_DEPTH or not command.strip():
        return None
    command = re.sub(r"\\\r?\n", " ", command)
    inners: list[str] = []
    for m in HEREDOC.finditer(command):
        if not re.search(r"['\"]", m.group(1)):
            # An unquoted delimiter still runs $(...) and backticks in the body.
            inners += substitutions(m.group(4), heredoc=True)[1]
        if heredoc_to_shell(command, m):
            inners.append(m.group(4))
    command = HEREDOC.sub(r"\1\3", command)

    flat, cut = substitutions(command)
    inners += cut
    for stages in parse(flat):
        stages = [[w for w in words if w not in (TO_FILE, TO_SESSION)] for words in stages]
        for k, words in enumerate(stages):
            hit = stage_leak(words, depth, scope, piped=k > 0)
            # Only on the last stage: zsh runs these commands, and there
            # `cmd >/dev/null | head` sends the output to both (MULTIOS).
            if hit and TO_DEV_NULL not in stages[-1] and not any(
                    sanitizes(later, hit[0]) for later in stages[k + 1:]):
                return hit
        scope.note(stages[0])
    # After the outer commands, so every folder and path the line sets is known.
    for inner in inners:
        hit = analyze(inner, depth + 1, scope)
        if hit:
            return hit
    return None


def shell_tokens(command: str) -> list[str]:
    """Words and operators. Raises ValueError where shlex cannot read the quotes."""
    lex = shlex.shlex(command, posix=True, punctuation_chars=OPS)
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""
    return list(lex)


def creates_guard_override(command: str) -> bool:
    """Recognize a few direct writes without treating a mention as a write."""
    command = re.sub(r"\\\r?\n", " ", command)
    # A heredoc body is prose unless it is fed to a shell.
    if any(heredoc_to_shell(command, m) and creates_guard_override(m.group(4)) for m in HEREDOC.finditer(command)):
        return True
    command = HEREDOC.sub(r"\1\3", command)
    try:
        tokens = shell_tokens(command)
    except ValueError:  # usually an apostrophe in a comment, which the shell ignores
        command = re.sub(r"(?m)(^|\s)#.*$", r"\1", command)
        try:
            tokens = shell_tokens(command)
        except ValueError:
            tokens = re.findall(r"""[;&|()<>\n]+|[^\s;&|()<>"']+""", command)

    def writes(words: list[str]) -> bool:
        words = unwrap(words)
        paths = [bool(GUARD_OFF_PATH.search(w)) for w in words[1:]]
        name = base(words[0]) if words else ""
        return (name in WRITES_ANY_PATH and any(paths)) or (name in WRITES_LAST_PATH and bool(paths) and paths[-1])

    words: list[str] = []
    into = False  # the next word is where a redirection writes
    for token in tokens:
        if token and all(c in OPS for c in token):
            into = ">" in token
            if set(token) & set("<>") and words and re.fullmatch(r"\d", words[-1]):
                words.pop()  # shlex splits `2>` into "2" and ">"
            if not set(token) & set("<>"):
                if writes(words):
                    return True
                words = []
        elif into:
            if GUARD_OFF_PATH.search(token):
                return True
            into = False
        else:
            words.append(token)
    return writes(words)


def exec_commands(code: str) -> list[str]:
    cmds = []
    for _, body in JS_CMD.findall(code):
        cmds.append(re.sub(r"\\(.)", lambda m: JS_ESCAPES.get(m.group(1), m.group(1)),
                           body, flags=re.S))
    return cmds


# --- hook protocol ----------------------------------------------------------

def log_failure(stage: str, exc: BaseException) -> None:
    """Record a failed check without exposing hook input or changing its result."""
    try:
        tb = exc.__traceback__
        while tb and tb.tb_next:
            tb = tb.tb_next
        line = tb.tb_lineno if tb else 0
        record = "%s guard=%s stage=%s exception=%s line=%d\n" % (
            datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            GUARD_NAME, stage, type(exc).__name__, line)
        FAILURE_LOG.parent.mkdir(parents=True, exist_ok=True)
        before = os.lstat(str(FAILURE_LOG)) if FAILURE_LOG.exists() else None
        if before is not None and not stat.S_ISREG(before.st_mode):
            return
        flags = os.O_RDWR | os.O_APPEND | os.O_CREAT
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(str(FAILURE_LOG), flags, 0o600)
        try:
            after = os.fstat(fd)
            if not stat.S_ISREG(after.st_mode) or (before is not None and before.st_ino != after.st_ino):
                return
            fcntl.flock(fd, fcntl.LOCK_EX)
            size = os.fstat(fd).st_size
            if size + len(record) > FAILURE_LOG_MAX:
                os.lseek(fd, max(0, size - FAILURE_LOG_MAX // 2), os.SEEK_SET)
                kept = os.read(fd, FAILURE_LOG_MAX // 2)
                cut = kept.find(b"\n")
                kept = kept[cut + 1:] if cut >= 0 else kept
                os.ftruncate(fd, 0)
                os.lseek(fd, 0, os.SEEK_SET)
                os.write(fd, kept)
            os.write(fd, record.encode("ascii", "replace"))
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
    except Exception:
        pass

def read_payload() -> dict:
    try:
        payload = json.load(sys.stdin)
    except Exception as exc:
        log_failure("payload", exc)
        return {}
    if not isinstance(payload, dict):
        log_failure("payload", TypeError("payload is not an object"))
        return {}
    return payload


MESSAGES = {
    ARGV: f"""\
Local dev servers pass secrets as argv (wrangler pages dev --binding KEY=value).
This output would land in the session transcript, which is persisted,
ingested by Recall, and archived to R2. On 2026-10-07 `pgrep -fl` leaked
about seven live credentials this way, in two sessions.

Check for a process without printing its arguments:
  pgrep -f <pattern>               pids only
  pgrep -f <pattern> | wc -l       a count
  ps -o pid=,comm= -p <pid>        pid and executable name
  ps -axc                          every process, names only (macOS)

If the arguments really must be seen, pipe them through the redactor as a
later stage of the same pipeline:
  ... | {REDACTOR}
It blanks every NAME=value. A secret passed as a separate argument
(--token abc) is not covered.""",
    LAUNCHD: f"""\
launchd's environment holds live tokens, and this output would land in the
session transcript, which is persisted, ingested by Recall, and archived to
R2. On 2026-12-02 `launchctl print` on one LaunchAgent leaked one this way.

Ask for what you need without the environment:
  launchctl list <label>                        pid, last exit status, program
  launchctl print <target> >/dev/null 2>&1      is it loaded (exit status)
  launchctl print <target> | grep -q 'state = running'
  launchctl print <target> | {LAUNCHD_FILTER}
                                                state, runs, last exit code, with
                                                the environment blocks dropped
  launchctl getenv <NAME> | wc -c               is it set (0 means no)

The NAME=value redactor does not work here: launchd prints NAME => value.
To use a token in a command, read it from the secrets manager for that command
alone (with-secret), not from launchd.""",
    CONFIG: """\
~/.codex/config.toml and its backups hold live tokens in plain text: a
1Password template is materialized there. This output would land in the session
transcript, which is persisted, ingested by Recall, and archived to R2. Between
2026-11-06 and 2026-11-30 three reads of this file leaked one this way.

Read the tracked template, which holds op:// references instead of values:
  ~/.dotfiles/files/home/.codex/config.toml.opvault

For something only the live file knows:
  grep -c <pattern> ~/.codex/config.toml        is it there (-q and -l pass too)
  python3 -c "import tomllib,pathlib; print(tomllib.loads((pathlib.Path.home()/'.codex/config.toml').read_text())['model'])"
                                                one named value that is not a secret

Make changes in the template, then materialize it. Writing the live file is
not blocked. No text filter is accepted: a TOML value can span lines.""",
}
MESSAGES[GETENV] = MESSAGES[LAUNCHD]
MESSAGES[SECRET] = """\
This prints a live credential into the session transcript, which is persisted,
ingested by Recall, and archived to R2. On 2026-12-02 two commands like this
leaked one each, and the only repair is to replace the key.

Use the value without printing it:
  with-secret <item> --as VAR -- <command>      one command gets it, as $VAR
  KEY=$(op read op://vault/item/field)          captured; do not echo it after
  op read ... | npx wrangler secret put NAME    read on stdin by what needs it

Check it without printing it:
  op read ... | wc -c                           its length
  op read ... | grep -q '^prefix_' && echo ok   how it starts
  op read ... >/dev/null && echo readable       with no pipe after it: zsh sends the
                                                output to /dev/null and to the pipe
  [ "$(op read ...)" = "$KEY" ] && echo same

See an item's fields, or one that is not secret (a hostname, a note):
  op item get <item>                            concealed fields stay concealed
  op item get <item> --format json | jq -r '.fields[].label'"""
MESSAGES[OVERRIDE] = """\
This command creates a guard override. The guard is a speed bump, not a sandbox,
but an automated bypass should not be the response to a block."""


def deny(hit: Hit) -> None:
    source, headline = hit
    lines = [
        f"Process-argv guard: BLOCKED ({headline}).",
        "",
        MESSAGES[source],
        "",
        "If this block is wrong, say so to the person and let them decide.",
    ]
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "\n".join(lines),
        }
    }))
    sys.exit(0)


def check(payload: dict) -> None:
    if OVERRIDE_FILE.exists():
        return
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if tool == "exec" and isinstance(tool_input, str):
        tool_input = {"code": tool_input}  # Codex freeform `exec` may send its source bare
    if not isinstance(tool_input, dict):
        return
    scope = Scope(payload.get("cwd"))
    if tool in ("Read", "Grep"):
        path = tool_input.get("file_path" if tool == "Read" else "path")
        folder = False
        if tool == "Grep":
            if tool_input.get("output_mode") != "content":
                return  # names or counts
            path = path or "."
            filters = [[v] if isinstance(v, str) and v else []
                       for v in (tool_input.get("glob"), tool_input.get("type"))]
            folder = covers_config(*filters)
        if isinstance(path, str) and (scope.is_live_config(path)
                                      or (folder and scope.is_codex_folder(path))):
            deny((CONFIG, f"{tool} on the live Codex config"))
        return
    if tool == "Bash":
        command = tool_input.get("command")
        commands = [command] if isinstance(command, str) else []
    elif tool == "exec":
        code = tool_input.get("code") or tool_input.get("input") or tool_input.get("command")
        commands = exec_commands(code) if isinstance(code, str) else []
    else:
        return
    for command in commands:
        if creates_guard_override(command):
            deny((OVERRIDE, "creating a guard override"))
        hit = analyze(command, 0, scope)
        if hit:
            deny(hit)
        secret = secret_leak(command)
        if secret:
            deny((SECRET, secret[0]))


def main() -> None:
    # argv mode ("check") is accepted and ignored; the Codex adapter passes it.
    try:
        check(read_payload())
    except SystemExit:
        raise
    except Exception as exc:
        log_failure("check", exc)
    sys.exit(0)


if __name__ == "__main__":
    main()
