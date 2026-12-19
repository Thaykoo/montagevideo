"""Incrustation d'une vidéo dans une zone (verres d'un masque, écran de téléphone, TV, panneau…).

1. Tu dessines la zone une fois sur ton clip principal.
2. La zone est suivie automatiquement (flux optique sur ce qui l'entoure), même pendant un zoom ou un mouvement.
3. Au rendu, la seconde vidéo est placée dans la zone, avec bords adoucis et mode de fusion au choix.
"""
import subprocess

import cv2
import numpy as np

from .ffmpeg_utils import FFMPEG, iter_frames, probe

TRACK_W = 480


def track_zone(clip_path, t0, rect, out_npz, max_seconds=90, progress=lambda p, m="": None):
    """rect = [x, y, w, h] normalisés (0-1) dessinés à l'instant t0 (s). Enregistre la zone pour chaque image."""
    info = probe(clip_path)
    fps = min(info["fps"], 30.0)
    W = TRACK_W
    H = max(2, int(round(W * info["height"] / info["width"] / 2)) * 2)
    frames = []
    for g in iter_frames(clip_path, W, H, fps, duration=min(info["duration"], max_seconds), gray=True):
        frames.append(g)
    n = len(frames)
    if n == 0:
        raise ValueError("Clip illisible.")
    k0 = int(np.clip(round(t0 * fps), 0, n - 1))
    x, y, w, h = rect
    start = np.array([(x + w / 2) * W, (y + h / 2) * H, w * W, h * H], dtype=np.float64)
    boxes = np.zeros((n, 4))
    boxes[k0] = start

    def features(img, box):
        cx, cy, bw, bh = box
        mask = np.zeros_like(img)
        ex, ey = bw * 1.1, bh * 1.6  # zone autour (visage, cadre…) en excluant l'intérieur
        cv2.rectangle(mask, (int(cx - ex), int(cy - ey)), (int(cx + ex), int(cy + ey)), 255, -1)
        cv2.ellipse(mask, (int(cx), int(cy)), (int(bw * 0.5), int(bh * 0.5)), 0, 0, 360, 0, -1)
        pts = cv2.goodFeaturesToTrack(img, maxCorners=200, qualityLevel=0.005, minDistance=4, mask=mask)
        if pts is None or len(pts) < 15:  # pas assez de détails autour : on prend toute l'image
            pts = cv2.goodFeaturesToTrack(img, maxCorners=200, qualityLevel=0.005, minDistance=6)
        return pts

    def relocate(ref_img, ref_box, img):
        """Retrouve la zone par comparaison d'images à plusieurs échelles (après un flash, un saut de zoom…)."""
        cx, cy, bw, bh = ref_box
        ex, ey = bw * 1.3, bh * 2.0
        x0, y0 = int(max(0, cx - ex)), int(max(0, cy - ey))
        x1, y1 = int(min(W, cx + ex)), int(min(H, cy + ey))
        tpl = ref_img[y0:y1, x0:x1]
        if tpl.shape[0] < 8 or tpl.shape[1] < 8:
            return None, 0.0
        best = (None, -1.0)
        for sc in (0.8, 0.87, 0.93, 1.0, 1.07, 1.15, 1.25, 1.35):
            t = cv2.resize(tpl, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA)
            if t.shape[0] >= H or t.shape[1] >= W:
                continue
            r = cv2.matchTemplate(img, t, cv2.TM_CCOEFF_NORMED)
            _, mx, _, loc = cv2.minMaxLoc(r)
            if mx > best[1]:
                ncx = loc[0] + (cx - x0) * sc
                ncy = loc[1] + (cy - y0) * sc
                best = (np.array([ncx, ncy, bw * sc, bh * sc]), mx)
        return best

    bad = np.zeros(n, dtype=bool)
    for direction in (1, -1):
        box = start.copy()
        ref = k0                      # dernière image où la zone est sûre
        pts = features(frames[ref], box)
        k = k0
        steps = 0
        while 0 <= k + direction < n:
            nk = k + direction
            ok = False
            if pts is not None and len(pts) >= 8 and np.abs(frames[ref].astype(np.int16) - frames[nk]).mean() < 45:
                nxt, st, _ = cv2.calcOpticalFlowPyrLK(frames[ref], frames[nk], pts, None, winSize=(21, 21), maxLevel=3)
                good = st.ravel() == 1
                if good.sum() >= 10:
                    m, inl = cv2.estimateAffinePartial2D(pts[good], nxt[good], method=cv2.RANSAC,
                                                         ransacReprojThreshold=2.5)
                    if m is not None and inl is not None and inl.sum() >= max(10, 0.5 * good.sum()):
                        sc = float(np.hypot(m[0, 0], m[1, 0]))
                        if 0.85 < sc < 1.18:
                            c = m @ np.array([boxes[ref][0], boxes[ref][1], 1.0])
                            box = np.array([c[0], c[1], boxes[ref][2] * sc, boxes[ref][3] * sc])
                            ok = True
            if not ok:
                cand, score = relocate(frames[ref], boxes[ref], frames[nk])
                if cand is not None and score > 0.55:
                    box, ok = cand, True
            boxes[nk] = box
            k = nk
            steps += 1
            if ok:
                # on avance l'image de référence régulièrement (ou après un saut)
                if steps % 6 == 0 or not (pts is not None and len(pts) >= 30) or abs(nk - ref) > 6:
                    ref = nk
                    pts = features(frames[ref], box)
            else:
                bad[nk] = True        # image illisible (flash…) : on garde la dernière position
            if steps % 20 == 0:
                progress(0.1 + 0.85 * (steps / n), "Suivi de la zone…")

    # lissage pour éviter les tremblements
    ker = np.ones(5) / 5
    sm = boxes.copy()
    if n >= 7:
        for j in range(4):
            sm[:, j] = np.convolve(np.pad(boxes[:, j], 2, mode="edge"), ker, mode="valid")
    norm = sm / np.array([W, H, W, H])
    np.savez_compressed(out_npz, boxes=norm, fps=fps)
    return {"frames": n, "fps": fps}


