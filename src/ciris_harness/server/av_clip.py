"""Real encoded media for a call: an H.264 clip and an Opus track, cut into the frames a client sends.

`make` encodes a source video with ffmpeg once per profile and stores it as a list of access units; a member
(`av_member.py`) sends them on the call's socket at their frame rate, looping. The clip opens on an IDR and holds
no B-frames, so a loop is seamless and "decodable" can be read from which frames arrived: a frame decodes when its
keyframe and every frame since arrived.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Dict, List

#: width, height, fps, kbit/s: what a client sends for a thumbnail, a tile, a full window and a full screen.
PROFILES: Dict[str, Any] = {
    "thumb": (320, 240, 15, 120),
    "360p": (640, 360, 30, 400),
    "540p": (960, 540, 30, 900),
    "720p": (1280, 720, 30, 1500),
    "1080p": (1920, 1080, 30, 3000),
    "1080p5": (1920, 1080, 30, 5000),
}
GOP_S, CLIP_S = 2, 10


def _nals(buf: bytes) -> List[int]:
    """The offset of each start code."""
    out, i = [], buf.find(b"\0\0\1")
    while i >= 0:
        out.append(i - 1 if i and buf[i - 1] == 0 else i)
        i = buf.find(b"\0\0\1", i + 3)
    return out


def access_units(buf: bytes) -> List[bytes]:
    """An Annex B stream with access unit delimiters (NAL type 9), one entry a frame."""
    cuts = []
    for at in _nals(buf):
        k = at + (4 if buf[at:at + 4] == b"\0\0\0\1" else 3)
        if buf[k] & 0x1F == 9:
            cuts.append(at)
    return [buf[a:b] for a, b in zip(cuts, cuts[1:] + [len(buf)])]


def is_key(au: bytes) -> bool:
    for at in _nals(au):
        k = at + (4 if au[at:at + 4] == b"\0\0\0\1" else 3)
        if au[k] & 0x1F == 5:
            return True
    return False


def ogg_packets(buf: bytes) -> List[bytes]:
    """The packets of a one-stream Ogg file."""
    out, at, part = [], 0, b""
    while buf[at:at + 4] == b"OggS":
        n = buf[at + 26]
        lace = buf[at + 27:at + 27 + n]
        p = at + 27 + n
        for x in lace:
            part += buf[p:p + x]
            p += x
            if x < 255:
                out.append(part)
                part = b""
        at = p
    return out


def _ff(*args: str) -> None:
    got = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], capture_output=True, text=True)
    if got.returncode:
        raise RuntimeError(f"ffmpeg {' '.join(args)[:200]}: {got.stderr[-500:]}")


def make(source: Path, out: Path, names: List[str]) -> Dict[str, Path]:
    """`<out>/<profile>.h264` with its index, and `<out>/audio.opus`, made once."""
    out.mkdir(parents=True, exist_ok=True)
    for name in names:
        if name not in PROFILES or (out / f"{name}.json").exists():
            continue
        w, h, fps, kbit = PROFILES[name]
        raw = out / f"{name}.h264"
        _ff("-stream_loop", "-1", "-i", str(source), "-t", str(CLIP_S), "-an", "-vf", f"scale={w}:{h},fps={fps}",
            "-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency", "-profile:v", "main", "-pix_fmt",
            "yuv420p", "-b:v", f"{kbit}k", "-maxrate", f"{kbit}k", "-bufsize", f"{kbit}k", "-g", str(fps * GOP_S),
            "-keyint_min", str(fps * GOP_S), "-sc_threshold", "0", "-bf", "0", "-x264-params",
            "aud=1:repeat-headers=1:sliced-threads=0", "-f", "h264", str(raw))
        aus = access_units(raw.read_bytes())
        doc = {"fps": fps, "sizes": [len(a) for a in aus], "keys": [i for i, a in enumerate(aus) if is_key(a)],
               "kbit": round(sum(map(len, aus)) * 8 / 1000 / (len(aus) / fps), 1)}
        (out / f"{name}.json").write_text(json.dumps(doc))
    if not (out / "audio.json").exists():
        # A voice-like signal (no voice recording is kept here): shaped noise at a syllable rate.
        _ff("-f", "lavfi", "-i", f"anoisesrc=color=pink:r=48000:d={CLIP_S},lowpass=f=3400,tremolo=f=4:d=0.9",
            "-c:a", "libopus", "-b:a", "32k", "-vbr", "on", "-frame_duration", "20", str(out / "audio.opus"))
        pk = ogg_packets((out / "audio.opus").read_bytes())[2:]
        (out / "audio.bin").write_bytes(b"".join(pk))
        (out / "audio.json").write_text(json.dumps({"fps": 50, "sizes": [len(p) for p in pk], "keys": [],
                                                    "kbit": round(sum(map(len, pk)) * 8 / 1000 / (len(pk) / 50), 1)}))
    return {n: out / f"{n}.json" for n in names}


def load(folder: Path, name: str) -> Dict[str, Any]:
    """{fps, frames, keys}. `key<bytes>x<delta>` is a synthetic shape: a keyframe of that size every 2 s and
    deltas of `delta` bytes, 30 a second, for finding the size at which a keyframe stops arriving."""
    if name.startswith("key") and "x" in name:
        k, d = (int(x) for x in name[3:].split("x"))
        blob = bytes((i * 131 + (i >> 8)) & 255 for i in range(max(k, d)))
        return {"fps": 30, "frames": [blob[:k]] + [blob[:d]] * 59, "keys": {0}}
    doc = json.loads((folder / f"{name}.json").read_text())
    raw = (folder / ("audio.bin" if name == "audio" else f"{name}.h264")).read_bytes()
    frames, at = [], 0
    for n in doc["sizes"]:
        frames.append(raw[at:at + n])
        at += n
    return {"fps": doc["fps"], "frames": frames, "keys": set(doc["keys"])}
