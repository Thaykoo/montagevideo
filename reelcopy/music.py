"""Découpe selon la musique : on écoute le son et on coupe sur les coups (kick, caisse claire…).

- les passages « forts » (le drop, les « HARD ! ») : une coupe à chaque coup ;
- les passages calmes : un seul plan (coupé en deux seulement s'il est très long).
"""
import subprocess

import numpy as np

from .ffmpeg_utils import FFMPEG

SR = 22050
HOP = 220   # 10 ms
WIN = 1024


def load_audio(path, start=0.0, duration=None):
    args = [FFMPEG, "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}", "-i", path]
    if duration:
        args += ["-t", f"{duration:.3f}"]
    args += ["-vn", "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"]
    raw = subprocess.run(args, capture_output=True, timeout=300).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0


def _features(x):
    n = max(0, (len(x) - WIN) // HOP)
    if n < 10:
        return None
    w = np.hanning(WIN).astype(np.float32)
    idx = np.arange(WIN)[None, :] + HOP * np.arange(n)[:, None]
    S = np.abs(np.fft.rfft(x[idx] * w, axis=1))
    logS = np.log1p(S * 10)
    flux = np.r_[0.0, np.maximum(0, np.diff(logS, axis=0)).sum(1)]
    rms = np.sqrt((x[idx] ** 2).mean(1))
    t = np.arange(n) * HOP / SR
    return t, flux / max(flux.max(), 1e-9), rms / max(rms.max(), 1e-9)


def analyze(path, duration, start=0.0):
    """Renvoie (onsets, sections). onsets : [(t, force)] ; sections : [(début, fin, fort?)]."""
    x = load_audio(path, start, duration)
    f = _features(x)
    if f is None:
        return [], [(0.0, duration, False)]
    t, flux, rms = f
    n = len(t)
    # coups = pics de « nouveauté » spectrale
    onsets = []
    for i in range(4, n - 4):
        if flux[i] >= 0.2 and flux[i] == flux[i - 4:i + 5].max():
            onsets.append((float(t[i]), float(flux[i])))
    # énergie lissée (≈ 0,25 s) → passages forts / calmes
    k = 25
    env = np.convolve(rms, np.ones(k) / k, mode="same")
    lo, hi = np.percentile(env, 15), np.percentile(env, 95)
    thr = lo + 0.45 * (hi - lo)
    strong = env > thr
    # on ignore les micro-trous (< 0,2 s) et les micro-passages (< 0,35 s)
    strong = _clean(strong, 20, True)
    strong = _clean(strong, 35, False)
    sections, i = [], 0
    while i < n:
        j = i
        while j < n and strong[j] == strong[i]:
            j += 1
        sections.append([float(t[i]), float(t[j - 1] + HOP / SR), bool(strong[i])])
        i = j
    # un passage fort démarre sur son premier coup (pas avant)
    for s in sections:
        if s[2]:
            near = [o for o, _ in onsets if s[0] - 0.15 <= o <= s[0] + 0.25]
            if near:
                s[0] = near[0]
    for a, b in zip(sections, sections[1:]):
        a[1] = b[0]
    sections[0][0], sections[-1][1] = 0.0, float(duration)
    return onsets, [tuple(s) for s in sections]


def _clean(mask, min_len, value):
    """Remplace les suites de `value` plus courtes que min_len par l'autre valeur."""
    m = mask.copy()
    i, n = 0, len(m)
    while i < n:
        j = i
        while j < n and m[j] == m[i]:
            j += 1
        if m[i] == value and j - i < min_len and i > 0 and j < n:
            m[i:j] = not value
        i = j
    return m


def cut_points(onsets, sections, min_gap=0.17, calm_max=2.6, every=1, per=0):
    """Coupes : chaque coup des passages forts (ou 1 sur `every`, pour avoir moins de vidéos à trouver) ;
    un plan par passage calme (deux s'il est trop long). Renvoie [(début, fin, fort?)]."""
    out = []
    for a, b, hard in sections:
        if hard:
            cuts = [a]
            for o, force in onsets:
                if a + min_gap <= o <= b - min_gap and force >= 0.4 and o - cuts[-1] >= min_gap:
                    cuts.append(o)
            if per:
                # `per` plans de même longueur, chaque coupe calée sur le coup le plus proche
                hits, chosen = cuts[1:], [a]
                for j in range(1, per):
                    target = a + j * (b - a) / per
                    cand = [o for o in hits if o - chosen[-1] >= 0.3 and b - o >= 0.3]
                    if cand:
                        chosen.append(min(cand, key=lambda o: abs(o - target)))
                cuts = chosen
            elif every > 1:
                cuts = cuts[::every]
                # pas de petit bout tout seul à la fin du passage
                if len(cuts) > 1 and b - cuts[-1] < 0.2:
                    cuts.pop()
            cuts.append(b)
        else:
            cuts = [a, b]
            if b - a > calm_max:
                mid = [(force, o) for o, force in onsets if a + 1.0 <= o <= b - 1.0]
                if mid:
                    cuts = [a, max(mid)[1], b]
        out += [(cuts[k], cuts[k + 1], hard) for k in range(len(cuts) - 1)]
    return out


def best_cut_points(onsets, sections, video_cuts, duration, min_len=0.3, long_max=2.6, snap=0.1):
    """« Meilleur découpage » : coupes sur les VRAIS coups forts de la musique (pas sur chaque
    charleston, qui donnerait des plans de 0,2 s), jamais moins de `min_len` entre deux coupes ;
    là où la musique ne donne rien (passage calme, trou de plus de `long_max` s), on reprend les
    coupes de la vidéo d'origine, recalées sur le coup le plus proche. Renvoie [(début, fin, fort?)]."""
    def hard_at(t):
        return any(a <= t < b and h for a, b, h in sections)

    strong = [(o, f) for o, f in onsets if hard_at(o)]
    forces = sorted(f for _, f in strong)
    # seuil relatif à la chanson : nettement au-dessus du coup « normal » du passage fort
    thr = max(0.5, forces[len(forces) // 2] + 0.2) if forces else 1.0
    cuts = []
    for o, f in sorted(strong, key=lambda x: -x[1]):
        if f < thr:
            break
        if o >= min_len and duration - o >= min_len and all(abs(o - c) >= min_len for c in cuts):
            cuts.append(o)

    def fits(t):
        return min_len <= t <= duration - min_len and all(abs(t - c) >= min_len for c in cuts)

    # coupes de la vidéo : dans les passages calmes, et dans les trous trop longs sans coup fort
    for v in sorted(video_cuts):
        near = [o for o, _ in onsets if abs(o - v) <= snap]
        t = min(near, key=lambda o: abs(o - v)) if near else v
        bounds = [0.0] + sorted(cuts) + [duration]
        gap = next((b - a for a, b in zip(bounds, bounds[1:]) if a <= t < b), 0)
        if (not hard_at(t) or gap > long_max) and fits(t):
            cuts.append(t)
    bounds = [0.0] + sorted(cuts) + [float(duration)]
    return [(a, b, hard_at((a + b) / 2)) for a, b in zip(bounds, bounds[1:])]
