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
                       ".guard-off"):
            with self.subTest(needle=needle):
                self.assertIn(needle, reason)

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


if __name__ == "__main__":
    unittest.main()
