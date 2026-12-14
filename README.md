# Ruby — Siri of Omarchy

<p align="center">
  <img src="assets/ruby-assistant.png" alt="Ruby, voice assistant for Omarchy" width="320" />
</p>

**Ruby** is a local-first voice assistant for Hyprland on Omarchy/Arch.  
Press **Insert** to talk (push-to-talk), or say **“Hey Ruby”** for hands-free wake-word mode. Ruby transcribes locally, routes commands through fast deterministic skills and/or an LLM (with native tool-calling), and acts on your desktop — then confirms with notifications and spoken replies.

> Topics: `hyprland` `voice-assistant` `offline` `whisper` `ollama` `piper` `arch-linux` `omarchy`

## Features

### Voice & interaction
- **Push-to-talk (PTT):** `Insert` toggle to record/send (`local-voice`).
- **Wake word:** optional “Hey Ruby” listener (`local-voice-wake`) with configurable phrases/timing, wake acknowledgment sound, and ~300ms listen gate after wake.
  Every chunk must clear four gates before Ruby reacts: **audio energy** (`WAKE_MIN_RMS`), a **wake phrase anchored to the start** of the utterance, **whisper token confidence** (`WAKE_MIN_CONF`), and a **cooldown** — and nothing is listened to while she is speaking (`WAKE_SKIP_DURING_TTS`), so she can no longer trigger on her own voice, music, or room noise. The wake pass runs with **no ASR prompt** (whisper echoes prompts on non-speech audio, which used to fire her with “open close launch search…”). Inspect any recording with `local-voice-wake test <file.wav>`; accepted hits and near misses are logged to `$XDG_RUNTIME_DIR/voice-assistant/wake.log`.
- **Voice presets (online, English only):** `VOICE_PROFILE` in `voice.conf` picks `teen` (default — Emma, about sixteen), `bright` (Emma, adult), `cute` (Ana), `cute-gb` (Maisie) or `warm` (Ava); `local-voice-tts --list` shows them and Ruby Engine has a preset picker plus Preview. Japanese-only voices (`ja-JP-*`) are excluded on purpose — they have no English phonemes and read English as Japanese gibberish no matter how much pitch/rate you add.
- **Local speech pipeline:** Whisper (`whisper-cli`) for STT and Piper for offline TTS (customizable voice/timing in `voice.conf` / Ruby Engine).
- **Websites open without the brain:** "open bing.com", "go to github.com", "open google", or a bare "reddit.com" go straight to the browser (~100 ms, works with the LLM down). Spoken "dot" becomes a dot, bare domains and IPs work, and the running browser is reused — resolved from its actual process, so a `firefox-nightly` session gets the tab instead of a different `firefox` profile. Well-known names (`google`, `github`, `wikipedia`, `gmail`, `maps` → OpenStreetMap, …) are in `SITE_ALIASES`; a real app of the same name still wins ("open spotify" launches the app).

### Ruby Chat app (`bin/ruby-chat`, separate from Ruby Engine)

