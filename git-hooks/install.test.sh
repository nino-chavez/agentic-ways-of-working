#!/usr/bin/env bash
# Regression test: a global install must not silence a repo's own hooks.
#
#   bash git-hooks/install.test.sh
#
# Runs install.sh against a throwaway HOME and real git commits and pushes.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export HOME="$TMP/home" XDG_CONFIG_HOME="$TMP/home/.config" GIT_CONFIG_GLOBAL="$TMP/home/.gitconfig" GIT_CONFIG_NOSYSTEM=1
unset CLAUDE_CODE_SESSION_ID CODEX_THREAD_ID
mkdir -p "$XDG_CONFIG_HOME/git-hooks"
git config --global user.name t
git config --global user.email t@example.com
fails=0
check() { if eval "$2"; then printf 'ok   %s\n' "$1"; else printf 'FAIL %s\n' "$1"; fails=$((fails + 1)); fi; }

DEST="$XDG_CONFIG_HOME/git-hooks"
printf '#!/bin/sh\necho mine\n' > "$DEST/pre-rebase"; chmod +x "$DEST/pre-rebase"
bash "$HERE/install.sh" >/dev/null 2>&1

git init -q --bare "$TMP/remote.git"
git init -q -b main "$TMP/repo"
git -C "$TMP/repo" remote add origin "$TMP/remote.git"
L="$TMP/repo/.git/hooks"; mkdir -p "$L"
hook() { printf '#!/bin/sh\n%s\n' "$2" > "$L/$1"; chmod +x "$L/$1"; }

check "a repo with no hooks commits normally" 'git -C "$TMP/repo" commit -q --allow-empty -m one'
hook pre-commit "touch '$TMP/pre-commit-ran'; exit 1"
check "the repo's pre-commit still refuses a commit" '! git -C "$TMP/repo" commit -q --allow-empty -m two 2>/dev/null && [ -e "$TMP/pre-commit-ran" ]'
git -C "$TMP/repo" worktree add -q "$TMP/linked" -b side 2>/dev/null
check "it also refuses one in a linked worktree" '! git -C "$TMP/linked" commit -q --allow-empty -m two 2>/dev/null'
rm "$L/pre-commit"
hook pre-push "echo \"\$1\" > '$TMP/push'; cat >> '$TMP/push'"
git -C "$TMP/repo" push -q origin main 2>/dev/null
check "the repo's pre-push gets its arguments and input" 'grep -qx origin "$TMP/push" && grep -q refs/heads/main "$TMP/push"'
hook pre-push "exit 1"
git -C "$TMP/repo" commit -q --allow-empty -m three
check "the repo's pre-push still refuses a push" '! git -C "$TMP/repo" push -q origin main 2>/dev/null'
check "a hook already in the global folder is left alone" 'grep -q "echo mine" "$DEST/pre-rebase"'
git -C "$TMP/repo" config core.hooksPath "$L"
cp "$DEST/pre-commit" "$L/pre-commit"
check "installed as the repo's own hook, it does not call itself" 'git -C "$TMP/repo" commit -q --allow-empty -m four'

git -C "$TMP/repo" config --unset core.hooksPath
rm -f "$L"/pre-*
cp "$HERE/pre-commit-secret-scan" "$DEST/pre-commit"
hook pre-commit "exit 1"
check "behind the secret scan, the repo's pre-commit still refuses" '! git -C "$TMP/repo" commit -q --allow-empty -m five 2>/dev/null'
rm "$L/pre-commit"
check "the secret scan alone lets a clean commit through" 'git -C "$TMP/repo" commit -q --allow-empty -m six'

# A repo hook that calls the scan itself. Each run adds a line; a loop stops at 5.
wrapper() { printf '#!/bin/sh\necho x >> "%s/runs"\n[ "$(wc -l < "%s/runs")" -lt 5 ] || exit 1\n"%s"\n' "$TMP" "$TMP" "$1" > "$L/pre-commit"; chmod +x "$L/pre-commit"; rm -f "$TMP/runs"; }
once() { git -C "$TMP/repo" commit -q --allow-empty -m "$1" 2>/dev/null && [ "$(wc -l < "$TMP/runs")" -eq 1 ]; }
wrapper "$HERE/pre-commit-secret-scan"
check "a repo hook that calls the scan runs once behind the global scan" 'once seven'
ln -sf "$HERE/pre-commit-secret-scan" "$DEST/pre-commit"
wrapper "$HERE/pre-commit-secret-scan"
check "and once when both are the same file" 'once eight'
git -C "$TMP/repo" config core.hooksPath "$L"
wrapper "$HERE/pre-commit-secret-scan"
check "and once with no global scan" 'once nine'
git -C "$TMP/repo" config --unset core.hooksPath
rm "$DEST/pre-commit"; cp "$HERE/run-local-hook" "$DEST/pre-commit"
wrapper "$DEST/pre-commit"
check "a repo hook that calls the pass-through back runs once" 'once ten'

[ "$fails" -eq 0 ] || { echo "$fails failed"; exit 1; }
echo "all passed"
