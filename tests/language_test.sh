#!/usr/bin/env bash
# language_test.sh — regression net for multilingual support.
#
# Ruby's primary language is always English. She additionally reads, tracks and
# speaks Russian, Arabic, French and Spanish. No network needed.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LANG="$REPO/bin/ruby-language.py"
TTS="$REPO/bin/ruby-tts-edge.py"
[[ -x "$LANG" ]] || { echo "missing $LANG" >&2; exit 1; }

fails=0
ok()   { printf '  ok   %-44s %s\n' "$1" "$2"; }
bad()  { printf '  FAIL %-44s %s\n' "$1" "$2"; fails=$((fails + 1)); }
check() { # check <label> <expected> <actual>
    if [[ "$2" == "$3" ]]; then ok "$1" "$3"; else bad "$1" "expected $2 got $3"; fi
}

TMP="$(mktemp -d "${TMPDIR:-/tmp}/ruby-lang-test.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
export XDG_STATE_HOME="$TMP/state"

echo "supported languages:"
out=$(python3 "$LANG" list)
check "primary always english" "en" "$(python3 "$LANG" primary)"
for code in ru ar fr es; do
    if grep -qE "^$code	" <<<"$out"; then ok "language $code listed" ""; else bad "language $code listed" ""; fi
done

echo "language detection:"
check "english"  en "$(python3 "$LANG" detect 'open firefox please')"
check "russian"  ru "$(python3 "$LANG" detect 'Привет, как дела? Поставь музыку.')"
check "arabic"   ar "$(python3 "$LANG" detect 'مرحبا كيف حالك أريد الموسيقى')"
check "french"   fr "$(python3 "$LANG" detect 'Bonjour, comment ça va ? Je veux écouter de la musique.')"
check "spanish"  es "$(python3 "$LANG" detect 'Hola, ¿cómo estás? Quiero escuchar música.')"
check "russian track name" ru "$(python3 "$LANG" detect 'Группа Крови')"
check "arabic track name"  ar "$(python3 "$LANG" detect 'أم كلثوم')"
check "short english command" en "$(python3 "$LANG" detect 'open firefox')"

echo "language tracking:"
python3 "$LANG" note 'Привет, как дела?' >/dev/null
python3 "$LANG" note 'Bonjour, comment ça va ?' >/dev/null
python3 "$LANG" track 'Кино — Группа Крови' >/dev/null
stats=$(python3 "$LANG" stats)
check "primary in stats" en "$(python3 - <<PY
import json,sys
d=json.loads('''$stats''')
print(d["primary"])
PY
)"
check "russian counted" 1 "$(python3 - <<PY
import json
d=json.loads('''$stats''')
print(d["counts"].get("ru",0))
PY
)"
check "track recorded" 1 "$(python3 - <<PY
import json
d=json.loads('''$stats''')
print(len(d["tracks_by_language"].get("ru",[])))
PY
)"

echo "language runs for reading (track-name matching):"
segs=$(python3 "$LANG" segments 'Playing: Кино — Группа Крови.')
check "russian span detected" ru "$(python3 - <<PY
import json
print(json.loads('''$segs''')[-1]["lang"])
PY
)"
segs=$(python3 "$LANG" segments 'Playing: أم كلثوم.')
check "arabic span detected" ar "$(python3 - <<PY
import json
print(json.loads('''$segs''')[-1]["lang"])
PY
)"
segs=$(python3 "$LANG" segments 'Hello there friend.')
check "pure english single run" en "$(python3 - <<PY
import json
d=json.loads('''$segs'''); print(d[0]["lang"]); 
PY
)"

echo "voices:"
check "russian voice"   ru-RU-SvetlanaNeural "$(python3 "$LANG" voice-for ru)"
check "arabic voice"    ar-EG-SalmaNeural    "$(python3 "$LANG" voice-for ar)"
check "french voice"    fr-FR-DeniseNeural   "$(python3 "$LANG" voice-for fr)"
check "spanish voice"   es-ES-ElviraNeural   "$(python3 "$LANG" voice-for es)"
check "track voice"     ru-RU-SvetlanaNeural "$(python3 "$LANG" voice 'Группа Крови')"
check "russian stt"     ru "$(python3 "$LANG" whisper ru)"
check "arabic stt"      ar "$(python3 "$LANG" whisper ar)"

echo "llm instruction keeps english primary:"
prompt=$(python3 "$LANG" prompt)
case "$prompt" in
    *"Reply in English"*) ok "reply in English" "" ;;
    *) bad "reply in English" "$prompt" ;;
esac
case "$prompt" in
    *"Russian"*"Arabic"*"French"*"Spanish"*|*"Russian, Arabic, French and Spanish"*) ok "lists all languages" "" ;;
    *) bad "lists all languages" "$prompt" ;;
esac

echo "multi-voice synthesizer presence:"
[[ -x "$TTS" ]] && ok "ruby-tts-edge.py executable" "" || bad "ruby-tts-edge.py executable" ""

echo
if (( fails )); then echo "language tests: $fails failure(s)"; exit 1; fi
echo "language tests: all passed"
