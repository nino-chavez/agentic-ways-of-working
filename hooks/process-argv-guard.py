#!/usr/bin/env python3
"""Process-argv guard — deny commands that print other processes' argv, launchd's environment, or the live Codex config.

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

What makes a pipeline safe: a stage, the leaking one included, whose stdout
goes to /dev/null, or a later stage that is `wc`, `grep -c`/`-q`, or the filter
for that source. The filters differ because the formats do. REDACTOR blanks
NAME=value and nothing else: launchd prints `NAME => value` and the config has
`Name = "value"`, and both come through it untouched (the tests run it). So
launchd output needs LAUNCHD_FILTER, and the config has no filter: a TOML value
can span lines. Output sent to a file is not safe; it is one `cat` away.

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
deliberately obfuscated command gets through.

Always deny, never deny-once: the measured failure is an agent that had the
rule in context and ran the command anyway, so the retry must not pass. The
way through is a safe form or the redactor.

Fail-open: unparseable payload, non-dict shapes, any exception => exit 0.
Escape hatch:
  touch ~/.claude/cache/process-argv-guard/.guard-off
"""
from __future__ import annotations

import copy
import fnmatch
import itertools
import json
import os
import re
import shlex
import sys
from pathlib import Path

OVERRIDE_FILE = Path.home() / ".claude" / "cache" / "process-argv-guard" / ".guard-off"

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
ARGV, LAUNCHD, GETENV, CONFIG = "argv", "launchd", "launchd-value", "codex-config"
Hit = tuple[str, str]  # (source, headline)

MAX_DEPTH = 4
OPS = ";&|()<>\n"
HEREDOC = re.compile(r"((?<!<)<<-?\s*['\"]?(\w+)['\"]?)([^\n]*)\n(.*?)\n\s*\2\b", re.S)
SUBST = re.compile(r"\$\(([^()]*)\)|`([^`]*)`")
SINGLE_QUOTED = re.compile(r"'[^']*'")
# Stands in for a substitution or heredoc that was cut out, so that it is analysed
# where it stood. Each one is new: a private-use character no command line holds.
MARK = re.compile("\ue000\\d+\ue000")
MARK_NUMBERS = itertools.count()
TO_DEV_NULL = "\0stdout-to-dev-null"  # a word no command line can hold
SUBSHELL, SUBSHELL_END = [["("]], [[")"]]
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
PROC_PATH = re.compile(r"^<?/proc/[^/\s]+/(cmdline|environ)$")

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


def new_mark() -> str:
    return f"\ue000{next(MARK_NUMBERS)}\ue000"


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


