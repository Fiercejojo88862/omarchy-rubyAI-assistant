#!/usr/bin/env bash
# voiceprint_test.sh — regression net for ruby-voiceprint.py.
#
# Uses synthetic "speakers" (different pitch + formants) instead of real
# recordings, so it is deterministic and contains no biometric data. Covers:
#   * matcher selftest (same speaker clusters, other speaker does not)
#   * enrollment from files
#   * score exit codes: 0 match, 1 no match, 3 no profile
#   * fail-open behaviour with no profile (the wake gate must never lock out)
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VP="$REPO/bin/ruby-voiceprint.py"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/ruby-vp-test.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

fail=0
pass() { printf '  ok   %s\n' "$*"; }
bad()  { printf '  FAIL %s\n' "$*"; fail=$((fail + 1)); }

echo "matcher selftest:"
if python3 "$VP" selftest >"$TMP/selftest.out" 2>&1; then
    pass "$(tail -1 "$TMP/selftest.out")"
else
    bad "selftest"
    sed 's/^/       /' "$TMP/selftest.out"
fi

# --- synthetic clips (two samples of speaker A, one of speaker B) -----------
python3 - "$VP" "$TMP" <<'PY'
import importlib.util, sys
from pathlib import Path

spec = importlib.util.spec_from_file_location("vp", sys.argv[1])
vp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vp)

out = Path(sys.argv[2])
a = [(650, 90), (1100, 120), (2400, 180)]
b = [(420, 80), (1900, 130), (2900, 200)]
for name, f0, formants, seed in (
    ("a1.wav", 118.0, a, 11),
    ("a2.wav", 124.0, a, 12),
    ("b1.wav", 208.0, b, 13),
):
    vp._write_wav(out / name, vp._synthetic_voice(f0, formants, seed))
PY

export XDG_DATA_HOME="$TMP/data"

echo "no profile:"
set +e
out=$(python3 "$VP" score "$TMP/a1.wav" 2>/dev/null); rc=$?
set -e
[[ "$rc" -eq 3 ]] && pass "score exits 3 without a profile" || bad "score rc=$rc (want 3)"

echo "enrollment:"
if python3 "$VP" enroll --from-files "$TMP/a1.wav" "$TMP/a2.wav" >"$TMP/enroll.out" 2>&1; then
    pass "enrolled from 2 files"
else
    bad "enroll failed"
    sed 's/^/       /' "$TMP/enroll.out"
fi
[[ -f "$XDG_DATA_HOME/voice-assistant/voiceprint/profile.json" ]] \
    && pass "profile written" || bad "profile missing"

echo "scoring:"
set +e
python3 "$VP" score "$TMP/a2.wav" >/dev/null 2>&1; same_rc=$?
python3 "$VP" score "$TMP/b1.wav" >/dev/null 2>&1; other_rc=$?
set -e
[[ "$same_rc" -eq 0 ]] && pass "same speaker accepted" || bad "same speaker rc=$same_rc (want 0)"
[[ "$other_rc" -eq 1 ]] && pass "other speaker rejected" || bad "other speaker rc=$other_rc (want 1)"

echo "gate fail-open:"
# The wake script must proceed when the gate is off / unenrolled.
export XDG_DATA_HOME="$TMP/empty"
set +e
python3 "$VP" score "$TMP/a1.wav" >/dev/null 2>&1; empty_rc=$?
set -e
[[ "$empty_rc" -eq 3 ]] && pass "no profile -> gate fails open (rc 3)" || bad "rc=$empty_rc (want 3)"

echo
if (( fail )); then
    echo "voiceprint tests: $fail failure(s)"
    exit 1
fi
echo "voiceprint tests: all passed"
