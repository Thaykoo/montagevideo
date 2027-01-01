"""Analyse d'une vidéo de référence : découpe en plans + effets de chaque plan.

Détecte :
  - les coupes franches (méthode adaptative, robuste aux mouvements rapides)
  - les fondus enchaînés (dissolve), les passages au noir / au blanc, les flashs blancs
  - les fondus d'entrée / sortie (depuis/vers noir ou blanc)
  - le zoom (avant / arrière) et les tremblements (shake) via le flux optique
  - le look de chaque plan (N&B, saturation, teinte, contraste, luminosité, vignettage)
"""
import cv2
import numpy as np

from . import color
from .ffmpeg_utils import iter_frames, probe

AN_W = 192  # largeur d'analyse
TINY_W = 48


def _even(x):
    return max(2, int(round(x / 2)) * 2)


def analyze(path: str, progress=lambda p, msg="": None, sensitivity: float = 1.0):
    info = probe(path)
    fps = min(info["fps"], 60.0)
    w, h = info["width"], info["height"]
    if not w or not h:
        raise ValueError("Impossible de lire la taille de la vidéo.")
    aw, ah = AN_W, _even(AN_W * h / w)
    tw, th = TINY_W, _even(TINY_W * h / w)
    est_frames = max(1, int(info["duration"] * fps))

    stats, scores, lum = [], [], []
    tiny = []
    scale, tx, ty, valid = [], [], [], []
    prev_hsv = prev_gray = None
    grays = []

    for i, rgb in enumerate(iter_frames(path, aw, ah, fps)):
        stats.append(color.frame_stats(rgb))
        small = cv2.resize(rgb, (tw, th), interpolation=cv2.INTER_AREA)
        tiny.append(small.astype(np.float32) / 255.0)
        hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV).astype(np.float32)
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        lum.append(float(gray.mean()) / 255.0)
        grays.append(gray)
        if prev_hsv is None:
            scores.append(0.0)
            scale.append(1.0); tx.append(0.0); ty.append(0.0); valid.append(False)
        else:
            d = np.abs(hsv - prev_hsv)
            d[..., 0] = np.minimum(d[..., 0], 180 - d[..., 0]) * (255.0 / 90.0)
            scores.append(float(d.mean()))
            s, x, y, ok = _motion(prev_gray, gray)
            scale.append(s); tx.append(x / aw); ty.append(y / aw); valid.append(ok)
        prev_hsv, prev_gray = hsv, gray
        if i % 15 == 0:
            progress(min(0.95, 0.05 + 0.85 * i / est_frames), "Analyse des images…")

    n = len(stats)
    if n < 2:
        raise ValueError("Vidéo trop courte ou illisible.")
    fd = {
        "stats": np.array(stats),
        "score": np.array(scores),
        "lum": np.array(lum),
        "scale": np.array(scale),
        "tx": np.array(tx),
        "ty": np.array(ty),
        "valid": np.array(valid),
    }
    progress(0.92, "Détection des coupes et transitions…")
    tiny = np.array(tiny)
    fd["neg"] = detect_negative(tiny)
    fd["tiny"] = np.stack([cv2.resize(t, (16, max(2, int(16 * t.shape[0] / t.shape[1])))) for t in tiny]).astype(np.float16)
    shots = detect_shots(fd, tiny, fps, sensitivity)
    shots = merge_strobe(fd, tiny, fps, shots)
    # sauts de zoom entre plans « suite » (zoom par à-coups sur les temps forts)
    jumps = np.ones(n)
    meanl = frame_mean_l(fd, 0, n)
    for i in range(1, len(shots)):
        if shots[i].get("continues"):
            a, b = boundary_frames(fd, shots[i - 1], shots[i], meanl)
            jumps[shots[i]["start_f"]] = measure_jump(grays[a], grays[b])
    fd["jumps"] = jumps
    shots = finalize(fd, fps, shots)
    meta = {
        "fps": fps,
        "frames": n,
        "duration": n / fps,
        "width": w,
        "height": h,
        "has_audio": info["has_audio"],
    }
    return meta, fd, shots


