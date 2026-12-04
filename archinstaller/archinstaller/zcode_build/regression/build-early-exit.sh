#!/usr/bin/env bash
# build.sh section 1b: the build-stamp.txt up-to-date early exit. A real
# build only stamps after full success, so the harness stamps itself after a
# strip-stage failure and then verifies the nightly behavior end to end
# without pnpm: matching stamp -> exit 0 after exactly one fetch; an
# upstream move, a tools-hash change or the desktop-flag flip must rebuild;
# ZCODE_FORCE overrides; ZCODE_SKIP_FETCH resolves from local tags only.
# build.sh always runs from the sandbox copy (the tools-change case edits
# the copy, never tracked files). Synthetic upstream, no network — see
# _lib.sh.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/_lib.sh"
reg_setup

# run 1: no stamp yet — proceeds into the strip stage and dies there
if run_build; then die "run 1 should die in the strip stage, not succeed"; fi
grep -q "checkout v1.0.0 @" "$OUT_LOG" || die "run 1 never reached the checkout"
if grep -q "up to date" "$OUT_LOG"; then die "early exit without a stamp"; fi
ok "no stamp, no early exit"

# run 2: stamp as the real build would have written it — the nightly no-op
write_stamp v1.0.0 0
if ! run_build; then die "matching stamp must exit 0: $(tail -3 "$OUT_LOG")"; fi
grep -qF "up to date (v1.0.0 @" "$OUT_LOG" || die "no up-to-date exit: $(tail -3 "$OUT_LOG")"
ok "matching stamp exits early"

# run 3: ZCODE_FORCE=1 overrides the matching stamp (rebuild path)
if run_build ZCODE_FORCE=1; then die "run 3 should die in the strip stage, not succeed"; fi
if grep -q "up to date" "$OUT_LOG"; then die "ZCODE_FORCE=1 did not override the stamp"; fi
ok "ZCODE_FORCE overrides"

# run 4: an upstream move stales the stamp (new tag -> new commit)
upstream_write file.txt "release two"
upstream_tag v2.0.0
if run_build; then die "run 4 should die in the strip stage, not succeed"; fi
grep -q "checkout v2.0.0 @" "$OUT_LOG" || die "run 4 never reached the new tag"
if grep -q "up to date" "$OUT_LOG"; then die "stale stamp early-exited after an upstream move"; fi
ok "upstream move stales the stamp"

# run 5: a tools change stales the stamp too — the stamp records the tools
# hash, so editing a build tool (the sandbox copy here) must rebuild even
# with a freshly matching stamp
write_stamp v2.0.0 0
echo "# tools edit" >> "$SANDBOX/build.sh"
if run_build; then die "run 5 should die in the strip stage, not succeed"; fi
if grep -q "up to date" "$OUT_LOG"; then die "stamp did not notice the tools change"; fi
ok "tools change stales the stamp"

# run 6: restore the tool file — the early exit must come back (isolates
# run 5's failure to the edit, not to hidden drift)
cp "$BUILD_ROOT/build.sh" "$SANDBOX/build.sh"
if ! run_build; then die "restored tools must match the stamp again: $(tail -3 "$OUT_LOG")"; fi
grep -qF "up to date (v2.0.0 @" "$OUT_LOG" || die "no up-to-date exit after restore"
ok "early exit restored with the tools hash"

# run 7: the desktop flag is stamped too — flipping it must rebuild (the
# stub fpm satisfies the ZCODE_DESKTOP=1 tool gate without the network)
if run_build ZCODE_DESKTOP=1; then die "run 7 should die in the strip stage, not succeed"; fi
if grep -q "up to date" "$OUT_LOG"; then die "stamp ignored the desktop flag"; fi
ok "desktop flag flip stales the stamp"

# run 8: ZCODE_SKIP_FETCH=1 — degraded-network no-op: upstream has moved,
# but src cannot see it; REF resolves from already-fetched local tags and
# the stamp guards correctness (README's documented semantics)
upstream_write file.txt "release three"
upstream_tag v3.0.0
if ! run_build ZCODE_SKIP_FETCH=1; then die "SKIP_FETCH no-op must exit 0: $(tail -3 "$OUT_LOG")"; fi
grep -qF "up to date (v2.0.0 @" "$OUT_LOG" || die "SKIP_FETCH must resolve from local tags"
ok "ZCODE_SKIP_FETCH resolves local tags only"

reg_done