- **Not the settings app.** `ruby-chat` is a **text + chat app** for talking with Ruby and **building a relationship**; `ruby-engine` is the separate settings app. Launcher `Ruby Chat`, or `ruby-chat`. `ruby-chat --cli` (text REPL, no display), `ruby-chat --say "…"`. GTK4/Adwaita, falls back to CLI. `applications/ruby-chat.desktop` installed.
- **Remembers stuff.** Long-term memory = `ruby_memory` SQLite `~/.local/share/voice-assistant/memory.db`, shared with voice Ruby. `ruby-chat` auto-extracts **durable facts about you** (name, age, role, likes, plans…) and saves them; memory + relationship are injected into context. Explicit `/remember <fact>`, `/forget`-safe, `/memory`. Nothing cloud; no invention.
- **Relationship.** `~/.local/state/voice-assistant/relationship.json`: name, first/last chat, turn count, notes, topics, favorites. `/name <n>`, `/relationship`. Chat history `ruby-chat.json`. `/clear` clears chat but keeps memory.
- **Brain chain** same as Ruby: `ruby-inkling` → `llama3.2:3b` (`RUBY_LLM_FALLBACK_MODEL`); local Ollama; primary English; track names verbatim. 
- Slash: `/remember /name /memory /relationship /clear /quit`.
- **Media (`bin/ruby_media.py`).** Ruby can generate and send files in chat and by voice: "generate an image of …", "create a pdf called X: …", "make a word document …", "edit <path> replace A with B" / "add \"…\"", "send me <path>". Images appear inline in the chat (files as tap-to-open chips). Everything Ruby generates lands in `~/Documents/Ruby Media/` organized by type — `Images/`, `PDFs/`, `Word Documents/`, `Files/` (override with `RUBY_MEDIA_DIR`); files she edits also save there as new *-edited.* versions, while "send me" references the original file in place. Voice requests open the result in its viewer. Image backends: `RUBY_IMAGE_API_KEY` (+ `RUBY_IMAGE_BASE_URL`, `RUBY_IMAGE_MODEL`) OpenAI-compatible API, or `RUBY_SD_URL` local Stable Diffusion, otherwise a Pillow artwork fallback. Word docs are written/edited in pure Python; PDF creation is dependency-free and PDF append/extract uses `pypdf` if installed. `/media` lists the phrasings.

### Wi-Fi model preference (`Inkling-2-Mini`)

- **Whenever connected to Wi-Fi, Ruby uses Ollama `Inkling-2-Mini`.** `_wifi_connected()` (`nmcli`, Wi-Fi enabled + `STATE=connected` + an active `802-11-wireless` connection, best-effort, never blocks). Offline/no-WiFi → primary `OLLAMA_MODEL=ruby-inkling`. `llama3.2:3b` llama3 fallback + local voice unchanged.
- Model name override `RUBY_WIFI_MODEL_NAME` (or `OLLAMA_WIFI_MODEL`); disable `RUBY_WIFI_MODEL=0`. Default `Inkling-2-Mini`. `ruby-inkling` (Ruby's tuned Inkling-2-Mini + system-prompt build) remains available offline; `Inkling-2-Mini` is `ollama cp`'d in Ruby's container + host. Applied in `_local_ollama_model`, passed to `ruby_agent` (`RUBY_OLLAMA_MODEL`), and in `ruby-chat`.
- Note: `ruby-inkling` **is** Ruby's custom Inkling-2-Mini build; `Inkling-2-Mini` uses stock weights + the global system prompt rather than the baked-in Ruby persona.

### LLM fallback chain (inkling → llama3 → local voice)

- **`OLLAMA_MODEL=ruby-inkling` first ("when possible").** `qwen2.5:1.5b` intent router separate.
- **`RUBY_LLM_FALLBACK_MODEL`** (voice.conf or env) → default **`llama3.2:3b`** ("llama3"). When inkling can't load / errors / returns nothing, `_ollama_chat_messages` retries with llama3; the tool-calling agent (`ruby_agent.py`) is re-run with `RUBY_OLLAMA_MODEL=<fallback>`. Fallback is *local* Ollama, never cloud.
- **Local voice fallback when no LLM answers:** nothing hangs. Ruby's **always-first local/deterministic voice path** (`local-voice` + `local-voice-exec` `try_task_intent` + `try_fast_launch`, no cloud, no brain) handles commands first, and `_handle_ai_question` returning nothing simply falls through to it. Chain is `ruby-inkling → llama3.2:3b → local-voice`.
- **DJ voice** (`ruby-dj.py`) is separate and unaffected: `RUBY_DJ_MODEL`. 

### DJ voice (`bin/ruby-dj.py`, separate model)

- **Ruby AI stays on her own brain** (`OLLAMA_MODEL=ruby-inkling`, `qwen2.5:1.5b` intent router, `RUBY_DJ_MODEL` untouched). **DJ voice is a separate, lightweight LLM path with its own model.**
- **`RUBY_DJ_MODEL`** (voice.conf or env) → default **`llama3.2:3b`**. `OLLAMA_MODEL` does not affect it. Backend = Ruby's ephemeral Ollama (`ruby-ollama-up`, `RUBY_OLLAMA_BASE_URL`, default `http://127.0.0.1:11435`); `ruby-dj.py` starts it on demand. No cloud. `ollama pull llama3.2:3b` (already pulled; on host + in Ruby's container).
- **`dj mode on` / `dj off` / `dj status`** (also `be my dj`, `turn on the dj`, `start dj mode`, …). Only claims DJ-specific phrasing, so normal commands still work in DJ mode. Speaks in Ruby's voice; `ruby-mood` gets `dj`.
- **`dj intro` / `intro this track`** — short hyped spoken intro for the current (`playerctl`) track. **Track/artist names are read verbatim in their own language/script — never translated, renamed or transliterated**; a verbatim copy is always appended, known names scrubbed from the model output. (llama3.2:3b is weaker than inkling and can occasionally sneak in an alias; the verbatim name always still appears.)
- **`dj hype` / `pump me up` / `hype me up`** (in DJ mode) — short shout-out. **`dj chat <…>` / `dj ask` / `ask the dj`** — DJ-style chat about the music/mood, using current track + local recent-track history. **`what's playing`** in DJ mode → current track. **`dj model`**. CLI mirrors it.
- **`dj history`** — local `~/.local/state/voice-assistant/dj_history.jsonl`. No biometrics, no cloud.
- Tests: `bash tests/dj_test.sh`.

