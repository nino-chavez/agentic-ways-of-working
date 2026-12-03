#!/usr/bin/env python3
"""Regression test for process-argv-guard.py. Run: python3 -m unittest test_process_argv_guard

Every case feeds a command string to the hook; nothing here runs ps or pgrep.
HOME points at a per-test tmpdir so the .guard-off escape hatch is isolated
and `~/.codex/config.toml` never means the real one. No case reads a real
credential: the fixture values below are made up and built at run time.
Malformed payloads are fed as raw strings, not built by a helper, because a
helper can only ever produce well-shaped payloads (json-shape-guard gap,
2026-09-19).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).with_name("process-argv-guard.py")
REDACTOR = r"sed -E 's/([A-Za-z0-9_.-]+=)[^[:space:]]+/\1REDACTED/g'"
# The narrower redactor first proposed; it leaks R2_ACCESS_KEY_ID= and
# DATABASE_URL=, so it must not unlock a pipeline.
NARROW_REDACTOR = (r"sed -E 's/(--binding [A-Z_]+=)[^ ]+/\1REDACTED/g; "
                   r"s/(KEY|TOKEN|SECRET)=[^ ]+/\1=REDACTED/g'")

DENY = [
    # the spec's forms
    "pgrep -fl wrangler",
    "pgrep -lf wrangler",
    "pgrep -l wrangler",
    "pgrep -a node",
    "pgrep -f -l 'wrangler pages dev'",
    "pgrep -afl node",
    "pgrep --list-full node",
    "pgrep -u me -fl node",
    "ps aux",
    "ps auxww",
    "ps -ef",
    "ps eww 123",
    "ps -o args= -p 123",
    "ps -o command -p 123",
    "ps -o pid,command",
    "ps -ww -p 123",
    "cat /proc/123/cmdline",
    "cat /proc/*/cmdline",
    "tr '\\0' ' ' < /proc/1/cmdline",
    "strings /proc/self/environ",
    # beyond the flag list: plain ps prints the command column on macOS
    "ps -p 123",
    "ps",
    "ps -axo pid,command",
    "ps axo pid,args",
    "ps -O ppid -p 123",
    "ps -c -E -p 123",
    # format sets that append COMMAND to an -o list (commit review of c7dc75f)
    "ps -j -o pid -p 123",
    "ps -l -o pid -p 123",
    "ps -v -o pid -p 123",
    "ps -f -o pid -p 123",
    "ps uo pid",
    # pipelines that still print argv
    "ps aux | grep wrangler",
    "ps aux | grep wrangler | head -5",
    "ps aux | sed 's/foo/bar/'",
    "ps aux | sed 's/x/REDACTED/'",
    f"ps aux | {NARROW_REDACTOR}",
    "pgrep -f wrangler | xargs ps -o args= -p",
    "pgrep -f wrangler | xargs ps -p",
    # wrappers, separators, nesting
    "sudo ps aux",
    "FOO=1 ps aux",
    "env -i ps aux",
    "timeout 5 ps aux",
    "cd /tmp && ps aux",
    "echo hi; pgrep -fl wrangler",
    "true || ps -ef",
    "bash -c 'ps aux'",
    "zsh -lc \"pgrep -fl wrangler\"",
    "eval 'ps aux'",
    "echo \"$(ps aux)\"",
    "x=$(ps aux | grep node); echo $x",
    "echo `ps aux`",
    # a heredoc fed to a shell is the command, not prose
    "bash <<'EOF'\nps aux\nEOF",
    "cat <<'EOF' | sh\npgrep -fl wrangler\nEOF",
    # a here-string is not a heredoc: the lines after it are commands
    "tr a b <<< echo\npgrep -fl wrangler\necho done",
    "sudo zsh -s <<EOF\necho hi\nps -ef\nEOF",
    # commit review of 95d64a3
    "cat <<EOF\n$(ps aux)\nEOF",
    "cat <<EOF\n`pgrep -fl wrangler`\nEOF",
    "bash <<< 'ps aux'",
    "sh <<< \"pgrep -fl wrangler\"",
    "ps aux | sed -E -e p -e 's/([A-Za-z0-9_.-]+=)[^[:space:]]+/\\1REDACTED/g'",
    "ps aux | sed -n -E 's/([A-Za-z0-9_.-]+=)[^[:space:]]+/\\1REDACTED/gp'",
    "/bin/ps aux",
    "if pgrep -fl wrangler; then echo up; fi",
    "pstree -p 123",
    "procs wrangler",
    # a quoted heading is not a comment (replay of past commands, 2026-12-02)
    "echo '# processes'; ps aux",
    'echo "# processes"; pgrep -fl wrangler',
    # unparseable by shlex: an apostrophe in a comment
    "ls # don't print argv\nps aux",
    "echo 'unbalanced\nps aux",
]

ALLOW = [
    "pgrep -f wrangler",
    "pgrep -f 'wrangler pages dev'",
    "pgrep -f wrangler | wc -l",
    "pgrep -fu me node",
    "ps -o pid=,comm= -p 123",
    "ps -o pid= -o comm= -p 123",
    "ps -p 123 -o pid,ppid,etime,comm",
    "ps -axc",
    "ps axc",
    "ps -c -p 123",
    "ps -u eric -o pid,comm",
    "ps aux | wc -l",
    "ps aux | grep -c wrangler",
    "ps aux | grep -q wrangler && echo running",
    f"ps aux | {REDACTOR}",
    f"ps aux | grep wrangler | {REDACTOR}",
    f"ps aux |\n  {REDACTOR}",
    f"ps aux | \n  {REDACTOR}",
    f"pgrep -fl wrangler | {REDACTOR}",
    "pgrep -f wrangler | xargs ps -o pid=,comm= -p",
    "pgrep -f wrangler >/dev/null 2>&1 && echo up",
    # prose about the rule must pass
    "git commit -m \"deny pgrep -fl and ps aux; allow pgrep -f\"",
    "echo \"never run ps aux\"",
    "echo 'echo $(ps aux) leaks'",
    "cat > note.md <<'EOF'\nNever run ps aux or pgrep -fl here.\ncat /proc/1/cmdline\nEOF",
    "grep -n 'ps aux' notes.md",
    "rg 'pgrep -fl' ~/.claude",
    "# ps aux would leak\nls",
    "ls # ps aux would leak",
    "ls; # ps aux would leak\ngit status",
    "bash <<'EOF'\npgrep -f wrangler | wc -l\nEOF",
    "cat <<'EOF' > script.sh\nps aux\nEOF",
    "python3 - <<'EOF'\nprint('ps aux')\nEOF",
    # escaped substitutions are literal text
    'git commit -m "docs: \\`ps aux | grep x\\` is denied"',
    'echo \\`ps aux\\`',
    'echo "\\$(ps aux) is literal"',
    "cat <<'EOF'\n$(ps aux) is documented here\nEOF",
    "bash <<< 'pgrep -f wrangler | wc -l'",
    "ps aux | sed -E -e 's/([A-Za-z0-9_.-]+=)[^[:space:]]+/\\1REDACTED/g'",
    # names that merely start with ps
    "psql -c 'select 1'",
    "pstree -p 123 | wc -l",
    "ls /proc",
    "git status",
]

# Two sources that hold live credentials but are not a process listing. Both put
# the token in a session transcript (four times between 2026-11-06 and
# 2026-12-02), and the guard returned no decision on either.
CONFIG = "~/.codex/config.toml"
LAUNCHD_FILTER = "sed '/=>/,/}/d'"

DENY_LAUNCHD = [
    "launchctl print gui/501/com.example.job",
    "launchctl print gui/$(id -u)/com.example.job",
    "launchctl print gui/$UID/com.example.job 2>&1 | head -20",
    "launchctl print gui/501",
    "launchctl print system",
    "/bin/launchctl print user/501",
    "sudo launchctl print system/com.example.job",
    "launchctl dumpstate",
    "sudo launchctl procinfo 123",
    # a filter by field name still prints any line that matches
    "launchctl print gui/501/com.example.job | grep -E 'state|pid'",
    "launchctl print gui/501/com.example.job | grep -iE 'TOKEN'",
    # stderr thrown away is not stdout thrown away
    "launchctl print gui/501/com.example.job 2>/dev/null",
    "launchctl print gui/501/com.example.job 2>/dev/null | head -8",
    "launchctl print gui/501/com.example.job >&2",
    "launchctl print gui/501/com.example.job >/dev/null >&2",
    # a file is one `cat` away from the transcript
    "launchctl print gui/501/com.example.job > /tmp/job.txt; head /tmp/job.txt",
    # the accepted argv redactor needs NAME=value; launchd prints NAME => value
    f"launchctl print gui/501/com.example.job | {REDACTOR}",
    # the block filter only counts when it is the whole sed script
    "launchctl print gui/501/com.example.job | sed -n -e p -e '/=>/,/}/d'",
    "launchctl print gui/501/com.example.job | sed 's/=>/:/;/=>/,/}/d'",
    "launchctl getenv A_TOKEN",
    "launchctl getenv SOME_NAME || echo unset",
    "for k in A_TOKEN B_TOKEN; do launchctl getenv \"$k\"; done",
    # captured, then one expansion away: "${v:+SET}${v:-unset}" prints the value
    'v=$(launchctl getenv A_TOKEN 2>/dev/null); echo "${v:+SET}${v:-unset}"',
    'echo "feed: $(launchctl getenv A_TOKEN || true)"',
    f"launchctl getenv A_TOKEN | {REDACTOR}",
    f"launchctl getenv A_TOKEN | {LAUNCHD_FILTER}",
    # nesting
    "bash -c 'launchctl print gui/501/com.example.job'",
    'echo "$(launchctl print gui/$(id -u)/com.example.job)"',
    'L=$(launchctl print gui/$(id -u)/com.example.job); echo "$L" | grep pid',
    "diff <(launchctl print gui/501/a) <(launchctl print gui/501/b)",
    "cat <<EOF\n$(launchctl print gui/$(id -u)/com.example.job)\nEOF",
    "cd /tmp && launchctl kickstart gui/501/x; launchctl print gui/501/x | tail -3",
]

ALLOW_LAUNCHD = [
    "launchctl list",
    "launchctl list com.example.job",
    "launchctl list | grep com.example",
    "launchctl print-disabled gui/501",
    "launchctl blame gui/501/com.example.job",
    "launchctl bootout gui/$(id -u)/com.example.job",
    "launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.example.job.plist",
    "launchctl kickstart -k gui/$(id -u)/com.example.job",
    "launchctl setenv SOME_NAME some-value",
    # exit status only: how bootstrap.sh and the reload loops wait for a job
    'launchctl print "$domain/$label" >/dev/null 2>&1 || break',
    "until ! launchctl print gui/$(id -u)/com.example.job >/dev/null 2>&1; do sleep 0.2; done",
    "if launchctl print gui/501/com.example.job &>/dev/null; then echo loaded; fi",
    "launchctl print gui/501/com.example.job 2>&1 >/dev/null",
    "launchctl print gui/501/com.example.job 1> /dev/null && echo loaded",
    "launchctl print gui/501/com.example.job | grep pid >/dev/null && echo up",
    # counts and yes/no
    "launchctl print gui/$(id -u)/com.example.job | grep -q 'state = running'",
    "until launchctl print gui/$(id -u)/com.example.job | grep -q 'state = not running'; do sleep 1; done",
    'echo "$(launchctl print gui/$(id -u)/com.example.job | grep -c runs)"',
    "launchctl getenv A_TOKEN | wc -c",
    "launchctl getenv A_TOKEN >/dev/null 2>&1 && echo set",
    "launchctl getenv SOME_NAME | grep -qx expected",
    # environment blocks dropped
    f"launchctl print gui/$(id -u)/com.example.job | {LAUNCHD_FILTER}",
    f"launchctl print gui/501/com.example.job 2>&1 | {LAUNCHD_FILTER} | grep -E 'state|runs'",
    f"launchctl print gui/501/com.example.job | grep -E 'state|runs' | {LAUNCHD_FILTER}",
    f'x="$(launchctl print gui/501/com.example.job | {LAUNCHD_FILTER})"; echo "$x"',
    # prose
    "git commit -m 'deny launchctl print and launchctl getenv'",
    "rg -n 'launchctl print' docs",
    "launchctl help print",
    "cat > note.md <<'EOF'\nNever run launchctl print here.\nEOF",
]

DENY_CONFIG = [
    'cat "$(echo /Users/)me/.codex/config.toml"',
    'cat "$(echo /Users)$(echo /me)/.codex/config.toml"',
    "tr a b <<< echo\ncat ~/.codex/config.toml\necho done",
    f"cat {CONFIG}",
    "cat '{home}/.codex/config.toml'",
    "cat $HOME/.codex/config.toml",
    'cat "${HOME}/.codex/config.toml"',
    # the three leaking shapes: grep -A twice, sed once
    f"grep -n -A4 -i recall {CONFIG} 2>/dev/null | head -30",
    f"grep -A 3 recall_context {CONFIG}",
    f"sed -n '215,230p' {CONFIG}",
    f"head -40 {CONFIG}",
    f"tail -n 20 {CONFIG}",
    f"awk '/^\\[mcp/' {CONFIG}",
    f"rg mcp {CONFIG}",
    f"less {CONFIG}",
    f"bat {CONFIG}",
    f"cut -c1-80 {CONFIG}",
    f"sort {CONFIG}",
    f"strings {CONFIG}",
    f"diff files/home/.codex/config.toml.opvault {CONFIG}",
    f"git diff --no-index files/home/.codex/config.toml.opvault {CONFIG}",
    f"while read -r l; do echo \"$l\"; done < {CONFIG}",
    f"tr a b < {CONFIG}",
    f"echo \"$(<{CONFIG})\"",
    # the pattern comes from -e, so the first operand is a file
    f"grep -e recall {CONFIG}",
    f"grep --regexp=recall {CONFIG}",
    # a pattern holding c, l or q is not -c, -l or -q
    f"grep -ecloud {CONFIG}",
    "grep -rn recall ~/.codex",
    "rg recall ~/.codex/",
    # a filter that still lets config.toml through (commit review of 73ebf3d)
    "rg -g '!sessions' recall ~/.codex",
    "rg -t toml -A4 recall ~/.codex",
    "rg --glob '**/*.{toml,json}' recall ~/.codex",
    "grep -rn -A4 --include='*.toml' recall ~/.codex",
    "grep -rn --exclude='*.jsonl' recall ~/.codex",
    "grep -rn --exclude-dir sessions recall ~/.codex",
    # a filter that leaves out config.toml but not its backups (review of 0a28ecb)
    "grep -rn recall ~/.codex --exclude=config.toml",
    "rg -g '!config.toml' recall ~/.codex",
    "rg --type-not toml recall ~/.codex",
    "rg -g '*.bak*' recall ~/.codex",
    # no path means the current directory
    "cd ~/.codex && rg recall",
    "cd ~/.codex && grep -rn recall",
    "cd ~/.codex && rg --color never recall",
    "cd ~/.codex && rg --max-filesize 1M recall",
    "cd ~/.codex && grep --color -rn recall",
    # -L is --follow in ripgrep, not a list of names
    f"rg -L recall {CONFIG}",
    # its copies hold the same tokens
    f"cat {CONFIG}.bak.20260822-073812",
    "cat ~/.codex/config.toml.pre-resource-fix-20260822",
    "grep model ~/.local/state/dotfiles/backups/20260926-180740.36908/.codex/config.toml",
    "cat ~/.codex/*.toml",
    "head ~/.codex/config*",
    "cat ~/.codex/{AGENTS.md,config.toml}",
    # reached by a directory change or a variable set in the same command
    "cd ~/.codex && cat config.toml",
    "cd ~/.codex; grep -n model ./config.toml",
    "cd ~/.codex >/dev/null 2>&1 && head -3 config.toml",
    f"export F={CONFIG}; head -3 $F",
    f"F={CONFIG}; grep -n model \"$F\"",
    f"for f in ~/.codex/hooks.json {CONFIG}; do grep -n model \"$f\"; done",
    "B=$(ls -d /backups/*); cat \"$B/.codex/config.toml\"",
    'cat "${CODEX_HOME:-$HOME/.codex}/config.toml"',
    # redactors that do not blank `Name = "value"`
    f"cat {CONFIG} | {REDACTOR}",
    f"cat {CONFIG} | {LAUNCHD_FILTER}",
    f"sed -n '1,15p' {CONFIG} | sed -E 's/(key|token|secret)[^=]*=.*/\\1=REDACTED/I'",
    f"diff <(sed -E 's/x/y/' a.opvault) <(sed -E 's/x/y/' {CONFIG})",
    f"sudo cat {CONFIG}",
    f"cat {CONFIG} > /tmp/c.toml; head /tmp/c.toml",
    f"bash -c 'cat {CONFIG}'",
    f"echo '# codex plugins'; grep -nE '^enabled' {CONFIG} | head",
    f"# don't\ncat {CONFIG}",
]

ALLOW_CONFIG = [
    # the tracked template holds references, not values
    "cat ~/.dotfiles/files/home/.codex/config.toml.opvault",
    "grep -n -A4 recall files/home/.codex/config.toml.opvault",
    # counts, names and yes/no
    f"grep -c recall {CONFIG}",
    f"grep -q '^model' {CONFIG} && echo set",
    f"grep -qF -e recall {CONFIG}",
    "grep -rl recall ~/.codex",
    f"grep -l model {CONFIG} ~/.codex/hooks.json",
    f"rg --count mcp {CONFIG}",
    f"cat {CONFIG} | wc -l",
    f"cat {CONFIG} | grep -c '^\\[mcp_servers'",
    f"grep recall {CONFIG} >/dev/null && echo present",
    f"wc -l {CONFIG}",
    f"ls -la {CONFIG}",
    f"stat -f '%Sm' {CONFIG}",
    f"shasum -a 256 {CONFIG}",
    f"diff -q a.toml {CONFIG}",
    # writes
    f"cat > {CONFIG} <<'EOF'\nmodel = \"x\"\nEOF",
    f"cat new.toml >> {CONFIG}",
    f"cat new.toml | tee {CONFIG} >/dev/null",
    f"sed -i '' 's/a/b/' {CONFIG}",
    f"sed -i.bak -e 's/a/b/' {CONFIG}",
    f"sed -Ei '' 's/a/b/' {CONFIG}",
    f"perl -pi -e 's/a/b/' {CONFIG}",
    f"cp {CONFIG} {CONFIG}.bak",
    f"chmod 600 {CONFIG}",
    f"rm -f {CONFIG}.bak",
    # what bootstrap.sh runs
    f"op inject -i rendered -o {CONFIG} --force",
    f"python3 scripts/render-home.py --preserve-codex-state old.toml {CONFIG}",
    "~/.dotfiles/bootstrap.sh",
    "dotfiles-sync --check --fetch",
    "sync-with-secret 'Some item' --as A_TOKEN -- true",
    # one named value, read by a parser
    "python3 -c \"import tomllib,pathlib; print(tomllib.loads((pathlib.Path.home()/'.codex/config.toml').read_text())['model'])\"",
    # other files with the same name, and the rest of ~/.codex
    "cat .codex/config.toml",
    "cat /work/repo/.codex/config.toml",
    "cat ~/.config/example/config.toml",
    "cat ~/.codex/hooks.json",
    "cat ~/.codex/*.md",
    "grep -rn recall ~/.codex/sessions",
    "grep -rn recall ~/.codex --include='*.md'",
    "grep -rn recall ~/.codex --exclude='config.toml*'",
    "rg -g '*.md' recall ~/.codex",
    "rg -g '!config.toml*' recall ~/.codex",
    "rg -t md recall ~/.codex",
    "rg --files ~/.codex",
    f"grep -L recall {CONFIG}",
    "cd ~/.codex && ls | grep recall",
    "cd /work/repo && rg recall",
    "cd ~/.codex && ls; cat /work/repo/config.toml",
    # the path as a search pattern or as prose
    f"rg -n '{CONFIG}' docs",
    f"grep -rn \"{CONFIG}\" ~/.dotfiles",
    f"echo 'never cat {CONFIG}'",
    f"git commit -m 'deny reads of {CONFIG}'",
]

# Commands that print a credential straight from a secrets manager. Two leaked one
# into a transcript on 2026-12-02: a bare `with-secret`, and one whose output was
# thought to be hidden. The item names are made up and nothing here is run.
REF = "'op://Example Vault/Example item/credential'"
KEYCHAIN = "security find-generic-password -a me -s example"
ITEM_JSON = "op item get 'Example item' --vault 'Example Vault' --format json"

DENY_SECRET = [
    "with-secret 'Example item'",
    "with-secret 'Example item' --field api_key",
    "~/.local/bin/with-secret 'Example item' 2>&1 | head -3",
    # without --as it prints the value and never runs the command
    "with-secret 'Example item' --field api_key -- sh -c 'curl -H \"k: $SECRET\" https://example.com'",
    f"op read {REF}",
    f"op read -n {REF}",
    f"op read {REF} 2>/dev/null",
    f"op read {REF} && echo ok",
    f"op --account my.example.com read {REF}",
    f"env -u OP_SERVICE_ACCOUNT_TOKEN op --account my.example.com read {REF}",
    f"opw read {REF}",
    f"zsh -lic \"opw read {REF}\"",
    f"for f in a b; do op read \"op://Example Vault/Example item/$f\"; done",
    "op item get 'Example item' --reveal",
    "op item get 'Example item' --fields label=credential --reveal",
    "op item get 'Example item' --fields credential",
    "op item get 'Example item' --fields=label=credential",
    # concealed fields are only concealed in the human-readable output
    ITEM_JSON,
    "op item get 'Example item' --format=json",
    "op --format json item get 'Example item'",
    f"{ITEM_JSON} | head -40",
    f"{ITEM_JSON} | grep -A2 credential",
    f"{ITEM_JSON} | jq .",
    f"{ITEM_JSON} | jq",
    f"{ITEM_JSON} | jq -r '.fields'",
    f"{ITEM_JSON} | jq '.fields[]'",
    f"{ITEM_JSON} | jq '{{title, fields}}'",
    f"{ITEM_JSON} | jq '.fields[] | select(.label==\"credential\")'",
    f"{ITEM_JSON} | jq -r '.fields[] | select(.label==\"credential\") | .value'",
    f"{ITEM_JSON} | jq '.fields[] | {{label, value}}'",
    f"{ITEM_JSON} | jq '.fields[] | \"\\(.label) \\(.value[0:4])\"'",
    # a program passes only when it plainly picks names out
    *(f"{ITEM_JSON} | jq '{p}'" for p in (
        ".fields | tostring", ".fields[] | tojson", "to_entries", ".[]", "..", "del(.urls)",
        ".fields[] | [.[]]", ".fields[] | to_entries", ".fields[0]", ".title, .",
        ".fields[] | del(.id)", ".fields | .[0]", ".fields | first", ".fields[0:2]", ".fields[] | @json",
        '.fields[] | {label, "value"}', '.fields[] | .label as $l | .["value"]', '{title, "fields"}',
        '.fields[] | ."value"', '.title = "new"', ".title |= ascii_upcase", '.fields[0].label = "x"',
        ".id as $i | .", ".title as $t | tostring", ".title | input", ".fields[0] | .value | length, keys", ".fields | length, sort, true",
        ".fields[] | {id} + .value | length", '.fields | map(select(.label=="credential"))[0]',
        ".fields?[0]", ".fields [0]", ".fields[0:2][0]", ".fields[length]", ".fields | map(select(.id))[length]",
        ".fields | .[]", ".title // .",
        '.fields[] | "\\(.)"', '.fields[] | select(.type=="CONCEALED")')),
    f"{ITEM_JSON} | jq -r --arg l credential '.fields[] | select(.label==$l) | .value'",
    f"{ITEM_JSON} | jq --arg l credential .",
    f"{ITEM_JSON} | jq --indent 2 .",
    f"{ITEM_JSON} | jq -f program.jq",
    f"{ITEM_JSON} | cat | jq .",
    # shown on the way, whatever the last stage does
    f"op read {REF} | tee /dev/stderr | wc -c",
    f"op read {REF} >&2 | wc -c",
    f"tee /dev/stderr <<< \"$(op read {REF})\" | wc -c",
    f"tee /dev/stderr < <(op read {REF}) | wc -c",
    f"op read {REF} | cat >&2 | wc -c",
    f"op read {REF} | sudo tee /dev/tty >/dev/null",
    # a write prints the item back; the second is what leaked on 2026-11-30, when
    # its error path printed the end of the text
    "op item create --category password --title x --format json 'password=x'",
    "opw-agent item create --template t.json --format json 2>&1 | python3 -c \"import sys; t=sys.stdin.read(); print(t[-400:])\"",
    "opw-agent item edit 'Example item' 'credential[concealed]=x' --format json | node -e 'x'",
    # a filter that names plain fields and prints others
    f"{ITEM_JSON} | jq '.fields[] | select(.label != \"notesPlain\") | .value'",
    f"{ITEM_JSON} | jq '.fields[] | select(.label==\"username\" or .type==\"CONCEALED\") | .value'",
    f"{ITEM_JSON} | jq '(.fields[] | select(.label==\"username\") | .value), (.fields[] | .value)'",
    f"{ITEM_JSON} | jq '.fields[] | {{len: (.value | length), value}}'",
    "op item get 'Example item' --fields username,credential",
    "op read 'op://Example Vault/username/credential'",
    "op read 'op://Example Vault/Example item/username?attribute=otp'",
    "op document get 'Example key file'",
    "op inject -i template.env",
    "cat template.env | op inject",
    "op inject -i template.env | head -5",
    "mcp-op-headers example",
    "mcp-op-headers example --live",
    "/usr/bin/python3 ~/.local/bin/mcp-op-headers example --refresh",
    "python3 adapters/mcp-auth-headers.py",
    "python3 -I adapters/mcp-auth-headers.py",
    "adapters/mcp-auth-headers.py --refresh | head -c 40",
    f"{KEYCHAIN} -w",
    "security find-generic-password -ws example",
    "security find-internet-password -s example.com -w",
    f"{KEYCHAIN} -w ~/Library/Keychains/login.keychain-db | head -c 8",
    # -g prints the password on stderr, which neither $(...) nor >/dev/null catches
    f"{KEYCHAIN} -g",
    f"{KEYCHAIN} -g >/dev/null",
    f"x=$({KEYCHAIN} -g)",
    f"{KEYCHAIN} -g 2>&1 >/dev/null | grep password",
    # The Bash tool runs zsh, where a pipe after >/dev/null still gets the output
    # (MULTIOS). The first two are the second leak's shape.
    "for i in 1 2; do /usr/bin/time -p with-secret 'Example item' 2>&1 >/dev/null | head -1; done",
    "/usr/bin/time -p with-secret 'Example item' 2>&1 >/dev/null | awk '/real/{print $2}'",
    f"op read {REF} >/dev/null | cat",
    f"op read {REF} > out.txt | tail -1",
    # text filters hand it on, whole or in part
    f"op read {REF} | head -c 8",
    f"op read {REF} | cut -c1-3",
    f"op read {REF} | tr -d '\\n'",
    f"op read {REF} | base64",
    f"op read {REF} | sed -E 's/(.{{3}}).*/\\1/'",
    f"op read {REF} | tee key.txt",
    f"op read {REF} | jq -r .token",
    f"op read {REF} | xargs echo",
    f"op read {REF} | grep .",
    f"op read {REF} >&2",
    f"op read {REF} > /dev/stderr",
    # captured, then printed
    f"echo \"$(op read {REF})\"",
    f"echo `op read {REF}`",
    f"printf 'KEY=%s\\n' \"$(op read {REF})\"",
    f"printf 'KEY=%s\\n' \"$(op read {REF})\" | head -2",
    f"echo \"$(op read {REF} | cut -c1-4)\"",
    f"bash -c \"echo $(op read {REF})\"",
    f"cat <<< \"$(op read {REF})\"",
    f"cat <<EOF\nKEY=$(op read {REF})\nEOF",
    f"bash <<'EOF'\nop read {REF}\nEOF",
    f"cat <(op read {REF})",
    f"cat < <(op read {REF})",
    f"diff <(op read {REF}) key.txt",
    f"grep -rn \"$(op read {REF})\" .",
    f"echo \"$(echo \"$(op read {REF})\")\"",
]

ALLOW_SECRET = [
    # handed to one command
    "with-secret 'Example item' --as GH_TOKEN -- gh api user",
    "with-secret 'Example item' --field api_key --as KEY -- sh -c 'curl -H \"k: $KEY\" https://example.com'",
    "with-secret --help",
    "command -v with-secret",
    "sed -n 1,40p \"$(command -v with-secret)\" | head -20",
    # captured
    f"KEY=$(op read {REF})",
    f"KEY=\"$(op read {REF} 2>/dev/null)\"; echo ${{#KEY}}",
    f"export KEY=$(op read {REF} | tr -d '\\n')",
    "export KEY=\"$(with-secret 'Example item')\"; npm test",
    f"KEY=$(op read {REF}) npx tsx smoke.mts 2>&1 | tail -40",
    f"[ \"$(op read {REF})\" = \"$T\" ] && echo same || echo different",
    f"[[ -n \"$(op read {REF})\" ]] && echo set",
    f"T=$({KEYCHAIN} -w 2>/dev/null | tr -d '\\n'); echo \"${{#T}}\"",
    # passed to a command that does not print it
    f"curl -sS -H \"Authorization: Bearer $(op read {REF})\" https://example.com | jq .name",
    f"security add-generic-password -U -a me -s example -w \"$(op read {REF})\" && echo stored",
    f"jq -n --arg k \"$(op read {REF})\" '{{k:$k}}' | curl -d @- https://example.com",
    f"op read {REF} | npx wrangler secret put EXAMPLE",
    f"op read {REF} | tr -d '\\n' | npx wrangler secret put EXAMPLE",
    f"op read {REF} | gh secret set EXAMPLE",
    f"op read {REF} | tr -d '\\n' | shasum -a 256 | cut -c1-12",
    f"echo \"$(op read {REF} | shasum | cut -c1-10)\"",
    f"docker login -u me --password-stdin < <(op read {REF})",
    f"grep -rl \"$(op read {REF})\" . && echo found",
    f"sed -i '' \"s/PLACEHOLDER/$(op read {REF})/\" config.ini",
    f"printf %s \"$(op read {REF})\" | npx wrangler secret put EXAMPLE",
    f"case \"$(op read {REF})\" in ex_*) echo ok;; esac",
    # thrown away, counted, or yes/no
    "with-secret 'Example item' >/dev/null",
    f"op read {REF} >/dev/null 2>&1 && echo readable",
    f"op read {REF} &>/dev/null && echo readable",
    f"op read {REF} 2>/dev/null | wc -c",
    f"op read {REF} | tr -d '\\n' | wc -c | tr -d ' '",
    f"op read {REF} | grep -c '^ex_'",
    f"op read {REF} | grep -q '^ex_' && echo ok",
    f"op read {REF} | cut -c1-4 >/dev/null",
    f"echo \"len $(op read {REF} | wc -c)\"",
    f"{KEYCHAIN} -w | wc -c",
    f"{KEYCHAIN} -w >/dev/null 2>&1 && echo present",
    f"{KEYCHAIN}",
    "security find-generic-password -s wg -a wg",
    # written to a file
    f"op read {REF} > .env",
    f"(umask 077; op read {REF} > key.txt) && ls -l key.txt",
    f"op read {REF} -o key.pem",
    f"op read --out-file key.pem {REF}",
    f"printf 'KEY=%s\\n' \"$(op read {REF})\" > .dev.vars && ls -l .dev.vars",
    f"cat > .env <<EOF\nKEY=$(op read {REF})\nEOF",
    f"{ITEM_JSON} > item.json",
    "op inject -i template.env -o .env --force",
    "op inject --in-file template.env --out-file=.env",
    "op document get 'Example key file' --out-file key.p8",
    # names, not values
    "op item list --vault 'Example Vault' --format json | jq -r '.[].title'",
    "op item list --vault 'Example Vault' | grep -i example",
    "op item get 'Example item' --vault 'Example Vault'",
    "op item edit 'Example item' 'notesPlain=x' >/dev/null 2>&1",
    f"{ITEM_JSON} | jq '{{title, fields: [.fields[] | {{label, type}}]}}'",
    f"{ITEM_JSON} | jq -r '.fields[] | .label'",
    f"{ITEM_JSON} | jq -r '[.fields[].label] | join(\", \")'",
    f"{ITEM_JSON} | jq '[.fields[] | select(.value != null and .value != \"\") | .label]'",
    *(f"{ITEM_JSON} | jq -r '{p}'" for p in (
        "{version, updated_at}", ".id", ".urls[].href", ".fields | length", ".fields | map(.label)",
        '.fields[] | .label + " " + .type', '"updated \\(.updated_at) version \\(.version)"',
        "{title, fields: [.fields[] | {label, section: (.section.label // null)}]}")),
    "opw-agent item create --template t.json --format json 2>&1 | jq -c '{id, title, created_at}'",
    f"{ITEM_JSON} | python3 -c \"import json,sys; print([f['label'] for f in json.load(sys.stdin)['fields']])\"",
    f"{ITEM_JSON} | jq '[.fields[] | {{label, type}}] | map(select(.label|test(\"key\")))'",
    f"{ITEM_JSON} | jq '.fields[] | {{label, len: ((.value // \"\") | length)}}'",
    f"{ITEM_JSON} | jq -r '.fields[] | \"\\(.label) \\(.value|length)\"'",
    # the fields of 1Password's API Credential template that hold no secret
    "op read 'op://Example Vault/Example item/hostname'",
    "op read 'op://Example Vault/Example item/notesPlain' | head -20",
    "op read \"op://Example Vault/Example item/valid from\"",
    "op item get 'Example item' --fields label=notesPlain --reveal | head -20",
    "op item get 'Example item' --fields=notesPlain,username,hostname",
    "op item get 'Example item' --fields username --format json",
    "echo \"user: $(op item get 'Example item' --fields label=username)\"",
    f"{ITEM_JSON} | jq -r '.fields[] | select(.label==\"notesPlain\") | .value' | head -5",
    f"{ITEM_JSON} | jq -r '.fields[] | select(.id==\"notesPlain\" or .label==\"username\")|.value // \"\"'",
    "mcp-op-headers --list",
    "mcp-op-headers example --clear-cache",
    "mcp-op-headers example >/dev/null && echo ok",
    "mcp-op-headers example | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))'",
    "python3 -m unittest tests.test_mcp_op_headers",
    "op --help | grep -i cache",
    "op read --help",
    "op whoami",
    "op run --env-file .env.tpl -- npm test",
    # prose
    "git commit -m 'deny op read and with-secret without --as'",
    "rg -n 'op read' docs",
    "echo 'never run op read op://x/y/z'",
    "cat > note.md <<'EOF'\nKEY=$(op read op://x/y/z)\nEOF",
    "cat ~/.local/bin/mcp-op-headers | head -20",
]


class ProcessArgvGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.realpath(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_raw(self, raw: str) -> subprocess.CompletedProcess:
        env = dict(os.environ, HOME=self.home)
        return subprocess.run([sys.executable, str(HOOK), "check"], input=raw,
                              capture_output=True, text=True, timeout=10, env=env)

    def decide(self, payload: dict) -> tuple[str, str]:
        result = self.run_raw(json.dumps(payload))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        if not result.stdout.strip():
            return "allow", ""
        spec = json.loads(result.stdout)["hookSpecificOutput"]
        return spec["permissionDecision"], spec["permissionDecisionReason"]

    def bash(self, command: str) -> tuple[str, str]:
        return self.decide({"tool_name": "Bash", "tool_input": {"command": command}})

    def test_denied_forms(self):
        for command in DENY:
            with self.subTest(command=command):
                self.assertEqual(self.bash(command)[0], "deny")

    def test_allowed_forms(self):
        for command in ALLOW:
            with self.subTest(command=command):
                self.assertEqual(self.bash(command)[0], "allow")

    def test_launchd_forms(self):
        for command in DENY_LAUNCHD:
            with self.subTest(command=command):
                verdict, reason = self.bash(command)
                self.assertEqual(verdict, "deny")
                self.assertIn("launchctl list <label>", reason)
                self.assertIn(LAUNCHD_FILTER, reason)
        for command in ALLOW_LAUNCHD:
            with self.subTest(command=command):
                self.assertEqual(self.bash(command)[0], "allow")

    def test_codex_config_forms(self):
        for command in DENY_CONFIG:
            command = command.replace("{home}", self.home)
            with self.subTest(command=command):
                verdict, reason = self.bash(command)
                self.assertEqual(verdict, "deny")
                self.assertIn("~/.dotfiles/files/home/.codex/config.toml.opvault", reason)
                self.assertNotIn(REDACTOR, reason)
        for command in ALLOW_CONFIG:
            with self.subTest(command=command):
                self.assertEqual(self.bash(command)[0], "allow")

    def test_secret_reader_forms(self):
        for command in DENY_SECRET:
            with self.subTest(command=command):
                verdict, reason = self.bash(command)
                self.assertEqual(verdict, "deny")
                self.assertIn("with-secret <item> --as VAR -- <command>", reason)
        for command in ALLOW_SECRET:
            with self.subTest(command=command):
                self.assertEqual(self.bash(command)[0], "allow")

    def test_dev_null_before_a_pipe_hides_nothing(self):
        """zsh sends stdout to both the file and the pipe (MULTIOS), so a redirection
        counts only on the last stage. Shown on harmless text where zsh is installed."""
        for command in ("ps aux >/dev/null | grep node", "pgrep -fl node >/dev/null | head",
                        "launchctl print gui/501/x 2>&1 >/dev/null | head -5",
                        "ps aux | grep node >/dev/null | cat"):
            with self.subTest(command=command):
                self.assertEqual(self.bash(command)[0], "deny")
        self.assertEqual(self.bash("ps aux >/dev/null | wc -l")[0], "allow")
        zsh = shutil.which("zsh")
        if zsh:
            shown = subprocess.run([zsh, "-fc", "echo harmless >/dev/null | cat"], capture_output=True,
                                   text=True, timeout=10, stdin=subprocess.DEVNULL).stdout
            self.assertEqual(shown, "harmless\n")

    def test_process_listing_to_dev_null_or_through_process_substitution(self):
        self.assertEqual(self.bash("ps aux >/dev/null")[0], "allow")
        self.assertEqual(self.bash("ps aux 2>/dev/null")[0], "deny")
        self.assertEqual(self.bash("diff <(ps aux) before.txt")[0], "deny")
        self.assertEqual(self.bash(f'x="$(ps aux | {REDACTOR})"')[0], "allow")
        # A pattern holding c or q is not -c or -q.
        self.assertEqual(self.bash("ps aux | grep -erequest")[0], "deny")
        self.assertEqual(self.bash("ps aux | rg -L node")[0], "deny")

    def test_accepted_filters_against_fixture_text(self):
        """Why each source has its own filter: run the real sed over the two
        formats, with a made-up value, and look at what survives."""
        fake = "fake" + "-" + "value" * 4
        launchd = ("gui/501/com.example.job = {\n\tstate = running\n\truns = 7\n"
                   "\tinherited environment = {\n\t\tA_TOKEN => " + fake + "\n"
                   "\t\tJSON => {\"a\": 1}\n\t\tB_TOKEN => line one\n" + fake + "\n\t}\n"
                   "\tlast exit code = 0\n}\n")
        toml = '[mcp_servers.x.http_headers]\nAuthorization = "Bearer ' + fake + '"\n'

        def through(command: str, text: str) -> str:
            return subprocess.run(["bash", "-c", command], input=text, capture_output=True,
                                  text=True, timeout=10, check=True).stdout

        self.assertIn(fake, through(REDACTOR, launchd))
        self.assertIn(fake, through(REDACTOR, toml))
        self.assertIn(fake, through(LAUNCHD_FILTER, toml))
        kept = through(LAUNCHD_FILTER, launchd)
        self.assertNotIn(fake, kept)
        for line in ("state = running", "runs = 7", "last exit code = 0"):
            self.assertIn(line, kept)

    def test_read_and_grep_tools(self):
        live = os.path.join(self.home, ".codex", "config.toml")
        template = os.path.join(self.home, ".dotfiles/files/home/.codex/config.toml.opvault")

        def tool(name, **tool_input):
            return self.decide({"tool_name": name, "tool_input": tool_input, "cwd": self.home})[0]

        self.assertEqual(tool("Read", file_path=live), "deny")
        self.assertEqual(tool("Read", file_path=live, offset=5, limit=2), "deny")
        self.assertEqual(tool("Read", file_path=live + ".bak.1"), "deny")
        self.assertEqual(tool("Read", file_path=template), "allow")
        self.assertEqual(tool("Read", file_path="/work/repo/.codex/config.toml"), "allow")
        self.assertEqual(tool("Grep", pattern="x", path=live, output_mode="content"), "deny")
        self.assertEqual(tool("Grep", pattern="x", path=os.path.dirname(live),
                              output_mode="content"), "deny")
        folder = os.path.dirname(live)
        self.assertEqual(tool("Grep", pattern="x", path=folder, output_mode="content", glob="*.toml"), "deny")
        self.assertEqual(tool("Grep", pattern="x", path=folder, output_mode="content", glob="*.md"), "allow")
        for glob in ("!config.toml", "*.bak*"):
            self.assertEqual(tool("Grep", pattern="x", path=folder, output_mode="content", glob=glob), "deny")
        self.assertEqual(tool("Grep", pattern="x", path=folder, output_mode="content", type="toml"), "deny")
        self.assertEqual(tool("Grep", pattern="x", path=folder, output_mode="content", type="md"), "allow")
        no_path = {"tool_name": "Grep", "tool_input": {"pattern": "x", "output_mode": "content"}}
        self.assertEqual(self.decide(dict(no_path, cwd=folder))[0], "deny")
        self.assertEqual(self.decide(dict(no_path, cwd="/work/repo"))[0], "allow")
        self.assertEqual(tool("Grep", pattern="x", path=live, output_mode="count"), "allow")
        self.assertEqual(tool("Grep", pattern="x", path=live), "allow")
        # Writes are not reads.
        self.assertEqual(tool("Write", file_path=live, content="x"), "allow")
        self.assertEqual(tool("Edit", file_path=live, old_string="a", new_string="b"), "allow")

    def test_every_folder_and_value_a_line_sets_counts(self):
        """Nothing later in the line, in a shell of its own or in a branch that may
        not run takes a folder or a value away (reviews of 0a28ecb and f6d6c97)."""
        deny = [
            'cd ~/.codex; echo "$(cat config.toml)"; cd /tmp',
            'F=~/.codex/config.toml; echo "$(cat "$F")"; F=/tmp/x',
            'cd ~/.codex; bash -c "cd /tmp"; cat config.toml',
            'cd ~/.codex; bash <<< "cd /tmp"; cat config.toml',
            'cd ~/.codex; (cd /tmp; ls); cat config.toml',
            'cd ~/.codex; cd /tmp | true; cat config.toml',
            'cd ~/.codex; x=$(cd /tmp; pwd); cat config.toml',
            'cd ~/.codex && bash <<EOF\ncat config.toml\nEOF',
            'cd ~/.codex && cat <<EOF\n$(cat config.toml)\nEOF',
            'cd ~/.codex; git commit -m "$(cat <<EOF\n$(cat config.toml)\nEOF\n)"; cd /tmp',
            'if true; then cd ~/.codex; fi; cat config.toml',
            'for d in a; do F=~/.codex/config.toml; cat "$F"; done',
            '(cd ~/.codex; case $x in a) cat config.toml;; esac)',
            '(F=~/.codex/config.toml; case $x in a) cat "$F";; esac)',
            '(cd ~/.codex; echo ")"; cat config.toml)',
            'cd ~/.codex; if false; then cd /tmp; fi; cat config.toml',
            'cd ~/.codex; if [ -d x ]; then cd /tmp; else cat config.toml; fi',
            'cd ~/.codex; test -d x && cd /tmp; cat config.toml',
            'cd ~; (cd /tmp); cd .codex; cat config.toml',
            'cd ~/.codex; ' + ''.join(f'cd /d{n}; ' for n in range(100)) + 'cat config.toml',
            'for f in ' + ' '.join(f'/d{n}' for n in range(100)) + ' ~/.codex/config.toml; do cat "$f"; done',
            'F=~/.codex/config.toml; ' + ''.join(f'F=/d{n}; ' for n in range(100)) + 'cat "$F"',
            # The cost: this one reads the repository's file. An absolute path clears it.
            '(cd ~/.codex && ls); cat config.toml',
        ]
        allow = [
            'cat config.toml; cd ~/.codex',
            '(cd ~/.codex && ls); cat /work/repo/config.toml',
            'cd /work/other && cat config.toml',
            'case x in a) cat config.toml;; esac',
        ]
        for want, commands in (("deny", deny), ("allow", allow)):
            for command in commands:
                with self.subTest(command=command):
                    payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": "/work/repo"}
                    self.assertEqual(self.decide(payload)[0], want)

    def test_relative_path_uses_the_session_cwd(self):
        codex = os.path.join(self.home, ".codex")
        payload = {"tool_name": "Bash", "tool_input": {"command": "cat config.toml"}}
        self.assertEqual(self.decide(dict(payload, cwd=codex))[0], "deny")
        self.assertEqual(self.decide(dict(payload, cwd="/work/repo"))[0], "allow")
        self.assertEqual(self.decide(dict(payload, cwd=5))[0], "allow")

    def test_retry_is_denied_again(self):
        self.assertEqual(self.bash("pgrep -fl wrangler")[0], "deny")
        self.assertEqual(self.bash("pgrep -fl wrangler")[0], "deny")

    def test_message_names_the_safe_forms_and_the_redactor(self):
        _, reason = self.bash("ps aux")
        for needle in ("pgrep -f <pattern>", "| wc -l", "ps -o pid=,comm= -p <pid>", REDACTOR,
                       "If this block is wrong, say so to the person and let them decide."):
            with self.subTest(needle=needle):
                self.assertIn(needle, reason)
        self.assertNotIn(".guard-off", reason)

    def test_guard_override_creation_is_denied_but_mentions_are_allowed(self):
        targets = [
            "touch ~/.claude/cache/read-guard/.guard-off",
            "echo x > ~/.claude/cache/process-argv-guard/.guard-off",
            "cp source .claude-sessions/.guard-off",
            "echo x | tee .claude-sessions/.guard-off",
            'touch "$HOME/.claude/cache/read-guard/.guard-off"',
            "touch ~/.claude/cache/read-guard/.guard-off; ls",
            "cd /tmp && sudo touch '/x/read-guard/.guard-off' && ls",
            "# don't block\ntouch ~/.claude/cache/read-guard/.guard-off",
            "touch ~/.claude/cache/read-guard/.guard-off # don't",
            "bash <<'EOF'\ntouch ~/.claude/cache/read-guard/.guard-off\nEOF",
            "cp source ~/.claude/cache/read-guard/.guard-off 2>/dev/null",
            "cp source ~/.claude/cache/read-guard/.guard-off 2>&1",
            'echo x >"$HOME/.claude/cache/read-guard/.guard-off"',
        ]
        for command in targets:
            with self.subTest(command=command):
                self.assertEqual(self.bash(command)[0], "deny")
        for command in (
            "grep -n .guard-off docs.txt", "cat .guard-off", "ls .guard-off", "rm .guard-off",
            'git commit -m "do not touch ~/.claude/cache/read-guard/.guard-off here"',
            "cat > notes.md <<'EOF'\nDon't do this:\ntouch ~/.claude/cache/read-guard/.guard-off\nEOF",
            "# don't\ngit commit -m \"notes\ntouch ~/.claude/cache/read-guard/.guard-off\"",
            "cp read-guard/.guard-off elsewhere", "touch a\ncat read-guard/.guard-off",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.bash(command)[0], "allow")

    def test_payload_failure_is_logged_without_input(self):
        marker = "test-marker-must-not-log"
        result = self.run_raw("[\"%s\"]" % marker)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        log = Path(self.home, ".claude", "cache", "guard-failures.log")
        lines = log.read_text(encoding="ascii").splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn("guard=process-argv-guard stage=payload exception=TypeError line=", lines[0])
        self.assertNotIn(marker, lines[0])

    def test_codex_exec_shape(self):
        for source in ('await tools.exec_command({cmd: "launchctl print gui/501/x"})',
                       'await tools.exec_command({cmd: "grep -A4 recall ~/.codex/config.toml"})'):
            self.assertEqual(self.decide({"tool_name": "exec", "tool_input": {"code": source}})[0], "deny")
        leak = 'await tools.exec_command({cmd: "pgrep -fl wrangler"})'
        safe = "await tools.exec_command({'cmd': 'pgrep -f wrangler | wc -l'})"
        self.assertEqual(self.decide({"tool_name": "exec", "tool_input": {"code": leak}})[0], "deny")
        self.assertEqual(self.decide({"tool_name": "exec", "tool_input": {"code": safe}})[0], "allow")
        # A freeform `exec` may send its source bare.
        self.assertEqual(self.decide({"tool_name": "exec", "tool_input": leak})[0], "deny")
        self.assertEqual(self.decide({"tool_name": "exec", "tool_input": safe})[0], "allow")

    def test_other_tools_ignored(self):
        payload = {"tool_name": "Read", "tool_input": {"file_path": "/proc/1/cmdline"}}
        self.assertEqual(self.decide(payload)[0], "allow")

    def test_guard_off_allows(self):
        off = Path(self.home, ".claude", "cache", "process-argv-guard", ".guard-off")
        off.parent.mkdir(parents=True)
        off.touch()
        self.assertEqual(self.bash("ps aux")[0], "allow")

    def test_malformed_payloads_fail_open_silently(self):
        for raw in ("", "not json", "null", "[]", '"x"', "123",
                    '{"tool_name":"Bash","tool_input":"a string"}',
                    '{"tool_name":"Bash","tool_input":{"command":5}}',
                    '{"tool_name":"Bash","tool_input":null}',
                    '{"tool_name":"exec","tool_input":{"code":["pgrep -fl x"]}}'):
            with self.subTest(raw=raw):
                result = self.run_raw(raw)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertEqual(result.stderr, "")



class FailureLogCap(unittest.TestCase):
    def test_a_full_log_is_trimmed_and_still_written(self):
        """The log was once opened write-only, so trimming failed and logging stopped for good."""
        import importlib.util
        import tempfile
        from unittest import mock
        spec = importlib.util.spec_from_file_location("guard_under_test", Path(__file__).with_name("process-argv-guard.py"))
        guard = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, "dont_write_bytecode", True):
            spec.loader.exec_module(guard)
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp, "guard-failures.log")
            log.write_text("old line\n" * (guard.FAILURE_LOG_MAX // 9))
            with mock.patch.object(guard, "FAILURE_LOG", log):
                guard.log_failure("check", ValueError("secret"))
            text = log.read_text()
            self.assertLess(len(text), guard.FAILURE_LOG_MAX * 0.6)
            self.assertIn("exception=ValueError", text.splitlines()[-1])
            self.assertTrue(text.startswith("old line\n"))
            self.assertNotIn("secret", text)


if __name__ == "__main__":
    unittest.main()
