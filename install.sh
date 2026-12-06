#!/usr/bin/env bash
# Ruby — all-in-one installer for Omarchy / Arch Linux + Hyprland.
#
# Installs system packages, the Python TTS engine, speech models, scripts,
# configs, desktop entries, the Hyprland keybinding, the wake-word autostart
# and the watcher service. Safe to re-run; never overwrites your configs,
# notes or recordings.
#
#   ./install.sh              install / repair everything
#   ./install.sh --doctor     only report what is installed / working
#   ./install.sh --no-deps    skip pacman/pip package installation
#   ./install.sh --no-model   skip the Ollama model download
#   ./install.sh --yes        assume yes for optional downloads
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN="$HOME/.local/bin"
CONF="$HOME/.config/voice-assistant"
MODEL_DIR="$HOME/.local/share/whisper-models"
PIPER_DIR="$HOME/.local/share/piper"
UNIT_DIR="$HOME/.config/systemd/user"
AUTOSTART_DIR="$HOME/.config/autostart"
HYPR_CONF="$HOME/.config/hypr/bindings.lua"

MODE=install
SKIP_DEPS=0
PULL_MODEL=1
ASSUME_YES=0
WHISPER_FILE="${WHISPER_FILE:-ggml-base.en.bin}"
WHISPER_URL="https://huggingface.co/ggerganov/whisper.cpp/resolve/main/$WHISPER_FILE"
PIPER_VOICES=(en_GB-cori-high en_GB-southern_english_female-low en_GB-jenny_dioco-medium)

BEGIN_MARK="-- BEGIN RUBY VOICE (omarchy-siri)"
END_MARK="-- END RUBY VOICE (omarchy-siri)"

for arg in "$@"; do
    case "$arg" in
        --doctor)    MODE=doctor ;;
        --no-deps)   SKIP_DEPS=1 ;;
        --no-model)  PULL_MODEL=0 ;;
        --yes|-y)    ASSUME_YES=1 ;;
        -h|--help)
            sed -n '2,13p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
            exit 0 ;;
        *) echo "unknown option: $arg (try --help)" >&2; exit 2 ;;
    esac
done

if [[ -t 1 ]]; then
    B=$'\033[1;34m'; G=$'\033[1;32m'; Y=$'\033[1;33m'; R=$'\033[1;31m'; Z=$'\033[0m'
else
    B=""; G=""; Y=""; R=""; Z=""
fi
info() { printf '%s==>%s %s\n' "$B" "$Z" "$*"; }
ok()   { printf '%s  ok%s %s\n' "$G" "$Z" "$*"; }
warn() { printf '%s [!]%s %s\n' "$Y" "$Z" "$*"; }
fail() { printf '%s [x]%s %s\n' "$R" "$Z" "$*"; }
die()  { fail "$*"; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }
opencode_path() {
    command -v opencode 2>/dev/null || {
        [[ -x "$HOME/.opencode/bin/opencode" ]] && echo "$HOME/.opencode/bin/opencode"
    } || true
}

# A `piper` on PATH is not enough: Arch's piper 0.8 owns /usr/bin/piper but
# imports the legacy `piper.application` module, which the pip piper-tts
# package replaces. Check that a CLI can actually run before trusting it.
piper_works() {
    local c
    for c in "$HOME/.local/bin/piper" "$(command -v piper 2>/dev/null || true)"; do
        [[ -n "$c" && -x "$c" ]] || continue
        "$c" --help >/dev/null 2>&1 && return 0
    done
    python3 -m piper --help >/dev/null 2>&1
}

# Run a privileged command. In a terminal we use sudo (it can prompt); when the
# installer is launched by an agent/GUI without a TTY we fall back to pkexec.
as_root() {
    if (( EUID == 0 )); then
        "$@"
    elif [[ -t 0 ]] && have sudo; then
        sudo "$@"
    elif have pkexec; then
        # No TTY (agent/GUI launch): GUI polkit agent.
        pkexec "$@"
    else
        die "need elevated rights and neither sudo nor pkexec was found (run as root)"
    fi
}

