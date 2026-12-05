#!/usr/bin/env bash
# Regression test for the review trigger in post-commit.
#
#   bash git-hooks/post-commit.test.sh
#
# Builds throwaway repos whose core.hooksPath holds this hook and a stub
# reviewer, commits, and checks whether the hook says it started a review.
# HOOK=<path> runs the same assertions against another copy of the hook.

set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOOK="${HOOK:-$HERE/post-commit}"
TMP="$(mktemp -d)"
  TMP="$(cd "$TMP" && pwd -P)"
trap 'rm -rf "$TMP"' EXIT
export HOME="$TMP/home" XDG_CONFIG_HOME="$TMP/home/config"
mkdir -p "$HOME"
export CLAUDE_REVIEW_ALLOW="$TMP/allow"
printf "%s/*\n" "$TMP" > "$CLAUDE_REVIEW_ALLOW"

HOOKS="$TMP/hooks"
mkdir -p "$HOOKS"
cp "$HOOK" "$HOOKS/post-commit"
# Stub reviewer: the test only checks the trigger, never spends a review. It
# answers --lock the way the real one does (busy while $HOOKS/busy exists) and
# records the lock a started run was handed.
cat > "$HOOKS/claude-review-run.sh" <<'STUB'
#!/bin/sh
here="$(dirname "$0")"
[ "$1" = --allowed ] && exit 0
if [ "$1" = --lock ]; then
  [ -e "$here/busy" ] && exit 1
  mkdir "$2/.git/claude-review.lock" 2>/dev/null || exit 1
  echo "$2/.git/claude-review.lock"
  exit 0
fi
echo "$3" > "$here/launched"
rmdir "$3" 2>/dev/null
exit 0
STUB
chmod +x "$HOOKS/post-commit" "$HOOKS/claude-review-run.sh"

fails=0
pass() { printf 'ok   %s\n' "$1"; }
fail() { printf 'FAIL %s\n' "$1"; fails=$((fails + 1)); }

g() { env -u REVIEW -u CLAUDE_REVIEW_HOOK GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 "$@"; }

new_repo() {
  local r="$TMP/$1"
  g git init -q -b main "$r"
  g git -C "$r" config core.hooksPath "$HOOKS"
  g git -C "$r" config user.name t
  g git -C "$r" config user.email t@example.com
  mkdir -p "$r/rules/deep" "$r/src"
  printf 'paths = rules/*.md, rules/**\n' > "$r/.claude-review.conf"
  # keep.md matters: bash only swallowed a deleted file's match when the glob
  # still matched some other file on disk, as it does in any real rules folder.
  echo a > "$r/rules/a.md"; echo k > "$r/rules/keep.md"
  echo b > "$r/rules/deep/b.md"; echo c > "$r/src/c.txt"
  g git -C "$r" add -A
  g git -C "$r" -c core.hooksPath=/dev/null commit -q -m root
  echo "$r"
}

# commit_reviews <repo> <message>: 0 when the hook started a review.
commit_reviews() {
  local out
  out="$(g git -C "$1" commit -q -m "$2" 2>&1)"
  sleep 1
  rmdir "$(g git -C "$1" rev-parse --git-dir)/claude-review.lock" 2>/dev/null
  printf '%s' "$out" | grep -q 'reviewing'
}

r="$(new_repo edit)"
echo more >> "$r/rules/a.md"; g git -C "$r" add -A
if commit_reviews "$r" "edit watched"; then pass "editing a watched file is reviewed"; else fail "editing a watched file is reviewed"; fi

r="$(new_repo delete)"
g git -C "$r" rm -q rules/a.md
if commit_reviews "$r" "delete watched"; then pass "deleting a watched file is reviewed"; else fail "deleting a watched file is reviewed"; fi

r="$(new_repo delete-deep)"
g git -C "$r" rm -q rules/deep/b.md
if commit_reviews "$r" "delete nested"; then pass "deleting a nested watched file is reviewed"; else fail "deleting a nested watched file is reviewed"; fi

r="$(new_repo unwatched)"
echo more >> "$r/src/c.txt"; g git -C "$r" add -A
if commit_reviews "$r" "small unwatched"; then fail "a small unwatched edit is not reviewed"; else pass "a small unwatched edit is not reviewed"; fi