### Multilingual reading (`bin/ruby-language.py`)

- **Primary language is always English.** Nothing switches Ruby out of English.
- **Ruby reads and tracks Russian, Arabic, French and Spanish** in addition to English.
  - **Speech-to-text:** push-to-talk and wake-word command transcription use the multilingual `ggml-large-v3-turbo` model with `-l auto`, so a sentence or track name in ru/ar/fr/es is transcribed in its own script instead of being forced into English. `WHISPER_LANG` can pin a language; `WHISPER_LANG=auto` (default) detects.
  - **Language tracking:** every utterance is classified locally (Unicode script + stop-word scoring, no cloud) and counted in `~/.local/state/voice-assistant/language.json` — per-language totals, first/last seen, recent history, and separate **track names** per language. `ruby-language.py stats`, `list`, `current`, `detect`, `note`, `track`.
  - **Track-name matching (reading):** `local-voice-tts` splits each line into language runs and synthesizes them with a matching voice, so `Playing: Кино — Группа Крови.` is read in English and the **Russian span in a Russian accent** (`ru-RU-SvetlanaNeural`); Arabic spans use `ar-EG-SalmaNeural`, French `fr-FR-DeniseNeural`, Spanish `es-ES-ElviraNeural`. English spans keep Ruby's selected English preset. See `bin/ruby-tts-edge.py`. Offline Piper fallback is English-only.
  - **Ruby says what she reads:** the LLM instruction adds "Reply in English… never translate a song/artist/track name that is not in English — read it exactly as given, and speak it in its own language."
- **Translation** is unchanged: `local-voice-translate` (`translate X to French`, `how do you say … in Spanish`) supports ru/ar/fr/es + 14 more, fully local.
- Supported table, voices and codes: `ruby-language.py list`. Tests: `bash tests/language_test.sh`.
- **Optional voiceprint gate:** `ruby-voiceprint.py enroll` records a few samples and builds a private speaker profile; with `VOICEPRINT=1` the wake listener only acts when the chunk matches your voice, so the TV or another person cannot drive Ruby. Fails open (no profile = old behaviour), runs on CPU, keeps no recordings.

- **Shared audio state machine:** `idle`, `wake`, `listening`, `thinking`, `speaking`, `barging` across voice components.
- **Barge-in (optional):** interrupt TTS when you speak, flush playback queue (best-effort), and return to listening (`ruby-bargein-monitor`, `BARGE_IN` toggle).
- **PipeWire echo-cancellation helper:** `ruby-aec-setup` for improved barge-in behavior (best-effort runtime/persistent setup guidance).

