#!/usr/bin/env python3
"""ruby-dj — Ruby's DJ voice, a separate brain from Ruby AI itself.

Ruby AI keeps its own model (OLLAMA_MODEL=ruby-inkling, plus the
qwen2.5:1.5b intent router). The **DJ voice** is a lightweight, separate path
with its own model so music-mode chatter never changes Ruby's main brain:

  RUBY_DJ_MODEL   (default llama3.2:3b; must be pulled in Ruby's backend)

It never needs the cloud. It reads which track is playing (playerctl), keeps a
small local history of what has spun, and writes short spoken DJ intros /
playlist chat in Ruby's voice — while NEVER translating a song, artist or
track name that isn't in English; it reads it exactly as given.

CLI:
  ruby-dj.py on | off | status          DJ mode state
  ruby-dj.py model                       active DJ model
  ruby-dj.py track                       current track as "Artist — Title"
  ruby-dj.py history                     recent tracks (local)
  ruby-dj.py intro                       spoken intro for the current track
  ruby-dj.py intro "Artist — Title"      spoken intro for a named track
  ruby-dj.py next                        intro for whatever is playing now
  ruby-dj.py hype                        short hype shout-out
  ruby-dj.py chat "<question>"           DJ chat about the music / mood
  ruby-dj.py ask "<question>"            same as chat
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

CONF = Path(os.environ.get("RUBY_CONFIG_DIR") or (Path.home() / ".config" / "voice-assistant")) / "voice.conf"
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state")) / "voice-assistant"
MODE_FILE = STATE_DIR / "dj_mode"
HISTORY_FILE = STATE_DIR / "dj_history.jsonl"

DJ_MODEL_DEFAULT = "llama3.2:3b"
PRIMARY_LANGUAGE = "en"

DJ_SYSTEM = (
    "You are {name}, a lively, fun DJ on the user's Linux desktop, hosting a music session. "
    "Primary language is always English; keep everything else in English. "
    "Speak naturally for text-to-speech: short sentences, no markdown, no bullet lists, no emojis, no URLs. "
    "Be warm, upbeat, a little cheeky, never robotic. "
    "NEVER translate or alter a song title, artist name or track name that is not in English — "
    "read it exactly as given and in its own language/script; keep the track's own words verbatim. "
    "Never invent facts about a track, artist, album or year; if you don't know, say so lightly."
)

NAME = os.environ.get("RUBY_NAME") or os.environ.get("ASSISTANT_NAME") or "Ruby"


# --------------------------------------------------------------------------- #
def _read_kv(path: Path) -> dict:
    out: dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            out[k.strip().upper()] = v.strip().strip("'\"")
    except OSError:
        pass
    return out


def base_url() -> str:
    conf = _read_kv(CONF)
    base = (os.environ.get("RUBY_OLLAMA_BASE_URL")
            or conf.get("RUBY_OLLAMA_BASE_URL")
            or "http://127.0.0.1:11435")
    return base.rstrip("/")


def dj_model() -> str:
    conf = _read_kv(CONF)
    return (os.environ.get("RUBY_DJ_MODEL")
            or conf.get("RUBY_DJ_MODEL")
            or DJ_MODEL_DEFAULT).strip() or DJ_MODEL_DEFAULT


def _run(cmd: list[str], timeout: int = 5) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return (r.stdout or "").strip()
    except Exception:
        return ""


def current_track() -> str:
    """Artist — Title of what is playing now, or ''."""
    if not shutil.which("playerctl"):
        return ""
    meta = _run(["playerctl", "metadata", "--format", "{{artist}} - {{title}}"], timeout=4)
    meta = meta.strip(" -").strip()
    if not meta or meta.lower() in (" -", ""):
        title = _run(["playerctl", "metadata", "--format", "{{title}}"], timeout=4).strip()
        meta = title
    return meta[:200]


def now_playing_line() -> str:
    t = current_track()
    return f"Now spinning: {t}." if t else ""


# --------------------------------------------------------------------------- #
def record_track(track: str) -> None:
    if not track:
        return
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with HISTORY_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "track": track[:200]},
                               ensure_ascii=False) + "\n")
    except OSError:
        pass


def history(limit: int = 15) -> list[str]:
    try:
        lines = HISTORY_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out: list[str] = []
    for line in lines[-200:]:
        try:
            out.append(json.loads(line).get("track", ""))
        except ValueError:
            continue
    return [t for t in out if t][-limit:]


# --------------------------------------------------------------------------- #
def ensure_backend(timeout: float = 120.0) -> bool:
    """Start Ruby's ephemeral Ollama backend on demand (never fail shut)."""
    base = base_url()
    try:
        with urllib.request.urlopen(base + "/api/tags", timeout=2):
            return True
    except Exception:
        pass
    helper = Path(__file__).resolve().parent / "ruby-ollama-up"
    if not helper.is_file():
        helper = Path.home() / ".local/bin/ruby-ollama-up"
    if not helper.is_file():
        return False
    try:
        subprocess.run([str(helper)], capture_output=True, timeout=timeout,
                       env={**os.environ, "RUBY_OLLAMA_BASE_URL": base})
    except Exception:
        return False
    try:
        with urllib.request.urlopen(base + "/api/tags", timeout=3):
            return True
    except Exception:
        return False