# Read KEY=VALUE from a config file without echoing secrets elsewhere.
conf_get() {
    local file="$1" key="$2" default="${3:-}"
    [[ -f "$file" ]] || { printf '%s' "$default"; return; }
    local val
    val=$(grep -E "^[[:space:]]*${key}[[:space:]]*=" "$file" 2>/dev/null \
        | tail -1 | cut -d= -f2- | sed 's/#.*//;s/^[[:space:]]*//;s/[[:space:]]*$//') || true
    printf '%s' "${val:-$default}"
}

truthy() {
    case "${1,,}" in 1|true|yes|on) return 0 ;; *) return 1 ;; esac
}

size_of() { stat -c%s "$1" 2>/dev/null || echo 0; }

# Deterministic routing probe: rehearsal mode, no audio, no side effects.
# (The golden-file selftest is environment-specific: it changes with which
# apps are installed, so the installer uses a stable probe instead.)
routing_ok() {
    local out
    out=$(VOICE_REHEARSAL=1 VOICE_DRYRUN=1 VOICE_ECHO=1 \
          "$REPO/bin/local-voice-exec" "what is 2 plus 2" 2>&1 || true)
    grep -q "That's 4" <<<"$out"
}

# ---------------------------------------------------------------- checks -----
check_bin() { have "$1" && ok "$1 ($(command -v "$1"))" || fail "$1 missing"; }
check_file() {
    local path="$1" label="$2" min="${3:-1}"
    if [[ -f "$path" ]] && (( $(size_of "$path") >= min )); then
        ok "$label"
    else
        fail "$label ($path)"
    fi
}