### LLM routing & tools
- **Native tool-calling agent:** Groq/OpenAI-compatible or local Ollama (`bin/ruby_agent.py`) with structured tool schemas, schema validation (retry once on invalid args, then answer without tool), and **2–3 hop** tool-execution cap.
- **OpenCode agent brain:** choose **OpenCode local agent** in Ruby Engine → Cloud Brain. Ruby runs a bundled agent with desktop-control, screen-vision and memory skills, and falls back to local Ollama on error (`bin/ruby_opencode.py`).
- **Three agent postures:** `ruby` (allowlisted desktop tools, no shell or edits), `ruby-shell` (trusted full shell + coding CLIs, denylisted but **not sandboxed**), and `ruby-dev` (edits in `OPENCODE_CWD`, no push/sudo/packages).
- **Coding-agent delegation:** `bin/ruby_delegate.py` detects and runs any installed coding CLI — OpenCode, Claude Code, Codex, Cursor Agent, Aider, Gemini — in the foreground or detached with a completion notification.
- **Deterministic fast paths preserved:** existing regex/skill handlers remain first-class for quick, reliable commands.
- **Short in-progress filler:** brief spoken feedback while tool-calling chains run.
- **Desktop tools:** `desktop_context` (active window/workspaces/windows), notes, notifications, and updated `hypruse` verbs for semantic clicks, typing, keys and scrolling.

### Memory & notes
- **SQLite-backed notes/logs:** `~/.local/share/voice-assistant/memory.db` for notes and auto-tagged logs (`#gym`, `#car`, `#money`, `#school`).
- **Semantic + keyword search:** local Ollama embeddings with **FTS5 fallback**; embedding model stored per vector to avoid mismatched-model comparisons.
- **Legacy migration:** automatic migration from legacy `~/.local/state/voice-assistant/notes.md`.
- **Natural memory queries:** retrieve/summarize saved notes and logs via handlers and the `search_memory` tool.
- **Debug transcript log:** `~/.local/share/voice-assistant/transcript.jsonl` (heard text, intent/route, tool calls, response).

### Desktop control & assistance
- **Hyprland/system actions:** app/window/workspace/media/display/system controls through local skills/dispatch (environment-dependent capabilities).
- **Computer use (hypruse):** semantic screen/control interaction where available (e.g. describe, click controls, scroll, keys, type/launch workflows) with safety refusals in sensitive contexts.
- **Vision-enhanced screen inspection:** `ruby_vision.py` (`grim` + vision LLM, cloud or local Ollama vision model), **1280px downscale**, **delete-after-inference**, and safety guards that skip capture when session is locked or a password/auth field is focused.
- **Timers/reminders, weather, calendar, clipboard, translation, web lookups, and more:** local-first skills with optional network features only where configured/needed.

### Proactive & integrations
- **Watcher daemon (`ruby-watcher`):** proactive alerts/summaries (calendar event reminders, unexpected Docker container exits, Canvas due-soon alerts when available, unlock brief after extended idle/lock) with quiet/DND respect and **persisted last-alerted timestamps** to avoid re-firing after restarts. The unlock brief can be written by the configured brain from live calendar/container facts (`BRIEF_BRAIN=1`) and falls back to the built-in template.
- **LubeLogger integration (optional):** send `#car` logs to LubeLogger when configured; **vehicle ID validated before any POST**, `integrations.conf` treated as sensitive (`0600`), and **local SQLite logging remains the fallback/source of truth** on failure/unconfigured/invalid ID.

### Apps & UI
- **Ruby Engine:** GTK4/libadwaita settings app (`bin/ruby-engine`) for voice, persona, wake word, cloud brain, and related controls (including Stage 4 audio/wake controls).
- **Desktop assets:** assistant/app icons and launcher integration (`applications/ruby-engine.desktop`, `assets/`, `icons/`).

## What’s included

