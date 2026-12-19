"""Mesure du « look » d'une image et transfert de ce look vers une autre vidéo via un LUT 3D (.cube).

Principe : on compare la vidéo de référence (le plan à copier) et ton clip dans l'espace Lab :
  - L (luminosité) : on fait correspondre les histogrammes -> même contraste, mêmes noirs/blancs, même exposition
  - a/b (couleurs) : on fait correspondre moyenne et écart-type -> même teinte, même saturation (ou N&B)
Le résultat est écrit dans un LUT que FFmpeg applique au rendu (filtre lut3d).
"""
import cv2
import numpy as np

HIST_BINS = 128
# indices du vecteur de stats par image
I_N = HIST_BINS
I_SA, I_SB, I_SAA, I_SBB, I_CHROMA, I_CORNER, I_CENTER = range(HIST_BINS + 1, HIST_BINS + 8)
STAT_LEN = HIST_BINS + 8
MAX_DL = 14.0    # écart de luminosité maximal (sur 100) imposé par le look copié
MAX_TINT = 7.0   # décalage de teinte maximal (unités Lab a/b)


def frame_stats(rgb: np.ndarray) -> np.ndarray:
    """Vecteur de statistiques additives pour une image RGB uint8."""
    lab = cv2.cvtColor(rgb.astype(np.float32) / 255.0, cv2.COLOR_RGB2Lab)
    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    v = np.zeros(STAT_LEN, dtype=np.float64)
    hist, _ = np.histogram(L, bins=HIST_BINS, range=(0, 100))
    v[:HIST_BINS] = hist
    v[I_N] = L.size
    v[I_SA] = a.sum()
    v[I_SB] = b.sum()
    v[I_SAA] = (a.astype(np.float64) ** 2).sum()
    v[I_SBB] = (b.astype(np.float64) ** 2).sum()
    v[I_CHROMA] = np.sqrt(a * a + b * b).sum()
    h, w = L.shape
    ch, cw = max(1, int(h * 0.14)), max(1, int(w * 0.18))
    corners = np.concatenate([L[:ch, :cw].ravel(), L[:ch, -cw:].ravel(), L[-ch:, :cw].ravel(), L[-ch:, -cw:].ravel()])
    center = L[int(h * 0.3):int(h * 0.7), int(w * 0.3):int(w * 0.7)]
    v[I_CORNER] = corners.mean()
    v[I_CENTER] = center.mean()
    return v


def summarize(acc: np.ndarray, nframes: int) -> dict:
    """Transforme des stats additionnées sur plusieurs images en description lisible du look."""
    n = max(acc[I_N], 1.0)
    hist = acc[:HIST_BINS]
    centers = (np.arange(HIST_BINS) + 0.5) * (100.0 / HIST_BINS)
    mean_l = float((hist * centers).sum() / n)
    std_l = float(np.sqrt(max((hist * (centers - mean_l) ** 2).sum() / n, 0.0)))
    ma, mb = acc[I_SA] / n, acc[I_SB] / n
    sda = float(np.sqrt(max(acc[I_SAA] / n - ma * ma, 0.0)))
    sdb = float(np.sqrt(max(acc[I_SBB] / n - mb * mb, 0.0)))
    chroma = float(acc[I_CHROMA] / n)
    nf = max(nframes, 1)
    corner, center = acc[I_CORNER] / nf, acc[I_CENTER] / nf
    return {
        "brightness": round(mean_l / 100.0, 3),
        "contrast": round(std_l / 100.0, 3),
        "chroma": round(chroma, 2),
        "a_mean": round(float(ma), 2),
        "b_mean": round(float(mb), 2),
        "a_std": round(sda, 2),
        "b_std": round(sdb, 2),
        "vignette": round(float(corner / center) if center > 1 else 1.0, 3),
        "bw": bool(chroma < 3.0),
    }


def describe_look(s: dict) -> list:
    """Étiquettes compréhensibles pour l'interface."""
    tags = []
    if s["bw"]:
        tags.append("Noir & blanc")
    else:
        if s["chroma"] < 9:
            tags.append("Désaturé")
        elif s["chroma"] > 30:
            tags.append("Couleurs saturées")
        if s["b_mean"] > 9:
            tags.append("Teinte chaude")
        elif s["b_mean"] < -5:
            tags.append("Teinte froide")
        if s["a_mean"] > 7:
            tags.append("Teinte rosée")
        elif s["a_mean"] < -6:
            tags.append("Teinte verte")
    if s["brightness"] < 0.28:
        tags.append("Sombre")
    elif s["brightness"] > 0.68:
        tags.append("Lumineux")
    if s["contrast"] > 0.30:
        tags.append("Contrasté")
    elif s["contrast"] < 0.13:
        tags.append("Contraste doux")
    if s["vignette"] < 0.66:
        tags.append("Vignettage")
    return tags


