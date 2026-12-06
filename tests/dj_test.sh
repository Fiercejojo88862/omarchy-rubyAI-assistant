#!/usr/bin/env bash
# dj_test.sh — regression net for ruby-dj.py (DJ voice = separate llama3.2:3b brain).
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DJ="$REPO/bin/ruby-dj.py"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/ruby-dj-test.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
export XDG_STATE_HOME="$TMP/state" HOME="$TMP/home"
mkdir -p "$TMP/home"

fails=0
ok() { printf '  ok   %s\n' "$*"; }
bad() { printf '  FAIL %s\n' "$*"; fails=$((fails+1)); }

[[ -x "$DJ" ]] || { echo "missing $DJ" >&2; exit 1; }

# model resolution: RUBY_DJ_MODEL > voice.conf > llama3.2:3b; NOT OLLAMA_MODEL
m=$(python3 "$DJ" model)
[[ "$m" == "llama3.2:3b" ]] && ok "default DJ model llama3.2:3b" || bad "default DJ model: $m"

mkdir -p "$TMP/home/.config/voice-assistant"
printf 'OLLAMA_MODEL=ruby-inkling\nRUBY_OLLAMA_BASE_URL=http://127.0.0.1:11435\n' > "$TMP/home/.config/voice-assistant/voice.conf"
m=$(python3 "$DJ" model)
[[ "$m" == "llama3.2:3b" ]] && ok "OLLAMA_MODEL does not hijack DJ" || bad "OLLAMA_MODEL hijacked DJ: $m"

printf 'RUBY_DJ_MODEL=my-dj-model\n' >> "$TMP/home/.config/voice-assistant/voice.conf"
m=$(python3 "$DJ" model)
[[ "$m" == "my-dj-model" ]] && ok "RUBY_DJ_MODEL override" || bad "RUBY_DJ_MODEL override: $m"

m=$(RUBY_DJ_MODEL=env-dj python3 "$DJ" model)
[[ "$m" == "env-dj" ]] && ok "RUBY_DJ_MODEL env override" || bad "env override: $m"

# mode on/off
python3 "$DJ" on >/dev/null
python3 "$DJ" status | grep -q '"dj_mode": true' && ok "dj mode on" || bad "dj mode on"
python3 "$DJ" off >/dev/null
python3 "$DJ" status | grep -q '"dj_mode": false' && ok "dj mode off" || bad "dj mode off"

# verbatim track scrubbing helper
scrub=$(python3 - "$DJ" <<'PY'
import importlib.util, sys
spec=importlib.util.spec_from_file_location("dj", sys.argv[1]); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
print(m.scrub_name("Get ready for Кино — Группа Крови, folks!", "Кино — Группа Крови"))
PY
)
case "$scrub" in *Кино*|*Крови*) bad "known track name removed from model text: $scrub";; *) ok "known track name removed; verbatim added by caller";; esac

echo
if (( fails )); then echo "dj tests: $fails failure(s)"; exit 1; fi
echo "dj tests: all passed"