r="$(new_repo disable)"
printf 'paths = rules/*.md, rules/**\nenabled = false\n' > "$r/.claude-review.conf"
echo more >> "$r/rules/a.md"; g git -C "$r" add -A
if commit_reviews "$r" "disable reviews"; then pass "the commit that disables reviews is reviewed"; else fail "the commit that disables reviews is reviewed"; fi

r="$(new_repo narrow)"
printf 'paths = src/**\n' > "$r/.claude-review.conf"
g git -C "$r" rm -q rules/a.md; g git -C "$r" add -A
if commit_reviews "$r" "narrow paths"; then pass "the commit that narrows paths is reviewed"; else fail "the commit that narrows paths is reviewed"; fi

r="$(new_repo disable-only)"
printf 'paths = rules/*.md, rules/**\nenabled = false\n' > "$r/.claude-review.conf"; g git -C "$r" add -A
if commit_reviews "$r" "only disable"; then pass "a config-only commit that disables reviews is reviewed"; else fail "a config-only commit that disables reviews is reviewed"; fi

r="$(new_repo narrow-only)"
printf 'paths = src/**\n' > "$r/.claude-review.conf"; g git -C "$r" add -A
if commit_reviews "$r" "only narrow"; then pass "a config-only commit that narrows paths is reviewed"; else fail "a config-only commit that narrows paths is reviewed"; fi

r="$(new_repo stays-off)"
printf 'enabled = false\n' > "$r/.claude-review.conf"; g git -C "$r" add -A
g git -C "$r" -c core.hooksPath=/dev/null commit -q -m "disable"
echo more >> "$r/rules/a.md"; g git -C "$r" add -A
if commit_reviews "$r" "after disable"; then fail "a repo already disabled stays unreviewed"; else pass "a repo already disabled stays unreviewed"; fi

# The runner owns the one-review-at-a-time lock; the hook asks it and obeys.
r="$(new_repo busy)"
echo more >> "$r/rules/a.md"; g git -C "$r" add -A
: > "$HOOKS/busy"; rm -f "$HOOKS/launched"
out="$(g git -C "$r" commit -q -m "lands mid-review" 2>&1)"
sleep 1
rm -f "$HOOKS/busy"
if [[ "$out" == *"already running"* ]] && [[ "$out" != *"in background"* ]] && [ ! -e "$HOOKS/launched" ]; then
  pass "a commit that lands while a review runs is skipped, and says so"
else
  fail "a commit that lands while a review runs is skipped, and says so"
fi

r="$(new_repo handed)"
echo more >> "$r/rules/a.md"; g git -C "$r" add -A
rm -f "$HOOKS/launched"
g git -C "$r" commit -q -m "free" >/dev/null 2>&1
sleep 1
if [ "$(cat "$HOOKS/launched" 2>/dev/null)" = "$r/.git/claude-review.lock" ]; then
  pass "the run the hook starts is handed the lock the runner gave it"
else
  fail "the run the hook starts is handed the lock the runner gave it"
fi

# Exercise the real permission check before the hook starts a background job.
cp "$HERE/claude-review-run.sh" "$HOOKS/claude-review-run.sh"
mkdir -p "$TMP/bin"
printf '#!/bin/sh\nprintf called >> "$CLAUDE_TEST_LOG"\necho "VERDICT: PASS"\n' > "$TMP/bin/claude"
chmod +x "$TMP/bin/claude"
export PATH="$TMP/bin:$PATH" CLAUDE_TEST_LOG="$TMP/called"
r="$(new_repo denied)"
g git -C "$r" remote add origin https://github.com/other/repo.git
printf 'github.com/owner/*\n' > "$CLAUDE_REVIEW_ALLOW"
echo changed >> "$r/src/c.txt"; g git -C "$r" add -A
out="$(REVIEW=1 git -C "$r" -c core.hooksPath="$HOOKS" commit -q -m forced 2>&1)"
if [ ! -e "$CLAUDE_TEST_LOG" ] && [[ "$out" == *"$CLAUDE_REVIEW_ALLOW"* ]] && [[ "$out" == *"$r"* ]] && [ "$(printf '%s\n' "$out" | wc -l | tr -d ' ')" = 1 ]; then
  pass "forced disallowed commit succeeds with one message and no review"
