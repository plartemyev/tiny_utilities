#!/usr/bin/env bash
# Shared harness for the zcode_build regression scripts (git-mechanics.sh,
# build-early-exit.sh). Proving build.sh's checkout/stamp mechanics needs two
# things a real run must never touch: a SYNTHETIC upstream (file://, so the
# shallow protocol actually engages — plain local paths ignore --depth) and a
# SANDBOX COPY of build.sh + the stamp's tools-hash files (so the tools-change
# case can edit a build.sh without touching tracked files). Both live in a
# scratch dir wiped on exit (zcode_build/tmp/ — test SCRATCH, not a test
# dependency: every run rebuilds everything from the tracked tree, per the
# AGENTS.md rule against untracked test dependencies).
#
# Expected failure shape: a run that gets PAST the git/stamp stage dies in
# strip-telemetry.sh (the synthetic source has no strip anchors) — rc!=0 with
# a "checkout ..." line is the success signal here; rc=0 + "up to date" is
# only reachable through the stamp early-exit.

REG_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUILD_ROOT="$(cd "$REG_DIR/.." && pwd)"

# build.sh section 1b's stamp tools-hash list, verbatim order. Keep in sync
# with build.sh: drift makes the sandbox cat fail and every run dies loudly.
TOOLS_FILES=(build.sh strip-telemetry.sh strip_telemetry.py
             patch_standalone_web.py patch_coding_plan_auth.py
             verify-stripped.sh packaging/zcode/PKGBUILD packaging/zcode-wrapper
             packaging/zcode-desktop/PKGBUILD packaging/zcode-desktop/zcode-desktop.install)

PASS=0
SANDBOX="" UPSTREAM="" OUT="" OUT_LOG="" SCRATCH=""

ok()          { echo "ok: $*"; PASS=$((PASS + 1)); }
die()         { echo "FAIL: $*" >&2; exit 1; }
check()       { local desc=$1; shift; "$@" && ok "$desc" || die "$desc"; }
check_fails() { local desc=$1; shift; "$@" && die "$desc: expected failure" || ok "$desc"; }

reg_setup() {
    mkdir -p "$BUILD_ROOT/tmp"
    rm -rf "$BUILD_ROOT/tmp"/regress.* 2>/dev/null || true
    SCRATCH="$(mktemp -d "$BUILD_ROOT/tmp/regress.XXXXXX")"
    trap 'rm -rf "$SCRATCH"' EXIT
    SANDBOX="$SCRATCH/sandbox"
    for rel in "${TOOLS_FILES[@]}"; do
        mkdir -p "$SANDBOX/$(dirname "$rel")"
        cp "$BUILD_ROOT/$rel" "$SANDBOX/$rel"
    done
    # stub fpm: build.sh only `command -v`-checks it (before the desktop
    # packaging, which strip-fail never reaches); without the stub a
    # ZCODE_DESKTOP=1 run would `gem install fpm` from the network
    mkdir -p "$SCRATCH/bin"
    printf '#!/bin/sh\nexit 0\n' > "$SCRATCH/bin/fpm"
    chmod 755 "$SCRATCH/bin/fpm"
    UPSTREAM="$SCRATCH/upstream"
    git init -q -b main "$UPSTREAM"
    upstream_write file.txt "release one"
    upstream_tag v1.0.0
}

upstream_write() {  # upstream_write <file> <content-line>
    printf '%s\n' "$2" > "$UPSTREAM/$1"
    git -C "$UPSTREAM" add "$1"
    git -C "$UPSTREAM" -c user.name=regression -c user.email=regression@invalid \
        commit -qm "synthetic: $1"
}
upstream_tag()         { git -C "$UPSTREAM" tag "$1"; }
upstream_del_tag()     { git -C "$UPSTREAM" tag -d "$1"; }
upstream_commit()      { git -C "$UPSTREAM" rev-parse "$1^{commit}"; }
upstream_commit_short(){ git -C "$UPSTREAM" rev-parse --short=12 "$1^{commit}"; }

run_build() {  # run_build [KEY=VALUE ...] — run the SANDBOX build.sh; rc is caller's to check
    OUT="$SANDBOX/out"
    OUT_LOG="$SANDBOX/last-run.log"
    # -u neutralizes stray ZCODE_* exports from the invoking shell
    env -u ZCODE_REF -u ZCODE_DESKTOP -u ZCODE_ELECTRON_MIRROR \
        -u ZCODE_WEB_LOCAL_PROJECTS -u ZCODE_AUTH_FALLBACK \
        -u ZCODE_SKIP_FETCH -u ZCODE_CACHE -u ZCODE_WORK -u ZCODE_OUT \
        -u ZCODE_FORCE -u ZCODE_SHALLOW -u ZCODE_UPSTREAM_URL \
        PATH="$SCRATCH/bin:$PATH" \
        ZCODE_UPSTREAM_URL="file://$UPSTREAM" \
        ZCODE_CACHE="$SANDBOX/cache" ZCODE_WORK="$SANDBOX/work" \
        ZCODE_OUT="$OUT" ZCODE_DESKTOP=0 \
        "$@" bash "$SANDBOX/build.sh" >"$OUT_LOG" 2>&1
}

tools_sha() {  # the stamp's tools hash over the SANDBOX copies (build.sh section 1b order)
    (cd "$SANDBOX" && cat build.sh strip-telemetry.sh strip_telemetry.py \
        patch_standalone_web.py patch_coding_plan_auth.py verify-stripped.sh \
        packaging/zcode/PKGBUILD packaging/zcode-wrapper \
        packaging/zcode-desktop/PKGBUILD \
        packaging/zcode-desktop/zcode-desktop.install | sha256sum | cut -d' ' -f1)
}

write_stamp() {  # write_stamp <ref> <desktop-flag> — the stamp build.sh section 9 writes
    printf '0.0.0 1 %s %s %s %s %s\n' "$(upstream_commit_short "$1")" \
        "$(date -u +%FT%TZ)" "$(tools_sha)" "$2" "$1" > "$OUT/build-stamp.txt"
}

reg_done() { echo "ALL OK ($PASS checks)"; }
