#!/usr/bin/env python3
"""ruby-tts-edge — Edge TTS with per-language-run voice matching.

Ruby's primary language is always English, but a spoken line can contain a
track name, artist or phrase in another language. Splitting the text into
language runs and synthesizing each with the matching native voice means a
Russian track is read with a Russian accent (and Arabic/French/Spanish names
are read correctly) without switching Ruby out of English.

Supported non-English runs: ru, ar, fr, es (see bin/ruby-language.py).

  ruby-tts-edge.py --voice en-US-EmmaMultilingualNeural --pitch +30Hz \
      --rate +4% --volume +0% --text "Playing Группа Крови." --out out.mp3

Purely-English input takes the single-call fast path. Nothing is uploaded
beyond what edge-tts itself sends.
"""
from __future__ import annotations

import argparse
import importlib.util
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _language_module():
    spec = importlib.util.spec_from_file_location("ruby_language", HERE / "ruby-language.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def find_edge_tts() -> str | None:
    return shutil.which("edge-tts")


def synth_one(edge: str, *, voice: str, pitch: str, rate: str, volume: str,
              text: str, out: Path) -> bool:
    try:
        r = subprocess.run(
            [edge, "--voice", voice, f"--pitch={pitch}", f"--rate={rate}",
             f"--volume={volume}", "--text", text, "--write-media", str(out)],
            capture_output=True, timeout=90,
        )
    except Exception:
        return False
    return r.returncode == 0 and out.exists() and out.stat().st_size > 0


def concat_mp3(parts: list[Path], out: Path, ffmpeg: str) -> bool:
    listing = out.with_suffix(".txt")
    listing.write_text("".join(f"file '{p}'\n" for p in parts), encoding="utf-8")
    try:
        r = subprocess.run(
            [ffmpeg, "-v", "error", "-y", "-f", "concat", "-safe", "0",
             "-i", str(listing), "-c:a", "libmp3lame", "-q:a", "2", str(out)],
            capture_output=True, timeout=120,
        )
    except Exception:
        return False
    finally:
        listing.unlink(missing_ok=True)
    return r.returncode == 0 and out.exists() and out.stat().st_size > 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ruby-tts-edge.py", description=__doc__)
    ap.add_argument("--voice", required=True, help="voice for English runs (preset)")
    ap.add_argument("--pitch", default="+0Hz")
    ap.add_argument("--rate", default="+0%")
    ap.add_argument("--volume", default="+0%")
    ap.add_argument("--text", required=True)
    ap.add_argument("--out", required=True, help="output .mp3")
    ap.add_argument("--primary", default="en")
    args = ap.parse_args(argv)

    edge = find_edge_tts()
    if not edge:
        return 1
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return 1
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    text = args.text.strip()
    if not text:
        return 1

    lang = _language_module()
    try:
        segs = lang.segments(text, primary=args.primary)
    except Exception:
        segs = [{"lang": args.primary, "text": text}]
    if not segs:
        segs = [{"lang": args.primary, "text": text}]

    def voice_for(code: str) -> tuple[str, str, str]:
        """Native voice for a non-primary language; preset voice for English."""
        if code in (args.primary, "en"):
            return args.voice, args.pitch, args.rate
        return lang.voice_for_lang(code), "+0Hz", "+0%"

    # Fast path: nothing but primary-language runs.
    if all(s["lang"] in (args.primary, "en") for s in segs):
        v, p, r = voice_for(args.primary)
        return 0 if synth_one(edge, voice=v, pitch=p, rate=r, volume=args.volume,
                              text=text, out=out) else 1

    with tempfile.TemporaryDirectory(prefix="ruby-tts-edge-") as td:
        parts: list[Path] = []
        for i, seg in enumerate(segs):
            v, p, r = voice_for(seg["lang"])
            part = Path(td) / f"seg{i:02d}.mp3"
            if not synth_one(edge, voice=v, pitch=p, rate=r, volume=args.volume,
                             text=seg["text"], out=part):
                return 1
            parts.append(part)
        if len(parts) == 1:
            out.write_bytes(parts[0].read_bytes())
            return 0
        return 0 if concat_mp3(parts, out, ffmpeg) else 1


if __name__ == "__main__":
    raise SystemExit(main())