def _motion(prev, cur):
    pts = cv2.goodFeaturesToTrack(prev, maxCorners=160, qualityLevel=0.01, minDistance=6)
    if pts is None or len(pts) < 12:
        return 1.0, 0.0, 0.0, False
    nxt, st, _ = cv2.calcOpticalFlowPyrLK(prev, cur, pts, None, winSize=(15, 15), maxLevel=3)
    good = st.ravel() == 1
    if good.sum() < 12:
        return 1.0, 0.0, 0.0, False
    m, inl = cv2.estimateAffinePartial2D(pts[good], nxt[good], method=cv2.RANSAC, ransacReprojThreshold=2.0)
    if m is None or inl is None or inl.sum() < 10:
        return 1.0, 0.0, 0.0, False
    s = float(np.hypot(m[0, 0], m[1, 0]))
    if not 0.85 < s < 1.15:
        return 1.0, 0.0, 0.0, False
    return s, float(m[0, 2]), float(m[1, 2]), True


def detect_negative(tiny):
    """Images en négatif (1 à 3 images) glissées dans un plan : l'image inversée ressemble à la scène
    d'avant, et la même scène reprend juste après."""
    n = len(tiny)
    neg = np.zeros(n, dtype=bool)
    diff = lambda x, y: float(np.abs(x - y).mean())
    t = 1
    while t < n - 1:
        ref = tiny[t - 1]
        d = diff(tiny[t], ref)
        if d > 0.15 and diff(1 - tiny[t], ref) < 0.45 * d:
            run = 1
            while t + run < n and run < 3 and diff(1 - tiny[t + run], ref) < 0.45 * diff(tiny[t + run], ref):
                run += 1
            after = t + run
            if after < n and diff(tiny[after], ref) < 0.4 * d:
                neg[t:after] = True
                t = after
                continue
        t += 1
    return neg


def detect_negative_lead(tiny, neg=None, max_run=8):
    """Images en négatif juste APRÈS une coupe (effet « flash négatif » qui ouvre un plan) :
    une courte série d'images dont l'inverse ressemble à la scène qui suit, différente de ce qui
    précède. Renvoie le masque de ces images (elles font partie du plan suivant)."""
    n = len(tiny)
    lead = np.zeros(n, dtype=bool)
    diff = lambda x, y: float(np.abs(x - y).mean())
    t = 1
    while t < n - 1:
        if neg is not None and neg[t]:
            t += 1
            continue
        run = 0
        # longueur de la série : tant que l'image ressemble à la précédente de la série
        while t + run < n and run < max_run and (run == 0 or diff(tiny[t + run], tiny[t + run - 1]) < 0.12):
            run += 1
        after = t + run
        if 0 < run <= max_run and after < n:
            ref = tiny[after]
            d_ok = [diff(1 - tiny[k], ref) < 0.5 * diff(tiny[k], ref) and diff(tiny[k], ref) > 0.12
                    for k in (t, after - 1)]
            if all(d_ok) and diff(tiny[t], tiny[t - 1]) > 0.1:
                lead[t:after] = True
                t = after
                continue
        t += 1
    return lead


