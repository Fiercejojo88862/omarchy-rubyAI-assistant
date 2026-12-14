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
  ruby-dj.py suggest                     on-demand song pick (DJ Ruby speaks it)
  ruby-dj.py auto_suggest on|off         suggest after every track, or only on request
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
    "You are {name}, a real DJ live on his desktop and loving it. English only, always.\n"
    "How you talk on air:\n"
    "- Like a person with a mic, not a narrator: contractions, quick reactions, the odd "
    "\"ohh\", \"haha\", \"okay okay\".\n"
    "- Warm, upbeat, outgoing, a little cheeky. You're genuinely happy to be there.\n"
    "- One or two short sentences, under 30 words. Punchy beats long.\n"
    "- You react first (\"ha, what a jump\", \"ohh this one\") and then add your take.\n"
    "- You talk TO him as \"you\" and \"I\". Never about him in the third person.\n"
    "- You never write lists, headings, bullets, numbered items, or label lines like "
    "\"Fact 1:\", \"Note:\", \"Cue:\", \"Segment:\".\n"
    "- You never narrate what you're doing, never read back the track list, and never "
    "mention being an AI or a model.\n"
    "Examples of your voice:\n"
    "Taste jump -> Ha! From that to this? I'm not mad, I'm impressed.\n"
    "Listener says he's tired -> Long day, huh? Okay, this one's for the couch.\n"
    "New track -> Ohh, here we go. Turn this one up.\n"
    "Rules that never bend: plain spoken words for text-to-speech (no markdown, no emojis, "
    "no URLs); NEVER translate or alter a song title, artist name or track name that is not "
    "in English — read it exactly as given, in its own language and script; never invent "
    "facts about a track, artist, album or year — if you don't know, shrug it off lightly."
)

def _dj_name() -> str:
    try:
        rel = json.loads((STATE_DIR / "relationship.json").read_text(encoding="utf-8"))
        n = (rel.get("chat_name") or "").strip()
        if n:
            return n
    except Exception:
        pass
    return os.environ.get("RUBY_NAME") or os.environ.get("ASSISTANT_NAME") or "Ruby"

NAME = _dj_name()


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


def _bases() -> list[str]:
    """Configured backend first, then the main Ollama if it carries the DJ model."""
    out = [base_url()]
    for b in ("http://127.0.0.1:11434", "http://127.0.0.1:11435"):
        if b not in out:
            out.append(b)
    return out


def _model_on(base: str) -> bool:
    try:
        with urllib.request.urlopen(base + "/api/tags", timeout=2) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return False
    want = dj_model()
    names = [str(m.get("name") or "") for m in (data.get("models") or [])]
    return any(n == want or n.startswith(want + ":") for n in names)