- **Core:** `bin/local-voice`, `bin/local-voice-exec`, `bin/local-voice-wake`, `bin/local-voice-tts`, `bin/local-voice-say`, `bin/local-voice-translate`
- **LLM & memory:** `bin/ruby_agent.py`, `bin/ruby_opencode.py`, `bin/ruby_memory.py`
- **OpenCode brain assets:** `integrations/opencode/agents/{ruby,ruby-shell,ruby-dev}.md` and `ruby-{desktop-control,screen-vision,memory,coding-agents}` skills (installed by `install.sh`)
- **Coding delegation:** `bin/ruby_delegate.py`
- **Vision & audio helpers:** `bin/ruby_vision.py`, `bin/ruby-visual`, `bin/ruby-bargein-monitor`, `bin/ruby-aec-setup`
- **Voiceprint:** `bin/ruby-voiceprint.py` (enroll / score / status / selftest)
- **Proactive/integrations:** `bin/ruby_watcher.py`, `bin/ruby_integrations.py`, `systemd/user/ruby-watcher.service`
- **UI/apps:** `bin/ruby-engine`, `applications/ruby-engine.desktop`
- **Configs/templates:** `config/*.conf.example` (persona, voice, wake, cloud, weather, calendar, translate, watcher, integrations)
- **Bindings & install:** `hypr/bindings-voice.lua`, `install.sh`
- **Tests:** `tests/golden.txt`, `tests/smoke_test.py`, `tests/wake_gate_test.sh`

## Install

```bash
git clone https://github.com/Fiercejojo88862/omarchy-siri.git ~/Documents/Ruby\ AI
cd ~/Documents/Ruby\ AI
./install.sh
```

The installer is all-in-one and safe to re-run. It:

- installs the Arch packages Ruby needs (`whisper-cpp`, PipeWire, `ffmpeg`, `libnotify`, `grim`, `wl-clipboard`, GTK4/libadwaita, Ollama, …)
- installs Piper TTS and optionally `hypruse`
- downloads the Whisper model and both Piper voices
- links every script into `~/.local/bin` and creates the desktop entries
- creates any missing configs in `~/.config/voice-assistant/` (never overwrites yours)
- adds the `Insert` push-to-talk binding to `~/.config/hypr/bindings.lua` and reloads Hyprland
- installs and enables `ruby-watcher.service`
- enables wake-word autostart when `WAKE_AUTOSTART=1`
- pulls the local `qwen2.5:3b` model for Ollama (one-time ~2 GB) and verifies the install

`sudo` may ask for your password. Then just press **Insert** to talk.

**Check or repair an existing install at any time:**

```bash
./install.sh --doctor     # report exactly what is missing or broken
./install.sh              # repair it
./install.sh --no-deps    # skip package installs
./install.sh --no-model   # skip the Ollama model download
```

Requirements handled by the installer: Hyprland (0.56+), PipeWire, Python 3.10+, `whisper-cli`, Piper + voices, and Ollama.  
Optional depending on features: `grim`/vision model for screen inspection, `hypruse` for computer-use actions, `songrec` for Shazam fallback, Docker/Canvas/calendar integrations, PipeWire AEC components for best barge-in results.

## Ephemeral Ollama (start-ruby.sh)

Ruby AI runs on a throwaway Ollama container instead of a long-running host server:

```bash
start-ruby.sh --test        # one-shot LLM test against ruby-inkling, then tear down
start-ruby.sh "<prompt>"   # start ephemeral ollama, run Ruby AI turn, tear down
```

The wrapper:
- removes any stale `ruby-ollama-temp` container,
- runs `ollama/ollama` with `--rm` on `127.0.0.1:11435:11434` (host `11435` → container `11434`, avoiding the host-ollama port `11434` conflict),
- mounts a persistent weights cache (`~/.cache/ruby-ollama:/root/.ollama`) so GGUF weights persist across runs,
- waits until `http://127.0.0.1:11435/api/tags` is ready,
- falls back to `--network host` (Ollama bound to `127.0.0.1:11435` inside the container) when the published port never answers — a host firewall reload can drop the docker bridge, and before this fallback every LLM command stalled for 90 s and then failed,
- builds the custom model `ruby-inkling` from `ruby-inkling.Modelfile` (`FROM hf.co/unsloth/Inkling-2-Mini-GGUF:UD-IQ2_XXS`, `PARAMETER num_predict 150`, `PARAMETER temperature 0.7`, system prompt: plain spoken replies, ≤2 sentences, no markdown/asterisks/bullets/emojis),
- starts Ruby AI and tears the container down via a shell trap (`EXIT INT TERM`) → `docker stop ruby-ollama-temp`.