doctor() {
    local bad=0
    info "System packages"
    for t in whisper-cli pw-record pw-play ffmpeg notify-send wl-copy grim \
             paplay canberra-gtk-play piper hyprctl python3; do
        if have "$t"; then ok "$t"; else fail "$t missing"; bad=$((bad+1)); fi
    done
    if piper_works; then ok "piper CLI functional"; else
        fail "piper CLI broken (reinstall: python3 -m pip install --user --break-system-packages --upgrade piper-tts)"
        bad=$((bad+1))
    fi

    info "Models"
    local model="$MODEL_DIR/$WHISPER_FILE"
    check_file "$model" "whisper model $WHISPER_FILE" 10000000 || bad=$((bad+1))
    for v in "${PIPER_VOICES[@]}"; do
        check_file "$PIPER_DIR/$v.onnx" "Piper voice $v" 1000000 || bad=$((bad+1))
    done

    info "Ruby files"
    for f in local-voice local-voice-exec local-voice-tts local-voice-wake ruby-engine ruby-ollama-up ruby-ollama-down ruby-voiceprint.py; do
        if [[ -x "$BIN/$f" ]]; then ok "$BIN/$f"; else fail "$BIN/$f missing"; bad=$((bad+1)); fi
    done
    for f in ruby-language.py ruby-tts-edge.py ruby-dj.py; do
        if [[ -x "$BIN/$f" ]]; then ok "$BIN/$f"; else fail "$BIN/$f missing"; bad=$((bad+1)); fi
    done
    if [[ -f "$HOME/.local/share/voxtype/models/ggml-large-v3-turbo.bin" \
          || -f "$HOME/.local/share/whisper-models/ggml-large-v3-turbo.bin" ]]; then
        ok "multilingual STT model ggml-large-v3-turbo"
    else
        warn "no multilingual whisper model (ggml-large-v3-turbo); Russian/Arabic/French/Spanish reading needs it"
    fi
    if have edge-tts; then ok "edge-tts (online voice)"; else
        warn "edge-tts missing (VOICE_PROFILE presets fall back to Piper)"
    fi
    for f in voice persona wake cloud calendar weather translate watcher integrations; do
        check_file "$CONF/$f.conf" "config $f.conf" || bad=$((bad+1))
    done

    info "Hyprland"
    # Accept either a managed marked block or a hand-added Insert binding.
    _insert_ok=0
    if [[ -f "$HYPR_CONF" ]] && grep -qF -- "$BEGIN_MARK" "$HYPR_CONF"; then
        ok "Insert binding block present"
        _insert_ok=1
    elif [[ -f "$HYPR_CONF" ]] && grep -Eq 'o\.(bind|rebind)\("Insert"' "$HYPR_CONF"; then
        ok "Insert bound manually in $HYPR_CONF (add \"$BEGIN_MARK\" to manage it)"
        _insert_ok=1
    fi
    if (( _insert_ok )); then
        if have hyprctl && hyprctl -j binds 2>/dev/null | grep -q '"key": *"Insert"'; then
            ok "Insert is live in Hyprland"
        else
            warn "Insert is written but not loaded yet (hyprctl reload)"
        fi
    else
        fail "Insert binding missing from $HYPR_CONF"; bad=$((bad+1))
    fi
    if [[ -f "$HOME/.config/autostart/ruby-wake.desktop" ]]; then ok "wake autostart enabled"; fi

    info "Brain"
    local ocbin
    ocbin="$(opencode_path)"
    if [[ -n "$ocbin" ]]; then
        ok "opencode ($ocbin)"
    else
        warn "opencode not installed (cloud API and Ollama still work)"
    fi
    for a in ruby ruby-shell ruby-dev; do
        if [[ -f "$HOME/.config/opencode/agents/$a.md" ]]; then
            ok "OpenCode agent $a"
        else
            warn "OpenCode agent $a not installed"
        fi
    done
    if [[ "$(conf_get "$CONF/cloud.conf" BRAIN_BACKEND cloud)" == "opencode" ]] && [[ -z "$ocbin" ]]; then
        fail "BRAIN_BACKEND=opencode but opencode is missing"; bad=$((bad+1))
    fi

    info "Services"
    if systemctl --user is-enabled ruby-watcher.service >/dev/null 2>&1; then
        ok "ruby-watcher.service enabled ($(systemctl --user is-active ruby-watcher.service 2>/dev/null || true))"
    else
        warn "ruby-watcher.service not enabled"
    fi
    if ! have docker; then
        warn "docker missing (Ruby's local brain is the ephemeral Ollama container)"
    else
        _vp_cache="${RUBY_OLLAMA_CACHE:-$HOME/.cache/ruby-ollama}"
        if [[ -d "$_vp_cache/models/manifests" ]] && find "$_vp_cache/models/manifests" -type f -print -quit 2>/dev/null | grep -q .; then
            ok "ephemeral Ollama cache has models"
        else
            warn "ephemeral Ollama cache empty (start-ruby.sh builds ruby-inkling on first run)"
        fi
        if docker image inspect ollama/ollama:latest >/dev/null 2>&1; then
            ok "ollama/ollama image present"
        else
            warn "ollama/ollama image not pulled"
        fi
    fi
    if [[ -f "${XDG_DATA_HOME:-$HOME/.local/share}/voice-assistant/voiceprint/profile.json" ]]; then
        ok "voiceprint enrolled"
        "$BIN/ruby-voiceprint.py" selftest >/dev/null 2>&1 \
            && ok "voiceprint matcher selftest" \
            || warn "voiceprint matcher selftest failed"
    else
        info "voiceprint not enrolled (optional: ruby-voiceprint.py enroll)"
    fi

    info "Routing self-test"
    _st_out=""
    _st_ok=0
    if _st_out=$("$REPO/bin/local-voice-exec" --selftest 2>&1); then
        if grep -q "selftest: PASS" <<<"$_st_out"; then
            _st_ok=1
        fi
    fi
    if (( _st_ok )); then
        ok "local-voice-exec --selftest"
    else
        fail "local-voice-exec --selftest"; bad=$((bad+1))
        printf '%s\n' "$_st_out" | tail -6
    fi

    if (( bad > 0 )); then
        warn "$bad core check(s) failed"
        return 1
    fi
    ok "all core checks passed"
}

if [[ "$MODE" == doctor ]]; then
    doctor
    exit $?
fi

# --------------------------------------------------------- 1. packages ------
info "Installing system packages"
if ! have pacman; then
    warn "pacman not found — this installer targets Arch/Omarchy; skipping packages"
