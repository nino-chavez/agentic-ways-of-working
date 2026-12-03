#!/usr/bin/env bash
#
# install.sh — install these ways of working into a Claude Code setup.
#
# What it does (all idempotent, all reversible):
#   1. Symlinks skills/  -> ~/.claude/skills/
#   2. Symlinks commands/ -> ~/.claude/commands/
#   3. Symlinks hooks/    -> ~/.claude/hooks/
#   4. Symlinks bin/      -> ~/.local/bin/  (command-line tools; AWW_BIN_DIR overrides)
#   5. Registers the hooks in ~/.claude/settings.json (backed up first)
#   6. Tells you how to point your harness's rules file at principles/working-style.md
#
# Symlinks (not copies) so `git pull` updates everything in place. Pass --copy
# to copy instead. Nothing here touches secrets. Hooks are stdlib-only; the one
# platform-specific piece is read-guard's image branch (macOS `sips`), which
# fails open on other platforms.
#
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLAUDE_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
MODE="link"   # link | copy
[[ "${1:-}" == "--copy" ]] && MODE="copy"

say()  { printf '  %s\n' "$1"; }
head() { printf '\n== %s ==\n' "$1"; }

place() {  # place <src> <dest>
  local src="$1" dest="$2"
  mkdir -p "$(dirname "$dest")"
  if [[ -e "$dest" || -L "$dest" ]]; then rm -rf "$dest"; fi
  if [[ "$MODE" == "copy" ]]; then cp -R "$src" "$dest"; else ln -s "$src" "$dest"; fi
  say "$(basename "$dest")"
}

