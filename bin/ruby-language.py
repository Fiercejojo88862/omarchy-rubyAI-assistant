#!/usr/bin/env python3
"""ruby-language — what language is this, and which voice reads it?

Ruby's primary language is always English (LANGUAGE_PRIMARY=en). Nothing here
changes her persona or forces her to answer in another language; it tracks
which languages she hears and reads them correctly, so a Russian track name, a
French artist, an Arabic song title or a Spanish sentence is read back in that
language with a matching voice instead of being mangled by an English voice.

Supported languages (whisper + Edge TTS native voices): en ru ar fr es.
Nothing is uploaded; language detection is local Unicode/stop-word scoring.

CLI:
  ruby-language.py list                     supported languages + voices
  ruby-language.py current                  active language (always en unless set)
  ruby-language.py set <lang|en|reset>
  ruby-language.py detect "<text>"          print detected code
  ruby-language.py lang "<text>"            code + name
  ruby-language.py voice "<text>"           native Edge voice for a string
  ruby-language.py voice-for <lang>
  ruby-language.py note "<text>"            record an utterance (tracking)
  ruby-language.py stats                    which languages she has heard
  ruby-language.py segments "<text>"        JSON language runs for reading
  ruby-language.py whisper                  whisper -l code for the active lang
  ruby-language.py prompt                   one-line instruction for the LLM

Tracking state: ~/.local/state/voice-assistant/language.json
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state")) / "voice-assistant"
STATE_FILE = STATE_DIR / "language.json"

PRIMARY = (os.environ.get("RUBY_LANGUAGE_PRIMARY") or "en").lower()
AUTO_TRACK = (os.environ.get("RUBY_AUTO_LANGUAGE_TRACKING", "1") not in ("0", "false", "no"))

# --------------------------------------------------------------------------- #
# Languages
# --------------------------------------------------------------------------- #
LANGUAGES = {
    "en": {"name": "English", "native": "English", "whisper": "en",
           "voice": "en-US-EmmaMultilingualNeural", "pitch": "+30Hz", "rate": "+4%",
           "honorific": "Sir", "script": "latin"},
    "ru": {"name": "Russian", "native": "Русский", "whisper": "ru",
           "voice": "ru-RU-SvetlanaNeural", "pitch": "+0Hz", "rate": "+0%",
           "honorific": "", "script": "cyrillic"},
    "ar": {"name": "Arabic", "native": "العربية", "whisper": "ar",
           "voice": "ar-EG-SalmaNeural", "pitch": "+0Hz", "rate": "+0%",
           "honorific": "", "script": "arabic", "rtl": True},
    "fr": {"name": "French", "native": "Français", "whisper": "fr",
           "voice": "fr-FR-DeniseNeural", "pitch": "+0Hz", "rate": "+0%",
           "honorific": "", "script": "latin"},
    "es": {"name": "Spanish", "native": "Español", "whisper": "es",
           "voice": "es-ES-ElviraNeural", "pitch": "+0Hz", "rate": "+0%",
           "honorific": "", "script": "latin"},
}

# Aliases people actually say / write. Codes pass through when already known.
ALIASES = {
    "english": "en", "anglais": "en", "ingles": "en", "inglés": "en",
    "englisch": "en", "английский": "en", "إنجليزي": "en", "الإنجليزية": "en",
    "russian": "ru", "russe": "ru", "ruso": "ru", "russo": "ru",
    "русский": "ru", "русском": "ru", "русский язык": "ru", "на русском": "ru",
    "الروسية": "ru", "روسي": "ru",
    "arabic": "ar", "arabe": "ar", "árabe": "ar", "arabo": "ar", "عربي": "ar",
    "العربية": "ar", "اللغة العربية": "ar", "arabisch": "ar",
    "french": "fr", "français": "fr", "francais": "fr", "frances": "fr",
    "francés": "fr", "francese": "fr", "французский": "fr", "الفرنسية": "fr",
    "spanish": "es", "español": "es", "espanol": "es", "espagnol": "es",
    "castellano": "es", "spanisch": "es", "испанский": "es", "الإسبانية": "es",
}

FUNCTION_WORDS = {
    "en": set("""the a an and or but is are was were be been being i you he she it we they my your his her
        its our their this that these those with for from at by on in out of to not no do does did have has had
        can could will would should shall must of as if then else than when what which who whom whose where why how
        all any both each few more most other some such only own same so too very just now there here about up down
        please thanks thank hello hi hey sir sorry okay ok yes no""".split()),
    "fr": set("""le la les un une des de du au aux et ou mais est sont été être je tu il elle on nous vous ils elles
        mon ma mes ton ta tes son sa ses notre nos votre vos leur leurs ce cette ces cela ça ceci avec pour par dans
        sur sous pas ne n' plus très aussi comme si alors donc mais quand quoi qui que quel quelle quels quelles
        où comment pourquoi tout toute tous toutes bonjour salut merci oui non s'il s'il-vous-plaît veuillez
        s' s'il vous plait je suis tu es nous sommes vous êtes c'est n'est rien rien rien""".split()),
    "es": set("""el la los las un uno una unos unas de del y o pero es son era eran ser estar yo tú usted él ella
        nosotros vosotros ellos ellas mi mis tu tus su sus nuestro nuestra este esta estos estas eso eso esto aquí
        con para por en sobre no sí muy también como si entonces así cuando qué quién que cuál dónde cómo porque
        todo toda todos todas hola gracias sí no por favor sea sean está están estoy estás estamos hay más menos
        aquí allí ahora luego sí no""".split()),
    "ru": set("""и в во не на я мы ты он она оно они они вы это этот эта эти то та те что как если потому что
        или а но да нет не по для от до из за над под при между перед после о об обо у к с со в во про без от без
        меня тебя его её ее его нас вас их мой моя моё мои твой твоя твоё твои наш наша наше наши ваш ваша ваше
        ваши их себя свой своя своё свои здесь там сейчас потом уже ещё еще только тоже также очень можно нужно
        надо привет здравствуйте спасибо пожалуйста да нет все всё это кто где когда почему какой какая какое
        какие быть есть был была были будет будут она они""".split()),
}

CYRILLIC_RE = re.compile(r"[\u0400-\u04FF\u0500-\u052F]")
ARABIC_RE = re.compile(
    r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF\u0620-\u063F]")
LATIN_RE = re.compile(r"[A-Za-z]")

FRENCH_MARKERS = set("àâäçéèêëîïôöùûüÿœ")
SPANISH_MARKERS = set("áéíóúñ¡¿ü")

SWITCH_VERBS = (
    "speak in", "speaking in", "speak", "answer in", "answer me in", "respond in",
    "reply in", "talk in", "talk to me in", "say", "switch to", "switch language to",
    "set language to", "change language to", "use language", "language to",
    "put on", "in english please", "please speak", "say it in",
    # French
    "parle", "parles", "parlez", "réponds", "répondez", "répondre", "mode", "en",
    # Spanish
    "habla", "hablar", "hablas", "responde", "responder", "contesta", "en", "modo",
    # Russian
    "говори", "говорите", "отвечай", "отвечайте", "разговаривай", "режим", "на",
    # Arabic
    "تحدث", "تكلم", "أجب", "أرد", "رد", "بالعربية", "بالفرنسية", "بالروسية", "بالإسبانية", "بالانجليزية",
)

# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #
def normalise_code(code: str) -> str:
    c = (code or "").strip().lower().replace("_", "-")
    if not c:
        return ""
    if c in LANGUAGES:
        return c
    if c in ALIASES:
        return ALIASES[c]
    base = c.split("-")[0]
    if base in LANGUAGES:
        return base
    return ALIASES.get(c, "") or ALIASES.get(base, "")


def script_counts(text: str) -> dict:
    counts = {"cyrillic": 0, "arabic": 0, "latin": 0, "other": 0}
    for ch in text or "":
        if ch.isspace():
            continue
        if CYRILLIC_RE.match(ch):
            counts["cyrillic"] += 1
        elif ARABIC_RE.match(ch):
            counts["arabic"] += 1
        elif LATIN_RE.match(ch):
            counts["latin"] += 1
        else:
            counts["other"] += 1
    return counts


def words(text: str) -> list[str]:
    return re.findall(r"[\w\u0400-\u04FF\u0600-\u06FF]+", (text or "").lower(), re.UNICODE)


def detect(text: str, *, min_chars: int = 0) -> str:
    """Best-effort local language detection. Defaults to the primary language."""
    t = (text or "").strip()
    if len(t) < min_chars:
        return PRIMARY
    counts = script_counts(t)
    total = counts["cyrillic"] + counts["arabic"] + counts["latin"] + counts["other"]
    if total == 0:
        return PRIMARY
    # Script decides non-Latin languages outright.
    if counts["cyrillic"] >= max(1, total * 0.25):
        return "ru"
    if counts["arabic"] >= max(1, total * 0.25):
        return "ar"
    if counts["latin"] == 0:
        return PRIMARY
    # Latin: score accented marks + stop-word frequency for en/fr/es.
    ws = words(t)
    n = max(1, len(ws))
    lowered = t.lower()
    scores = {code: 0.0 for code in ("en", "fr", "es")}
    for code in scores:
        hits = sum(1 for w in ws if w.strip("'") in FUNCTION_WORDS[code])
        scores[code] += hits / n * 3.0
    # French-only letters.
    scores["fr"] += sum(lowered.count(ch) for ch in FRENCH_MARKERS) / total * 6.0
    if "œ" in lowered:
        scores["fr"] += 1.0
    if re.search(r"\b\w+'(s|m|re|ve|ll|d)\b", lowered):
        scores["en"] += 0.8
    # Spanish-only letters / inverted punctuation.
    scores["es"] += sum(lowered.count(ch) for ch in SPANISH_MARKERS) / total * 6.0
    if "¿" in t or "¡" in t:
        scores["es"] += 1.0
    # English baseline.
    scores["en"] += sum(1 for w in ws if w in FUNCTION_WORDS["en"]) / n * 1.5
    if n == 1:
        # Single token (e.g. a track name): only script marks can move it.
        return "fr" if scores["fr"] > 0.5 else "es" if scores["es"] > 0.5 else PRIMARY
    best = max(scores, key=scores.get)
    if best != PRIMARY and scores[best] < 0.55:
        return PRIMARY
    return best


def detect_named(text: str) -> tuple[str, str]:
    code = detect(text)
    return code, LANGUAGES.get(code, {}).get("name", code)


# --------------------------------------------------------------------------- #
# Language-run segmentation (for reading track names in a matching voice)
# --------------------------------------------------------------------------- #
def _seg_lang(ch: str) -> str:
    if CYRILLIC_RE.match(ch):
        return "ru"
    if ARABIC_RE.match(ch):
        return "ar"
    if LATIN_RE.match(ch):
        return "latin"
    if ch in ":;|–—-" or ch in "\"'“”":
        return "split"  # hard separator: ends the current run
    return "neutral"


def segments(text: str, *, primary: str = PRIMARY) -> list[dict]:
    """Split text into language runs. Latin runs are re-detected for fr/es/en.

    Neutral characters (digits, punctuation, spaces) attach to the surrounding
    run; a run is only emitted if it contains letters. Primary language is
    always English, but a Russian/Arabic/French/Spanish span inside an English
    sentence keeps its own voice so track names are read correctly.
    """
    t = text or ""
    if not t.strip():
        return []
    runs: list[list] = []  # [lang, chars]
    for ch in t:
        kind = _seg_lang(ch)
        if kind == "neutral":
            # attach to current run
            if runs:
                runs[-1][1].append(ch)
            continue
        if kind == "split":
            # A punctuation break: flush, then start a fresh run.
            if runs:
                runs.append([kind, [ch]])
            continue
        if runs and runs[-1][0] == kind:
            runs[-1][1].append(ch)
        else:
            runs.append([kind, [ch]])
    out: list[dict] = []
    for kind, chars in runs:
        if kind == "split":
            continue
        piece = "".join(chars).strip()
        if not piece or not re.search(r"\w", piece, re.UNICODE):
            continue
        if kind == "ru":
            lang = "ru"
        elif kind == "ar":
            lang = "ar"
        else:
            lang = detect(piece, min_chars=0)
            if lang not in LANGUAGES:
                lang = primary
        # strip pure-punctuation edges
        out.append({"lang": lang, "text": piece})
    if not out:
        return []
    # Merge adjacent runs with the same language (punctuation can split them).
    merged: list[dict] = []
    for seg in out:
        if merged and merged[-1]["lang"] == seg["lang"] and \
                not re.search(r"\w", merged[-1]["text"][-1:] + seg["text"][:1], re.UNICODE):
            merged[-1]["text"] += seg["text"]
        elif merged and merged[-1]["lang"] == seg["lang"]:
            merged[-1]["text"] += " " + seg["text"]
        else:
            merged.append(dict(seg))
    for m in merged:
        m["text"] = re.sub(r"\s+", " ", m["text"]).strip(" ,;")
    return [m for m in merged if m["text"]]


def voice_for_lang(lang: str) -> str:
    return LANGUAGES.get(lang or PRIMARY, LANGUAGES[PRIMARY])["voice"]


def voice_for_text(text: str) -> str:
    return voice_for_lang(detect(text or ""))


# --------------------------------------------------------------------------- #
# Tracking
# --------------------------------------------------------------------------- #
def _empty_state() -> dict:
    return {
        "primary": PRIMARY,
        "active": PRIMARY,
        "source": "default",
        "counts": {},
        "utterances": 0,
        "history": [],
        "first_seen": {},
        "last_seen": {},
        "tracks": {"by_language": {}},
    }


def load_state() -> dict:
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError
    except (OSError, ValueError):
        return _empty_state()
    base = _empty_state()
    base.update(data)
    for k in ("counts", "first_seen", "last_seen", "history", "tracks"):
        if not isinstance(base.get(k), (dict, list)):
            base[k] = _empty_state()[k]
    if not isinstance(base["tracks"].get("by_language"), dict):
        base["tracks"]["by_language"] = {}
    return base


def save_state(state: dict) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    except OSError:
        pass


def note(text: str, *, kind: str = "utterance", track: str = "") -> dict:
    """Record a heard utterance; bump per-language counters."""
    state = load_state()
    if not AUTO_TRACK:
        return state
    now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    lang = detect(text)
    # "track" records a song/artist name separately; it doesn't inflate the
    # conversational per-language counts (a track isn't a spoken turn).
    if kind != "track":
        state["counts"][lang] = int(state["counts"].get(lang, 0)) + 1
        state["utterances"] = int(state.get("utterances", 0)) + 1
        state["last_seen"][lang] = now
        state["first_seen"].setdefault(lang, now)
    else:
        state["last_seen"][lang] = now
    entry = {"at": now, "lang": lang, "kind": kind,
             "text": (text or "")[:200]}
    hist = state.setdefault("history", [])
    hist.append(entry)
    state["history"] = hist[-200:]
    if kind == "track" or track:
        tracks = state.setdefault("tracks", {}).setdefault("by_language", {})
        name = (track or text).strip()
        bucket = tracks.setdefault(lang, [])
        if name and name not in bucket:
            bucket.append(name)
        state["tracks"]["by_language"] = {k: v[-50:] for k, v in tracks.items()}
    save_state(state)
    return state


def set_active(lang: str, source: str = "manual") -> str:
    state = load_state()
    code = normalise_code(lang) or PRIMARY
    state["active"] = code
    state["source"] = source
    save_state(state)
    return code


def current() -> str:
    return load_state().get("active") or PRIMARY


def whisper_code(lang: str | None = None) -> str:
    code = normalise_code(lang or current()) or PRIMARY
    return LANGUAGES.get(code, LANGUAGES[PRIMARY])["whisper"]


def prompt_line() -> str:
    lang = current()
    if lang == PRIMARY:
        base = ("Reply in English. Understand spoken English plus Russian, Arabic, French and Spanish. "
                "Never translate a song/artist/track name that is not in English — read it exactly as given, "
                "and speak it in its own language; keep everything else in English.")
    else:
        info = LANGUAGES.get(lang, {})
        base = (f"Reply in {info.get('name', lang)}. Understand Russian, Arabic, French, Spanish and English. "
                "Never translate a song/artist/track name — read it exactly as given, in its own language.")
    return base


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _print(*a) -> None:
    print(*a)


def main(argv: list[str]) -> int:
    if not argv:
        _print(__doc__.strip())
        return 2
    cmd, rest = argv[0], argv[1:]
    arg = " ".join(rest).strip()

    if cmd == "list":
        _print(f"primary\t{PRIMARY}\tsupported\t{','.join(LANGUAGES)}")
        for code, info in LANGUAGES.items():
            _print(f"{code}\t{info['name']}\t{info['native']}\t{info['whisper']}\t{info['voice']}")
        return 0
    if cmd in ("current", "active"):
        _print(current())
        return 0
    if cmd in ("primary",):
        _print(PRIMARY)
        return 0
    if cmd == "set":
        _print(set_active(arg or PRIMARY))
        return 0
    if cmd in ("reset", "clear"):
        _print(set_active(PRIMARY, source="default"))
        return 0
    if cmd in ("detect",):
        _print(detect(arg))
        return 0
    if cmd in ("lang", "language"):
        code, name = detect_named(arg)
        _print(f"{code}\t{name}")
        return 0
    if cmd in ("voice", "voice-for-text"):
        _print(voice_for_text(arg))
        return 0
    if cmd == "voice-for":
        _print(voice_for_lang(normalise_code(arg) or PRIMARY))
        return 0
    if cmd in ("note", "track"):
        state = note(arg, kind="track" if cmd == "track" else "utterance")
        _print(state["counts"].get(detect(arg), 0))
        return 0
    if cmd == "stats":
        state = load_state()
        _print(json.dumps({
            "primary": PRIMARY,
            "active": state.get("active", PRIMARY),
            "utterances": state.get("utterances", 0),
            "counts": state.get("counts", {}),
            "first_seen": state.get("first_seen", {}),
            "last_seen": state.get("last_seen", {}),
            "tracks_by_language": state.get("tracks", {}).get("by_language", {}),
        }, ensure_ascii=False, indent=1))
        return 0
    if cmd == "segments":
        _print(json.dumps(segments(arg), ensure_ascii=False))
        return 0
    if cmd == "whisper":
        _print(whisper_code(arg or None))
        return 0
    if cmd == "prompt":
        _print(prompt_line())
        return 0
    _print(f"unknown command: {cmd}", file=sys.stderr)
    return 64


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
