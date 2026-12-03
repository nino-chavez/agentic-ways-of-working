"""Tests for secret-scan.py. Run: python3 -m unittest discover skills/session-closeout/scripts

Fake credentials are assembled at runtime so no key-shaped literal lands in the
repo (the pre-commit hook and GitGuardian would both flag one)."""
import contextlib
import importlib.util
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent / "secret-scan.py"

try:
    from compression import zstd as ZSTD_MODULE
except ImportError:
    ZSTD_MODULE = None
ZSTD_COMMAND = shutil.which("zstd")


def pack(path: Path, keep: bool = False) -> Path:
    """What Codex does a week after the last write: compress beside the file, keep its time, drop the plain one."""
    packed = path.with_name(path.name + ".zst")
    if ZSTD_MODULE:
        packed.write_bytes(ZSTD_MODULE.compress(path.read_bytes()))
    else:
        subprocess.run([ZSTD_COMMAND, "-q", "-f", "-o", str(packed), str(path)], check=True,
                       stdin=subprocess.DEVNULL, timeout=30)
    stamp = path.stat().st_mtime
    os.utime(packed, (stamp, stamp))
    if not keep:
        path.unlink()
    return packed


def rand(n: int = 32) -> str:
    return secrets.token_hex(n // 2)


ALNUM = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"  # no 0, O, I or l


def pick(n: int, alphabet: str = ALNUM) -> str:
    return "".join(secrets.choice(alphabet) for _ in range(n))


def typed_password() -> str:
    """The shape a person types: short, mixed case, a digit, a symbol. Too short for token_shaped."""
    return f"Tulip{secrets.randbelow(10)}:{secrets.randbelow(90) + 10}moss"


def line(text: str) -> str:
    return json.dumps({"type": "user", "message": {"content": text}}) + "\n"


class ScanFixture(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.cwd = self.home / "work"
        self.cwd.mkdir()
        self.slug = re.sub(r"[^A-Za-z0-9]", "-", str(self.cwd.resolve()))
        self.project = self.home / ".claude" / "projects" / self.slug
        self.project.mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def write(self, sid: str, *texts: str) -> Path:
        p = self.project / f"{sid}.jsonl"
        p.write_text("".join(line(t) for t in texts))
        return p

    def run_scan(self, *args, env_extra=None, script=SCRIPT):
        env = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        env.update(env_extra or {})
        return subprocess.run([sys.executable, str(script), *args], cwd=self.cwd, env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)


class SecretScanTest(ScanFixture):
    def test_reports_each_detector_and_never_prints_values(self):
        prefix_key = "sk-" + "ant-" + rand(40)
        assigned = rand(40)
        bearer = rand(48)
        side_key = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0" + "K1l2M3n4O5p6Q7r8S9t0"[:16]
        self.write("s1", f"key is {prefix_key}", f"env: MY_SERVICE_TOKEN={assigned} USER=me",
                   f"curl -H 'Authorization: Bearer {bearer}' https://x.test")
        side = self.project / "s1" / "tool-results"
        side.mkdir(parents=True)
        (side / "big-output.txt").write_text(f"saved output\n{side_key}\n")

        r = self.run_scan("--session-id", "s1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("prefix", r.stdout)
        self.assertIn("assign MY_SERVICE_TOKEN", r.stdout)
        self.assertIn("bearer", r.stdout)
        self.assertIn("tool-results/big-output.txt", r.stdout)
        for value in (prefix_key, assigned, bearer, side_key):
            self.assertNotIn(value[-12:], r.stdout)

    def test_its_own_bearer_finding_is_not_a_new_finding(self):
        # 2026-11-28: the scan prints "bearer Authorization: Bearer  <file> line N", and
        # the file name is token-shaped. Each rerun read the last run's output back
        # from the transcript and reported it as a new bearer finding.
        bearer = rand(48)
        self.write("s1", f"curl -H 'Authorization: Bearer {bearer}' https://x.test")
        side = self.project / "s1" / "subagents"
        side.mkdir(parents=True)
        (side / "agent-a94c9fa5fcf292396.jsonl").write_text(line(f"Authorization: Bearer {rand(48)}"))
        first = self.run_scan("--session-id", "s1")
        self.assertEqual(first.returncode, 1, first.stdout)
        self.assertIn("subagents/agent-a94c9fa5fcf292396.jsonl line 1", first.stdout)
        # The next session holds that output as a tool result, then quotes a finding in prose.
        quoted = [l.strip() for l in first.stdout.splitlines() if l.strip().startswith("bearer")][0]
        self.write("s2", first.stdout, f"The scan reported `{quoted}`; it is spec text.")
        r = self.run_scan("--session-id", "s2")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("SECRET_SCAN_CLEAN", r.stdout)

    def test_bearer_token_beside_its_scan_output_is_still_caught(self):
        out = "  bearer Authorization: Bearer  s1.jsonl line 3"
        bearer = rand(48)
        self.write("s3", f"{out}\nthen: curl -H 'Authorization: Bearer {bearer}' https://x.test")
        r = self.run_scan("--session-id", "s3")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("s3.jsonl line 1", r.stdout)
        self.assertNotIn(bearer[-12:], r.stdout)

    def test_real_token_followed_by_line_text_is_still_caught(self):
        # Only the report's exact shape is skipped; one space and " line N" is a real header.
        bearer = rand(48)
        self.write("s6", f"error: Authorization: Bearer {bearer} line 4 of the config")
        r = self.run_scan("--session-id", "s6")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("bearer", r.stdout)

    def test_provider_shapes_added_to_the_shared_list(self):
        # 2026-11-19: the hook's PATTERNS block gained these shapes, and this
        # scanner reads the same block. Python must read each entry as grep does.
        cases = {
            "Google API key": "AIza" + pick(35),
            "Google API key bound to a service account": "AQ." + pick(50),
            "OpenRouter": "sk-or-v1-" + rand(64),
            "Perplexity": "pplx-" + pick(48),
            "Resend": "re_" + pick(8, BASE58) + "_" + pick(24, BASE58),
            "Supabase secret key": "sb_secret_" + pick(22) + "_" + pick(8),
            "Stripe restricted live": "rk_live_" + pick(99),
            "OpenAI legacy key": "sk-" + pick(48),
            "OpenAI admin or service-account key": "sk-svcacct-" + pick(60),
        }
        for i, (label, key) in enumerate(cases.items()):
            with self.subTest(label):
                self.write(f"p{i}", f"the value is {key} today")
                r = self.run_scan("--session-id", f"p{i}")
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn(f"prefix {label}  p{i}.jsonl", r.stdout)
                self.assertNotIn(key[-12:], r.stdout)

    def test_provider_lookalikes_are_clean(self):
        self.write("p20",
                   f"id store_{pick(8, BASE58)}_{pick(24, BASE58)}",
                   f"id re_{pick(8, BASE58)}_{pick(32, BASE58)}",
                   f"ref task-{rand(48)}",
                   f"see FAQ.{pick(50)}",
                   f"key sk_test_{pick(99)}",
                   f"key sb_publishable_{pick(22)}_{pick(8)}",
                   f"key pplx-{rand(16)}")
        r = self.run_scan("--session-id", "p20")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("SECRET_SCAN_CLEAN", r.stdout)

    def test_live_value_from_environment(self):
        value = rand(64)
        self.write("s2", f"ps output ... {value} ...")
        r = self.run_scan("--session-id", "s2", env_extra={"DEMO_CONTEXT_TOKEN": value})
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("live   DEMO_CONTEXT_TOKEN", r.stdout)
        self.assertIn("rotate it", r.stdout)
        self.assertNotIn(value[:8], r.stdout)

    def test_lookalikes_are_clean(self):
        self.write("s3",
                   'bearer_token_env_var = "RECALL_CONTEXT_TOKEN"',
                   "ANTHROPIC_API_KEY=$(with-secret 'Anthropic x')",
                   "API_KEY=op://Developer Secrets/Item/credential",
                   "export GH_TOKEN=${GH_TOKEN}",
                   f"EXAMPLE_KEYRING_SERVICE=svc{rand(20)}",
                   f"VITE_SUPABASE_ANON_KEY=ey{rand(40)}",
                   f"PUBLIC_SUPABASE_PUBLISHABLE_DEFAULT_KEY=sb{rand(40)}",
                   f"TURNSTILE_SITE_KEY=0x{rand(24)}",
                   "STRIPE_SECRET_KEY=your-stripe-secret-key-here",
                   "Authorization: Bearer <token>")
        r = self.run_scan("--session-id", "s3")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("SECRET_SCAN_CLEAN", r.stdout)

    def test_json_escaped_env_dump_quoted_export_and_json_config(self):
        a, b, c = rand(40), rand(40), rand(40)
        # A tool result holding `cat .env` output: real newlines, stored JSON-escaped.
        env_dump = f"PORT=3000\nSTRIPE_SECRET_KEY={a}\nDEBUG=1\n"
        p = self.project / "s6.jsonl"
        p.write_text(json.dumps({"type": "user", "message": {"content": [
            {"type": "tool_result", "content": env_dump}]}}) + "\n"
            + line(f'export DEPLOY_TOKEN="{b}"')
            + line(json.dumps({"mcpServers": {"x": {"env": {"SERVICE_API_KEY": c}}}})))
        r = self.run_scan("--session-id", "s6")
        self.assertEqual(r.returncode, 1, r.stdout)
        for name in ("STRIPE_SECRET_KEY", "DEPLOY_TOKEN", "SERVICE_API_KEY"):
            self.assertIn(f"assign {name}", r.stdout)
        for value in (a, b, c):
            self.assertNotIn(value[-12:], r.stdout)

    def test_secret_in_a_tool_call_input_object(self):
        value = rand(40)
        p = self.project / "s8.jsonl"
        p.write_text(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "mcp__x__configure", "input": {"API_KEY": value}}]}}) + "\n")
        r = self.run_scan("--session-id", "s8")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("assign API_KEY", r.stdout)
        self.assertNotIn(value[-12:], r.stdout)

    def test_empty_assignment_does_not_take_the_next_line(self):
        self.write("s9", f"API_KEY=\nDATABASE_URL_X=postgres{rand(24)}\n")
        r = self.run_scan("--session-id", "s9")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_typed_password_after_a_label(self):
        # Regression (2026-11-04): a password pasted into a chat message, read through
        # an MCP tool, scanned clean. The tool returns JSON as text, so the message
        # sits in JSON inside the transcript's JSON, and one decode leaves its
        # newlines as backslash-n. This mirrors that record's structure.
        pw, pw2, pw3 = typed_password(), typed_password(), typed_password()
        chat = json.dumps({"messages": "=== Message from A (U01) at 2026-11-04 ===\n"
                           f"Login for the test account:\nsomeone@corp.test\nPW: {pw}\n",
                           "pagination_info": "No more messages"})
        mcp = [{"type": "text", "text": chat}]
        p = self.project / "s11.jsonl"
        p.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": [
            {"tool_use_id": "toolu_01", "type": "tool_result", "content": mcp}]},
            "toolUseResult": mcp}) + "\n"
            + json.dumps({"type": "user", "message": {"content": [
                {"type": "tool_result", "content": f"$ cat notes.txt\nstaging admin\npassword: {pw2}\n"}]}}) + "\n"
            + line(f"Server=db.test;Uid=app;Pwd={pw3};"))
        r = self.run_scan("--session-id", "s11")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("passwd PW  s11.jsonl line 1", r.stdout)
        self.assertIn("passwd password  s11.jsonl line 2", r.stdout)
        self.assertIn("passwd Pwd  s11.jsonl line 3", r.stdout)
        for value in (pw, pw2, pw3):
            self.assertNotIn(value, r.stdout)
            self.assertNotIn(value[-6:], r.stdout)

    def test_password_lookalikes_are_clean(self):
        self.write("s12",
                   "cd $(pwd)/build && pwd=$(pwd)",
                   "PWD=/Users/someone/work\nOLDPWD=/Users/someone",
                   "def login(user: str, password: str, pw: Optional[str] = None):",
                   'password=os.environ.get("DB_PASSWORD")',
                   "password=sha256(raw).hexdigest()",
                   "password: changeme123",
                   "password: process.env.DB_PASSWORD, pw: true",
                   'config = {"password": "${DB_PASSWORD}", "pwd": "<your password>"}',
                   "password: ********",
                   "PW: same as the one in 1Password",
                   "To reset the password: step2 in the runbook.",
                   f"https://zoom.test/j/8123?pwd={rand(30)}.1&from=addon")
        r = self.run_scan("--session-id", "s12")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("SECRET_SCAN_CLEAN", r.stdout)

    def test_credential_inside_a_url(self):
        # Regression (2026-11-30): `git remote get-url` printed
        # https://x-access-token:<JWT>@host/owner/repo.git and the scan read clean,
        # because no detector looks inside a URL: no NAME=, no Bearer, no provider prefix.
        jwt = f"eyJ{pick(30)}.eyJ{pick(80)}.{pick(43)}"
        bare, oauth, pw, legacy = pick(40), pick(20), typed_password(), rand(40)
        self.write("u1",
                   f"$ git remote get-url origin\nhttps://x-access-token:{jwt}@builder.invalid/o/r.git",
                   f"origin\thttps://{bare}@github.com/o/r.git (fetch)",
                   f"DATABASE_URL=postgres://app:{pw}@[::1]:5432/app",
                   f"remote: https://oauth2:{oauth}@gitlab.com/o/r.git",
                   # The token is the user and the password is filler (GitHub's documented form).
                   f"https://{legacy}:x-oauth-basic@git.test/o/r.git",
                   f"https://{legacy}:@git.test/o/r.git")
        r = self.run_scan("--session-id", "u1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("url    builder.invalid  u1.jsonl line 1", r.stdout)
        self.assertIn("url    github.com  u1.jsonl line 2", r.stdout)
        self.assertIn("url    [::1]  u1.jsonl line 3", r.stdout)
        self.assertIn("url    gitlab.com  u1.jsonl line 4", r.stdout)
        self.assertIn("url    git.test  u1.jsonl line 5,6", r.stdout)
        for value in (jwt, bare, oauth, pw, legacy):
            self.assertNotIn(value[-6:], r.stdout)
        # The next session holds that report as a tool result; it is not a new finding.
        self.write("u2", r.stdout)
        again = self.run_scan("--session-id", "u2")
        self.assertEqual(again.returncode, 0, again.stdout)

    def test_url_password_without_a_digit(self):
        # A passphrase of letters and punctuation in a database URL read clean, because
        # the password check required a digit (found 2026-12-01).
        letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
        punct = f"{pick(5, letters)}.{pick(4, letters)}-{pick(5, letters)}"
        plain = pick(15, letters)
        ref = pick(20, "abcdefghijklmnopqrstuvwxyz")
        self.write("u4",
                   f"postgresql://postgres.{ref}:{punct}@aws-1-us-east-2.pooler.supabase.com:6543/postgres",
                   f"redis://default:{plain}@cache.test:6379")
        r = self.run_scan("--session-id", "u4")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("url    aws-1-us-east-2.pooler.supabase.com  u4.jsonl line 1", r.stdout)
        self.assertIn("url    cache.test  u4.jsonl line 2", r.stdout)
        for value in (punct, plain):
            self.assertNotIn(value[-6:], r.stdout)

    def test_url_password_placeholders_are_clean(self):
        # The slot in docs and templates: no digit either, and never a credential. The first
        # line is Supabase's own connection string; on 2026-12-01 its [YOUR-PASSWORD], pasted
        # in three prompts, was taken for a real password until its hash was checked.
        self.write("u5",
                   "postgresql://postgres.[YOUR-PROJECT-REF]:[YOUR-PASSWORD]@aws-0-us-west-1.pooler.supabase.com:6543/postgres",
                   "postgresql://postgres:[PASSWORD]@db.projectref.supabase.co:5432/postgres",
                   "postgres://postgres.projectref:password@aws-0-us-east-1.pooler.supabase.com:6543/postgres",
                   "postgresql://postgres:projectref@db.example-host.test:5432/postgres",
                   "postgres://app:DB_PASSWORD@db.test:5432/app",
                   "mysql://root:mypassword@localhost/db",
                   "postgres://username:password@db.test/app",
                   "postgres://owner:secretpassword@db.test/app",
                   "git clone https://${GH_TOKEN}:x-oauth-basic@github.com/o/r.git")
        r = self.run_scan("--session-id", "u5")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("SECRET_SCAN_CLEAN", r.stdout)

    def test_url_lookalikes_are_clean(self):
        self.write("u3",
                   "git@github.com:owner/repo.git",
                   "ssh://git@github.com/owner/repo.git",
                   "https://someone@host.test/path",
                   "git clone https://x-access-token:${GH_TOKEN}@github.com/o/r.git",
                   "https://user:<token>@host.test/x",
                   "https://oauth2:***@gitlab.com/o/r.git",
                   "postgres://postgres:postgres@localhost:5432/db",
                   "redis://:password@localhost:6379/0",
                   "https://www.npmjs.com/package/@scope/name",
                   f"https://medium.test/@someone/post-{rand(20)}",
                   f"https://host.test:8443/path?next=https://other.test/{rand(30)}",
                   f"mailto:someone{rand(20)}@corp.test")
        r = self.run_scan("--session-id", "u3")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("SECRET_SCAN_CLEAN", r.stdout)

    def test_password_label_in_an_image_is_not_text(self):
        # A PDF page saved beside the transcript as a JPEG: random bytes can spell "pw:".
        self.write("s13", "nothing here")
        side = self.project / "s13" / "tool-results" / "pdf-1"
        side.mkdir(parents=True)
        (side / "page-01.jpg").write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\n\x8aPw:" + typed_password().encode() + b"\x00\xff\xd9")
        r = self.run_scan("--session-id", "s13")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_too_deeply_nested_line_is_scanned_as_text(self):
        bearer = rand(48)
        depth = 5000  # past the JSON decoder's recursion limit
        self.project.joinpath("s14.jsonl").write_text(
            "[" * depth + json.dumps(f"curl -H 'Authorization: Bearer {bearer}'") + "]" * depth + "\n")
        r = self.run_scan("--session-id", "s14")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("bearer", r.stdout)
        self.assertNotIn(bearer[-12:], r.stdout)

    def test_unlistable_side_folder_is_an_error_not_clean(self):
        self.write("s10", "nothing here")
        sub = self.project / "s10" / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent.jsonl").write_text(line("nothing"))
        sub.chmod(0)
        try:
            r = self.run_scan("--session-id", "s10")
        finally:
            sub.chmod(0o700)
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("could not read", r.stdout)

    def test_unreadable_transcript_is_an_error_not_clean(self):
        p = self.write("s7", "nothing here")
        p.chmod(0)
        try:
            r = self.run_scan("--session-id", "s7")
        finally:
            p.chmod(0o600)
        self.assertEqual(r.returncode, 2, r.stdout)

    def test_codex_guess_matches_a_cwd_with_spaces(self):
        spaced = self.home / "Application Support" / "work"
        spaced.mkdir(parents=True)
        day = self.home / ".codex" / "sessions" / "2026" / "10" / "07"
        day.mkdir(parents=True)
        (day / "rollout-2026-10-07T00-00-00-abc.jsonl").write_text(
            json.dumps({"type": "session_meta", "payload": {"cwd": str(spaced.resolve())}}) + "\n")
        env = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        r = subprocess.run([sys.executable, str(SCRIPT)], cwd=spaced, env=env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("rollout-2026-10-07T00-00-00-abc.jsonl", r.stdout)

    def test_codex_thread_id_finds_its_rollout(self):
        # SKILL.md step 4 tells Codex to pass --session-id "$CODEX_THREAD_ID".
        thread = "01a00000-0000-7000-8000-00000000c0de"
        value = rand(40)
        day = self.home / ".codex" / "sessions" / "2026" / "10" / "30"
        day.mkdir(parents=True)
        rollout = day / f"rollout-2026-10-30T09-00-00-{thread}.jsonl"
        rollout.write_text(
            json.dumps({"type": "session_meta", "payload": {"id": thread}}) + "\n"
            + json.dumps({"type": "response_item", "payload": {
                "type": "custom_tool_call_output", "output": f"$ cat .env\nDEPLOY_TOKEN={value}\n"}}) + "\n")
        r = self.run_scan("--session-id", thread)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"{rollout} (session id;", r.stdout)
        self.assertIn("assign DEPLOY_TOKEN", r.stdout)
        self.assertNotIn(value[-12:], r.stdout)

    def test_unsubstituted_session_id_falls_back_to_cwd_guess(self):
        self.write("s4", "nothing here")
        r = self.run_scan("--session-id", "${CLAUDE_SESSION_ID}")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("guessed from cwd", r.stdout)
        self.assertIn("s4.jsonl", r.stdout)

    def test_unknown_session_is_an_error_not_clean(self):
        r = self.run_scan("--session-id", "no-such-session")
        self.assertEqual(r.returncode, 2)
        self.assertIn("not a clean result", r.stdout)

    def test_missing_pattern_source_is_an_error_not_clean(self):
        copy = self.home / "repo" / "skills" / "session-closeout" / "scripts" / "secret-scan.py"
        copy.parent.mkdir(parents=True)
        shutil.copy(SCRIPT, copy)
        self.write("s5", "nothing here")
        r = self.run_scan("--session-id", "s5", script=copy)
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("SECRET_SCAN_ERROR", r.stdout)


@unittest.skipUnless(ZSTD_MODULE or ZSTD_COMMAND, "needs Python 3.14 or newer, or the zstd command")
class PackedCodexTest(ScanFixture):
    """Codex packs a transcript into .jsonl.zst a week after its last write. Every transcript here is made up."""

    THREAD = "01a00000-0000-7000-8000-00000000c0de"

    def rollout(self, *texts: str, cwd: str = "") -> Path:
        day = self.home / ".codex" / "sessions" / "2026" / "10" / "30"
        day.mkdir(parents=True, exist_ok=True)
        path = day / f"rollout-2026-10-30T09-00-00-{self.THREAD}.jsonl"
        rows = [{"type": "session_meta", "payload": {"id": self.THREAD, "cwd": cwd}}]
        rows += [{"type": "response_item", "payload": {"type": "custom_tool_call_output", "output": t}} for t in texts]
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        return path

    def readers(self):
        """An environment for each way to read a packed file that this machine has."""
        if ZSTD_MODULE:
            yield "module", {}
        if ZSTD_COMMAND:
            stub = self.home / "stub"  # stands in front of the real module, as if this Python had none
            stub.mkdir(exist_ok=True)
            (stub / "compression.py").write_text("raise ImportError('no compression module')\n")
            yield "command", {"PYTHONPATH": str(stub)}

    def in_process(self, reader, *args):
        """main() with zstd_reader replaced, for the case where nothing on the machine reads .zst."""
        spec = importlib.util.spec_from_file_location("secret_scan", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        out = io.StringIO()
        with mock.patch.object(module, "zstd_reader", return_value=reader), \
                mock.patch.dict(os.environ, {"HOME": str(self.home)}), \
                mock.patch.object(sys, "argv", ["secret-scan.py", *args]), contextlib.redirect_stdout(out):
            return module.main(), out.getvalue()

    def test_a_packed_session_is_found_by_id_and_every_rule_reads_it(self):
        value, password = rand(40), typed_password()
        packed = pack(self.rollout("nothing on this line", f"$ cat .env\nDEPLOY_TOKEN={value}\n", f"PW: {password}"))
        for reader, env in self.readers():
            with self.subTest(reader=reader):
                r = self.run_scan("--session-id", self.THREAD, env_extra=env)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn(f"{packed} (session id;", r.stdout)
                self.assertRegex(r.stdout, r"assign DEPLOY_TOKEN .* line 3\b")
                self.assertRegex(r.stdout, r"passwd PW .* line 4\b")
                self.assertNotIn(value[-12:], r.stdout)
                self.assertNotIn(password, r.stdout)

    def test_a_clean_packed_session_is_clean(self):
        pack(self.rollout("nothing here"))
        for reader, env in self.readers():
            with self.subTest(reader=reader):
                r = self.run_scan("--session-id", self.THREAD, env_extra=env)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_given_path_is_scanned_in_the_form_it_has_now(self):
        plain = self.rollout(f"DEPLOY_TOKEN={rand(40)}")
        packed = pack(plain)
        for given in (plain, packed):
            with self.subTest(given=given.name):
                r = self.run_scan("--transcript", str(given))
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn(f"{packed} (given;", r.stdout)

    def test_both_forms_are_one_session_and_the_plain_file_wins(self):
        plain = self.rollout("nothing here")
        packed = pack(plain, keep=True)
        self.rollout("nothing here", f"DEPLOY_TOKEN={rand(40)}")  # only the plain file has the resumed turn
        os.utime(packed, (plain.stat().st_mtime + 60,) * 2)
        r = self.run_scan("--session-id", self.THREAD)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"{plain} (session id; 1 file(s))", r.stdout)

    def test_the_cwd_guess_reads_a_packed_session(self):
        packed = pack(self.rollout("nothing here", cwd=str(self.cwd.resolve())))
        r = self.run_scan()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(packed.name, r.stdout)

    def test_files_saved_beside_a_packed_session_are_scanned(self):
        packed = pack(self.rollout("nothing here"))
        side = packed.with_name(packed.name.removesuffix(".jsonl.zst"))
        side.mkdir()
        (side / "big-output.txt").write_text(f"DEPLOY_TOKEN={rand(40)}\n")
        r = self.run_scan("--session-id", self.THREAD)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("big-output.txt line 1", r.stdout)

    def test_a_packed_file_cut_short_is_an_error_not_clean(self):
        packed = pack(self.rollout("nothing here"))
        packed.write_bytes(packed.read_bytes()[:-6])
        for reader, env in self.readers():
            with self.subTest(reader=reader):
                r = self.run_scan("--session-id", self.THREAD, env_extra=env)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("not a clean result", r.stdout)

    def test_no_way_to_read_a_packed_file_is_an_error_not_clean(self):
        pack(self.rollout("nothing here", cwd=str(Path.cwd())))
        status, out = self.in_process(None, "--session-id", self.THREAD)
        self.assertEqual(status, 2, out)
        self.assertIn("no zstd", out)
        status, out = self.in_process(None)
        self.assertEqual(status, 2, out)
        self.assertIn("1 packed Codex transcript(s) could not be read", out)


if __name__ == "__main__":
    unittest.main()