else
  fail "forced disallowed commit succeeds with one message and no review"
fi

# A list symlinked out of a dotfiles checkout counts, and a submodule is judged by its remote.
RUN="$HERE/claude-review-run.sh"
dots="$(new_repo dots)"
printf 'github.com/owner/*\n!github.com/owner/client-*\n' > "$dots/allow.txt"
ln -sf "$dots/allow.txt" "$TMP/linked"
export CLAUDE_REVIEW_ALLOW="$TMP/linked"
mine="$(new_repo mine)"; g git -C "$mine" remote add origin git@github.com:owner/mine.git
if "$RUN" --allowed "$mine"; then pass "a list symlinked from a checkout is read"; else fail "a list symlinked from a checkout is read"; fi
g git -C "$mine" -c protocol.file.allow=always submodule add -q "$r" sub
g git -C "$mine/sub" remote set-url origin https://github.com/owner/sub.git
if "$RUN" --allowed "$mine/sub"; then pass "a submodule with an allowed remote runs"; else fail "a submodule with an allowed remote runs"; fi
g git -C "$mine/sub" remote set-url origin https://github.com/owner/client-a.git
if "$RUN" --allowed "$mine/sub"; then fail "a denied submodule stays off"; else pass "a denied submodule stays off"; fi

g git -C "$mine/sub" remote set-url origin https://github.com/owner/sub.git
for deny in "$mine" "$TMP/min*" "$mine/"; do
  printf 'github.com/owner/*\n!%s\n' "$deny" > "$dots/allow.txt"
  if "$RUN" --allowed "$mine/sub" 2>/dev/null; then fail "denied folder covers its submodule ($deny)"; else pass "denied folder covers its submodule"; fi
done

# The hook's review and a run started by hand for the same commit. On
# 2026-12-05 the hand run took no lock: both wrote last-review.md, and it ended
# with VERDICT: PASS followed by VERDICT: INVALID. Real hook, real runner, a
# slow stub in place of the reviewer.
printf '%s/*\n' "$TMP" > "$TMP/allow-all"
export CLAUDE_REVIEW_ALLOW="$TMP/allow-all"
export CLAUDE_TEST_LOG="$TMP/calls" CLAUDE_REVIEW_HISTORY_DIR="$TMP/history"
export CLAUDE_REVIEW_HINTS_DIR="$TMP/no-hints" CLAUDE_REVIEW_POLL=0.2
printf '#!/bin/sh\necho call >> "$CLAUDE_TEST_LOG"\nsleep 2\necho "VERDICT: PASS"\n' > "$TMP/bin/claude"
printf '#!/bin/sh\nexit 0\n' > "$TMP/bin/osascript"
chmod +x "$TMP/bin/claude" "$TMP/bin/osascript"
r="$(new_repo together)"
echo more >> "$r/rules/a.md"; g git -C "$r" add -A
out="$(g git -C "$r" commit -q -m "hook and hand" 2>&1)"
sha="$(g git -C "$r" rev-parse HEAD)"
# In the background with a 20 s limit, so a regression fails instead of hanging.
( g "$HOOKS/claude-review-run.sh" "$r" "$sha" 2>"$TMP/hand.err"; echo $? > "$TMP/hand.rc" ) &
i=0; while [ ! -e "$TMP/hand.rc" ] && [ "$i" -lt 200 ]; do sleep 0.1; i=$((i+1)); done
rc="$(cat "$TMP/hand.rc" 2>/dev/null || echo waited)"
got="$rc/$(wc -l < "$TMP/calls" | tr -d ' ')/$(grep -c '^VERDICT:' "$r/.git/last-review.md")/$(grep -c "^VERDICT: PASS $sha\$" "$r/.git/last-review.md")"
if [[ "$out" == *"in background"* ]] && [ "$got" = "0/1/1/1" ] && [ ! -e "$r/.git/claude-review.lock" ]; then
  pass "the hook's review and a hand run of the same commit leave one verdict"
else
  fail "the hook's review and a hand run of the same commit leave one verdict (got $got)"
fi

[ "$fails" -eq 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
