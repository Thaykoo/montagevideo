"""Détourage automatique d'une personne (modèle MediaPipe « selfie multiclass », hors ligne)."""
import os
import threading

import cv2
import numpy as np

MODEL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "models",
                     "selfie_multiclass_256x256.tflite")
_local = threading.local()


def _segmenter():
    seg = getattr(_local, "seg", None)
    if seg is None:
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision
        opts = vision.ImageSegmenterOptions(base_options=BaseOptions(model_asset_path=MODEL),
                                            running_mode=vision.RunningMode.IMAGE,
                                            output_confidence_masks=True, output_category_mask=False)
        seg = vision.ImageSegmenter.create_from_options(opts)
        _local.seg = seg
        _local.mp = mp
    return seg


def person_alpha(bgr, prev=None, smooth=0.5):
    """Renvoie un masque float32 (0..1) de la personne, de la taille de l'image.
    prev : masque de l'image précédente, pour éviter le scintillement en vidéo."""
    seg = _segmenter()
    mp = _local.mp
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    res = seg.segment(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)))
    bg = res.confidence_masks[0].numpy_view().astype(np.float32)
    a = 1.0 - bg
    if a.shape[:2] != bgr.shape[:2]:
        a = cv2.resize(a, (bgr.shape[1], bgr.shape[0]), interpolation=cv2.INTER_LINEAR)
    # bords nets mais doux : on resserre la transition et on adoucit légèrement
    a = np.clip((a - 0.35) / 0.3, 0, 1)
    k = max(3, (min(bgr.shape[:2]) // 300) | 1)
    a = cv2.GaussianBlur(a, (k, k), 0)
    if prev is not None and prev.shape == a.shape:
        a = smooth * prev + (1 - smooth) * a
    return a


# ---------------------------------------------------------------- détourage d'objet complet (personne + planche / skis)
OBJ_MODEL = os.path.join(os.path.dirname(MODEL), "isnet-general-use.onnx")
OBJ_MODEL_URL = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx"
_obj = {"sess": None, "lock": threading.Lock(), "tried": False}


def ensure_object_model():
    """Télécharge le modèle IS-Net (≈ 170 Mo) la première fois qu'on en a besoin. Trop gros pour être
    rangé avec le code ; sans lui, le détourage marche quand même (sans la planche / les skis)."""
    if os.path.exists(OBJ_MODEL) or _obj["tried"]:
        return os.path.exists(OBJ_MODEL)
    _obj["tried"] = True
    import urllib.request

    tmp = OBJ_MODEL + ".part"
    try:
        urllib.request.urlretrieve(OBJ_MODEL_URL, tmp)
        os.replace(tmp, OBJ_MODEL)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return os.path.exists(OBJ_MODEL)


def object_alpha(rgb):
    """Masque (0-1) de l'objet principal de l'image (modèle IS-Net, hors ligne). Contrairement au
    détourage « personne », il garde ce que la personne porte ou chevauche : planche, skis, bâtons.
    None si le modèle n'est pas disponible."""
    with _obj["lock"]:
        if not ensure_object_model():
            return None
    try:
        import onnxruntime as ort
    except Exception:
        return None
    with _obj["lock"]:
        if _obj["sess"] is None:
            so = ort.SessionOptions()
            so.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
            _obj["sess"] = ort.InferenceSession(OBJ_MODEL, so, providers=["CPUExecutionProvider"])
        sess = _obj["sess"]
        h, w = rgb.shape[:2]
        x = cv2.resize(rgb, (1024, 1024), interpolation=cv2.INTER_AREA if max(h, w) > 1024 else cv2.INTER_CUBIC)
        x = x.astype(np.float32) / 255.0
        x = x / max(float(x.max()), 1e-6) - 0.5
        x = np.transpose(x, (2, 0, 1))[None]
        out = sess.run(None, {sess.get_inputs()[0].name: x})[0][0, 0]
    mi, ma = float(out.min()), float(out.max())
    a = (out - mi) / max(ma - mi, 1e-6)
    return cv2.resize(a.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR)