Ruby's LLM config points at `http://127.0.0.1:11435` with local model `ruby-inkling` and `reasoning_effort` low.

## Configuration

Copy/edit configs in `~/.config/voice-assistant/` (or run `local-voice-exec --init-config` where supported). Key files:
- `persona.conf`, `voice.conf`, `wake.conf`, `cloud.conf`
- `weather.conf`, `calendar.conf`, `translate.conf`
- `watcher.conf`, `integrations.conf`

**Sensitive configs** (e.g. cloud/integrations) should remain local and permission-restricted (`chmod 600` where applicable).

### Choosing a brain

`cloud.conf` selects what answers open-ended requests:

```ini
CLOUD_ENABLED=1
BRAIN_BACKEND=cloud        # OpenAI-compatible API
# or
BRAIN_BACKEND=opencode     # local OpenCode agent
```

With `opencode`, Ruby always keeps deterministic skills first, then asks the
agent (default 60s budget) and falls back to local Ollama if it fails. Settings:

```ini
OPENCODE_AGENT=ruby        # ruby | ruby-shell | ruby-dev
OPENCODE_MODEL=            # blank = OpenCode's default model
OPENCODE_DELEGATE_AGENT=ruby-dev
OPENCODE_CWD=~/.local/share/voice-assistant/agent
OPENCODE_TIMEOUT=60
OPENCODE_AUTO=1
```

The bundled `ruby` agent can inspect the desktop, click named controls, type,
press keys, open apps on workspaces, read the screen, and save/search notes. Its
permission allowlist denies sudo, package installs, file edits, shell commands
outside the allowlist, and reads of `.env`, SSH/GPG/AWS keys and
`cloud.conf`/`integrations.conf`.

Screen inspection needs a local vision model (or a cloud vision key):

```bash
ollama pull qwen2.5vl:3b
```

Then set `VISION_MODEL=qwen2.5vl:3b` in `voice.conf` (the template already does).

Agents and skills are installed by `install.sh`, and Ruby Engine installs them
when you save the OpenCode backend. To install or repair them manually:

```bash
./bin/ruby_opencode.py --install   # copies agents + skills, backs up edits
./bin/ruby_opencode.py --check     # verify binary, agent, model, cwd
```

### Shell and coding agents

Pick the posture in **Ruby Engine → Cloud Brain → Agent**:

| Agent | Shell | Edits | Use |
|---|---|---|---|
| `ruby` | allowlisted commands only | no | everyday desktop control (default) |
| `ruby-shell` | any command (denylisted basics) | yes | terminal work, delegating to coding CLIs |
| `ruby-dev` | allowlisted dev commands | inside `OPENCODE_CWD` | hands-off coding in one project |

`ruby-shell` is a **trusted mode, not a sandbox**. `--auto` means no prompt
appears, so it can do anything your user can, including deleting files. The
policy denies `sudo`, power actions, `pacman -S`, `mkfs`, disk `dd`, and
`git push`, but that is a guardrail, not a jail. Secret read rules only cover
the file-read tool; a shell command can still read those files. Run it only on a
machine and account you trust with voice commands.

For the native (Ollama/cloud) agent, set `ALLOW_SHELL=1` to expose a `run_shell`
tool. It is capped at 60 seconds and refuses the same destructive commands.

#### Delegating to another coding CLI

`ruby_delegate.py` detects installed agents and runs one non-interactively:

```bash
./bin/ruby_delegate.py --list
./bin/ruby_delegate.py --json --cli auto --cwd ~/proj --prompt "fix the failing tests"
./bin/ruby_delegate.py --json --background --cwd ~/proj --prompt "refactor the parser"
```

`--background` writes a log under `~/.local/state/voice-assistant/delegate/`,
writes a result JSON beside it, and sends a desktop notification on completion.
Ruby's `delegate_coding` tool uses the same helper, so a long coding job does not
hold up the voice request. Unsafe sandbox-bypass flags are opt-in with
`DELEGATE_UNSAFE=1`; leave it off unless the workspace is disposable.

