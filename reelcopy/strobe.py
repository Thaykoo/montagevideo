"""Effet « fond qui défile » : une personne détourée reste fixe pendant que le décor derrière elle
change toutes les 2-3 images (ou, sans personne, montage éclair de plusieurs vidéos)."""
import subprocess

import cv2
import numpy as np

from .ffmpeg_utils import FFMPEG


def _reader(path, start, W, H, fps, duration, crop=None):
    """Images RGB d'une vidéo, recadrée pour remplir W×H (comme le rendu final)."""
    args = [FFMPEG, "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, start):.3f}", "-i", path,
            "-t", f"{duration:.3f}", "-an",
            "-vf", f"fps={fps},{crop + ',' if crop else ''}scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}",
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    size = W * H * 3
    last = None
    try:
        while True:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            last = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
            yield last
    finally:
        proc.stdout.close()
        proc.kill()
        proc.wait()
    while last is not None:  # vidéo trop courte : on fige la dernière image
        yield last
    if last is None:
        while True:
            yield np.zeros((H, W, 3), np.uint8)


def render(out_path, W, H, fps, duration, interval, backgrounds, subject=None, subject_filter="bw"):
    """backgrounds : liste de (fichier, début[, recadrage]). subject : (fichier, début[, recadrage]) ou None.
    interval : durée (s) de chaque décor avant de passer au suivant."""
    n = max(1, int(round(duration * fps)))
    step = max(1, int(round(interval * fps)))
    bgs = [_reader(b[0], b[1], W, H, fps, duration + 1, b[2] if len(b) > 2 else None) for b in backgrounds] or [None]
    subj = _reader(subject[0], subject[1], W, H, fps, duration + 1, subject[2] if len(subject) > 2 else None) \
        if subject else None
    enc = subprocess.Popen([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo",
                            "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "15", "-pix_fmt", "yuv420p",
                            out_path], stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    alpha = None
    sw = 512  # le détourage se calcule en petit puis s'agrandit (rapide, bords doux)
    sh_ = max(2, int(round(H * sw / W)))
    try:
        for f in range(n):
            k = (f // step) % len(bgs)
            bg = next(bgs[k]) if bgs[k] is not None else np.zeros((H, W, 3), np.uint8)
            if subj is not None:
                from .segment import person_alpha
                fr = next(subj)
                small = cv2.resize(fr, (sw, sh_), interpolation=cv2.INTER_AREA)
                alpha = person_alpha(small, alpha, smooth=0.4)
                a = cv2.resize(alpha, (W, H), interpolation=cv2.INTER_LINEAR)[..., None]
                fg = fr
                if subject_filter == "bw":
                    g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
                    g = cv2.convertScaleAbs(g, alpha=1.1, beta=-10)
                    fg = cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)
                img = (fg.astype(np.float32) * a + bg.astype(np.float32) * (1 - a)).astype(np.uint8)
            else:
                img = bg
            enc.stdin.write(np.ascontiguousarray(img).tobytes())
    finally:
        enc.stdin.close()
        err = enc.stderr.read().decode(errors="ignore")
        enc.wait()
        for g in bgs + [subj]:
            if g is not None:
                g.close()
    if enc.returncode != 0:
        raise RuntimeError("Encodage de l'effet « fond qui défile » impossible : " + err[-300:])
    return out_path
