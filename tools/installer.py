#!/usr/bin/env python3
"""The work behind install.sh and uninstall.sh.

Two promises, and what keeps them:

  Nothing of yours is lost.   A path this installer did not put there is moved to
                              <claude dir>/.agentic-ways-of-working/backups/ first.
                              So is an installed file you have edited since.
  Nothing runs unasked.       Hooks run on every tool call, so none is registered
                              until you name it. Files are copied, so `git pull`
                              changes nothing until you install again (--link opts
                              out of that).

manifest.json, beside the backups, records each placed path, how to recognise it
as ours, and where the original went. It is saved before each change, so a run
that dies halfway can still be undone.
"""
import argparse
import datetime
import errno
import hashlib
import json
import os
import shlex
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CLAUDE = Path(os.path.abspath(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"))
BIN = Path(os.path.abspath(os.environ.get("AWW_BIN_DIR") or Path.home() / ".local/bin"))
STATE = CLAUDE / ".agentic-ways-of-working"
MANIFEST = STATE / "manifest.json"
SETTINGS = CLAUDE / "settings.json"
JUNK = ("__pycache__", ".DS_Store")

# name: (what it does, [(event, arguments, timeout in seconds, tool matcher)])
HOOKS = {
    "blueprint-session-start": ("sends a Blueprint project's start brief when a session starts",
                                [("SessionStart", "", 10, "")]),
    "anti-hesitation": ("bounces a turn that ends by asking permission to continue", [("Stop", "", 5, "")]),
    "campsite": ("reminds the agent when campsite mode is on for a project", [("UserPromptSubmit", "", 3, "")]),
    "worktree-guard": ("blocks git and edits in a checkout another live session is using",
                       [("SessionStart", "register", 5, ""),
                        ("PreToolUse", "check", 5, "Bash|Write|Edit|MultiEdit"),
                        ("SessionEnd", "unregister", 5, "")]),
    "worktree-reaper": ("finds stale worktrees and build output; with --reap, deletes them",
                        [("SessionEnd", "reap", 60, "")]),
    "session-reaper": ("finds abandoned dev servers, browser tabs and database stacks; with --reap, stops them",
                       [("SessionEnd", "reap", 30, "")]),
    "read-guard": ("blocks oversized images and repeat reads of an unchanged file", [("PreToolUse", "", 15, "Read")]),
    "process-argv-guard": ("blocks commands that would print secrets into the transcript",
                           [("PreToolUse", "", 5, "Bash|Read|Grep")]),
    "output-trim": ("shortens very long command output and keeps the original on disk", [("PostToolUse", "", 10, "Bash")]),
}
REAPERS = ("worktree-reaper", "session-reaper")
STATUSLINE = "statusline"  # selectable like a hook, stored under its own settings key


def fail(message):
    raise SystemExit(f"error: {message}")


def say(message):
    print(f"  {message}")


# --- recognising our own files ------------------------------------------------

def digest(path):
    """Content hash of a file or folder, blind to caches Python leaves behind."""
    h = hashlib.sha256()
    if path.is_dir() and not path.is_symlink():
        for child in sorted(path.iterdir(), key=lambda p: p.name):
            if child.name not in JUNK:
                h.update(child.name.encode() + b"\0" + digest(child).encode())
    elif path.is_symlink():
        h.update(b"link\0" + os.readlink(path).encode())
    else:
        h.update(b"file\0" + path.read_bytes())
    return h.hexdigest()


def is_ours(dest, entry):
    """Is the thing at dest exactly what this installer put there?"""
    if entry is None or not os.path.lexists(dest):
        return False
    if entry["kind"] == "link":
        return dest.is_symlink() and os.readlink(dest) == entry["value"]
    return not dest.is_symlink() and digest(dest) == entry["value"]


def remove(path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


# --- json files ---------------------------------------------------------------

def read_json(path, empty):
    if not path.exists():
        return empty
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        fail(f"{path} cannot be read as JSON ({exc}). Nothing was changed.")
    if not isinstance(data, dict):
        fail(f"{path} is not a JSON object. Nothing was changed.")
    return data


def write_json(path, data):
    """Replace in one step, through a symlink, keeping the file's permissions."""
    path = Path(os.path.realpath(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    if path.exists():
        shutil.copymode(path, tmp)
    os.replace(tmp, path)


def load_settings():
    settings = read_json(SETTINGS, {})
    hooks = settings.get("hooks", {})
    if not isinstance(hooks, dict) or not all(
            isinstance(blocks, list) and all(isinstance(b, dict) and isinstance(b.get("hooks", []), list) for b in blocks)
            for blocks in hooks.values()):
        fail(f"{SETTINGS} has a hooks section this installer does not understand. Nothing was changed.")
    return settings


# --- hook registrations -------------------------------------------------------

def command_for(name, arguments=""):
    script = CLAUDE / ("statusline.py" if name == STATUSLINE else f"hooks/{name}.py")
    return f"python3 {shlex.quote(str(script))} {arguments}".strip()


def registrations(name, reap):
    for event, arguments, timeout, matcher in HOOKS[name][1]:
        if name in REAPERS and not reap:
            arguments += " --report-only"
        yield event, command_for(name, arguments), timeout, matcher


def belongs_to(command, name):
    return command == command_for(name) or str(command).startswith(command_for(name) + " ")


def registered(settings, name):
    """Every command in settings that runs this hook from this Claude folder."""
    if name == STATUSLINE:
        line = settings.get("statusLine")
        return [line["command"]] if isinstance(line, dict) and belongs_to(line.get("command"), name) else []
    return [h["command"] for blocks in settings.get("hooks", {}).values() for b in blocks
            for h in b.get("hooks", []) if isinstance(h, dict) and belongs_to(h.get("command"), name)]


def unregister(settings, name):
    if name == STATUSLINE:
        if registered(settings, name):
            del settings["statusLine"]
        return
    hooks = settings.get("hooks", {})
    for event in list(hooks):
        kept = []
        for block in hooks[event]:
            mine = [h for h in block.get("hooks", []) if isinstance(h, dict) and belongs_to(h.get("command"), name)]
            if mine:
                block["hooks"] = [h for h in block["hooks"] if h not in mine]
            if block.get("hooks") or not mine:
                kept.append(block)
        hooks[event] = kept
        if not kept:
            del hooks[event]
    if "hooks" in settings and not hooks:
        del settings["hooks"]


def register(settings, name, reap):
    if name == STATUSLINE:
        if "statusLine" in settings:
            say("statusline: you already have one, so it is left alone")
        else:
            settings["statusLine"] = {"type": "command", "command": command_for(name)}
        return
    for event, command, timeout, matcher in registrations(name, reap):
        blocks = settings.setdefault("hooks", {}).setdefault(event, [])
        block = next((b for b in blocks if b.get("matcher", "") == matcher), None)
        if block is None:
            block = {"matcher": matcher, "hooks": []}
            blocks.append(block)
        block.setdefault("hooks", []).append({"type": "command", "command": command, "timeout": timeout})


# --- placing and retiring files -----------------------------------------------

def before_the_manifest(settings):
    """What an install from before there was a manifest left switched on."""
    return {"paths": {}, "hooks": [n for n in (*HOOKS, STATUSLINE) if registered(settings, n)],
            "reap": any("--report-only" not in c for n in REAPERS for c in registered(settings, n))}


class Run:
    def __init__(self, settings, link=False, dry=False):
        self.link, self.dry = link, dry
        self.manifest = read_json(MANIFEST, before_the_manifest(settings))
        self.paths = self.manifest["paths"]
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        self.backups = STATE / "backups" / f"{stamp}-{os.getpid()}"

    def save(self):
        if not self.dry:
            write_json(MANIFEST, self.manifest)

    def backup_path(self, path):
        return self.backups / str(path).lstrip("/")

    def set_aside(self, path, target):
        """Move path to target so that target is only ever missing or complete."""
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.rename(path, target)
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise
            partial = target.with_name(target.name + ".partial")  # another disk: copy, then drop the source
            if path.is_dir() and not path.is_symlink():
                shutil.copytree(path, partial, symlinks=True)
            else:
                shutil.copy2(path, partial, follow_symlinks=False)
            os.rename(partial, target)
            remove(path)

    def place(self, src, dest, shared=False):
        """Put src at dest. In a shared folder, someone else's file is never replaced."""
        entry = self.paths.get(str(dest))
        new = {"kind": "link", "value": str(src)} if self.link else {"kind": "copy", "value": digest(src)}
        new["backup"] = entry and entry.get("backup")
        # Before there was a manifest, this repo installed itself as plain links.
        legacy = dest.is_symlink() and os.path.realpath(dest) == os.path.realpath(src)
        ours = legacy or is_ours(dest, entry)
        if ours and not legacy and {**entry, "backup": None} == {**new, "backup": None}:
            return
        occupied = os.path.lexists(dest) and not ours
        if occupied and shared and entry is None:
            say(f"SKIP {dest}: it exists and is not from here")
            return
        # Copy beside the destination first: a copy that dies halfway then changes nothing.
        staged = dest.with_name(f".{dest.name}.installing-{os.getpid()}")
        aside = None
        if occupied:
            aside = self.backup_path(dest)
            # No backup where the manifest says one is: that run stopped before moving it, so this is the original.
            original = entry is None or bool(entry.get("backup") and not os.path.lexists(entry["backup"]))
            if original:
                new["backup"] = str(aside)
            say(f"{dest}: {'the existing one' if original else 'your edited copy'} moves to {aside}")
        if self.dry:
            say(f"{dest}: would be {'linked' if self.link else 'copied'}")
            self.paths[str(dest)] = new
            return
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            if self.link:
                staged.symlink_to(src)
            elif src.is_dir():
                shutil.copytree(src, staged, symlinks=True, ignore=shutil.ignore_patterns(*JUNK))
            else:
                shutil.copy2(src, staged)
            self.paths[str(dest)] = new
            self.save()
            if aside:
                self.set_aside(dest, aside)
            elif ours:
                remove(dest)
            os.rename(staged, dest)
        finally:
            if os.path.lexists(staged):
                remove(staged)

    def retire(self, dest):
        """Remove one path we placed and put back what it replaced."""
        entry = self.paths[str(dest)]
        backup = Path(entry["backup"]) if entry.get("backup") else None
        if os.path.lexists(dest) and not is_ours(dest, entry):
            say(f"{dest}: changed since it was installed, so it stays" + (f". The original is {backup}" if backup else ""))
        else:
            if os.path.lexists(dest):
                say(f"{dest}: removed")
                if not self.dry:
                    remove(dest)
            if backup and os.path.lexists(backup):
                say(f"{dest}: your original is back")
                if not self.dry:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(backup), str(dest))
        del self.paths[str(dest)]
        self.save()

    def write_settings(self, before, after):
        if before == after:
            return
        say(f"{SETTINGS}: hook entries updated")
        if self.dry:
            return
        if SETTINGS.exists():
            copy = self.backup_path(SETTINGS)
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(SETTINGS, copy)
            say(f"the version before this change is {copy}")
        write_json(SETTINGS, after)


# --- commands -----------------------------------------------------------------

def choose_hooks(text, run):
    """The hooks to have after this run. No --hooks means keep what is there."""
    known = [*HOOKS, STATUSLINE]
    if text is None:
        return [n for n in known if n in run.manifest["hooks"]]
    if text == "none":
        return []
    names = known if text == "all" else [n.strip() for n in text.split(",") if n.strip()]
    unknown = [n for n in names if n not in known]
    if unknown or not names:
        fail(f"unknown hook: {', '.join(unknown) or '(empty)'}. --list-hooks shows them. Nothing was changed.")
    return [n for n in known if n in names]


def install(args):
    settings = load_settings()
    run = Run(settings, link=args.link, dry=args.dry_run)
    hooks = choose_hooks(args.hooks, run)
    reap = args.reap or (args.hooks is None and run.manifest["reap"])
    had = [n for n in run.manifest["hooks"] if n not in hooks]

    plan = [(d, CLAUDE / "skills" / d.name, False) for d in sorted((REPO / "skills").iterdir()) if d.is_dir()]
    plan += [(f, CLAUDE / "commands" / f.name, False) for f in sorted((REPO / "commands").iterdir()) if f.is_file()]
    champions = run.manifest.get("champions", False) if args.champions is None else args.champions
    if champions:  # the AI Champions kit: opt-in, and a plain re-run keeps the choice
        plan += [(d, CLAUDE / "skills" / d.name, False) for d in sorted((REPO / "champions/skills").iterdir()) if d.is_dir()]
        plan += [(f, CLAUDE / "agents" / f.name, False) for f in sorted((REPO / "champions/agents").iterdir())
                 if f.is_file() and f.suffix == ".md"]
    plan += [(f, BIN / f.name, True) for f in sorted((REPO / "bin").iterdir()) if f.is_file()]
    plan += [(REPO / "hooks" / f"{n}.py", CLAUDE / "hooks" / f"{n}.py", False) for n in hooks if n in HOOKS]
    if STATUSLINE in hooks and ("statusLine" not in settings or registered(settings, STATUSLINE)):
        plan.append((REPO / "statusline.py", CLAUDE / "statusline.py", False))

    print(f"{'Would install' if args.dry_run else 'Installing'} into {CLAUDE} and {BIN}")
    after = json.loads(json.dumps(settings))
    for name in had + hooks:
        unregister(after, name)
    for name in hooks:
        register(after, name, reap)
    # Order matters: a registered hook whose file is missing fails on every tool call.
    # So new files land before they are registered, and old ones leave after.
    for src, dest, shared in plan:
        run.place(src, dest, shared)
    run.manifest.update(hooks=sorted({*hooks, *had}), reap=reap, champions=champions)
    run.save()
    run.write_settings(settings, after)
    wanted = {str(dest) for _, dest, _ in plan}
    for dest in [d for d in run.paths if d not in wanted]:
        run.retire(Path(dest))
    run.manifest["hooks"] = hooks
    run.save()

    print(f"\nHooks on: {', '.join(hooks) or 'none. ./install.sh --list-hooks shows what there is'}")
    on = [n for n in REAPERS if n in hooks]
    if on:
        print(f"{' and '.join(on)}: " + ("will delete or stop what they find." if reap
                                         else "only write what they would do to their logs. --reap lets them act."))
    if args.link:
        print("These are links into this checkout: `git pull` changes what runs, with no other step.")
    print("Your rules file (CLAUDE.md, AGENTS.md) was not touched. To use the principles, point it at\n"
          f"{REPO / 'principles/working-style.md'}; adapters/ has a one-line file for each harness.")
    print("Undo everything: ./uninstall.sh. Start a new session for hook changes to load.")


def uninstall(args):
    if not MANIFEST.exists():
        fail(f"nothing to undo: {MANIFEST} does not exist. If you installed before there was a manifest, "
             "run ./install.sh once so it takes over those files, then run this again.")
    settings = load_settings()
    run = Run(settings, dry=args.dry_run)
    after = json.loads(json.dumps(settings))
    for name in run.manifest["hooks"]:
        unregister(after, name)
    run.write_settings(settings, after)
    for dest in list(run.paths):
        run.retire(Path(dest))
    if not args.dry_run:
        MANIFEST.unlink()
    print(f"\n{'Nothing was changed (dry run).' if args.dry_run else 'Done.'} Backups not put back stay in {STATE / 'backups'}.")


def main():
    parser = argparse.ArgumentParser(prog="install.sh / uninstall.sh")
    sub = parser.add_subparsers(dest="action", required=True)
    inst = sub.add_parser("install", prog="install.sh")
    inst.add_argument("--hooks", metavar="NAMES", help="exactly these hooks: a,b,c or all or none. Left out: keep what is on now")
    inst.add_argument("--list-hooks", action="store_true", help="what each hook does")
    inst.add_argument("--reap", action="store_true", help="let the two reapers delete and stop things, not only report")
    how = inst.add_mutually_exclusive_group()
    how.add_argument("--copy", action="store_true", help="copy files (the default)")
    how.add_argument("--link", action="store_true", help="link to this checkout, so git pull changes what runs")
    inst.add_argument("--champions", action=argparse.BooleanOptionalAction, default=None,
                      help="add (or with --no-champions, remove) the AI Champions skills and agents in champions/. "
                           "Left out: keep what is on now")
    inst.add_argument("--dry-run", action="store_true", help="print the plan and change nothing")
    un = sub.add_parser("uninstall", prog="uninstall.sh")
    un.add_argument("--dry-run", action="store_true", help="print the plan and change nothing")
    args = parser.parse_args()
    if args.action == "uninstall":
        uninstall(args)
    elif args.list_hooks:
        for name, (what, _) in HOOKS.items():
            print(f"{name:24} {what}")
        print(f"{STATUSLINE:24} shows how full the context window is, if you have no statusline yet")
    else:
        install(args)


if __name__ == "__main__":
    sys.exit(main())