## Usage highlights

- **PTT:** bind/toggle `local-voice toggle` (e.g. `Insert`) in Hyprland bindings.
- **Wake word:** start/enable `local-voice-wake` (and optional autostart) for “Hey Ruby”. Uses overlapping 1.5s windows (0.7s hop) and fast `base.en` STT for a ~1s reaction; say the command in the same breath (“Hey Ruby, what time is it”) to skip the separate command-recording wait. Tune `WAKE_CHUNK_SECONDS` / `WAKE_OVERLAP_SECONDS` / `WAKE_COMMAND_MODEL` in `wake.conf`.
- **Vision screen inspection:** ask “what do you see”, “read what’s on my screen”, or “help me with this error” (requires `grim` and a configured vision model; capture is skipped when locked/password-focused).
- **Memory:** “take a note…”, “log car/gym/money/school…”, “show my notes/logs”, and natural recall/summary queries.
- **Watcher:** configure and enable `ruby-watcher.service` for proactive alerts/briefs.
- **Voice:** choose a preset in Ruby Engine (or `VOICE_PROFILE` in `voice.conf`) — `teen` (default), `bright`, `cute`, `cute-gb`, `warm` — and audition it with `local-voice-tts --list` / the Preview button. Piper Cori stays the offline fallback; `ruby-voice-restore` reverts to it. `LIFT` stays at `1.0` — a lift makes the offline voice chipmunky.
- **Voiceprint:** `ruby-voiceprint.py enroll` (4 samples, ~3 s each), then set `VOICEPRINT=1` in `wake.conf`. Inspect with `ruby-voiceprint.py status`, tune with `ruby-voiceprint.py test <clip.wav>`, `VOICEPRINT_PTT=1` extends the gate to Insert (off by default). Disable with `voiceprint.py disable`, erase with `forget`. Enrollment data stays in `~/.local/share/voice-assistant/voiceprint/` (0600) and never leaves the machine.
- **Song ID:** “what song is this” / “shazam this” records from the playing sink (clean audio) and the mic at the same time, sends only fingerprints to Shazam, and replies in ~12 seconds. Diagnostics: `/run/user/$UID/voice-assistant/shazam.log`.
- **Affection:** with `AFFECTION=loving` (or `warm`) in `persona.conf`, pet-name talk like “what’s up babe”, “hey baby”, “I love you sweetie” and “thanks babe” gets a fresh reply from the local AI in her tone — not a canned greeting. She skips “Sir” on these replies, rotates the emotional angle, falls back to a warm line if Ollama/cloud is unavailable, and still treats “open firefox babe” as a command. Set `AFFECTION=none` to disable.

## Testing

```bash
# Deterministic routing golden tests (rehearsal; no side effects)
./bin/local-voice-exec --selftest

# Stage 1b+ regression smoke tests (canonical voice commands, rehearsal)
python3 tests/smoke_test.py

# Wake-gate regression tests (phrase anchoring, prompt fragments, energy gate)
bash tests/wake_gate_test.sh

# Voiceprint matcher (synthetic speakers, no biometric data in the repo)
bash tests/voiceprint_test.sh

# Inspect any recording through the real wake gates
local-voice-wake test path/to/clip.wav
```

## Privacy & safety notes

- Local-first by design: core STT/TTS/routing/memory can run locally.
- The optional voiceprint profile is a numeric feature vector plus a threshold, stored `0600` in `~/.local/share/voice-assistant/voiceprint/`; enrollment recordings are deleted immediately and nothing is uploaded.
- Optional network features are used only when configured/invoked (e.g. weather/calendar/Canvas/web lookups/cloud brain/provider integrations).
- No audio is intended to leave the machine by default; treat API keys/tokens and personal config as secrets (`.gitignore` excludes local state/config artifacts where applicable).
- Vision capture includes safety guards (locked session / password or secure auth focus) and temporary captures are deleted after inference.

## License

MIT (repo code, unless otherwise noted). Upstream components (e.g. Piper voices, whisper.cpp) retain their respective licenses.
