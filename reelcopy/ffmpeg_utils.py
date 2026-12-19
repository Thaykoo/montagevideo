"""Petites fonctions autour de FFmpeg (binaire fourni par imageio-ffmpeg si absent du système)."""
import json
import os
import re
import shutil
import subprocess

import numpy as np


def ffmpeg_exe() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


FFMPEG = ffmpeg_exe()


class FFmpegError(RuntimeError):
    pass


def run(args, timeout=None):
    """Lance ffmpeg et lève une erreur lisible en cas d'échec."""
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise FFmpegError(proc.stderr.strip()[-2000:] or "ffmpeg a échoué")
    return proc


def probe(path: str) -> dict:
    """Infos d'une vidéo : durée, fps, largeur, hauteur (après rotation), présence d'audio."""
    proc = subprocess.run([FFMPEG, "-hide_banner", "-i", path], capture_output=True, text=True)
    err = proc.stderr
    info = {"duration": 0.0, "fps": 30.0, "width": 0, "height": 0, "has_audio": False}
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if m:
        h, mi, s = m.groups()
        info["duration"] = int(h) * 3600 + int(mi) * 60 + float(s)
    vline = next((l for l in err.splitlines() if "Video:" in l), None)
    if vline is None:
        raise FFmpegError("Aucune piste vidéo trouvée dans ce fichier.")
    m = re.search(r"(\d+(?:\.\d+)?)\s*fps", vline)
    if m:
        info["fps"] = float(m.group(1))
    else:
        m = re.search(r"(\d+(?:\.\d+)?)\s*tbr", vline)
        if m:
            info["fps"] = float(m.group(1))
    m = re.search(r",\s*(\d{2,5})x(\d{2,5})", vline)
    if m:
        info["width"], info["height"] = int(m.group(1)), int(m.group(2))
    rot = re.search(r"rotation of (-?\d+(?:\.\d+)?)", err) or re.search(r"rotate\s*:\s*(-?\d+)", err)
    if rot and abs(round(float(rot.group(1)))) % 180 == 90:
        info["width"], info["height"] = info["height"], info["width"]
    info["has_audio"] = "Audio:" in err
    mc = re.search(r"Video:\s*([a-z0-9_]+)", vline)
    info["vcodec"] = mc.group(1) if mc else ""
    if info["fps"] <= 0 or info["fps"] > 240:
        info["fps"] = 30.0
    return info


def iter_frames(path: str, width: int, height: int, fps: float, start: float = None, duration: float = None,
                gray: bool = False, flags: str = "area"):
    """Décode la vidéo en images numpy (RGB ou gris) à taille et cadence fixes."""
    args = [FFMPEG, "-hide_banner", "-loglevel", "error"]
    if start is not None:
        args += ["-ss", f"{max(0.0, start):.3f}"]
    args += ["-i", path]
    if duration is not None:
        args += ["-t", f"{duration:.3f}"]
    pix = "gray" if gray else "rgb24"
    args += ["-an", "-vf", f"fps={fps},scale={width}:{height}:flags={flags}", "-f", "rawvideo", "-pix_fmt", pix, "-"]
    ch = 1 if gray else 3
    size = width * height * ch
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=size * 4)
    try:
        while True:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            arr = np.frombuffer(buf, dtype=np.uint8)
            yield arr.reshape((height, width)) if gray else arr.reshape((height, width, 3))
    finally:
        proc.stdout.close()
        proc.kill()
        proc.wait()


def thumbnail(path: str, t: float, out: str, width: int = 270):
    os.makedirs(os.path.dirname(out), exist_ok=True)
    run(["-ss", f"{max(0.0, t):.3f}", "-i", path, "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "4", out])


def _np_default(o):
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(f"{type(o).__name__} non sérialisable")


def dump_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1, default=_np_default)
    os.replace(tmp, path)


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)