head "Skills -> $CLAUDE_DIR/skills"
for d in "$REPO_DIR"/skills/*/; do
  place "$d" "$CLAUDE_DIR/skills/$(basename "$d")"
done

head "Commands -> $CLAUDE_DIR/commands"
for f in "$REPO_DIR"/commands/*; do
  place "$f" "$CLAUDE_DIR/commands/$(basename "$f")"
done

head "Hooks -> $CLAUDE_DIR/hooks"
for f in "$REPO_DIR"/hooks/*.py; do
  place "$f" "$CLAUDE_DIR/hooks/$(basename "$f")"
done

head "Statusline -> $CLAUDE_DIR/statusline.py"
place "$REPO_DIR/statusline.py" "$CLAUDE_DIR/statusline.py"

BIN_DIR="${AWW_BIN_DIR:-$HOME/.local/bin}"
head "Command-line tools -> $BIN_DIR"
# place() replaces whatever is at the destination. That is right inside
# ~/.claude and wrong in a shared bin folder, where a same-named command may be
# someone else's. So this step only creates. It leaves an existing file alone
# unless that file is already this repo's link or an identical copy. In --copy
# mode an older copy therefore stays until you delete it and re-run.
for f in "$REPO_DIR"/bin/*; do
  [[ -f "$f" ]] || continue
  dest="$BIN_DIR/$(basename "$f")"
  if [[ -L "$dest" && "$(readlink "$dest")" == "$f" ]] || { [[ -f "$dest" && ! -L "$dest" ]] && cmp -s "$f" "$dest"; }; then
    say "$(basename "$dest") (already in place)"
  elif [[ -e "$dest" || -L "$dest" ]]; then
    say "SKIP $(basename "$dest"): $dest exists and is not this repo's current link or copy."
    say "     If it is an older copy from here, delete it and re-run. Otherwise it is yours; leave it."
  else
    mkdir -p "$BIN_DIR"
    if [[ "$MODE" == "copy" ]]; then cp "$f" "$dest"; else ln -s "$f" "$dest"; fi
    say "$(basename "$dest")"
  fi
done
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) say "note: $BIN_DIR is not on your PATH; add it to run these by name" ;;
esac

head "Wiring hooks into settings.json"
SETTINGS="$CLAUDE_DIR/settings.json"
[[ -f "$SETTINGS" ]] || echo '{}' > "$SETTINGS"
cp "$SETTINGS" "$SETTINGS.bak.$(date +%s)"
say "backed up to $SETTINGS.bak.*"

python3 - "$SETTINGS" "$CLAUDE_DIR" <<'PY'
import json, sys
settings_path, claude_dir = sys.argv[1], sys.argv[2]
with open(settings_path) as f:
    cfg = json.load(f)

hooks = cfg.setdefault("hooks", {})

def ensure(event, command, timeout, matcher=""):
    blocks = hooks.setdefault(event, [])
    # find/create the block for this matcher (matcher "" = all tools)
    block = next((b for b in blocks if b.get("matcher", "") == matcher), None)
    if block is None:
        block = {"matcher": matcher, "hooks": []}
        blocks.append(block)
    inner = block.setdefault("hooks", [])
    if any(h.get("command") == command for h in inner):
        return False
    inner.append({"type": "command", "command": command, "timeout": timeout})
    return True

def drop(event, command, matcher=""):
    """Remove a previously-wired command from a given matcher block (migration)."""
    for b in hooks.get(event, []):
        if b.get("matcher", "") == matcher:
            b["hooks"] = [h for h in b.get("hooks", []) if h.get("command") != command]

GUARD_MATCHER = "Bash|Write|Edit|MultiEdit"
# Migrate legacy narrow install: the guard used to gate only matcher="Bash";
# it now also gates file edits. Drop the old block's command before re-adding.
drop("PreToolUse", f"python3 {claude_dir}/hooks/worktree-guard.py check", matcher="Bash")

added = []
if ensure("SessionStart",     f"python3 {claude_dir}/hooks/blueprint-session-start.py", 10): added.append("SessionStart:blueprint-session-start")
if ensure("Stop",             f"python3 {claude_dir}/hooks/anti-hesitation.py", 5):         added.append("Stop:anti-hesitation")
if ensure("UserPromptSubmit", f"python3 {claude_dir}/hooks/campsite.py", 3):                added.append("UserPromptSubmit:campsite")
# Worktree isolation guard: register heartbeat at session boundaries + gate git
# ops (Bash) and file edits (Write/Edit/MultiEdit) against shared main checkouts.
if ensure("SessionStart",     f"python3 {claude_dir}/hooks/worktree-guard.py register", 5):                       added.append("SessionStart:worktree-guard")
if ensure("PreToolUse",       f"python3 {claude_dir}/hooks/worktree-guard.py check", 5, matcher=GUARD_MATCHER):   added.append("PreToolUse[edit+bash]:worktree-guard")
if ensure("SessionEnd",       f"python3 {claude_dir}/hooks/worktree-guard.py unregister", 5):                     added.append("SessionEnd:worktree-guard")
# Worktree reaper: the cleanup-side counterpart. `.worktrees/` is machine-ignored,
# so stale worktrees never show in `git status` and their build artifacts pile up
# invisibly (measured: 52 worktrees / 74 GB, 68 GB of it Rust target/, none merged).
# Reclaims build dirs from idle worktrees; removes landed+clean ones. Throttled.
if ensure("SessionEnd",       f"python3 {claude_dir}/hooks/worktree-reaper.py reap", 60):                          added.append("SessionEnd:worktree-reaper")
# Session reaper: what an ended session leaves RUNNING, where worktree-reaper
# covers what it leaves on disk. Orphaned dev servers, browser tabs pointed at
# ports nothing listens on, and idle local supabase stacks (measured: 7 vite
# servers up to 22h, 211 browser tabs / 18.6 GB, 3 stacks idle four days).
# Throttled per repo; every gate fails closed. `report` dry-runs it.
if ensure("SessionEnd",       f"python3 {claude_dir}/hooks/session-reaper.py reap", 30):                           added.append("SessionEnd:session-reaper")
# Read-cost guard: bounce oversized images (with a downscaled copy) and
# redundant re-reads of unchanged files. Image branch needs macOS sips;
# fails open elsewhere.
if ensure("PreToolUse",       f"python3 {claude_dir}/hooks/read-guard.py", 15, matcher="Read"):                   added.append("PreToolUse[Read]:read-guard")
# Process-argv guard: deny commands that print other processes' argv
# (pgrep -fl, ps aux, /proc/*/cmdline), launchd's environment (launchctl print,
# getenv), or the live Codex config. All three hold secrets, and the output
# lands in a persisted transcript (measured: ~7 credentials leaked twice in one
# day; one token in four transcripts). Safe forms pass. Fails open.
# Read and Grep are gated for the config file only. Migrate the Bash-only block.
ARGV_GUARD = f"python3 {claude_dir}/hooks/process-argv-guard.py"
drop("PreToolUse", ARGV_GUARD, matcher="Bash")
if ensure("PreToolUse",       ARGV_GUARD, 5, matcher="Bash|Read|Grep"):                                          added.append("PreToolUse[Bash|Read|Grep]:process-argv-guard")
# Output trim: read-guard's counterpart on the Bash side. Rewrites oversized
# Bash stdout (head + tail + rescued error lines, original spilled to disk)
# before the model sees it. Bash only; never Read/Edit/Agent. Fails open.
if ensure("PostToolUse",      f"python3 {claude_dir}/hooks/output-trim.py", 10, matcher="Bash"):                  added.append("PostToolUse[Bash]:output-trim")

# Context-usage statusline (session-hygiene visibility). Only set if the user
# has no statusline configured — never clobber an existing one.
if "statusLine" not in cfg:
    cfg["statusLine"] = {"type": "command", "command": f"python3 {claude_dir}/statusline.py"}
    added.append("statusLine:context-usage")

with open(settings_path, "w") as f:
    json.dump(cfg, f, indent=2)
    f.write("\n")

print("  added: " + (", ".join(added) if added else "nothing new (already wired)"))
PY

head "Harness rules file (manual, one line)"
cat <<EOF
  Point your harness at the canonical principles doc:

    Claude Code :  ln -sf "$REPO_DIR/adapters/CLAUDE.md"  ~/.claude/CLAUDE.md
    Codex       :  ln -sf "$REPO_DIR/adapters/AGENTS.md"  <repo>/AGENTS.md
    Gemini CLI  :  ln -sf "$REPO_DIR/principles/working-style.md"  ~/.gemini/GEMINI.md

  (Left manual on purpose — these overwrite an existing rules file.)

Done. Restart your Claude Code session so the hooks load.
EOF