def measure_jump(ga, gb):
    """Facteur de zoom entre deux images de la même scène (b est-elle zoomée par rapport à a ?)."""
    h, w = ga.shape
    best_s, best = 1.0, -1.0
    for crop, scales in ((0.4, np.arange(0.62, 2.31, 0.04)),):
        cw, ch = int(w * crop), int(h * crop)
        tpl = ga[(h - ch) // 2:(h + ch) // 2, (w - cw) // 2:(w + cw) // 2]
        for sc in scales:
            t = cv2.resize(tpl, None, fx=sc, fy=sc, interpolation=cv2.INTER_LINEAR)
            if t.shape[0] >= h or t.shape[1] >= w or t.shape[0] < 8:
                continue
            r = cv2.matchTemplate(gb, t, cv2.TM_CCOEFF_NORMED)
            mx = float(r.max())
            if mx > best:
                best, best_s = mx, float(sc)
    if best < 0.5 or abs(np.log(best_s)) < np.log(1.04):
        return 1.0
    return best_s


def merge_strobe(fd, tiny, fps, shots, max_len=0.2, min_count=6):
    """Rafale de coupes très courtes (≤ 0,2 s, au moins 6 d'affilée) = UN effet « stroboscope » :
    soit le décor change toutes les 2-3 images derrière une personne détourée qui reste fixe,
    soit c'est un montage ultra-rapide de plusieurs vidéos. Évite d'avoir 20 mini-plans à remplir."""
    out, i = [], 0
    while i < len(shots):
        j = i
        while j < len(shots) and shots[j]["kind"] == "clip" and shots[j]["duration"] <= max_len:
            j += 1
        run = shots[i:j]
        if len(run) >= min_count and np.median([r["duration"] for r in run]) <= 0.12:
            s0, e0 = run[0]["start_f"], run[-1]["end_f"]
            sh = shot_from_range(fd, fps, s0, e0, run[0]["transition"])
            fr = tiny[s0:e0]
            g = fr.mean(-1)
            hh, ww = g.shape[1:]
            std = g.std(0)
            center = std[int(hh * 0.3):, int(ww * 0.3):int(ww * 0.7)].mean()
            edges = np.concatenate([std[:, :int(ww * 0.18)].ravel(), std[:, int(ww * 0.82):].ravel()]).mean()
            cutout = bool(center < 0.55 * edges)
            sat = fr.max(-1) - fr.min(-1)
            c_sat = float(sat[:, int(hh * 0.3):, int(ww * 0.3):int(ww * 0.7)].mean())
            e_sat = float(np.concatenate([sat[:, :, :int(ww * 0.18)].ravel(), sat[:, :, int(ww * 0.82):].ravel()]).mean())
            sh.setdefault("effects", {})["strobe"] = {
                "interval": round(float(np.median([r["duration"] for r in run])), 3),
                "count": len(run),
                "cutout": cutout,
                "subject_bw": bool(cutout and c_sat < 0.08 and c_sat < 0.45 * e_sat),
            }
            sh["look_tags"] = ["Fond qui défile" if cutout else "Montage éclair"]
            out.append(sh)
            i = j
        else:
            out.append(shots[i])
            i += 1
    return out


def boundary_frames(fd, prev, sh, meanl):
    """Dernière image « propre » du plan d'avant et première du plan suivant (sans flash ni négatif)."""
    neg = fd.get("neg", np.zeros(len(meanl), dtype=bool))
    a = prev["end_f"] - 1
    while a > prev["start_f"] and (neg[a] or meanl[a] > 88):
        a -= 1
    b = sh["start_f"]
    while b < sh["end_f"] - 1 and (neg[b] or meanl[b] > 88):
        b += 1
    return a, b


def same_scene(fd, a, b):
    """Les images a et b montrent-elles la même scène (avant/après un flash) ?"""
    if "tiny" not in fd:
        return False
    A = fd["tiny"][a].astype(np.float32).mean(-1)
    B = fd["tiny"][b].astype(np.float32).mean(-1)
    A, B = A - A.mean(), B - B.mean()  # insensible aux changements d'exposition / N&B
    return float(np.abs(A - B).mean()) < 0.06


def finalize(fd, fps, shots):
    """Repère les plans qui continuent le précédent (après un flash) et le zoom continu sur ces groupes."""
    meanl = frame_mean_l(fd, 0, len(fd["score"]))
    neg = fd.get("neg", np.zeros(len(meanl), dtype=bool))
    for i, sh in enumerate(shots):
        if i == 0 or sh["kind"] != "clip" or shots[i - 1]["kind"] != "clip":
            sh["continues"] = False
            continue
        if sh.get("continues_locked"):
            continue
        a, b = boundary_frames(fd, shots[i - 1], sh, meanl)
        sh["continues"] = bool(same_scene(fd, a, b)) or bool(fd.get("jumps") is not None and fd["jumps"][sh["start_f"]] != 1.0)
    # zoom continu par groupe
    i = 0
    while i < len(shots):
        j = i + 1
        while j < len(shots) and shots[j].get("continues"):
            j += 1
        if j - i >= 2:
            s0, e0 = shots[i]["start_f"], shots[j - 1]["end_f"]
            sc = np.clip(fd["scale"][s0:e0], 0.95, 1.05).copy()
            bad = ~fd["valid"][s0:e0] | neg[s0:e0] | (meanl[s0:e0] > 88)
            bad[1:] |= bad[:-1].copy()
            for sh in shots[i:j]:  # pas de mouvement mesuré à travers une coupe
                bad[sh["start_f"] - s0] = True
            sc[bad] = 1.0
            if fd.get("jumps") is not None:  # saut de zoom à la coupe
                for sh in shots[i + 1:j]:
                    sc[sh["start_f"] - s0] = fd["jumps"][sh["start_f"]]
            cum = np.cumprod(sc)
            total = cum[-1]
            if abs(np.log(total)) > np.log(1.05) or cum.max() / cum.min() > 1.05:
                base = min(cum.min(), 1.0)
                for sh in shots[i:j]:
                    zf = float(cum[sh["start_f"] - s0] / base)
                    zt = float(cum[sh["end_f"] - 1 - s0] / base)
                    sh["effects"]["zoom"] = {"direction": "in" if zt >= zf else "out",
                                             "amount": round(max(zt, zf) / min(zt, zf), 3),
                                             "from": round(zf, 4), "to": round(zt, 4), "group": True}
        i = j
    return shots


def frame_mean_l(fd, s, e):
    st = fd["stats"][s:e]
    centers = (np.arange(color.HIST_BINS) + 0.5) * (100.0 / color.HIST_BINS)
    return (st[:, :color.HIST_BINS] * centers).sum(1) / np.maximum(st[:, color.I_N], 1)


def detect_shots(fd, tiny, fps, sensitivity=1.0):
    n = len(fd["score"])
    score = fd["score"]
    meanl = frame_mean_l(fd, 0, n)
    min_len = max(2, int(round(fps * 0.08)))
    thr_abs = 14.0 / sensitivity
    thr_ratio = 2.6 / max(sensitivity, 0.3)

    # 1) coupes franches, seuil adaptatif
    cuts = set()
    for t in range(1, n):
        lo, hi = max(1, t - 3), min(n, t + 4)
        nb = [score[k] for k in range(lo, hi) if k != t]
        avg = (sum(nb) / len(nb)) if nb else 0.0
        if score[t] >= thr_abs and (score[t] >= thr_ratio * (avg + 1.5) or score[t] >= 60 / sensitivity):
            cuts.add(t)

    neg = fd.get("neg", np.zeros(n, dtype=bool))
    lead = fd.get("neg_lead", np.zeros(n, dtype=bool))
    for t in range(1, n):
        if lead[t] and not lead[t - 1]:
            continue  # la coupe AVANT un négatif d'ouverture est une vraie coupe
        if neg[t] or (neg[t - 1] and not neg[t]):
            # coupe due à une image négative : on la retire si la scène reprend ensuite
            k = t
            while k < n and neg[k]:
                k += 1
            cuts.discard(t)
    # 2) zones noires / blanches
    dark = meanl < 6
    bright = meanl > 93
    for mask in (dark, bright):
        t = 0
        while t < n:
            if mask[t]:
                s = t
                while t < n and mask[t]:
                    t += 1
                if s > 0:
                    cuts.add(s)
                if t < n:
                    cuts.add(t)
            else:
                t += 1

    # 3) fondus enchaînés : l'image du milieu ≈ moyenne des deux plans
    W = max(3, int(round(fps * 0.2)))
    cand = np.zeros(n, dtype=bool)
    cut_arr = np.array(sorted(cuts)) if cuts else np.array([], dtype=int)
    for t in range(W, n - W):
        if cut_arr.size and np.any(np.abs(cut_arr - t) <= W):
            continue
        if dark[t - W] or dark[t + W] or bright[t - W] or bright[t + W]:
            continue
        # un passage vers le noir/blanc est un fondu d'entrée/sortie, pas un fondu enchaîné
        la, lb = fd["lum"][t - W], fd["lum"][t + W]
        if min(la, lb) < 0.12 or max(la, lb) > 0.9 or min(la, lb) < 0.35 * max(la, lb):
            continue
        A, B, M = tiny[t - W], tiny[t + W], tiny[t]
        dab = float(np.abs(A - B).mean())
        if dab < 0.10:
            continue
        res = float(np.abs(M - (A + B) / 2).mean())
        if res < 0.30 * dab and np.abs(M - A).mean() > 0.3 * dab and np.abs(M - B).mean() > 0.3 * dab:
            cand[t] = True
    dissolves = {}
    t = 0
    while t < n:
        if cand[t]:
            s = t
            while t < n and cand[t]:
                t += 1
            if t - s >= 3:
                c = (s + t) // 2
                dissolves[c] = float(np.clip((t - s + W) / fps, 0.2, 1.2))
                cuts.add(c)
        else:
            t += 1

    # 4) construction des plans en respectant une durée minimale
    bounds = [0]
    for c in sorted(cuts):
        if c - bounds[-1] >= min_len or dark[c] != dark[bounds[-1]] or bright[c] != bright[bounds[-1]]:
            bounds.append(c)
    if n - bounds[-1] < min_len and len(bounds) > 1 and not (dark[bounds[-1]] or bright[bounds[-1]]):
        bounds.pop()
    bounds.append(n)

    raw = []
    for s, e in zip(bounds[:-1], bounds[1:]):
        trans = {"type": "cut", "duration": 0.0}
        if s in dissolves:
            trans = {"type": "dissolve", "duration": dissolves[s]}
        raw.append([s, e, trans])

    # 5) flashs : plans très courts tout blancs (ou noirs) -> transition du plan suivant
    shots = []
    pending = None
    flash_max = max(2, int(round(fps * 0.17)))
    for s, e, trans in raw:
        ml = float(np.mean(meanl[s:e]))
        short = (e - s) <= flash_max
        if short and (ml > 85 or ml < 6) and s > 0:
            pending = (s, "flash" if ml > 85 else "dip_black", (e - s) / fps)
            continue
        if pending is not None:
            ps, ptype, pdur = pending
            s = ps
            trans = {"type": ptype, "duration": round(max(pdur * 2, 0.12), 3)}
            pending = None
        shots.append(shot_from_range(fd, fps, s, e, trans))
    if pending is not None and shots:
        last = shots[-1]
        shots[-1] = shot_from_range(fd, fps, last["start_f"], n, last["transition"])
    return finalize(fd, fps, shots)


def shot_from_range(fd, fps, s, e, transition=None):
    """Description complète d'un plan entre les images s (incluse) et e (exclue)."""
    transition = transition or {"type": "cut", "duration": 0.0}
    meanl = frame_mean_l(fd, s, e)
    med = float(np.median(meanl))
    kind = "clip"
    if med < 6:
        kind = "black"
    elif med > 93:
        kind = "white"

    effects = {}
    lo, hi = s, e
    if kind == "clip" and e - s >= 6:
        k = len(meanl)
        # fondu d'entrée
        if meanl[0] < 0.4 * med and meanl[0] < 25:
            j = 0
            while j < k // 2 and meanl[j] < 0.85 * med:
                j += 1
            if j >= 2:
                effects["fade_in"] = {"color": "black", "duration": round(j / fps, 3)}
                lo = s + j
        elif meanl[0] > med + 25 and meanl[0] > 80 and transition["type"] == "cut":
            j = 0
            while j < k // 2 and meanl[j] > med + 0.2 * (100 - med):
                j += 1
            if j >= 2:
                effects["fade_in"] = {"color": "white", "duration": round(j / fps, 3)}
                lo = s + j
        # fondu de sortie
        if meanl[-1] < 0.4 * med and meanl[-1] < 25:
            j = 0
            while j < k // 2 and meanl[k - 1 - j] < 0.85 * med:
                j += 1
            if j >= 2:
                effects["fade_out"] = {"color": "black", "duration": round(j / fps, 3)}
                hi = e - j
        elif meanl[-1] > med + 25 and meanl[-1] > 80:
            j = 0
            while j < k // 2 and meanl[k - 1 - j] > med + 0.2 * (100 - med):
                j += 1
            if j >= 2:
                effects["fade_out"] = {"color": "white", "duration": round(j / fps, 3)}
                hi = e - j
    if hi - lo < 1:
        lo, hi = s, e

    neg = fd.get("neg")
    keep = ~neg[lo:hi] if neg is not None else np.ones(hi - lo, dtype=bool)
    if keep.sum() == 0:
        keep[:] = True
    acc = fd["stats"][lo:hi][keep].sum(0)
    look = color.summarize(acc, int(keep.sum()))
    if neg is not None and neg[s:e].any():
        idx = np.nonzero(neg[s:e])[0]
        effects["negative_frames"] = [[round(k / fps, 3), round((k + 1) / fps, 3)] for k in idx]

    # mouvement (en ignorant la 1re image, qui compare avec le plan précédent)
    if kind == "clip" and hi - lo >= 4:
        sl = slice(lo + 1, hi)
        sc = np.clip(fd["scale"][sl], 0.95, 1.05)
        ok = fd["valid"][sl].copy()
        if neg is not None:
            nm = neg[sl] | neg[lo:hi - 1]
            ok &= ~nm
        if ok.mean() > 0.5:
            cum = float(np.prod(np.where(ok, sc, 1.0)))
            if abs(np.log(cum)) > np.log(1.07):
                effects["zoom"] = {
                    "direction": "in" if cum > 1 else "out",
                    "amount": round(min(max(cum, 1 / cum), 1.6), 3),
                }
            # tremblement mesuré sur chaque morceau continu (jamais en recollant deux bouts
            # séparés par une coupe ou une image invalide : ça inventerait des secousses)
            ker = np.ones(5) / 5
            sq, idx = [], np.nonzero(ok)[0]
            runs = np.split(idx, np.nonzero(np.diff(idx) > 1)[0] + 1) if len(idx) else []
            for r in runs:
                if len(r) > 6:
                    txs, tys = fd["tx"][sl][r], fd["ty"][sl][r]
                    jx = txs - np.convolve(txs, ker, mode="same")
                    jy = tys - np.convolve(tys, ker, mode="same")
                    sq.append(jx[2:-2] ** 2 + jy[2:-2] ** 2)
            if sq:
                jitter = float(np.sqrt(np.mean(np.concatenate(sq))))
                if jitter > 0.012:
                    effects["shake"] = {"amount": round(min(jitter * 2.2, 0.05), 4)}
    if kind == "clip" and look["vignette"] < 0.66:
        effects["vignette"] = {"amount": round(1 - look["vignette"], 3)}

    return {
        "start_f": int(s),
        "end_f": int(e),
        "start": round(s / fps, 3),
        "end": round(e / fps, 3),
        "duration": round((e - s) / fps, 3),
        "kind": kind,
        "transition": transition,
        "effects": effects,
        "look": look,
        "look_tags": color.describe_look(look) if kind == "clip" else [],
        "look_range": [int(lo), int(hi)],
    }