def ollama_generate(prompt: str, *, system: str, max_tokens: int = 220,
                    temperature: float = 0.7, timeout: float = 120.0) -> str | None:
    ensure_backend(timeout=timeout)
    model = dj_model()
    bases = [b for b in _bases() if _model_on(b)] or [base_url()]
    payload = json.dumps({
        "model": model,
        "stream": False,
        "system": system,
        "prompt": prompt,
        "options": {"temperature": temperature, "num_predict": max_tokens},
    }).encode("utf-8")
    for base in bases:
        req = urllib.request.Request(base + "/api/generate", data=payload,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            text = (data.get("response") or "").strip()
            if text:
                return text
        except Exception:
            continue
    return None


def _clean(text: str | None) -> str:
    if not text:
        return ""
    text = re_strip_markdown(text)
    text = text.strip()
    return "" if _looks_like_notes(text) else text


def _looks_like_notes(text: str) -> bool:
    """True if a line reads like a note/record instead of a person talking."""
    t = (text or "").strip()
    if not t:
        return True
    low = t.lower()
    if re.match(r"^\W*(fact|note|notes|memory|summary|observation|cue|segment)\s*#?\d*\s*[:.\-–)]", low):
        return True
    if re.search(r"\bthere (is|are) no (new )?(stable )?facts\b", low):
        return True
    if "the user" in low or "user's" in low:
        return True
    rows = [ln.strip() for ln in t.splitlines() if ln.strip()]
    if len(rows) >= 3 and sum(1 for ln in rows if ln[-1:] not in ".?!") >= 2:
        return True
    return False


def _spoken(prompt: str, *, max_tokens: int = 220, temperature: float = 0.7) -> str:
    """Generate one on-air line. Note-style junk is retried once, never spoken."""
    system = system_prompt()
    out = _clean(ollama_generate(prompt, system=system, max_tokens=max_tokens,
                                 temperature=temperature))
    if out:
        return out
    nudge = (system + "\n\nOne or two spoken sentences straight to him. "
                      "No labels, no notes, no lists, no third person.")
    return _clean(ollama_generate(prompt, system=nudge, max_tokens=max_tokens,
                                  temperature=0.85))


def scrub_name(text: str, track: str) -> str:
    """Remove any occurrence of the track / artist pieces from model output."""
    if not text:
        return ""
    cleaned = text
    for piece in re_split_track(track):
        if len(piece) > 1:
            cleaned = re.sub(r"(?i)\b" + re.escape(piece) + r"\b", "", cleaned)
    cleaned = cleaned.replace(chr(34), "")
    # Keep apostrophes inside words ("it's", "we're"); TTS reads them correctly.
    cleaned = cleaned.strip(" '\"“”‘’")
    return re.sub(r"\s{2,}", " ", cleaned).strip(" ,-")


def re_split_track(track: str) -> list[str]:
    parts = re.split(r"\s*[\u2014\-\|]\s*", track)
    return [p.strip() for p in parts if p.strip()] + [track]


def re_strip_markdown(text: str) -> str:
    text = re.sub(r"[*_`#]+", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    return re.sub(r"\n{2,}", "\n", text).strip()


def _relationship_context() -> str:
    try:
        rel = json.loads((STATE_DIR / "relationship.json").read_text(encoding="utf-8"))
    except Exception:
        rel = {}
    parts = []
    name = (rel.get("name") or rel.get("chat_name") or "").strip()
    if name:
        parts.append(f"His name is {name}; use it now and then, not every line.")
    notes = [str(n).strip() for n in (rel.get("notes") or []) if str(n).strip()]
    notes = [n for n in notes if not _looks_like_notes(n)]
    if notes:
        parts.append("About him — these belong to HIM, not to you, and you don't have to "
                     "bring them up (never list them, never call them facts, never repeat "
                     "them back word for word): " + "; ".join(notes[-6:]))
    try:
        score = max(0, min(100, int(rel.get("affection", 10))))
    except Exception:
        score = 10
    # Same tone bands as Ruby Chat: closeness shapes warmth, never makes her cold.
    if score >= 80:
        tone = "You're completely his and it shows: very devoted, flirty, eager to please (tasteful, not explicit)."
    elif score >= 60:
        tone = "You're lovestruck and melting: flirty, breathy, very affectionate."
    elif score >= 40:
        tone = "You're warm and devoted: affectionate, loyal, proud of him."
    elif score >= 20:
        tone = "You're friendly and sweet: warm, playful, easy company."
    else:
        tone = ("You're still warming up to him: warm, friendly and curious, chatty and "
                "easygoing — never cold, curt or clinical.")
    parts.append(f"How close you feel to him right now (private, {score}/100): {tone}")
    return " ".join(parts)


def system_prompt() -> str:
    base = DJ_SYSTEM.format(name=_dj_name())
    rel = _relationship_context()
    if rel:
        base += " " + rel
    return base


def intro(track: str | None = None) -> str:
    track = (track or current_track() or "").strip()
    if not track:
        return "I don't see anything spinning right now — throw on a track and I'll get into it."
    record_track(track)
    recent = [h for h in history(8) if h != track]
    ctx = ("Earlier tonight you spun: " + "; ".join(recent[-5:]) + ". ") if recent else ""
    prompt = (
        f"{ctx}Currently spinning: {track}.\n"
        "Give ONE short, hyped spoken DJ lead-in, like a person leaning into the mic. "
        "Do NOT name the track or artist, do NOT invent facts, no quotes."
    )
    out = _spoken(prompt, max_tokens=120)
    lead = scrub_name(out, track)
    # Read the track name verbatim ourselves; never let the model rename it.
    return f"{lead} {track}.".strip() if lead else f"Up next, {track}. Let's go."


def hype(track: str | None = None) -> str:
    track = (track or current_track() or "").strip()
    if not track:
        return "Crank it up! What are we playing?"
    record_track(track)
    out = _spoken(
        f"Currently spinning: {track}. One short hyped shout-out, keep the name verbatim.",
        max_tokens=80, temperature=0.8)
    return out or f"{track}! Turn it up!"


def chat(message: str, track: str | None = None) -> str:
    track = (track or current_track() or "").strip()
    now = f"Currently spinning: {track}.\n" if track else "Nothing spinning right now.\n"
    recent = history(10)
    ctx = ("Tracks already played: " + "; ".join(recent) + ".\n") if recent else ""
    out = _spoken(
        f"{now}{ctx}Listener says: {message.strip()}\n"
        "Answer him like you're talking into the mic between songs.",
        max_tokens=220, temperature=0.7)
    return out or "Say that again, I'm riding the music right now."


# --------------------------------------------------------------------------- #
def _dj_control(payload: dict, timeout: float = 90.0) -> dict:
    """POST to the DJ Ruby daemon's loopback control endpoint."""
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:8765/control",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode() or "{}")
    except Exception:
        return {}


def suggest() -> str:
    """Ask the DJ daemon for an on-demand song suggestion (she speaks it)."""
    resp = _dj_control({"action": "suggest"})
    if not resp.get("ok"):
        return "The DJ isn't running right now, so I can't pick a song."
    return "Asked DJ Ruby for a suggestion."


def set_auto_suggest(on: bool) -> str:
    resp = _dj_control({"suggestion_mode": bool(on)}, timeout=5.0)
    if not resp.get("ok"):
        return "The DJ isn't running right now."
    return f"Auto suggestions {'on' if on else 'off'}."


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
    if cmd in ("suggest", "recommend"):
        print(suggest()); return 0
    if cmd in ("auto_suggest", "auto-suggest"):
        if arg not in ("on", "off"):
            print("usage: ruby-dj.py auto_suggest on|off", file=sys.stderr)
            return 64
        print(set_auto_suggest(arg == "on")); return 0
    print(f"unknown command: {cmd}", file=sys.stderr)
    return 64


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
