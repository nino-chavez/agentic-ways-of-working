#!/usr/bin/env bash
# install.sh — set up the Claude post-commit review hook and the
# Agent-Session commit trailer (prepare-commit-msg).
#
# Usage:
#   ./install.sh                 install globally (sets git core.hooksPath)
#   ./install.sh --repo [PATH]   install into one repo only (default: cwd)
#   ./install.sh --uninstall     remove the global core.hooksPath setting
#   ./install.sh --help
#
# Global install runs the hook in every repo that doesn't define its own
# core.hooksPath. Repos using Husky/lefthook set their own, so they keep
# working but won't get this hook (git honors only one hooksPath).

set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODE="global"; REPO=""

while [ $# -gt 0 ]; do
  case "$1" in
    --global)    MODE="global"; shift ;;
    --repo)      MODE="repo"; REPO="${2:-$(pwd)}"; [ "${2:-}" ] && shift 2 || shift ;;
    --uninstall) MODE="uninstall"; shift ;;
    -h|--help)   sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *)           echo "unknown arg: $1" >&2; exit 1 ;;
  esac
done

command -v git >/dev/null 2>&1 || { echo "ERROR: git not found." >&2; exit 1; }
command -v claude >/dev/null 2>&1 \
  || echo "WARN: 'claude' CLI not on PATH. Install Claude Code and log in to your subscription before the hook can run."

install_files() {  # $1 = destination dir, $2 = "keep" to never replace a foreign hook
  local dest="$1" keep="${2:-}" f
  mkdir -p "$dest"
  for f in post-commit prepare-commit-msg commit-msg claude-review-run.sh; do
    # In a repo's own hooks dir a same-named hook (commitizen, Husky v4, a
    # ticket-id hook) is the repo's, and nothing would chain to it once
    # replaced. Our own earlier copies carry the "Global <name> hook" header
    # and are upgraded; the review runner is never a repo's hook.
    if [ "$keep" = keep ] && [ "$f" != claude-review-run.sh ] && [ -e "$dest/$f" ] \
       && ! grep -q '^# Global [a-z-]* hook (installed via' "$dest/$f"; then
      echo "SKIP: $dest/$f is the repo's own hook — not replacing it."
      echo "      Merge it by hand, or move it aside and re-run."
      continue
    fi
    rm -f "$dest/$f"
    cp "$SRC/$f" "$dest/$f"
    chmod +x "$dest/$f"
  done
}

# Every other hook a repo may have of its own. Git runs only the global folder
# once it is set, so each name needs a script there that calls the repo's hook.
# Left out: reference-transaction, which git starts several times per command.
PASS_THROUGH="applypatch-msg pre-applypatch post-applypatch pre-commit pre-merge-commit
  pre-rebase post-checkout post-merge pre-push post-rewrite pre-auto-gc sendemail-validate"

install_pass_through() {  # $1 = destination dir
  local dest="$1" name
  for name in $PASS_THROUGH; do
    if { [ -e "$dest/$name" ] || [ -L "$dest/$name" ]; } \
       && ! grep -q '^# Global pass-through hook (installed via' "$dest/$name" 2>/dev/null; then
      echo "KEPT: $dest/$name is already there. Make sure it calls the repo's own $name hook."
      continue
    fi
    rm -f "$dest/$name"
    cp "$SRC/run-local-hook" "$dest/$name"
    chmod +x "$dest/$name"
  done
}

case "$MODE" in
  global)
    DEST="${XDG_CONFIG_HOME:-$HOME/.config}/git-hooks"
    install_files "$DEST"
    install_pass_through "$DEST"
    cur="$(git config --global --get core.hooksPath || true)"
    if [ -n "$cur" ] && [ "$cur" != "$DEST" ]; then
      echo "NOTE: global core.hooksPath is already '$cur' — NOT overwriting."
      echo "      To enable this hook, either merge the scripts into that dir,"
      echo "      or run: git config --global core.hooksPath \"$DEST\""
    else
      git config --global core.hooksPath "$DEST"
      echo "Installed globally. core.hooksPath = $DEST"
    fi
    echo "Optional: copy claude-review.conf.example into a repo as .claude-review.conf to tune triggers."
    ;;
  repo)
    git -C "$REPO" rev-parse --git-dir >/dev/null 2>&1 || { echo "not a git repo: $REPO" >&2; exit 1; }
    local_hp="$(git -C "$REPO" config --get core.hooksPath || true)"
    HOOKS="$(git -C "$REPO" rev-parse --git-path hooks)"
    [ -d "$REPO/.git" ] && HOOKS="$REPO/.git/hooks"
    install_files "$HOOKS" keep
    echo "Installed into $HOOKS"
    if [ -n "$local_hp" ]; then
      echo "WARN: core.hooksPath is set to '$local_hp' (repo-local or global, e.g. Husky),"
      echo "      which overrides .git/hooks — the hooks won't fire from here. Place the four"
      echo "      scripts under '$local_hp' instead, or unset that core.hooksPath."
    fi
    ;;
  uninstall)
    cur="$(git config --global --get core.hooksPath || true)"
    if [ -n "$cur" ]; then
      git config --global --unset core.hooksPath
      echo "Removed global core.hooksPath (was '$cur')."
    else
      echo "No global core.hooksPath was set."
    fi
    echo "Per-repo installs: delete post-commit, prepare-commit-msg, commit-msg + claude-review-run.sh from that repo's hooks dir."
    ;;
esac

if [ "$MODE" != uninstall ]; then
  echo "Reviews stay off until you list a repo in ${CLAUDE_REVIEW_ALLOW:-${XDG_CONFIG_HOME:-$HOME/.config}/claude-review/allow.txt}."
  echo "Add a remote pattern such as github.com/owner/repo or an absolute main-checkout path."
  echo "See git-hooks/README.md for deny rules and remote requirements."
fi