def ollama_generate(prompt: str, *, system: str, max_tokens: int = 220,
                    temperature: float = 0.7, timeout: float = 120.0) -> str | None:
    ensure_backend(timeout=timeout)
    payload = json.dumps({
        "model": dj_model(),
        "stream": False,
        "system": system,
        "prompt": prompt,
        "options": {"temperature": temperature, "num_predict": max_tokens},
    }).encode("utf-8")
    req = urllib.request.Request(base_url() + "/api/generate", data=payload,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = (data.get("response") or "").strip()
        return text or None
    except Exception:
        return None


def _clean(text: str | None) -> str:
    if not text:
        return ""
    text = text.strip()
    text = re_strip_markdown(text)
    return text


def scrub_name(text: str, track: str) -> str:
    """Remove any occurrence of the track / artist pieces from model output."""
    if not text:
        return ""
    cleaned = text
    for piece in re_split_track(track):
        if len(piece) > 1:
            cleaned = re.sub(r"(?i)\b" + re.escape(piece) + r"\b", "", cleaned)
    cleaned = cleaned.replace(chr(34), '').replace(chr(39), '')
    return re.sub(r"\s{2,}", " ", cleaned).strip(" ,-")


def re_split_track(track: str) -> list[str]:
    parts = re.split(r"\s*[\u2014\-\|]\s*", track)
    return [p.strip() for p in parts if p.strip()] + [track]


def re_strip_markdown(text: str) -> str:
    text = re.sub(r"[*_`#]+", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    return re.sub(r"\n{2,}", "\n", text).strip()


def system_prompt() -> str:
    return DJ_SYSTEM.format(name=NAME)


def intro(track: str | None = None) -> str:
    track = (track or current_track() or "").strip()
    if not track:
        return "I don't see anything spinning right now — throw on a track and I'll get into it."
    record_track(track)
    recent = [h for h in history(8) if h != track]
    ctx = ("Earlier tonight you spun: " + "; ".join(recent[-5:]) + ". ") if recent else ""
    prompt = (
        f"{ctx}Currently spinning: {track}.\n"
        "Give ONE short, hyped spoken DJ lead-in. Do NOT name the track or artist, "
        "do NOT invent facts, no quotes."
    )
    out = _clean(ollama_generate(prompt, system=system_prompt(), max_tokens=120))
    lead = scrub_name(out, track)
    # Read the track name verbatim ourselves; never let the model rename it.
    return f"{lead} {track}.".strip() if lead else f"Up next, {track}. Let's go."


def hype(track: str | None = None) -> str:
    track = (track or current_track() or "").strip()
    if not track:
        return "Crank it up! What are we playing?"
    record_track(track)
    out = _clean(ollama_generate(
        f"Currently spinning: {track}. One short hyped shout-out, keep the name verbatim.",
        system=system_prompt(), max_tokens=80, temperature=0.8))
    return out or f"{track}! Turn it up!"


def chat(message: str, track: str | None = None) -> str:
    track = (track or current_track() or "").strip()
    now = f"Currently spinning: {track}.\n" if track else "Nothing spinning right now.\n"
    recent = history(10)
    ctx = ("Tracks already played: " + "; ".join(recent) + ".\n") if recent else ""
    out = _clean(ollama_generate(
        f"{now}{ctx}Listener says: {message.strip()}",
        system=system_prompt(), max_tokens=220, temperature=0.7))
    return out or "Say that again, I'm riding the music right now."


# --------------------------------------------------------------------------- #
def mode_on() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    MODE_FILE.write_text("1", encoding="utf-8")


def mode_off() -> None:
    try:
        MODE_FILE.write_text("0", encoding="utf-8")
    except OSError:
        pass


def mode_on_active() -> bool:
    try:
        return MODE_FILE.read_text(encoding="utf-8").strip() == "1"
    except OSError:
        return False


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__.strip())
        return 2
    cmd, rest = argv[0], argv[1:]
    arg = " ".join(rest).strip()
    if cmd == "on":
        mode_on(); print("DJ mode on")
        return 0
    if cmd == "off":
        mode_off(); print("DJ mode off")
        return 0
    if cmd in ("status", "state"):
        print(json.dumps({"dj_mode": mode_on_active(), "model": dj_model(),
                          "base": base_url(), "track": current_track(),
                          "history": history(10)}, ensure_ascii=False, indent=1))
        return 0
    if cmd == "model":
        print(dj_model()); return 0
    if cmd == "track":
        print(current_track()); return 0
    if cmd == "history":
        print("\n".join(history(50))); return 0
    if cmd in ("intro", "next"):
        print(intro(arg or None)); return 0
    if cmd == "hype":
        print(hype(arg or None)); return 0
    if cmd in ("chat", "ask"):
        print(chat(arg or "Say something as a DJ.")); return 0
    print(f"unknown command: {cmd}", file=sys.stderr)
    return 64


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
