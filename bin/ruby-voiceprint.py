#!/usr/bin/env python3
"""ruby-voiceprint — teach Ruby who you are.

Learns a compact, purely numerical signature of your voice from a handful of
short recordings, then lets the wake-word listener check "is that actually
me?" before it acts. Everything stays on this machine: no cloud, no uploads,
and no recordings are kept after enrollment — only one feature vector.

Usage:
  ruby-voiceprint.py enroll              record 4 samples (~3s each)
  ruby-voiceprint.py enroll --from-files a.wav b.wav
  ruby-voiceprint.py test FILE.wav       score one file against the profile
  ruby-voiceprint.py score FILE.wav      exit 0 = match, 1 = no match, 3 = none
  ruby-voiceprint.py status | enable | disable | forget | selftest

Profile: ~/.local/share/voice-assistant/voiceprint/profile.json (0600)
Config:  VOICEPRINT / VOICEPRINT_THRESHOLD in ~/.config/voice-assistant/wake.conf
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

try:
    import numpy as np
except Exception:  # pragma: no cover - numpy ships with the install
    sys.stderr.write("ruby-voiceprint: numpy is required (pacman -S python-numpy)\n")
    raise SystemExit(2)

SAMPLE_RATE = 16000
FEATURE_VERSION = 1
FRAME = 400          # 25 ms
HOP = 160            # 10 ms
N_FFT = 512
N_MELS = 26
N_CEPS = 19
DEFAULT_THRESHOLD = 0.78

DATA_HOME = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
PROFILE_DIR = DATA_HOME / "voice-assistant" / "voiceprint"
PROFILE_PATH = PROFILE_DIR / "profile.json"
WAKE_CONF = Path.home() / ".config" / "voice-assistant" / "wake.conf"
MIN_RMS = 250.0      # below this the sample is silence, not a voice


# --------------------------------------------------------------------------- #
# Audio
# --------------------------------------------------------------------------- #
def read_wav(path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        sw = w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if sw == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8)
        b = b[: (b.size // 3) * 3].reshape(-1, 3).astype(np.int32)
        val = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        val = np.where(val & 0x800000, val - 0x1000000, val)
        data = val.astype(np.float32) / 8388608.0
    elif sw == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"unsupported sample width: {sw * 8}-bit")
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1)
    if sr != SAMPLE_RATE and data.size:
        n = max(1, int(round(data.size * SAMPLE_RATE / sr)))
        data = np.interp(
            np.linspace(0, data.size - 1, n),
            np.arange(data.size),
            data,
        ).astype(np.float32)
    return data


def rms(x: np.ndarray) -> float:
    if x.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(x))))


def frames(x: np.ndarray, size: int = FRAME, hop: int = HOP) -> np.ndarray:
    if x.size < size:
        x = np.pad(x, (0, size - x.size))
    count = 1 + (x.size - size) // hop
    idx = np.arange(size)[None, :] + hop * np.arange(count)[:, None]
    return x[idx]


def _hz2mel(hz: float) -> float:
    return 2595.0 * math.log10(1.0 + hz / 700.0)


def _mel2hz(mel: float) -> float:
    return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)


def _mel_filterbank() -> np.ndarray:
    mels = np.linspace(_hz2mel(60.0), _hz2mel(SAMPLE_RATE / 2), N_MELS + 2)
    bins = np.floor((N_FFT + 1) * np.array([_mel2hz(m) for m in mels]) / SAMPLE_RATE).astype(int)
    fb = np.zeros((N_MELS, N_FFT // 2 + 1), dtype=np.float32)
    for i in range(N_MELS):
        left, centre, right = bins[i], bins[i + 1], bins[i + 2]
        centre = max(centre, left + 1)
        right = max(right, centre + 1)
        for k in range(left, min(centre, fb.shape[1])):
            fb[i, k] = (k - left) / (centre - left)
        for k in range(centre, min(right, fb.shape[1])):
            fb[i, k] = (right - k) / (right - centre)
    return fb


def _dct_matrix() -> np.ndarray:
    n = np.arange(N_MELS)[None, :]
    k = np.arange(N_CEPS)[:, None]
    return np.cos(math.pi * k * (2 * n + 1) / (2 * N_MELS)).astype(np.float32)


MEL_FB = _mel_filterbank()
DCT = _dct_matrix()


def _pitch_stats(x: np.ndarray) -> np.ndarray:
    size, hop = 640, 320
    fr = frames(x, size, hop)
    if fr.shape[0] < 2:
        return np.zeros(4, dtype=np.float32)
    fr = (fr - fr.mean(axis=1, keepdims=True)) * np.hanning(size)[None, :]
    spec = np.fft.rfft(fr, n=2 * size)
    corr = np.fft.irfft(np.abs(spec) ** 2, axis=1)[:, :size]
    min_lag, max_lag = int(SAMPLE_RATE / 400), int(SAMPLE_RATE / 60)
    seg = corr[:, min_lag:max_lag]
    peak = seg.max(axis=1)
    lag = seg.argmax(axis=1) + min_lag
    energy = np.sqrt(np.mean(fr ** 2, axis=1))
    base = np.maximum(corr[:, 0], 1e-6)
    voiced = (peak > 0.45 * base) & (energy > 1e-3)
    f0 = SAMPLE_RATE / lag[voiced]
    if f0.size < 3:
        return np.zeros(4, dtype=np.float32)
    lf = np.log(f0)
    return np.array(
        [lf.mean(), lf.std(), math.log(len(f0) / fr.shape[0] + 1e-6), np.median(lf)],
        dtype=np.float32,
    )


def embed(x: np.ndarray) -> np.ndarray:
    """A speaker signature: MFCC + delta statistics, pitch, spectral shape."""
    fr = frames(x) * np.hamming(FRAME)[None, :]
    power = np.abs(np.fft.rfft(fr, n=N_FFT)) ** 2
    mel = np.log(power @ MEL_FB.T + 1e-8)
    mfcc = mel @ DCT.T
    # Drop silent frames so pauses do not dominate the average.
    energy = np.sqrt(np.mean(fr ** 2, axis=1))
    keep = energy > max(1e-3, 0.05 * float(energy.max()))
    if keep.sum() >= 5:
        mfcc = mfcc[keep]
    if mfcc.shape[0] < 3:
        raise ValueError("too little speech in this clip")

    delta = np.gradient(mfcc, axis=0)
    centroid = (power.sum(axis=1) / np.maximum(power.shape[1], 1)) * 10.0
    logspec = np.log(np.maximum(power.mean(axis=1), 1e-10))
    spectral = np.array(
        [logspec.mean() / 12.0, logspec.std() / 6.0], dtype=np.float32
    )

    vec = np.concatenate(
        [
            mfcc.mean(axis=0) / 20.0,
            mfcc.std(axis=0) / 12.0,
            delta.mean(axis=0) / 4.0,
            delta.std(axis=0) / 2.0,
            _pitch_stats(x) / np.array([0.35, 0.25, 2.0, 0.35], dtype=np.float32),
            spectral,
        ]
    ).astype(np.float32)
    if not np.all(np.isfinite(vec)):
        raise ValueError("could not extract a usable voice signature")
    return vec


def profile_from(vectors):
    """Centroid + per-dimension spread, used as a diagonal Mahalanobis scale."""
    stack = np.stack(vectors)
    centroid = stack.mean(axis=0)
    spread = np.maximum(
        stack.std(axis=0),
        np.maximum(0.25 * np.abs(stack).mean(axis=0), 1e-3),
    ).astype(np.float32)
    return centroid.astype(np.float32), spread


def voice_distance(vec, centroid, spread) -> float:
    """Root-mean-square distance in enrollment-scaled units (0 = identical)."""
    return float(np.sqrt(np.mean(np.square((vec - centroid) / spread))))


def voice_similarity(distance: float) -> float:
    """Map distance to 0..1, where ~1 is the same voice and ~0 is someone else."""
    return float(math.exp(-0.5 * distance))


# --------------------------------------------------------------------------- #
# Config / profile
# --------------------------------------------------------------------------- #
def read_conf(path: Path) -> dict:
    data = {}
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            data[k.strip()] = v.strip()
    except OSError:
        pass
    return data


def set_conf(path: Path, key: str, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    if path.exists():
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    out, seen = [], False
    for line in lines:
        if line.strip().startswith(f"{key}=") or line.strip().startswith(f"{key} ="):
            out.append(f"{key}={value}")
            seen = True
        else:
            out.append(line)
    if not seen:
        out.append(f"{key}={value}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def load_profile():
    try:
        data = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if data.get("version") != FEATURE_VERSION:
        sys.stderr.write("ruby-voiceprint: profile from an older version — re-enroll\n")
        return None
    try:
        data["centroid"] = np.asarray(data["centroid"], dtype=np.float32)
        data["scale"] = np.asarray(data["scale"], dtype=np.float32)
        if data["centroid"].shape != data["scale"].shape:
            raise ValueError
    except Exception:
        return None
    return data


def effective_threshold(profile) -> float:
    conf = read_conf(WAKE_CONF)
    raw = (conf.get("VOICEPRINT_THRESHOLD") or "").strip()
    if raw:
        try:
            return max(0.1, min(0.99, float(raw)))
        except ValueError:
            pass
    return float(profile.get("threshold", DEFAULT_THRESHOLD))


# --------------------------------------------------------------------------- #
# Enroll
# --------------------------------------------------------------------------- #
def record_sample(seconds: float) -> Path:
    if not shutil.which("pw-record"):
        raise SystemExit("ruby-voiceprint: pw-record not found (PipeWire required)")
    fd, name = tempfile.mkstemp(prefix="ruby-vp-", suffix=".wav")
    os.close(fd)
    path = Path(name)
    proc = subprocess.Popen(
        ["pw-record", "--rate", str(SAMPLE_RATE), "--channels", "1", str(path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        time.sleep(seconds)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
    return path


def enroll(args) -> int:
    audio = []
    if args.from_files:
        audio = [Path(p) for p in args.from_files]
        for p in audio:
            if not p.is_file():
                raise SystemExit(f"ruby-voiceprint: no such file: {p}")
    else:
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        total = max(1, int(args.samples))
        print(f"Enrolling from {total} samples of {args.seconds:g}s. Speak normally.")
        for i in range(total):
            for attempt in (1, 2):
                print(f"  sample {i + 1}/{total}: speak now…", flush=True)
                clip = record_sample(args.seconds)
                try:
                    level = rms(read_wav(clip))
                except Exception:
                    level = 0.0
                if level >= MIN_RMS:
                    audio.append(clip)
                    break
                print("    too quiet — try again, a bit closer to the mic")
            else:
                print("    skipped (silence)")
        if not audio:
            print("ruby-voiceprint: no usable samples — nothing saved", file=sys.stderr)
            return 1

    vectors, kept = [], []
    for path in audio:
        try:
            vectors.append(embed(read_wav(path)))
            kept.append(path)
        except Exception as exc:
            print(f"  skipped {path.name}: {exc}", file=sys.stderr)
    if len(vectors) < 2:
        print("ruby-voiceprint: need at least 2 usable samples", file=sys.stderr)
        return 1

    centroid, spread = profile_from(vectors)
    if not np.all(np.isfinite(centroid)) or not np.all(np.isfinite(spread)):
        print("ruby-voiceprint: samples unreadable — nothing saved", file=sys.stderr)
        return 1

    dists = [voice_distance(v, centroid, spread) for v in vectors]
    self_scores = [voice_similarity(d) for d in dists]
    worst = min(self_scores)
    # Margin below the weakest genuine sample; clamped so a sloppy enrollment
    # cannot lock him out of his own assistant.
    threshold = max(0.55, min(0.90, worst - 0.10))

    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": FEATURE_VERSION,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "samples": len(vectors),
        "dimensions": int(centroid.size),
        "threshold": round(threshold, 3),
        "self_scores": [round(float(s), 3) for s in self_scores],
        "centroid": [round(float(v), 6) for v in centroid],
        "scale": [round(float(v), 6) for v in spread],
    }
    PROFILE_PATH.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
    os.chmod(PROFILE_PATH, 0o600)

    if not args.from_files:
        for path in audio:
            try:
                path.unlink()
            except OSError:
                pass

    print(f"\nEnrolled from {len(vectors)} samples ({payload['dimensions']} dims).")
    print(f"Self-similarity: {', '.join(f'{s:.2f}' for s in self_scores)}")
    print(f"Threshold: {threshold:.2f}")
    if worst < 0.72:
        print("  warning: samples varied a lot — re-enroll somewhere quieter if the")
        print("           gate rejects you later (ruby-voiceprint.py test <file.wav>).")
    print(f"Profile: {PROFILE_PATH}")
    return 0


# --------------------------------------------------------------------------- #
# Verify
# --------------------------------------------------------------------------- #
def score_file(path: Path):
    profile = load_profile()
    if profile is None:
        return None, None
    vec = embed(read_wav(path))
    dist = voice_distance(vec, profile["centroid"], profile["scale"])
    return voice_similarity(dist), profile


def safe_score(path: Path):
    """score_file that reports unusable audio instead of dumping a traceback."""
    try:
        return score_file(path)
    except Exception as exc:
        print(f"ruby-voiceprint: cannot read {path}: {exc}", file=sys.stderr)
        return None, None


def cmd_test(args) -> int:
    path = Path(args.file)
    if not path.is_file():
        print(f"ruby-voiceprint: no such file: {path}", file=sys.stderr)
        return 2
    result = safe_score(path)
    if result[0] is None:
        print("No usable profile or audio. Enroll with: ruby-voiceprint.py enroll")
        return 3
    sim, profile = result
    threshold = effective_threshold(profile)
    verdict = "MATCH" if sim >= threshold else "not you"
    print(f"file:      {path}")
    print(f"score:     {sim:.3f}")
    print(f"threshold: {threshold:.2f}")
    print(f"verdict:   {verdict}")
    return 0


def cmd_score(args) -> int:
    path = Path(args.file)
    if not path.is_file():
        return 2
    result = safe_score(path)
    if result[0] is None:
        print("0.000")
        return 3
    sim, profile = result
    print(f"{sim:.3f}")
    return 0 if sim >= effective_threshold(profile) else 1


def cmd_status(_args) -> int:
    profile = load_profile()
    conf = read_conf(WAKE_CONF)
    enabled = (conf.get("VOICEPRINT", "0") or "0").strip().lower() in ("1", "true", "yes", "on")
    if profile is None:
        print("voiceprint: not enrolled")
        print(f"gate:      {'on' if enabled else 'off'} (no effect until you enroll)")
        return 0
    print("voiceprint: enrolled")
    print(f"  created:   {profile.get('created', '?')}")
    print(f"  samples:   {profile.get('samples', '?')}")
    print(f"  threshold: {effective_threshold(profile):.2f}"
          + (" (from wake.conf)" if (conf.get("VOICEPRINT_THRESHOLD") or "").strip() else ""))
    print(f"  gate:      {'on' if enabled else 'off'} (VOICEPRINT in wake.conf)")
    print(f"  profile:   {PROFILE_PATH}")
    return 0


def cmd_toggle(value: str) -> int:
    set_conf(WAKE_CONF, "VOICEPRINT", value)
    print(f"voiceprint gate {'enabled' if value == '1' else 'disabled'} in {WAKE_CONF}")
    print("Restart the listener for it to take effect: systemctl --user restart ruby.service")
    return 0


def cmd_forget(_args) -> int:
    if PROFILE_DIR.exists():
        shutil.rmtree(PROFILE_DIR, ignore_errors=True)
    print("voiceprint profile removed")
    return 0


def _synthetic_voice(f0: float, formants, seed: int, seconds: float = 2.0) -> np.ndarray:
    """A crude test 'speaker': harmonic stack through three formant peaks."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    vibrato = 1.0 + 0.01 * np.sin(2 * math.pi * 5.0 * t)
    out = np.zeros_like(t)
    for h in range(1, 18):
        if f0 * h > SAMPLE_RATE / 2 - 200:
            break
        freq = f0 * h * vibrato
        amp = sum(0.6 * np.exp(-((freq - fc) ** 2) / (2 * bw ** 2)) for fc, bw in formants)
        out += (0.05 + amp) / h * np.sin(2 * math.pi * freq * t + rng.random() * 6.28)
    syllable = 0.55 + 0.45 * np.sin(2 * math.pi * 3.2 * t) ** 2
    out *= syllable
    out += rng.normal(0, 0.004, size=t.size)
    return (0.3 * out / max(1e-6, np.abs(out).max())).astype(np.float32)