def detect_shape_mask(clip_path, t0, rect, out_png):
    """Détecte la forme exacte de l'objet dans le rectangle (ex. le verre d'un masque de ski) avec GrabCut.
    Retourne la boîte du masque relative au rectangle [x, y, w, h], ou None si la détection échoue."""
    info = probe(clip_path)
    k = min(1.0, 1440 / max(info["width"], info["height"]))
    W, H = int(round(info["width"] * k / 2)) * 2, int(round(info["height"] * k / 2)) * 2
    fr = next(iter_frames(clip_path, W, H, 30, start=t0), None)
    if fr is None:
        fr = next(iter_frames(clip_path, W, H, 30, start=0), None)
    if fr is None:
        return None
    x, y, w, h = rect
    X, Y, RW, RH = int(x * W), int(y * H), max(4, int(w * W)), max(4, int(h * H))
    pad = int(0.25 * max(RW, RH))
    x0, y0 = max(0, X - pad), max(0, Y - pad)
    x1, y1 = min(W, X + RW + pad), min(H, Y + RH + pad)
    crop = cv2.cvtColor(np.ascontiguousarray(fr[y0:y1, x0:x1]), cv2.COLOR_RGB2BGR)
    gc = np.zeros(crop.shape[:2], np.uint8)
    bgd, fgd = np.zeros((1, 65)), np.zeros((1, 65))
    try:
        cv2.grabCut(crop, gc, (X - x0, Y - y0, min(RW, x1 - X), min(RH, y1 - Y)), bgd, fgd, 6, cv2.GC_INIT_WITH_RECT)
    except cv2.error:
        return None
    m = (((gc == 1) | (gc == 3)) * 255).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(m)
    if n <= 1:
        return None
    m = _refine_by_color(crop, m, (X - x0, Y - y0, RW, RH))
    n, lab, st, _ = cv2.connectedComponentsWithStats(m)
    if n <= 1:
        return None
    # on garde la plus grande forme ET celles de taille comparable : un masque ou des lunettes à deux
    # verres séparés par un montant donnent deux morceaux, il faut les deux
    areas = st[1:, cv2.CC_STAT_AREA]
    keep = 1 + np.flatnonzero(areas >= 0.3 * areas.max())
    m = (np.isin(lab, keep) * 255).astype(np.uint8)
    # on bouche les petits trous et on lisse le contour (chaque verre séparément)
    ks = max(3, int(min(RW, RH) * 0.06) | 1)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ks, ks)))
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    m = np.zeros_like(m)
    cv2.drawContours(m, cnts, -1, 255, -1)
    sm = max(5, int(min(RW, RH) * 0.03) | 1)
    m = cv2.GaussianBlur(m, (sm, sm), 0)
    m = ((m > 127) * 255).astype(np.uint8)
    area = (m > 0).sum()
    if area < 0.12 * RW * RH or area > 0.995 * (x1 - x0) * (y1 - y0):
        return None
    bx, by, bw, bh = cv2.boundingRect(m)
    # contour anti-crénelé (niveaux de gris) : bord net mais sans escalier
    aa = cv2.GaussianBlur(m, (3, 3), 0)[by:by + bh, bx:bx + bw]
    # PNG blanc avec transparence = forme (lisible par le navigateur pour l'aperçu)
    rgba = np.dstack([np.full_like(aa, 255)] * 3 + [aa])
    cv2.imwrite(out_png, rgba)
    # boîte du masque relative au rectangle dessiné
    return [(x0 + bx - X) / RW, (y0 + by - Y) / RH, bw / RW, bh / RH]


def _refine_by_color(crop_bgr, m, rect):
    """Le découpage « par zone » déborde souvent sur la sangle, le cadre ou le casque. On part du centre
    du verre et on s'étend de proche en proche tant que la couleur change doucement : un verre miroir en
    dégradé (cyan → violet) est pris en entier, et on s'arrête net sur le bord (sangle, cadre noir)."""
    x, y, w, h = rect
    inside = m > 0
    if inside.sum() < 50:
        return m
    lab = cv2.cvtColor(cv2.GaussianBlur(crop_bgr, (5, 5), 0), cv2.COLOR_BGR2Lab)
    H, W = m.shape
    best = None
    for tol in (4, 5, 6, 8):
        ff = np.ones((H + 2, W + 2), np.uint8)
        ff[1:-1, 1:-1][inside] = 0  # on ne sort jamais du premier découpage
        img = lab.copy()
        for fx in (0.3, 0.5, 0.7):
            for fy in (0.4, 0.6):
                sx, sy = int(x + w * fx), int(y + h * fy)
                if 0 <= sx < W and 0 <= sy < H and ff[sy + 1, sx + 1] == 0:
                    cv2.floodFill(img, ff, (sx, sy), (0, 0, 0), (tol,) * 3, (tol,) * 3,
                                  4 | cv2.FLOODFILL_MASK_ONLY | (2 << 8))
        grown = (ff[1:-1, 1:-1] == 2)
        best = grown
        if grown.sum() >= 0.6 * inside.sum():
            break
    keep = best.astype(np.uint8) * 255
    ks = max(3, int(min(w, h) * 0.08) | 1)
    keep = cv2.morphologyEx(keep, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ks, ks)))
    cnts, _ = cv2.findContours(keep, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    filled = np.zeros_like(keep)
    cv2.drawContours(filled, cnts, -1, 255, -1)
    # garde-fou : si on a trouvé trop peu, on garde le découpage d'origine
    if (filled > 0).sum() < 0.35 * inside.sum():
        return m
    return filled


def _custom_mask(png, w, h, feather, shrink):
    m = cv2.imread(png, cv2.IMREAD_UNCHANGED)
    if m.ndim == 3:
        m = m[..., 3] if m.shape[2] == 4 else cv2.cvtColor(m, cv2.COLOR_BGR2GRAY)
    m = cv2.resize(m, (max(1, w), max(1, h)), interpolation=cv2.INTER_AREA if m.shape[1] > w else cv2.INTER_CUBIC)
    m = np.clip(m.astype(np.float32) / 255.0, 0, 1)
    px = int(round(min(w, h) * float(shrink)))
    if px > 0:
        m = cv2.erode(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * px + 1, 2 * px + 1)))
    elif px < 0:
        m = cv2.dilate(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (-2 * px + 1, -2 * px + 1)))
    k = max(3, int(min(w, h) * max(float(feather), 0.004)) | 1)
    m = cv2.GaussianBlur(m, (k, k), 0)
    return np.clip(m, 0, 1)[..., None]