def _cdf(hist):
    h = hist.astype(np.float64) + 1e-3
    h = np.convolve(h, np.ones(3) / 3, mode="same")
    c = np.cumsum(h)
    return c / c[-1]


def build_lut(src_acc: np.ndarray, dst_acc: np.ndarray, strength: float = 1.0, size: int = 33) -> np.ndarray:
    """LUT 3D (size^3 x 3, ordre .cube : R varie le plus vite) qui donne au clip source le look de la cible."""
    strength = float(np.clip(strength, 0.0, 1.0))
    # --- courbe de luminosité par correspondance d'histogrammes
    centers = (np.arange(HIST_BINS) + 0.5) * (100.0 / HIST_BINS)
    cs, ct = _cdf(src_acc[:HIST_BINS]), _cdf(dst_acc[:HIST_BINS])
    xs = np.linspace(0, 100, 256)
    mapped = np.interp(np.interp(xs, centers, cs), ct, centers)
    mapped = np.maximum.accumulate(np.convolve(np.pad(mapped, 4, mode="edge"), np.ones(9) / 9, mode="valid"))
    # --- couleurs
    s, t = summarize(src_acc, 1), summarize(dst_acc, 1)
    src_sd = np.hypot(s["a_std"], s["b_std"])
    dst_sd = np.hypot(t["a_std"], t["b_std"])
    # saturation : on suit le modèle, mais sans extrême (le contenu des deux vidéos n'est jamais le même)
    ratio = float(np.clip(dst_sd / max(src_sd, 1e-3), 0.55, 1.6))
    if t["bw"]:
        ratio = 0.0

    g = np.linspace(0.0, 1.0, size, dtype=np.float32)
    b_, g_, r_ = np.meshgrid(g, g, g, indexing="ij")  # r varie le plus vite à l'aplatissement
    rgb = np.stack([r_, g_, b_], axis=-1).reshape(-1, 1, 3)
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2Lab).reshape(-1, 3)
    L, a, b = lab[:, 0], lab[:, 1], lab[:, 2]
    # luminosité : la courbe du modèle, mais limitée à ±MAX_DL (sinon un ciel sombre ou une neige
    # éclatante qui n'existent que dans une des deux vidéos faussent toute l'exposition)
    dl = np.clip(np.interp(L, xs, mapped) - L, -MAX_DL, MAX_DL)
    L2 = L + dl * strength
    if t["bw"]:
        # noir & blanc : toujours total, quelle que soit l'intensité
        a2 = np.zeros_like(a)
        b2 = np.zeros_like(b)
    else:
        # teinte : décalage plafonné, et les blancs (neige, nuages, ciel clair) restent blancs
        da = float(np.clip(t["a_mean"] - s["a_mean"] * ratio, -MAX_TINT, MAX_TINT))
        db = float(np.clip(t["b_mean"] - s["b_mean"] * ratio, -MAX_TINT, MAX_TINT))
        hi = np.clip((L2 - 70.0) / 25.0, 0.0, 1.0)
        keep_white = 1.0 - 0.85 * hi * hi * (3 - 2 * hi)
        a2 = a + (a * ratio - a + da * keep_white) * strength
        b2 = b + (b * ratio - b + db * keep_white) * strength
    out_lab = np.stack([L2, a2, b2], axis=-1).astype(np.float32).reshape(-1, 1, 3)
    out = cv2.cvtColor(out_lab, cv2.COLOR_Lab2RGB).reshape(-1, 3)
    return np.clip(out, 0.0, 1.0)


def write_cube(lut: np.ndarray, path: str, size: int = 33):
    with open(path, "w") as f:
        f.write(f"LUT_3D_SIZE {size}\nDOMAIN_MIN 0.0 0.0 0.0\nDOMAIN_MAX 1.0 1.0 1.0\n")
        for r, g, b in lut:
            f.write(f"{r:.5f} {g:.5f} {b:.5f}\n")