def _write_wav(path: Path, x: np.ndarray) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


def cmd_selftest(_args) -> int:
    """Verify the matcher separates two different voices, without a microphone."""
    a_formants = [(650, 90), (1100, 120), (2400, 180)]
    b_formants = [(420, 80), (1900, 130), (2900, 200)]
    with tempfile.TemporaryDirectory(prefix="ruby-vp-test-") as td:
        tmp = Path(td)
        vecs = {}
        clips = (
            ("a1", 118.0, a_formants, 1),
            ("a2", 124.0, a_formants, 2),
            ("a3", 120.0, a_formants, 5),
            ("b1", 208.0, b_formants, 3),
            ("b2", 214.0, b_formants, 4),
        )
        for name, f0, formants, seed in clips:
            p = tmp / f"{name}.wav"
            _write_wav(p, _synthetic_voice(f0, formants, seed))
            vecs[name] = embed(read_wav(p))

        centroid, spread = profile_from([vecs["a1"], vecs["a2"], vecs["a3"]])
        same = min(voice_similarity(voice_distance(vecs[n], centroid, spread))
                   for n in ("a1", "a2", "a3"))
        other = max(voice_similarity(voice_distance(vecs[n], centroid, spread))
                    for n in ("b1", "b2"))
        ok = same - other > 0.25
        print(f"same speaker : {same:.3f} (lowest genuine sample)")
        print(f"other speaker: {other:.3f} (highest impostor)")
        print(f"separation   : {same - other:.3f} (need > 0.25)")
        print("voiceprint selftest:", "PASS" if ok else "FAIL")
        return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(prog="ruby-voiceprint.py", description=__doc__)
    sub = parser.add_subparsers(dest="cmd")

    p_enroll = sub.add_parser("enroll", help="record (or import) samples and build a profile")
    p_enroll.add_argument("--samples", type=int, default=4)
    p_enroll.add_argument("--seconds", type=float, default=3.0)
    p_enroll.add_argument("--from-files", nargs="+", metavar="WAV")
    p_enroll.set_defaults(func=enroll)

    p_test = sub.add_parser("test", help="score one recording")
    p_test.add_argument("file")
    p_test.set_defaults(func=cmd_test)

    p_score = sub.add_parser("score", help="machine-readable score (for the wake gate)")
    p_score.add_argument("file")
    p_score.set_defaults(func=cmd_score)

    sub.add_parser("status", help="show profile and gate state").set_defaults(func=cmd_status)
    sub.add_parser("enable", help="turn the wake gate on").set_defaults(func=lambda _a: cmd_toggle("1"))
    sub.add_parser("disable", help="turn the wake gate off").set_defaults(func=lambda _a: cmd_toggle("0"))
    sub.add_parser("forget", help="delete the profile").set_defaults(func=cmd_forget)
    sub.add_parser("selftest", help="check the matcher separates voices").set_defaults(func=cmd_selftest)

    args = parser.parse_args()
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    try:
        return args.func(args)
    except BrokenPipeError:
        return 0
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
