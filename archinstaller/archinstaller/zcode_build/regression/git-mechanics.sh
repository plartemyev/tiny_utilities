#!/usr/bin/env bash
# build.sh git mechanics (section 1 checkout): persistent shallow clone of a
# SYNTHETIC file:// upstream, incremental fetch picking up a new tag without
# re-cloning, forced detach + clean over a dirty worktree, --prune-tags
# re-releases, the explicit ZCODE_REF pin and the ZCODE_SHALLOW=0 full clone.
# Never touches the network or the real repository. A run that gets past the
# git stage dies in strip-telemetry.sh by design — see _lib.sh.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/_lib.sh"
reg_setup

SRC=$SANDBOX/cache/src

# first run: fresh shallow clone at the latest tag
if run_build; then die "run 1 should die in the strip stage, not succeed"; fi
grep -q "checkout v1.0.0 @" "$OUT_LOG" || die "no checkout line for v1.0.0: $(tail -3 "$OUT_LOG")"
check "clone landed in the persistent cache" test -d "$SRC/.git"
check "clone is shallow" test -f "$SRC/.git/shallow"
check "HEAD is the tagged commit" test "$(git -C "$SRC" rev-parse HEAD)" = "$(upstream_commit v1.0.0)"
check_fails "HEAD is detached" git -C "$SRC" symbolic-ref -q HEAD
check "worktree clean after checkout" test -z "$(git -C "$SRC" status --porcelain)"

# second run: upstream moves — the checkout must be REUSED (no re-clone) and
# the fetch must bring the new tag in still-shallow form; the forced
# detach + clean must wipe a dirty worktree
upstream_write file.txt "release two"
upstream_tag v2.0.0
touch "$SRC/.git/regression-marker"   # a re-clone would lose it
echo dirty > "$SRC/file.txt"          # tracked modification
echo junk > "$SRC/untracked.txt"      # untracked file
if run_build; then die "run 2 should die in the strip stage, not succeed"; fi
grep -q "checkout v2.0.0 @" "$OUT_LOG" || die "fetch did not pick up the new tag"
check "no re-clone (marker survived)" test -f "$SRC/.git/regression-marker"
check "still shallow after incremental fetch" test -f "$SRC/.git/shallow"
check "new commit shallow-grafted" grep -q "$(upstream_commit v2.0.0)" "$SRC/.git/shallow"
check "dirty worktree wiped" test -z "$(git -C "$SRC" status --porcelain)"
check "tracked file restored" grep -q "release two" "$SRC/file.txt"
check "untracked file cleaned" test ! -e "$SRC/untracked.txt"

# third run: re-release — upstream deletes v2.0.0 and ships v2.0.1, so
# --prune --prune-tags must drop the stale local tag and resolution must
# move to the new one
upstream_del_tag v2.0.0
upstream_write file.txt "re-release"
upstream_tag v2.0.1
if run_build; then die "run 3 should die in the strip stage, not succeed"; fi
grep -q "checkout v2.0.1 @" "$OUT_LOG" || die "pruned tag still won resolution"
check "stale tag pruned locally" test -z "$(git -C "$SRC" tag -l v2.0.0)"

# fourth run: explicit ZCODE_REF pin bypasses tag resolution (FETCH_HEAD)
if run_build ZCODE_REF=v1.0.0; then die "run 4 should die in the strip stage, not succeed"; fi
grep -q "checkout v1.0.0 @" "$OUT_LOG" || die "ZCODE_REF pin not honored"
check "HEAD at the pinned tag" test "$(git -C "$SRC" rev-parse HEAD)" = "$(upstream_commit v1.0.0)"

# fifth run: ZCODE_SHALLOW=0 — a fresh cache clones full history
if run_build ZCODE_CACHE="$SANDBOX/cache-full" ZCODE_SHALLOW=0; then
    die "run 5 should die in the strip stage, not succeed"
fi
grep -q "checkout v2.0.1 @" "$OUT_LOG" || die "full clone missed the latest tag"
check "full clone is not shallow" test ! -e "$SANDBOX/cache-full/src/.git/shallow"

reg_done