def cut_substitutions(s: str, heredoc: bool = False) -> tuple[str, dict[str, str]]:
    """Split a command into itself with every `$(...)`, backtick pair, `<(...)`
    and `>(...)` replaced by a mark, and the command behind each mark. Single
    quotes are data, an escaped `\\$(` or backtick is literal, and comments are
    dropped. A heredoc body has no quoting of its own. ValueError when a quote
    or parenthesis never closes.

    Cutting matters for what is left: in `launchctl print gui/$(id -u)/x | wc -l`
    the parentheses otherwise end the pipeline before `wc` is seen."""
    out: list[str] = []
    inner: dict[str, str] = {}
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
            out.append(new_mark())
            inner[out[-1]] = s[i + 2:end - 1]
            i = end
            continue
        if c == "`":
            end = i + 1
            while end < len(s) and s[end] != "`":
                end += 2 if s[end] == "\\" else 1
            if end >= len(s):
                raise ValueError("unbalanced backtick")
            out.append(new_mark())
            inner[out[-1]] = s[i + 1:end].replace("\\`", "`")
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
    a /proc read through `<` is still seen, and a stage whose stdout ends up at
    /dev/null carries TO_DEV_NULL. A subshell's parentheses are pipelines of their
    own, SUBSHELL and SUBSHELL_END."""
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
                    cur = [w for w in cur if w != TO_DEV_NULL]
                    if target == "/dev/null":
                        cur.append(TO_DEV_NULL)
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
            out.extend([[c]] for c in t if c in "()")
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

class Scope:
    """Where a relative path and a variable point, as far as one command says."""

    def __init__(self, cwd: object = "") -> None:
        self.home = str(Path.home())
        self.codex = os.path.join(self.home, ".codex")
        self.cwd = cwd if isinstance(cwd, str) else ""
        self.vars = {"HOME": [self.home], "CODEX_HOME": [self.codex]}
        self.cut: dict[str, list[str]] = {}  # mark -> commands still to analyse

    def child(self) -> Scope:
        """For a shell of its own: what it changes is gone when it ends."""
        new = copy.copy(self)  # `cut` stays shared, so each command is analysed once
        new.vars = dict(self.vars)
        return new

    def expand(self, word: str) -> list[str]:
        """The values a word can take. An unknown variable stays as written."""
        values = [re.sub(r"^~(?=/|$)", lambda _: self.home, word)]
        for name, known in self.vars.items():
            ref = re.compile(r"\$(?:%s\b|\{%s\})" % (name, name))
            if any(ref.search(v) for v in values):
                values = [ref.sub(lambda _, k=k: k, v) for v in values for k in known][:32]
        return values

    def note(self, words: list[str]) -> None:
        """Remember `F=path`, `for f in paths` and `cd dir` for the commands after it."""
        while words and words[0] in SHELL_KEYWORDS:
            words = words[1:]
        if words[:1] == ["for"] and words[2:3] == ["in"]:
            self.vars[words[1]] = [v for w in words[3:] for v in self.expand(w)][:32] or [""]
        elif words[:1] == ["cd"]:
            for w in words[1:]:
                if not w.startswith("-"):
                    self.cwd = os.path.join(self.cwd, self.expand(w)[0])
                    break
        else:
            for w in words[1:] if words[:1] in (["export"], ["local"], ["readonly"]) else words:
                name, eq, value = w.partition("=")
                if not (eq and name.isidentifier()):
                    break
                self.vars[name] = self.expand(value)

    def paths(self, word: str) -> list[str]:
        word = word.strip("\"'")
        word = re.sub(r"\{[^{}]*\bconfig\.toml\b[^{}]*\}", "config.toml", word)  # {a,config.toml}
        return [os.path.normpath(os.path.join(self.cwd, v)) for v in self.expand(word) if v]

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
                if "$" in folder or MARK.search(folder):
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
    if TO_DEV_NULL in words:
        return True
    words = unwrap(words)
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
    if name in SHELLS:
        for a in args:
            if a.startswith("<<<"):  # bash <<< 'ps aux'
                return analyze(a[3:], depth + 1, scope.child())
        for k, a in enumerate(args):
            if a.startswith("-") and not a.startswith("--") and "c" in a[1:]:
                if k + 1 < len(args):
                    return analyze(args[k + 1], depth + 1, scope.child())
                return None
        return None
    if name == "eval":
        return analyze(" ".join(args), depth + 1, scope)
    return config_leak(name, args, scope, piped)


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


def substitutions(command: str, heredoc: bool = False) -> tuple[str, dict[str, str]]:
    """Command substitutions run even inside double quotes; single quotes are data.
    An escaped backtick or \\$( is literal text, not a substitution: a commit
    message quoting `ps aux | grep` in double quotes was denied (2026-10-07)."""
    try:
        return cut_substitutions(command, heredoc)
    except ValueError:  # a quote or parenthesis never closes: take what can be found
        scan = re.sub(r"\\[`$]", "", SINGLE_QUOTED.sub("''", command))
        return (re.sub(r"(?<!\\)`", " ; ", command),
                {new_mark(): m.group(1) or m.group(2) or "" for m in SUBST.finditer(scan)})


def analyze_cut(marks: list[str], depth: int, scope: Scope) -> Hit | None:
    for mark in marks:
        for command in scope.cut.pop(mark, []):
            hit = analyze(command, depth + 1, scope.child())
            if hit:
                return hit
    return None


def analyze(command: str, depth: int, scope: Scope) -> Hit | None:
    if depth > MAX_DEPTH or not command.strip():
        return None
    command = re.sub(r"\\\r?\n", " ", command)
    marks: list[str] = []

    def cut_heredoc(m: re.Match) -> str:
        body, runs = m.group(4), []
        if not re.search(r"['\"]", m.group(1)):
            # An unquoted delimiter still runs $(...) and backticks in the body.
            runs += substitutions(body, heredoc=True)[1].values()
        if heredoc_to_shell(command, m):
            runs.append(body)
        marks.append(new_mark())
        scope.cut[marks[-1]] = runs
        return m.group(1) + marks[-1] + m.group(3)

    command = HEREDOC.sub(cut_heredoc, command)

    flat, inner = substitutions(command)
    for mark, text in inner.items():
        marks.append(mark)
        scope.cut[mark] = [text]
    try:
        parsed = pipelines(flat)
    except ValueError:
        stripped = re.sub(r"(?m)(^|\s)#.*$", r"\1", flat)
        try:
            parsed = pipelines(stripped)
        except ValueError:
            parsed = crude_pipelines(stripped)

    outside: list[Scope] = []
    for stages in parsed:
        if stages == SUBSHELL:
            outside.append(scope.child())
            continue
        if stages == SUBSHELL_END:
            if outside:  # a `case` pattern closes one that never opened
                scope.cwd, scope.vars = outside[-1].cwd, outside.pop().vars
            continue
        # The shell runs these first, in the folder and with the variables of now.
        hit = analyze_cut(MARK.findall(" ".join(w for s in stages for w in s)), depth, scope)
        if hit:
            return hit
        for k, words in enumerate(stages):
            hit = stage_leak(words, depth, scope, piped=k > 0)
            if hit and TO_DEV_NULL not in words and not any(
                    sanitizes(later, hit[0]) for later in stages[k + 1:]):
                return hit
        if len(stages) == 1:  # each stage of a longer one is a shell of its own
            scope.note(stages[0])
    # Whatever stood where no word is kept, such as the target of a redirection.
    return analyze_cut(marks, depth, scope)


def exec_commands(code: str) -> list[str]:
    cmds = []
    for _, body in JS_CMD.findall(code):
        cmds.append(re.sub(r"\\(.)", lambda m: JS_ESCAPES.get(m.group(1), m.group(1)),
                           body, flags=re.S))
    return cmds


# --- hook protocol ----------------------------------------------------------

def read_payload() -> dict:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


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


def deny(hit: Hit) -> None:
    source, headline = hit
    lines = [
        f"Process-argv guard: BLOCKED ({headline}).",
        "",
        MESSAGES[source],
        "",
        f"Override once confirmed safe: touch {OVERRIDE_FILE}",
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
        hit = analyze(command, 0, scope)
        if hit:
            deny(hit)


def main() -> None:
    # argv mode ("check") is accepted and ignored; the Codex adapter passes it.
    try:
        check(read_payload())
    except SystemExit:
        raise
    except Exception:
        pass
    sys.exit(0)


if __name__ == "__main__":
    main()