def _mask(w, h, shape, feather):
    m = np.zeros((h, w), dtype=np.float32)
    if shape == "rect":
        m[:] = 1.0
    elif shape == "rounded":
        r = int(min(w, h) * 0.28)
        cv2.rectangle(m, (r, 0), (w - r - 1, h - 1), 1.0, -1)
        cv2.rectangle(m, (0, r), (w - 1, h - r - 1), 1.0, -1)
        for cx, cy in ((r, r), (w - r - 1, r), (r, h - r - 1), (w - r - 1, h - r - 1)):
            cv2.circle(m, (cx, cy), r, 1.0, -1)
    else:  # ellipse
        cv2.ellipse(m, (w // 2, h // 2), (max(1, w // 2 - 1), max(1, h // 2 - 1)), 0, 0, 360, 1.0, -1)
    if feather > 0:
        k = max(3, int(min(w, h) * feather) | 1)
        m = cv2.GaussianBlur(m, (k, k), 0)
        # on garde le bord à l'intérieur de la forme
        m = np.clip((m - 0.15) / 0.85, 0, 1)
    return m[..., None]


ZOOM_MIN, ZOOM_MAX = 0.4, 4.0  # sous ×1 : vidéo dézoomée, le reste du verre est la même vidéo floutée


def _crop_box(iw, ih, w, h, fx, fy, zoom):
    """Fenêtre (largeur, hauteur, centre) prise dans l'image pour remplir w x h. Avec un zoom < 1,
    la fenêtre est plus grande que l'image : l'image entière est visible et peut se déplacer dedans."""
    a = w / max(h, 1)
    if iw / ih > a:
        ch, cw = ih, ih * a
    else:
        cw, ch = iw, iw / a
    z = min(ZOOM_MAX, max(ZOOM_MIN, float(zoom)))
    cw, ch = cw / z, ch / z
    lo, hi = sorted((cw / 2, iw - cw / 2))
    cx = min(max(fx * iw, lo), hi)
    lo, hi = sorted((ch / 2, ih - ch / 2))
    cy = min(max(fy * ih, lo), hi)
    return cw, ch, cx, cy


def _blur_bg(img, w, h):
    """Fond flou et un peu assombri fait avec la même image (pour les bords d'une vidéo dézoomée)."""
    small = _cover(img, max(8, w // 6), max(8, h // 6))
    small = cv2.GaussianBlur(small, (0, 0), 2.5)
    return (cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR) * 0.65).astype(np.uint8)


def _frame(img, w, h, fx=0.5, fy=0.5, zoom=1.0):
    """Découpe dans img la partie choisie (centre fx, fy en 0-1, zoom 0,4 à 4) au format w x h."""
    ih, iw = img.shape[:2]
    cw, ch, cx, cy = _crop_box(iw, ih, w, h, fx, fy, zoom)
    if cw > iw + 0.5 or ch > ih + 0.5:  # dézoomé : vidéo entière posée sur son fond flou
        s = w / cw
        M = np.float32([[s, 0, -s * (cx - cw / 2)], [0, s, -s * (cy - ch / 2)]])
        fg = cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_AREA, borderMode=cv2.BORDER_CONSTANT)
        valid = cv2.warpAffine(np.ones((ih, iw), np.float32), M, (w, h), flags=cv2.INTER_LINEAR)[..., None]
        bg = _blur_bg(img, w, h)
        return (fg * valid + bg * (1 - valid)).astype(np.uint8)
    x0, y0 = int(round(cx - cw / 2)), int(round(cy - ch / 2))
    crop = img[max(0, y0):max(0, y0) + max(1, int(round(ch))), max(0, x0):max(0, x0) + max(1, int(round(cw)))]
    return cv2.resize(crop, (w, h), interpolation=cv2.INTER_AREA if crop.shape[1] > w else cv2.INTER_CUBIC)


def _cover(img, w, h):
    ih, iw = img.shape[:2]
    s = max(w / iw, h / ih)
    nw, nh = max(w, int(round(iw * s))), max(h, int(round(ih * s)))
    r = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
    x0, y0 = (nw - w) // 2, (nh - h) // 2
    return r[y0:y0 + h, x0:x0 + w]


# ---------------------------------------------------------------- verre suivi image par image
def build_color_model(clip_path, t0, rect, mask_png, mask_box, out_npy):
    """Couleurs du verre (histogramme a/b en Lab) mesurées sur l'image où la zone a été dessinée.
    Sert à retrouver la forme EXACTE du verre à chaque image : quand la tête bouge, se relève, tourne,
    la partie visible du verre change et la vidéo ne doit remplir que cette partie."""
    info = probe(clip_path)
    k = min(1.0, 1080 / min(info["width"], info["height"]))
    W, H = int(round(info["width"] * k / 2)) * 2, int(round(info["height"] * k / 2)) * 2
    fr = next(iter_frames(clip_path, W, H, 30, start=t0), None)
    if fr is None:
        return None
    x, y, w, h = rect
    bx, by, bw, bh = mask_box
    X, Y = int(round((x + bx * w) * W)), int(round((y + by * h) * H))
    MW, MH = max(2, int(round(bw * w * W))), max(2, int(round(bh * h * H)))
    m = cv2.imread(mask_png, cv2.IMREAD_UNCHANGED)
    m = m[..., 3] if m.ndim == 3 and m.shape[2] == 4 else (m if m.ndim == 2 else m[..., 0])
    m = cv2.resize(m, (MW, MH)) > 127
    lab = cv2.cvtColor(cv2.GaussianBlur(fr, (5, 5), 0), cv2.COLOR_RGB2Lab)
    patch = lab[max(0, Y):Y + MH, max(0, X):X + MW]
    m = m[:patch.shape[0], :patch.shape[1]]
    px = patch[m]
    if len(px) < 200:
        return None
    hin = cv2.calcHist([px[:, None, :]], [1, 2], None, [32, 32], [0, 256, 0, 256])
    # toutes les teintes du verre comptent, même rares (bords violets d'un verre miroir en dégradé)…
    hb = (hin > max(2, 0.0005 * len(px))).astype(np.uint8)
    hb = cv2.dilate(hb, np.ones((3, 3), np.uint8))
    # … sauf celles plus fréquentes juste autour (sangle, casque, cagoule, neige) : le verre s'arrête là
    ring = np.zeros(lab.shape[:2], np.uint8)
    cv2.rectangle(ring, (max(0, X - int(MW * .4)), max(0, Y - int(MH * .8))),
                  (min(W, X + int(MW * 1.4)), min(H, Y + int(MH * 1.8))), 1, -1)
    full = np.zeros(lab.shape[:2], np.uint8)
    full[max(0, Y):Y + m.shape[0], max(0, X):X + m.shape[1]] = m
    ring[cv2.dilate(full, np.ones((9, 9), np.uint8)) > 0] = 0
    hout = cv2.calcHist([lab], [1, 2], ring, [32, 32], [0, 256, 0, 256]) / max(1, int(ring.sum()))
    hb[(hout > hin / max(1, len(px))) & (hout > 0.002)] = 0
    hist = hb.astype(np.float32) * 255
    # vérification : le modèle doit retrouver l'essentiel du verre sur l'image de référence
    bp = cv2.calcBackProject([patch], [1, 2], hist, [0, 256, 0, 256], 1)
    if ((bp > 127) & m).sum() < 0.6 * m.sum():
        return None  # verre transparent / sans couleur propre : on garde la forme fixe
    np.save(out_npy, hist)
    return out_npy


def lens_mask(region_rgb, hist, expect_area, prev=None):
    """Masque (0-1) du verre dans une portion d'image, d'après ses couleurs."""
    lab = cv2.cvtColor(cv2.GaussianBlur(region_rgb, (5, 5), 0), cv2.COLOR_RGB2Lab)
    bp = cv2.calcBackProject([lab], [1, 2], hist, [0, 256, 0, 256], 1)
    m = (bp > (127 if hist.max() > 254 and np.isin(hist, (0, 255)).all() else 30)).astype(np.uint8) * 255
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    side = max(8.0, np.sqrt(max(expect_area, 1.0)))
    # limite : le verre vraiment vu (trous des reflets bouchés) + 2-3 px. Le lissage ne doit pas
    # déborder sur le bord noir du masque (sinon la vidéo dépasse en haut, en bosse ou en vague)
    lim = cv2.dilate(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    lc, _ = cv2.findContours(lim, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    lim = np.zeros_like(lim)
    cv2.drawContours(lim, lc, -1, 255, -1)
    ks = max(5, int(side * 0.12) | 1)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ks, ks)))
    n, lab_, st, _ = cv2.connectedComponentsWithStats(m)
    out = np.zeros(m.shape, np.float32)
    if n > 1:
        areas = st[1:, cv2.CC_STAT_AREA]
        if areas.max() >= 0.03 * expect_area:
            keep = 1 + np.flatnonzero(areas >= 0.3 * areas.max())
            mm = np.isin(lab_, keep).astype(np.uint8) * 255
            cnts, _ = cv2.findContours(mm, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            mm = np.zeros_like(mm)
            cv2.drawContours(mm, cnts, -1, 255, -1)
            # contour lissé (pas d'escalier ni de bosses) et légèrement élargi pour couvrir le liseré du verre
            sk = max(3, int(side * 0.05) | 1)
            mm = (cv2.GaussianBlur(mm, (sk, sk), 0) > 110).astype(np.uint8) * 255
            mm = cv2.dilate(mm, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
            mm = cv2.bitwise_and(mm, lim)
            out =cv2.GaussianBlur(mm, (5, 5), 0).astype(np.float32) / 255.0
    if prev is not None and prev.shape == out.shape:
        out = 0.3 * prev + 0.7 * out
    return out


_APPEAR_CACHE = {}


def lens_appear_time(clip_path, start, duration, track_npz, zone, after=0.05):
    """Instant (dans le plan) où la vidéo doit démarrer : quand le verre est presque entièrement visible
    (tête relevée, pas seulement le bord du verre qui pointe), plus `after` secondes pendant lesquelles
    on voit encore le vrai verre. 0 si le verre est là dès le début."""
    hist_path = zone.get("color_model_abs")
    if not hist_path or not zone.get("mask_box"):
        return 0.0
    key = (clip_path, round(start, 3), round(duration, 3), hist_path, after)
    if key in _APPEAR_CACHE:
        return _APPEAR_CACHE[key]
    hist = np.load(hist_path)
    info = probe(clip_path)
    W = 360
    H = max(2, int(round(W * info["height"] / info["width"] / 2)) * 2)
    z = np.load(track_npz)
    boxes, tfps = z["boxes"], float(z["fps"])
    fps = 30.0
    mx, my, mw, mh = zone["mask_box"]
    fracs = []  # part du verre visible à chaque image
    for i, fr in enumerate(iter_frames(clip_path, W, H, fps, start=start, duration=duration)):
        bi = int(np.clip(round((start + i / fps) * tfps), 0, len(boxes) - 1))
        cx, cy, bw, bh = boxes[bi] * np.array([W, H, W, H])
        rw, rh = mw * bw, mh * bh
        x0, y0 = cx - bw / 2 + mx * bw, cy - bh / 2 + my * bh
        ex, ey = rw * 0.35, rh * 0.6
        X0, Y0 = int(max(0, x0 - ex)), int(max(0, y0 - ey))
        X1, Y1 = int(min(W, x0 + rw + ex)), int(min(H, y0 + rh + ey))
        if X1 - X0 < 4 or Y1 - Y0 < 4:
            fracs.append(0.0)
            continue
        full = rw * rh * 0.8
        m = lens_mask(np.ascontiguousarray(fr[Y0:Y1, X0:X1]), hist, full)
        # on compte seulement le verre DANS la zone où la vidéo sera collée : tête baissée, le haut du verre
        # pointe juste à côté et ne doit pas suffire (sinon la vidéo s'affiche sur le casque)
        bx0, by0 = int(max(0, x0)) - X0, int(max(0, y0)) - Y0
        bx1, by1 = int(min(W, x0 + rw)) - X0, int(min(H, y0 + rh)) - Y0
        fracs.append(float(m[max(0, by0):by1, max(0, bx0):bx1].sum()) / max(full, 1.0))
    res = 0.0
    if fracs:
        # lissé sur ~0,1 s pour qu'une image isolée ne décide pas du départ
        sm = np.convolve(fracs, np.ones(3) / 3, mode="same") if len(fracs) >= 3 else np.array(fracs)
        top = float(sm.max())
        if top >= 0.2:
            # tête bien droite = le verre est (presque) au maximum de ce qu'on en voit face à la caméra
            i = next(k for k, f in enumerate(sm) if f >= 0.85 * top)
            res = 0.0 if i == 0 else i / fps + after
    _APPEAR_CACHE[key] = res
    return res


def refine_person(img_rgb, coarse):
    """Détourage net d'une personne : 2e passe sur un cadrage serré autour d'elle (bien plus de détails),
    puis filtre guidé (le contour colle aux vrais bords de l'image) et léger resserrage (pas de halo).
    Si la 2e passe rate (morceau manquant), on garde la 1re, simplement affinée."""
    from .segment import person_alpha

    H, W = coarse.shape
    ys, xs = np.where(coarse > 0.5)
    if len(xs) < 20:
        return coarse * 0
    x0, x1, y0, y1 = xs.min(), xs.max(), ys.min(), ys.max()
    pw, ph = int((x1 - x0) * 0.25) + 8, int((y1 - y0) * 0.12) + 8
    x0, x1, y0, y1 = max(0, x0 - pw), min(W, x1 + pw), max(0, y0 - ph), min(H, y1 + ph)
    crop = np.ascontiguousarray(img_rgb[y0:y1, x0:x1])
    s = 384 / max(crop.shape[:2])
    small = cv2.resize(crop, (max(2, int(crop.shape[1] * s)), max(2, int(crop.shape[0] * s))), interpolation=cv2.INTER_AREA)
    a = cv2.resize(person_alpha(cv2.cvtColor(small, cv2.COLOR_RGB2BGR)), (crop.shape[1], crop.shape[0]),
                   interpolation=cv2.INTER_LINEAR)
    c0 = coarse[y0:y1, x0:x1]
    if (a > 0.5).sum() < 0.7 * (c0 > 0.5).sum():
        a = c0  # 2e passe ratée : on garde la 1re
    # objet complet (planche, skis…) : modèle d'objet sur un cadrage qui descend sous les pieds
    from .segment import object_alpha
    py1 = min(H, y1 + int((y1 - y0) * 0.25))
    big_crop = np.ascontiguousarray(img_rgb[y0:py1, x0:x1])
    ob = object_alpha(big_crop)
    if ob is not None:
        person = np.zeros(ob.shape, np.float32)
        person[:a.shape[0]] = a
        obm = (ob > 0.5).astype(np.uint8)
        n, lab, st, _ = cv2.connectedComponentsWithStats(obm)
        touch = cv2.dilate((person > 0.5).astype(np.uint8), np.ones((9, 9), np.uint8))
        keep = np.zeros(ob.shape, np.float32)
        for k in range(1, n):
            comp = lab == k
            if (touch[comp] > 0).any():
                keep[comp] = 1
        ob = ob * cv2.dilate(keep, np.ones((5, 5), np.uint8))
        # la personne vient du détourage « personne » (fiable), le reste (planche…) du modèle d'objet,
        # seulement s'il est cohérent (sinon on garde la personne seule)
        if (ob > 0.5).sum() >= 0.8 * (person > 0.5).sum():
            a = np.maximum(person, ob)
            crop, y1 = big_crop, py1
    g = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
    r = max(2, int(min(crop.shape[:2]) * 0.01))
    try:
        a = cv2.ximgproc.guidedFilter(g, a.astype(np.float32), r, 1e-3)
    except Exception:
        pass
    a = np.clip((a - 0.45) / 0.25, 0, 1)
    a = cv2.erode(a, np.ones((3, 3), np.uint8))
    a = cv2.GaussianBlur(a, (3, 3), 0)
    out = np.zeros_like(coarse)
    out[y0:y1, x0:x1] = np.nan_to_num(a)
    return out


def _frame_affine(img, w, h, fx=0.5, fy=0.5, zoom=1.0):
    """Mêmes réglages que _frame, mais renvoie l'échelle et l'origine du cadrage pour pouvoir
    prendre une zone PLUS GRANDE que le verre avec exactement le même cadrage."""
    ih, iw = img.shape[:2]
    cw, ch, cx, cy = _crop_box(iw, ih, w, h, fx, fy, zoom)
    return w / cw, cx - cw / 2, cy - ch / 2


def _frame_ext(img, w, h, fx, fy, zoom, l, t, r, b, fill=False):
    """Image incrustée pour une zone qui déborde du verre de l, t, r, b pixels (même cadrage).
    Renvoie (image, validité 0-1). fill : ce qui est hors de la vidéo (dézoom) devient un fond flou."""
    s, ox, oy = _frame_affine(img, w, h, fx, fy, zoom)
    M = np.float32([[s, 0, l - s * ox], [0, s, t - s * oy]])
    size = (int(w + l + r), int(h + t + b))
    out = cv2.warpAffine(img, M, size, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
    valid = cv2.warpAffine(np.ones(img.shape[:2], np.float32), M, size, flags=cv2.INTER_LINEAR,
                           borderMode=cv2.BORDER_CONSTANT)
    if fill and float(zoom) < 1.0:
        bg = _blur_bg(img, size[0], size[1])
        v = valid[..., None]
        out = (out * v + bg * (1 - v)).astype(np.uint8)
        valid = np.ones_like(valid)
    return out, valid


def _paste(out, patch, alpha, x0, y0):
    """Colle patch (float 0-1) avec alpha (h, w, 1) à la position x0, y0 de out (uint8), en découpant aux bords."""
    H, W = out.shape[:2]
    ph, pw = patch.shape[:2]
    sx0, sy0 = max(0, x0), max(0, y0)
    sx1, sy1 = min(W, x0 + pw), min(H, y0 + ph)
    if sx1 <= sx0 or sy1 <= sy0:
        return
    px0, py0 = sx0 - x0, sy0 - y0
    p = patch[py0:py0 + sy1 - sy0, px0:px0 + sx1 - sx0]
    a = alpha[py0:py0 + sy1 - sy0, px0:px0 + sx1 - sx0]
    base = out[sy0:sy1, sx0:sx1].astype(np.float32) / 255.0
    out[sy0:sy1, sx0:sx1] = np.clip((base * (1 - a) + p * a) * 255.0 + 0.5, 0, 255).astype(np.uint8)


def composite(main_path, start, duration, track_npz, insert_path, insert_offset, out_path, fps,
              shape="ellipse", blend="normal", opacity=1.0, feather=0.08, mask_png=None, mask_box=None, shrink=0.0,
              track_start=None, framing=None, zone_flash=0.0, color_model=None, mask_src=None, delay=0.0,
              popout=0.0, main_speed=1.0, popout_big=False):
    """Produit un clip intermédiaire = clip principal + vidéo incrustée dans la zone suivie.
    color_model : couleurs du verre → forme suivie image par image (sinon forme fixe).
    mask_src    : (fichier, début) des images où chercher le verre si main_path a été retouché (look).
    delay       : la vidéo incrustée ne démarre qu'après `delay` s (avant : le vrai verre).
    popout      : pendant les `popout` dernières secondes, la personne de la vidéo incrustée sort du verre.
    popout_big  : la personne (et sa planche, ses skis…) détourée grandit devant la scène jusqu'à être
                  vue en grand et en entier au centre de l'image.
    main_speed  : vitesse du clip principal (accéléré/ralenti). La vidéo incrustée reste à vitesse normale ;
                  `duration`, `delay` et `popout` sont alors en temps du résultat."""
    sp = max(0.05, float(main_speed or 1.0))
    info = probe(main_path)
    # calcul en pleine définition (1080 de large au moins) : une vidéo 720p est agrandie UNE fois, proprement,
    # au lieu d'être incrustée en petit puis agrandie (flou, contours baveux)
    k = min(2.0, 1080 / min(info["width"], info["height"]))
    W = int(round(info["width"] * k / 2)) * 2
    H = int(round(info["height"] * k / 2)) * 2
    up = "lanczos" if k > 1.0 else "area"
    z = np.load(track_npz)
    boxes, tfps = z["boxes"], float(z["fps"])
    iinfo = probe(insert_path)
    framing = framing or {}
    fx, fy, fz = float(framing.get("x", 0.5)), float(framing.get("y", 0.5)), float(framing.get("zoom", 1.0))
    IW = min(2160, iinfo["width"], max(1080, int(1080 * fz)))
    IH = max(2, int(round(IW * iinfo["height"] / iinfo["width"] / 2)) * 2)
    ins_iter = iter_frames(insert_path, IW, IH, fps, start=insert_offset, duration=max(0.3, duration - delay) + 0.5)
    hist = np.load(color_model) if color_model else None
    use_custom = shape == "auto" and mask_png and mask_box
    nframes = int(round((duration + 0.5) * fps))

    enc = subprocess.Popen([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                            "-s", f"{W}x{H}", "-r", str(fps), "-i", "-", "-c:v", "libx264", "-preset", "fast",
                            "-crf", "12", "-pix_fmt", "yuv420p", out_path], stdin=subprocess.PIPE,
                           stderr=subprocess.PIPE)

    def padded(it, count):
        last = None
        for _ in range(count):
            f = next(it, None)
            if f is None:
                if last is None:
                    return
                f = last
            last = f
            yield f

    msrc = None
    if hist is not None and mask_src:
        msrc = padded(iter_frames(mask_src[0], W, H, fps / sp, start=mask_src[1], duration=(duration + 0.5) * sp, flags=up),
                      nframes)
    last_ins, prev_m, prev_a, pop_ref = None, None, None, None
    try:
        main_it = iter_frames(main_path, W, H, fps / sp, start=start, duration=(duration + 0.5) * sp, flags=up)
        for i, frame in enumerate(padded(main_it, nframes)):
            look_frame = next(msrc, frame) if msrc is not None else frame
            tr = i / fps
            t = (start if track_start is None else track_start) + min(tr * sp, (duration + 0.5) * sp)
            bi = int(np.clip(round(t * tfps), 0, len(boxes) - 1))
            cx, cy, bw, bh = boxes[bi] * np.array([W, H, W, H])
            if use_custom:  # boîte de la forme détectée, suit le rectangle suivi
                mx, my, mw, mh = mask_box
                rx, ry = cx - bw / 2, cy - bh / 2
                rw, rh = int(round(mw * bw)), int(round(mh * bh))
                x0, y0 = int(round(rx + mx * bw)), int(round(ry + my * bh))
            else:
                rw, rh = int(round(bw)), int(round(bh))
                x0, y0 = int(round(cx - bw / 2)), int(round(cy - bh / 2))
            out = frame
            if tr + 1e-6 < delay or rw < 4 or rh < 4:
                enc.stdin.write(np.ascontiguousarray(out).tobytes())
                continue
            ins = next(ins_iter, None)
            if ins is None:
                ins = last_ins
            last_ins = ins
            if ins is None:
                enc.stdin.write(np.ascontiguousarray(out).tobytes())
                continue
            out = frame.copy()
            ti = tr - delay
            # ---- 1) la vidéo dans le verre
            if hist is not None:
                el, et = int(rw * 0.35), int(rh * 0.6)
                patch, valid = _frame_ext(ins, rw, rh, fx, fy, fz, el, et, el, et, fill=True)
                gx0, gy0 = x0 - el, y0 - et
                X0, Y0 = max(0, gx0), max(0, gy0)
                X1, Y1 = min(W, gx0 + patch.shape[1]), min(H, gy0 + patch.shape[0])
                m = np.zeros(patch.shape[:2], np.float32)
                if X1 - X0 > 4 and Y1 - Y0 > 4:
                    mm = lens_mask(np.ascontiguousarray(look_frame[Y0:Y1, X0:X1]), hist, rw * rh * 0.8)
                    m[Y0 - gy0:Y1 - gy0, X0 - gx0:X1 - gx0] = mm
                if prev_m is not None and prev_m.shape == m.shape:
                    m = 0.25 * prev_m + 0.75 * m
                prev_m = m
                patch = patch.astype(np.float32) / 255.0
                m = (m * valid)[..., None]
                ox, oy = gx0, gy0
            else:
                patch = _frame(ins, rw, rh, fx, fy, fz).astype(np.float32) / 255.0
                if use_custom:
                    m = _custom_mask(mask_png, rw, rh, feather, shrink)
                else:
                    m = _mask(rw, rh, shape, feather)
                ox, oy = x0, y0
            if zone_flash and ti < zone_flash:  # flash blanc dans la zone, qui s'estompe
                kf = 1.0 - ti / zone_flash
                patch = patch * (1 - kf) + kf
            if use_custom or hist is not None:
                # légère ombre sur le pourtour intérieur : la vidéo paraît « dans » le verre
                kk = max(5, int(min(rw, rh) * 0.16) | 1)
                inner = cv2.GaussianBlur(m[..., 0], (kk, kk), 0)[..., None]
                lens_patch = patch * (0.80 + 0.20 * np.clip((inner - 0.35) / 0.5, 0, 1))
            else:
                lens_patch = patch
            mo = m * float(opacity)
            if blend in ("screen", "reflet"):
                H0, W0 = lens_patch.shape[:2]
                bx0, by0 = max(0, ox), max(0, oy)
                bx1, by1 = min(W, ox + W0), min(H, oy + H0)
                base = np.zeros_like(lens_patch)
                base[by0 - oy:by1 - oy, bx0 - ox:bx1 - ox] = out[by0:by1, bx0:bx1].astype(np.float32) / 255.0
                lens_patch = 1 - (1 - base) * (1 - lens_patch) if blend == "screen" else lens_patch * 0.82 + base * 0.18
            _paste(out, lens_patch, mo, ox, oy)
            # ---- 2) la personne sort du verre (fin du plan)
            if popout and tr >= duration - popout:  # détourage net (haute définition), même taille sauf « en grand »
                # détourage en plus grande définition (k fois l'échelle du verre) pour rester net en grand
                k = 3
                el, et = int(rw * 1.0), int(rh * 2.6)
                big, valid = _frame_ext(ins, rw * k, rh * k, fx, fy, fz, el * k, et * k, el * k, et * k)
                sw = 320
                sh_ = max(2, int(round(big.shape[0] * sw / big.shape[1])))
                from .segment import person_alpha
                small = cv2.resize(cv2.cvtColor(big, cv2.COLOR_RGB2BGR), (sw, sh_), interpolation=cv2.INTER_AREA)
                coarse = cv2.resize(person_alpha(small), (big.shape[1], big.shape[0]), interpolation=cv2.INTER_LINEAR)
                a = refine_person(big, coarse) * valid
                # en grand, un bout de décor collé se verrait : on garde la forme principale (personne + planche)
                # et on retire les excroissances fines (érosion/ouverture) qui la relient à du décor
                core = cv2.morphologyEx((a > 0.5).astype(np.uint8), cv2.MORPH_OPEN,
                                        cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15)))
                n_, lab_, st_, _ = cv2.connectedComponentsWithStats(core)
                if n_ > 1:
                    main = 1 + int(np.argmax(st_[1:, cv2.CC_STAT_AREA]))
                    keep = cv2.dilate((lab_ == main).astype(np.uint8), np.ones((9, 9), np.uint8))
                    a = a * cv2.GaussianBlur(keep.astype(np.float32), (9, 9), 0)
                if prev_a is not None and prev_a.shape == a.shape:
                    a = 0.3 * prev_a + 0.7 * a
                prev_a = a
                ys, xs = np.where(a > 0.3)
                if len(xs) > 20:
                    if pop_ref is None:  # taille et départ fixés sur la 1re image : pas de tremblement
                        bw_, bh_ = (xs.max() - xs.min() + 1) / k, (ys.max() - ys.min() + 1) / k
                        S = max(1.0, min(0.82 * H / bh_, 0.9 * W / bw_, 12.0)) if popout_big else 1.0
                        c0 = (x0 - el + (xs.min() + xs.max()) / 2 / k, y0 - et + (ys.min() + ys.max()) / 2 / k)
                        pop_ref = (S, c0)
                    S, c0 = pop_ref
                    q = min(1.0, (tr - (duration - popout)) / max(popout * 0.7, 1e-3))
                    e = 1 - (1 - q) ** 3  # grandit vite puis se pose : on le voit en entier
                    s = 1 + (S - 1) * e
                    if popout_big:
                        c = (c0[0] + (W / 2 - c0[0]) * e, c0[1] + (H * 0.5 - c0[1]) * e)
                    else:  # même taille, même place : la personne suit son mouvement dans la vidéo
                        c = (x0 - el + (xs.min() + xs.max()) / 2 / k, y0 - et + (ys.min() + ys.max()) / 2 / k)
                    m = int(0.04 * max(big.shape[:2]))
                    X0, Y0 = max(0, xs.min() - m), max(0, ys.min() - m)
                    X1, Y1 = min(big.shape[1], xs.max() + m + 1), min(big.shape[0], ys.max() + m + 1)
                    pw, ph = max(2, int(round((X1 - X0) * s / k))), max(2, int(round((Y1 - Y0) * s / k)))
                    interp = cv2.INTER_CUBIC if s > k else cv2.INTER_AREA
                    patch = cv2.resize(big[Y0:Y1, X0:X1], (pw, ph), interpolation=interp).astype(np.float32) / 255.0
                    pa = cv2.resize(a[Y0:Y1, X0:X1], (pw, ph), interpolation=cv2.INTER_LINEAR)[..., None]
                    # le centre de la personne suit c
                    pcx = ((xs.min() + xs.max()) / 2 - X0) * s / k
                    pcy = ((ys.min() + ys.max()) / 2 - Y0) * s / k
                    _paste(out, patch, np.clip(pa, 0, 1), int(round(c[0] - pcx)), int(round(c[1] - pcy)))
            elif False:  # ancien détourage basse définition (remplacé par celui du dessus)
                el, et = int(rw * 1.0), int(rh * 2.6)
                big, valid = _frame_ext(ins, rw, rh, fx, fy, fz, el, et, el, et)
                sw = 256
                sh_ = max(2, int(round(big.shape[0] * sw / big.shape[1])))
                from .segment import person_alpha
                small = cv2.resize(cv2.cvtColor(big, cv2.COLOR_RGB2BGR), (sw, sh_), interpolation=cv2.INTER_AREA)
                coarse = cv2.resize(person_alpha(small), (big.shape[1], big.shape[0]), interpolation=cv2.INTER_LINEAR)
                a = refine_person(big, coarse)
                if prev_a is not None and prev_a.shape == a.shape:
                    a = 0.3 * prev_a + 0.7 * a
                prev_a = a
                a = (a * valid)[..., None]
                _paste(out, big.astype(np.float32) / 255.0, a, x0 - el, y0 - et)
            enc.stdin.write(np.ascontiguousarray(out).tobytes())
    finally:
        enc.stdin.close()
        err = enc.stderr.read().decode(errors="ignore")
        enc.wait()
    if enc.returncode != 0:
        raise RuntimeError("Incrustation : " + err[-800:])
    return out_path
