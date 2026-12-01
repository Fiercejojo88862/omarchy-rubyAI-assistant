#!/usr/bin/env bash
# Wake-gate regression tests for bin/local-voice-wake.
#
# Guards the false-positive fix: the wake phrase must START the utterance, a bare
# name needs a command cue, and whisper prompt fragments must never be executed.
#
# Usage: bash tests/wake_gate_test.sh
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$REPO/bin/local-voice-wake"
[[ -f "$SRC" ]] || { echo "missing $SRC" >&2; exit 1; }

# Load the script's functions and config without running the CLI dispatcher.
TMP=$(mktemp)
trap 'rm -f "$TMP"' EXIT
sed '/^case "${1:-}" in/,$d' "$SRC" > "$TMP"
# shellcheck disable=SC1090
source "$TMP"

fails=0
check() { # check <label> <expected> <actual>
    if [[ "$2" == "$3" ]]; then
        printf '  ok   %-34s %s\n' "$1" "$3"
    else
        printf '  FAIL %-34s expected %s, got %s\n' "$1" "$2" "$3"
        fails=$((fails + 1))
    fi
}

wake() { if wake_detected "$1"; then echo yes; else echo no; fi; }
frag() { if is_prompt_fragment "$1"; then echo fragment; else echo command; fi; }

echo "wake phrase must be at the start:"
check "hey ruby"                yes "$(wake 'hey ruby')"
check "ruby"                    yes "$(wake 'ruby')"
check "hey ruby open firefox"   yes "$(wake 'hey ruby open firefox')"
check "ruby open firefox"       yes "$(wake 'ruby open firefox')"
check "ruby what time is it"    yes "$(wake 'ruby what time is it')"
check "um hey ruby"             yes "$(wake 'um hey ruby')"
check "hi ruby"                 yes "$(wake 'hi ruby')"
check "ok ruby launch terminal" yes "$(wake 'ok ruby launch terminal')"
check "ruby red dress"           no "$(wake 'ruby red dress')"
check "ruby tuesday"             no "$(wake 'ruby tuesday')"
check "please open ruby red"     no "$(wake 'please open ruby red')"
check "i said ruby"              no "$(wake 'i said ruby')"
check "you"                      no "$(wake 'you')"
check "empty"                    no "$(wake '')"
check "launch open"              no "$(wake 'launch open')"

echo "prompt fragments are never executed:"
check "launch open"                    fragment "$(frag 'launch open')"
check "open close launch"              fragment "$(frag 'open close launch')"
check "of search weather calendar"     fragment "$(frag 'of search weather calendar')"
check "search weather calendar timer"  fragment "$(frag 'search weather calendar timer')"
check "open firefox"                   command  "$(frag 'open firefox')"
check "close spotify"                  command  "$(frag 'close spotify')"
check "search for flights"             command  "$(frag 'search for flights')"

echo "audio energy gate:"
check "silence rms"          0 "$(chunk_rms /dev/null)"
quiet=$(awk -v r=350 -v m="$WAKE_MIN_RMS" 'BEGIN{print (r < m) ? "skip" : "pass"}')
loud=$(awk -v r=3900 -v m="$WAKE_MIN_RMS" 'BEGIN{print (r < m) ? "skip" : "pass"}')
check "room tone (350) is"  skip "$quiet"
check "speech (3900) is"    pass "$loud"

echo "wake phrase is stripped from the command:"
check "repeated name alone"  "" "$(extract_command "$(normalize 'Hey Ruby')" 'Hey Ruby')"
check "hey ruby + command"   "open firefox" "$(extract_command "$(normalize 'Hey Ruby open firefox')" 'Hey Ruby open firefox')"
check "plain command"        "set a timer for 10 minutes" "$(extract_command "$(normalize 'set a timer for 10 minutes')" 'set a timer for 10 minutes')"

if (( fails > 0 )); then
    echo
    echo "$fails wake-gate check(s) failed"
    exit 1
fi
echo
echo "all wake-gate checks passed"