elif (( SKIP_DEPS )); then
    warn "--no-deps: skipping pacman"
else
    REQUIRED_PKGS=(
        ffmpeg pipewire libnotify libpulse libcanberra
        wl-clipboard grim curl python python-pip
        python-gobject gtk4 libadwaita
    )
    # Only install whisper.cpp when no whisper-cli is present yet — GPU builds
    # (whisper.cpp-cuda-bin / whisper.cpp-opencl) already own /usr/bin/whisper-cli
    # and pacman would refuse the file conflict, aborting the whole transaction.
    have whisper-cli || REQUIRED_PKGS+=(whisper-cpp)
    have ollama || REQUIRED_PKGS+=(ollama)
    MISSING=()
    for p in "${REQUIRED_PKGS[@]}"; do
        pacman -Q "$p" >/dev/null 2>&1 || MISSING+=("$p")
    done
    if (( ${#MISSING[@]} )); then
        info "Installing: ${MISSING[*]}"
        FAILED_PKGS=()
        for p in "${MISSING[@]}"; do
            # One package per transaction: a single conflict/failure must not
            # abort the remaining installs.
            if as_root pacman -S --needed --noconfirm -- "$p"; then
                ok "$p installed"
            else
                warn "$p failed to install (fix and re-run ./install.sh)"
                FAILED_PKGS+=("$p")
            fi
        done
        if (( ${#FAILED_PKGS[@]} )); then
            warn "install incomplete; run: ./install.sh --doctor"
        fi
    else
        ok "system packages already present"
    fi
fi
if have whisper-cli; then
    _wprov=$(pacman -Qo "$(command -v whisper-cli)" 2>/dev/null | awk '{print $(NF-1)}')
    if [[ -n "$_wprov" ]]; then
        ok "whisper-cli provided by $_wprov"
    fi
fi

# Song/Shazam fallback is optional and not required for core voice commands.
have songrec || warn "optional: songrec missing (Shazam song ID fallback)"

# --------------------------------------------------------- 2. Python --------
info "Installing Piper TTS"
if piper_works; then
    ok "piper TTS already usable"
elif (( SKIP_DEPS )); then
    warn "--no-deps: skipping pip"
else
    python3 -m pip install --user --break-system-packages --upgrade piper-tts \
        || die "piper-tts install failed"
    hash -r
    piper_works || warn "no working piper CLI (local-voice-tts will use the pip module; add ~/.local/bin to PATH)"
fi

# Optional: online neural voice (VOICE_ENGINE=edge in voice.conf). Piper remains
# the offline fallback, so this is nice-to-have, never required.
if ! command -v edge-tts >/dev/null 2>&1; then
    if (( ! SKIP_DEPS )); then
        python3 -m pip install --user --break-system-packages --upgrade edge-tts \
            >/dev/null 2>&1 || warn "edge-tts install failed (online voice unavailable; Piper still works)"
    fi
fi

# Optional: Hyprland-native computer use.
if ! python3 -c 'import hypruse' >/dev/null 2>&1; then
    if (( ! SKIP_DEPS )); then
        python3 -m pip install --user --break-system-packages hypruse >/dev/null 2>&1 \
            || warn "hypruse install failed (computer-use actions will be unavailable)"
    fi
fi

# --------------------------------------------------------- 3. models --------
info "Installing speech models"
mkdir -p "$MODEL_DIR"
MODEL_PATH="$MODEL_DIR/$WHISPER_FILE"
if [[ -f "$MODEL_PATH" ]] && (( $(size_of "$MODEL_PATH") > 10000000 )); then
    ok "whisper model present ($WHISPER_FILE)"
else
    info "Downloading $WHISPER_FILE (~150MB)..."
    curl -fL --retry 3 --connect-timeout 20 -o "$MODEL_PATH.part" "$WHISPER_URL" \
        || die "could not download $WHISPER_URL"
    mv -f "$MODEL_PATH.part" "$MODEL_PATH"
    ok "whisper model downloaded"
fi

mkdir -p "$PIPER_DIR"
for v in "${PIPER_VOICES[@]}"; do
    if [[ -f "$PIPER_DIR/$v.onnx" ]]; then
        ok "Piper voice $v present"
        continue
    fi
    info "Downloading Piper voice $v..."
    python3 -m piper.download_voices "$v" --download-dir "$PIPER_DIR" \
        || warn "could not download Piper voice $v"
done

# --------------------------------------------------------- 4. scripts -------
info "Linking scripts into $BIN"
mkdir -p "$BIN"
for src in "$REPO"/bin/*; do
    [[ -f "$src" ]] || continue
    chmod +x "$src" 2>/dev/null || true
    ln -sf "$src" "$BIN/$(basename "$src")"
done
ok "scripts linked"

# Install the watcher unit even when it is not started yet.
mkdir -p "$UNIT_DIR"
cp -f "$REPO/systemd/user/ruby-watcher.service" "$UNIT_DIR/ruby-watcher.service"

# --------------------------------------------------------- 5. configs -------
info "Installing config templates in $CONF"
mkdir -p "$CONF"
for f in calendar persona weather translate cloud voice wake watcher integrations; do
    if [[ -f "$CONF/$f.conf" ]]; then
        ok "$f.conf kept"
    else
        cp "$REPO/config/$f.conf.example" "$CONF/$f.conf"
        ok "$f.conf created"
    fi
done
chmod 600 "$CONF"/*.conf 2>/dev/null || true

# --------------------------------------------------------- 6. desktop -------
info "Installing desktop entries and icons"
APP_DIR="$HOME/.local/share/applications"
mkdir -p "$APP_DIR"
cat > "$APP_DIR/apple-calendar.desktop" <<EOF
[Desktop Entry]
Name=Apple Calendar
Comment=Local viewer for iCloud home and work calendars
Exec=$BIN/apple-calendar
Icon=x-office-calendar
Terminal=false
Type=Application
Categories=Office;Calendar;
StartupNotify=true
EOF
cat > "$APP_DIR/ruby-chat.desktop" <<EOF
[Desktop Entry]
Name=Ruby Chat
Comment=Text and chat with Ruby — she remembers you across sessions
Exec=$BIN/ruby-chat
Icon=ruby-engine
Terminal=false
Type=Application
Categories=Network;Chat;
Keywords=ruby;chat;ai;assistant;omarchy;memory;relationship;
StartupNotify=true
EOF
cat > "$APP_DIR/ruby-engine.desktop" <<EOF
[Desktop Entry]
Name=Ruby Engine
Comment=Customize Ruby — voice, personality, cloud brain, and more on Omarchy
Exec=$BIN/ruby-engine
Icon=ruby-engine
Terminal=false
Type=Application
Categories=Settings;
Keywords=ruby;voice;assistant;omarchy;siri;tts;ai;personality;
StartupNotify=true
EOF
for sz in 512 256 128 64; do
    src="$REPO/icons/hicolor/${sz}x${sz}/apps/ruby-engine.png"
    dst="$HOME/.local/share/icons/hicolor/${sz}x${sz}/apps"
    if [[ -f "$src" ]]; then
        mkdir -p "$dst"
        cp -f "$src" "$dst/"
    fi
done
have gtk-update-icon-cache && gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
have update-desktop-database && update-desktop-database "$APP_DIR" 2>/dev/null || true
ok "desktop entries installed"

# --------------------------------------------------- 7. OpenCode agent -------
info "Installing OpenCode agent and skills"
OC_DIR="$HOME/.config/opencode"
if [[ -d "$REPO/integrations/opencode" ]]; then
    mkdir -p "$OC_DIR/agents" "$OC_DIR/skills"
    for src in "$REPO"/integrations/opencode/agents/*.md; do
        [[ -f "$src" ]] || continue
        name="$(basename "$src")"
        dst="$OC_DIR/agents/$name"
        if [[ -f "$dst" ]] && ! cmp -s "$src" "$dst"; then
            cp -f "$dst" "$dst.bak.$(date +%s)"
        fi
        cp -f "$src" "$dst"
    done
    for src in "$REPO"/integrations/opencode/skills/*/; do
        [[ -d "$src" ]] || continue
        name="$(basename "$src")"
        dst="$OC_DIR/skills/$name"
        mkdir -p "$dst"
        if [[ -f "$dst/SKILL.md" ]] && ! cmp -s "$src/SKILL.md" "$dst/SKILL.md"; then
            cp -f "$dst/SKILL.md" "$dst/SKILL.md.bak.$(date +%s)"
        fi
        cp -f "$src/SKILL.md" "$dst/SKILL.md"
    done
    ok "agents ruby and ruby-dev, plus desktop/vision/memory skills"
else
    warn "integrations/opencode missing; skipping agent assets"
fi
if [[ -n "$(opencode_path)" ]]; then
    ok "opencode found"
else
    warn "opencode not installed — install it to use the OpenCode brain (cloud API still works)"
fi

# --------------------------------------------------------- 8. keybinding ----
info "Installing Hyprland keybinding"
INSERT_LINE='o.bind("Insert", "Ruby: talk / send", "local-voice toggle")'
PANIC_LINE='o.bind("SUPER + ALT + BackSpace", "Panic: stop computer-use", "pkill -f hypruse")'
_ins_missing=0
_panic_missing=0
if [[ ! -f "$HYPR_CONF" ]]; then
    warn "no $HYPR_CONF (not an Omarchy/Hyprland Lua config?)"
    warn "add manually: $INSERT_LINE"
elif ! grep -qF -- "$BEGIN_MARK" "$HYPR_CONF"; then
    if grep -Eq 'o\.(bind|rebind)\("Insert"' "$HYPR_CONF"; then
        warn "Insert already bound manually; leaving it untouched"
    else
        _ins_missing=1
    fi
    if ! grep -qF -- "$PANIC_LINE" "$HYPR_CONF"; then
        _panic_missing=1
    fi
fi
if (( _ins_missing || _panic_missing )); then
    cp "$HYPR_CONF" "$HYPR_CONF.bak.$(date +%s)"
    {
        printf '\n%s\n' "-- BEGIN RUBY VOICE (omarchy-siri)"
        printf '%s\n' '-- Push-to-talk (toggle): press INS to record, press again to send.'
        if (( ! _ins_missing )); then
            printf '%s\n' "$INSERT_LINE"
        fi
        printf '%s\n' '-- Computer-use panic key: kills any in-flight hypruse click/type/scroll.'
        if (( ! _panic_missing )); then
            printf '%s\n' "$PANIC_LINE"
        fi
        printf '%s\n' "-- END RUBY VOICE (omarchy-siri)"
    } >> "$HYPR_CONF"
    ok "Ruby binding block added (backup: $HYPR_CONF.bak.*)"
elif [[ -f "$HYPR_CONF" ]] && grep -qF -- "-- BEGIN RUBY VOICE (omarchy-siri)" "$HYPR_CONF"; then
    ok "Ruby binding block already present"
fi

if have hyprctl && [[ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]]; then
    hyprctl reload >/dev/null 2>&1 || true
    errors=$(hyprctl configerrors 2>/dev/null || true)
    if [[ -n "${errors//[[:space:]]/}" ]]; then
        fail "Hyprland config errors:"
        printf '%s\n' "$errors"
    else
        ok "Hyprland reloaded with no config errors"
    fi
else
    warn "Hyprland not running in this session; binding applies on next login/start"
fi

# --------------------------------------------------- 9. wake autostart ------
if truthy "$(conf_get "$CONF/wake.conf" WAKE_AUTOSTART 0)"; then
    info "Enabling wake-word autostart"
    mkdir -p "$AUTOSTART_DIR"
    cat > "$AUTOSTART_DIR/ruby-wake.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Ruby Wake Word
Comment=Start Ruby wake-word listener (Hey Ruby)
Exec=$BIN/local-voice-wake start
X-GNOME-Autostart-enabled=true
EOF
    ok "wake-word listener will start on login"
else
    ok "wake-word autostart off (enable it in Ruby Engine or wake.conf)"
fi

# -------------------------------------------------- 10. watcher service -----
info "Installing watcher service"
if have systemctl && systemctl --user show-environment >/dev/null 2>&1; then
    systemctl --user daemon-reload
    systemctl --user enable ruby-watcher.service >/dev/null 2>&1 \
        || warn "could not enable ruby-watcher.service"
    if truthy "$(conf_get "$CONF/watcher.conf" WATCHER_ENABLED 0)"; then
        systemctl --user restart ruby-watcher.service >/dev/null 2>&1 \
            && ok "ruby-watcher.service running" \
            || warn "could not start ruby-watcher.service"
    else
        ok "ruby-watcher.service enabled (proactive alerts off until WATCHER_ENABLED=1)"
    fi
else
    warn "no user systemd session; start ruby_watcher.py yourself if you want alerts"
fi

# --------------------------------------------------------- 11. LLM ----------
# Ruby runs its brain in an ephemeral docker container (see ruby-ollama-up); a
# host ollama is optional. Only pull models a host server can actually serve —
# `ruby-inkling` is built inside the container from ruby-inkling.Modelfile.
if have ollama; then
    info "Checking the local LLM"
    OLLAMA_MODEL=$(conf_get "$CONF/voice.conf" OLLAMA_MODEL ruby-inkling)
    ROUTER_MODEL=$(conf_get "$CONF/voice.conf" ROUTER_MODEL qwen2.5:1.5b)
    _host_models="$(ollama list 2>/dev/null | awk 'NR>1 {print $1}')" || _host_models=""
    if ! ollama list >/dev/null 2>&1; then
        warn "host ollama not running — the ephemeral docker backend does not need it"
    fi
    for _m in "$OLLAMA_MODEL" "$ROUTER_MODEL"; do
        [[ -n "$_m" ]] || continue
        if [[ "$_m" == "ruby-inkling" ]]; then
            info "ruby-inkling is built by start-ruby.sh in the ephemeral container; no host pull"
            continue
        fi
        if grep -qx "$_m" <<<"$_host_models"; then
            ok "Ollama model $_m ready"
        elif (( ! PULL_MODEL )); then
            warn "--no-model: skipping pull of $_m"
        elif (( ASSUME_YES )) || [[ ! -t 0 ]]; then
            if ollama pull "$_m" >/dev/null 2>&1; then
                ok "Ollama model $_m ready"
            else
                warn "pull of $_m failed; ruby-ollama-up retries on demand"
            fi
        else
            info "optional model $_m skipped (ruby-ollama-up fetches it on demand)"
        fi
    done

else
    warn "host ollama missing: Ruby's ephemeral docker backend still works via ruby-ollama-up"
fi

# --------------------------------------------------------- 12. verify -------
info "Verifying installation"
SELFTEST_FAILED=0
ST_OUT=""
if ST_OUT=$("$BIN/local-voice-exec" --selftest 2>&1); then
    if ! grep -q "selftest: PASS" <<<"$ST_OUT"; then
        fail "routing self-test did not pass"
        printf '%s\n' "$ST_OUT" | tail -8
        SELFTEST_FAILED=1
    else
        ok "routing self-test passed"
    fi
else
    fail "routing self-test failed (run: $BIN/local-voice-exec --selftest)"
    printf '%s\n' "$ST_OUT"
    SELFTEST_FAILED=1
fi
have whisper-cli || { fail "whisper-cli still missing"; SELFTEST_FAILED=1; }
piper_works      || { fail "no working piper CLI"; SELFTEST_FAILED=1; }

echo
if (( SELFTEST_FAILED )); then
    fail "Install finished with problems. Run: ./install.sh --doctor"
    exit 1
fi
ok "Ruby is installed."
echo
echo "  Press Insert to talk, press it again to send."
echo "  Say \"Hey Ruby\" after enabling the wake listener in Ruby Engine."
echo "  Pick the OpenCode agent as Ruby's brain in Ruby Engine → Cloud Brain."
echo "  Diagnose any time with: ./install.sh --doctor"
