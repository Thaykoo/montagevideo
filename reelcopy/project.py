"""Stockage des projets (= modèles) sur le disque + tâches en arrière-plan."""
import os
import shutil
import threading
import time
import traceback
import uuid

import numpy as np

from . import analyzer, renderer
from .ffmpeg_utils import dump_json, load_json, probe, thumbnail

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "projets")
os.makedirs(ROOT, exist_ok=True)

_locks = {}
_locks_guard = threading.Lock()


def lock(pid):
    with _locks_guard:
        return _locks.setdefault(pid, threading.RLock())


def pdir(pid):
    safe = "".join(c for c in pid if c.isalnum() or c in "-_")
    return os.path.join(ROOT, safe)


def load(pid):
    return load_json(os.path.join(pdir(pid), "project.json"))


def save(p, touch=True):
    if touch:
        p["rev"] = int(p.get("rev", 0)) + 1
    dump_json(os.path.join(pdir(p["id"]), "project.json"), p)


def frame_data(pid):
    with np.load(os.path.join(pdir(pid), "frames.npz")) as z:
        return {k: z[k] for k in z.files}


def list_projects():
    out = []
    for name in os.listdir(ROOT):
        f = os.path.join(ROOT, name, "project.json")
        if os.path.exists(f):
            try:
                p = load_json(f)
            except Exception:
                continue
            filled = sum(1 for s in p.get("shots", []) if (s.get("slot") or {}).get("clip_id"))
            out.append({
                "id": p["id"], "name": p["name"], "created": p["created"], "status": p.get("status"),
                "shots": len(p.get("shots", [])), "filled": filled,
                "duration": p.get("meta", {}).get("duration"), "thumb": p.get("cover"),
            })
    out.sort(key=lambda x: x["created"], reverse=True)
    return out


# ---------------------------------------------------------------- tâches
JOBS = {}


def start_job(kind, pid, fn):
    jid = uuid.uuid4().hex[:10]
    JOBS[jid] = {"id": jid, "kind": kind, "project": pid, "status": "running", "progress": 0.0,
                 "message": "Démarrage…", "error": None, "result": None}

    def prog(p, msg=""):
        JOBS[jid]["progress"] = float(p)
        if msg:
            JOBS[jid]["message"] = msg

    def runner():
        try:
            JOBS[jid]["result"] = fn(prog)
            JOBS[jid]["status"] = "done"
            JOBS[jid]["progress"] = 1.0
        except Exception as e:
            traceback.print_exc()
            JOBS[jid]["status"] = "error"
            JOBS[jid]["error"] = str(e)

    threading.Thread(target=runner, daemon=True).start()
    return jid


# ---------------------------------------------------------------- création / analyse
def create(name, ref_filename, save_upload):
    pid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    d = pdir(pid)
    os.makedirs(os.path.join(d, "thumbs"))
    os.makedirs(os.path.join(d, "clips"))
    ext = os.path.splitext(ref_filename)[1].lower() or ".mp4"
    ref = "reference" + ext
    save_upload(os.path.join(d, ref))
    p = {"id": pid, "name": name or os.path.splitext(ref_filename)[0], "created": time.time(),
         "reference": ref, "status": "analyse", "meta": {}, "shots": [], "clips": {},
         "options": {"audio": "original", "look_strength": 0.85, "audio_offset": 0.0,
                     "format": "9:16"}}  # Reels / TikTok : vertical par défaut, même si le modèle est en paysage
    save(p)
    return p


def run_analysis(pid, sensitivity=1.0):
    def fn(prog):
        d = pdir(pid)
        with lock(pid):
            p = load(pid)
            p["status"] = "analyse"
            save(p)
        try:
            meta, fd, shots = analyzer.analyze(os.path.join(d, p["reference"]), prog, sensitivity)
        except Exception:
            with lock(pid):
                p = load(pid)
                p["status"] = "erreur"
                save(p)
            raise
        np.savez_compressed(os.path.join(d, "frames.npz"), **fd)
        with lock(pid):
            p = load(pid)
            old = p.get("shots", [])
            p["meta"] = meta
            p["sensitivity"] = sensitivity
            p["shots"] = shots
            # coupes de la vidéo d'origine, gardées pour le « meilleur découpage » même après une coupe musique
            p["video_cuts"] = [sh["start"] for sh in shots[1:]]
            p.pop("cut_mode", None)
            # en cas de ré-analyse, on garde les clips déjà placés dans l'ordre
            for i, sh in enumerate(shots):
                if i < len(old) and old[i].get("slot"):
                    sh["slot"] = old[i]["slot"]
            prog(0.96, "Création des miniatures…")
            make_thumbs(p)
            p["status"] = "pret"
            save(p)
        return {"shots": len(shots)}

    return start_job("analyse", pid, fn)


def make_thumbs(p):
    d = pdir(p["id"])
    ref = os.path.join(d, p["reference"])
    for sh in p["shots"]:
        name = f"thumbs/f_{sh['start_f']}_{sh['end_f']}.jpg"
        if not os.path.exists(os.path.join(d, name)):
            t = sh["start"] + sh["duration"] * 0.5
            try:
                thumbnail(ref, t, os.path.join(d, name))
            except Exception:
                continue
        sh["thumb"] = name
    if p["shots"]:
        p["cover"] = p["shots"][0].get("thumb")


def _rebuild(p, fd, ranges):
    """ranges: liste (start_f, end_f, transition, slot)."""
    fps = p["meta"]["fps"]
    shots = []
    for r in ranges:
        s, e, tr, slot = r[:4]
        old = r[4] if len(r) > 4 else None
        sh = analyzer.shot_from_range(fd, fps, s, e, tr)
        if slot:
            sh["slot"] = slot
        if old:
            # réglages faits à la main : ils survivent aux fusions / coupes
            user = dict(old.get("user_effects") or {})
            for k in ("zone_flash", "strobe"):  # effets qu'on ne peut pas re-détecter sur une seule plage
                if k in (old.get("effects") or {}) and (k != "strobe" or old["start_f"] == s):
                    user.setdefault(k, old["effects"][k])
            if user:
                sh["user_effects"] = user
                eff = sh.setdefault("effects", {})
                for k, v in user.items():
                    if v is None:
                        eff.pop(k, None)
                    else:
                        eff[k] = v
            if old.get("music"):
                sh["music"] = old["music"]
            if old.get("continues_locked"):
                sh["continues"], sh["continues_locked"] = old.get("continues", False), True
        shots.append(sh)
    analyzer.finalize(fd, fps, shots)
    # finalize peut re-détecter un zoom/vignettage : les réglages faits à la main ont le dernier mot
    for sh in shots:
        if p.get("cut_mode") == "musique":
            # coupes posées sur la musique : les fondus/flashs de la vidéo d'origine ne tombent plus au bon endroit
            for k in ("fade_in", "negative_frames", "strobe", "zone_flash"):
                if k not in (sh.get("user_effects") or {}):
                    sh.get("effects", {}).pop(k, None)
        for k, v in (sh.get("user_effects") or {}).items():
            if v is None:
                sh.get("effects", {}).pop(k, None)
            else:
                sh.setdefault("effects", {})[k] = v
    p["shots"] = shots
    make_thumbs(p)


def merge_with_next(pid, i):
    with lock(pid):
        p = load(pid)
        sh = p["shots"]
        if not 0 <= i < len(sh) - 1:
            raise ValueError("Impossible de fusionner ce plan.")
        fd = frame_data(pid)
        ranges = [(s["start_f"], s["end_f"], s["transition"], s.get("slot"), s) for s in sh]
        a, b = ranges[i], ranges[i + 1]
        keep = a if (a[3] or not b[3]) else b
        ranges[i:i + 2] = [(a[0], b[1], a[2], a[3] or b[3], keep[4])]
        _rebuild(p, fd, ranges)
        save(p)
        return p


def split_at(pid, t):
    with lock(pid):
        p = load(pid)
        fps = p["meta"]["fps"]
        f = int(round(t * fps))
        fd = frame_data(pid)
        ranges = [(s["start_f"], s["end_f"], s["transition"], s.get("slot"), s) for s in p["shots"]]
        for k, (s, e, tr, slot, old) in enumerate(ranges):
            if s < f < e:
                if f - s < 2 or e - f < 2:
                    raise ValueError("Trop près d'une coupe existante.")
                ranges[k:k + 1] = [(s, f, tr, slot, old), (f, e, {"type": "cut", "duration": 0.0}, None)]
                break
        else:
            raise ValueError("Il y a déjà une coupe à cet endroit.")
        _rebuild(p, fd, ranges)
        save(p)
        return p


def cut_to_music(pid, every=1, per=0, auto=False):
    """Refait toutes les coupes sur la musique : une coupe à chaque coup dans les passages forts,
    un plan par passage calme. Les clips déjà placés restent là où ils étaient dans le temps.
    auto : « meilleur découpage » = seulement les vrais coups forts, et les coupes de la vidéo
    d'origine là où la musique ne donne rien d'utile (voir music.best_cut_points)."""
    from . import music

    with lock(pid):
        p = load(pid)
        fps, dur = p["meta"]["fps"], p["meta"]["duration"]
        opts = p.get("options", {})
        if opts.get("audio") == "custom" and p.get("custom_audio"):
            src, start = os.path.join(pdir(pid), p["custom_audio"]), float(opts.get("audio_offset", 0))
        else:
            src, start = os.path.join(pdir(pid), p["reference"]), 0.0
        onsets, sections = music.analyze(src, dur, start)
        every = max(1, min(99, int(every or 1)))
        per = max(0, min(8, int(per or 0)))
        if auto:
            vcuts = p.get("video_cuts")
            if vcuts is None and p.get("cut_mode") != "musique":
                vcuts = [sh["start"] for sh in p["shots"][1:]]
            cuts = music.best_cut_points(onsets, sections, vcuts or [], dur)
        else:
            cuts = music.cut_points(onsets, sections, every=every, per=per)
        last = int(p["meta"]["frames"])
        frames, kinds = [], []
        for a, b, hard in cuts:
            fa, fb = int(round(a * fps)), min(last, int(round(b * fps)))
            if frames and fa < frames[-1][1]:
                fa = frames[-1][1]
            if fb - fa < 2:
                if frames:
                    frames[-1] = (frames[-1][0], fb)
                continue
            frames.append((fa, fb))
            kinds.append(hard)
        if frames:
            frames[-1] = (frames[-1][0], last)
        old = p["shots"]

        def shot_at(f):
            for sh in old:
                if sh["start_f"] <= f < sh["end_f"]:
                    return sh
            return {}

        fd = frame_data(pid)
        # pas de mouvement mesuré à travers une coupe de la vidéo d'origine (sinon faux zoom / tremblement)
        vcuts = p.get("video_cuts")
        if vcuts is None and p.get("cut_mode") != "musique":
            vcuts = [sh["start"] for sh in old[1:]]
        fd = dict(fd)
        fd["valid"] = fd["valid"].copy()
        for t in vcuts or []:
            f = int(round(t * fps))
            fd["valid"][max(0, f - 1):f + 2] = False
        # on garde clip, filtre ET réglages faits à la main (zoom/vignettage retirés…) du plan qui était là
        ranges, used = [], set()
        for a, b in frames:
            o = shot_at(a)
            slot = dict(o.get("slot") or {}) if o else None
            if o and id(o) in used and slot:
                # l'ancien plan est coupé en plusieurs : la vidéo des verres ne va que dans le premier morceau
                slot.pop("overlay", None)
            used.add(id(o))
            ranges.append((a, b, {"type": "cut", "duration": 0.0}, slot or None, o or None))
        _rebuild(p, fd, ranges)
        for sh, hard in zip(p["shots"], kinds):
            # chaque plan musical est indépendant : zoom / tremblement mesurés sur le plan seul,
            # pas en « zoom continu » sur des plans qui ne se suivent plus
            fresh = analyzer.shot_from_range(fd, fps, sh["start_f"], sh["end_f"], sh["transition"])["effects"]
            for k in ("zoom", "shake"):
                if k in (sh.get("user_effects") or {}):
                    continue
                if k in fresh:
                    sh["effects"][k] = fresh[k]
                else:
                    sh["effects"].pop(k, None)
            sh["music"] = "fort" if hard else "calme"
            sh["kind"] = "clip"
            sh["continues"] = False
            # sur une coupe musicale, les effets visuels repérés dans la vidéo d'origine ne veulent plus rien dire
            for k in ("fade_in", "fade_out", "negative_frames", "strobe", "zone_flash"):
                sh.get("effects", {}).pop(k, None)
        p["cut_mode"] = "musique"
        p["music_cut"] = "auto" if auto else f"p{per}" if per else f"e{every}"
        save(p)
        return p


def _keep_overlay_opts(new, data, old):
    """Départ et « sort du masque » : gardés quand on change autre chose (recadrage, début, ET autre
    vidéo : le bon moment dépend du plan, pas de la vidéo mise dans le masque) ;
    une valeur vide / null envoyée explicitement les retire."""
    for k in ("delay", "popout", "delay_after", "popout_big"):
        v = data[k] if k in data else old.get(k)
        if v not in (None, "", 0, "0", False):
            new[k] = v if v == "auto" else float(v)


def content_start(path, limit=4.0):
    """Début du vrai contenu d'une vidéo : saute l'intro noire (écran noir, petites photos sur fond
    noir…) que beaucoup de vidéos montées ont au début. 0 si la vidéo commence normalement."""
    import re
    import subprocess

    from .ffmpeg_utils import FFMPEG
    try:
        r = subprocess.run([FFMPEG, "-hide_banner", "-t", str(limit), "-i", path, "-an",
                            "-vf", "scale=90:-2,blackframe=amount=0:threshold=24", "-f", "null", "-"],
                           capture_output=True, text=True, timeout=60)
    except Exception:
        return 0.0
    frames = [(float(t), int(b)) for b, t in re.findall(r"pblack:(\d+) pts:\d+ t:([\d.]+)", r.stderr)]
    if not frames or frames[0][1] < 60:
        return 0.0  # pas d'intro noire
    for t, b in frames:
        if b < 30:
            return round(t, 2)
    return 0.0  # noire jusqu'au bout de ce qu'on a regardé : on ne touche à rien


def _start_of(p, pid, cid):
    """Début conseillé d'une vidéo (après son intro noire), calculé une fois puis gardé."""
    c = p["clips"].get(cid)
    if not c:
        return 0.0
    if "content_start" not in c:
        c["content_start"] = content_start(os.path.join(pdir(pid), c["file"]))
    return float(c["content_start"] or 0.0)


def update_shot(pid, i, data):
    with lock(pid):
        p = load(pid)
        sh = p["shots"][i]
        slot = sh.get("slot") or {}
        old_main = slot.get("clip_id")
        for k in ("clip_id", "offset", "speed", "apply_look", "apply_zoom", "apply_shake", "text", "text_pos",
                  "text_size", "fit", "filter", "follow", "overlay_look", "follow_mode", "text_anim", "text_style",
                  "text_color", "strobe", "strobe_cutout", "subject_filter", "strobe_interval", "strobe_clips",
                  "crop_zoom", "crop_x", "crop_y"):
            if k in data:
                slot[k] = data[k]
        if slot.get("clip_id") and slot["clip_id"] not in p["clips"]:
            slot["clip_id"] = None
        # nouvelle vidéo posée au tout début : on saute son éventuelle intro noire
        if slot.get("clip_id") and slot["clip_id"] != old_main and not float(slot.get("offset") or 0.0):
            slot["offset"] = _start_of(p, pid, slot["clip_id"])
        if "overlay" in data:
            ov = data["overlay"] or {}
            old_ov = dict(slot.get("overlay") or {})
            burst = [c for c in (ov.get("burst") or []) if c in p["clips"]]
            if burst:
                slot["overlay"] = {"clip_id": None, "burst": burst,
                                   "burst_interval": min(0.5, max(0.03, float(ov.get("burst_interval") or 0.067))),
                                   "x": min(1.0, max(0.0, float(ov.get("x", 0.5)))),
                                   "y": min(1.0, max(0.0, float(ov.get("y", 0.5)))),
                                   "zoom": min(4.0, max(0.4, float(ov.get("zoom", 1.0))))}
                _keep_overlay_opts(slot["overlay"], ov, old_ov)
            elif ov.get("clip_id") in p["clips"]:
                off = float(ov.get("offset") or 0.0)
                if not off and ov["clip_id"] != old_ov.get("clip_id"):
                    off = _start_of(p, pid, ov["clip_id"])  # vidéo du masque : pas d'intro noire dans le verre
                slot["overlay"] = {"clip_id": ov["clip_id"], "offset": off,
                                   "x": min(1.0, max(0.0, float(ov.get("x", 0.5)))),
                                   "y": min(1.0, max(0.0, float(ov.get("y", 0.5)))),
                                   "zoom": min(4.0, max(0.4, float(ov.get("zoom", 1.0))))}
                _keep_overlay_opts(slot["overlay"], ov, old_ov)
            else:
                slot.pop("overlay", None)
        sh["slot"] = slot
        if "continues" in data and i > 0:
            sh["continues"] = bool(data["continues"])
            sh["continues_locked"] = True
        if "transition" in data and data["transition"] in ("cut", "dissolve", "flash", "dip_black", "zoom"):
            tt = data["transition"]
            dur = float(data.get("transition_duration") or sh["transition"].get("duration") or 0)
            if tt == "dissolve" and dur <= 0:
                dur = 0.4
            if tt in ("flash", "dip_black") and dur <= 0:
                dur = 0.2
            if tt == "zoom" and dur <= 0:
                dur = 0.3  # durée de chaque moitié : fin du plan d'avant + début de celui-ci
            sh["transition"] = {"type": tt, "duration": 0.0 if tt == "cut" else dur}
            sh["user_transition"] = True  # choisie à la main : c'est la seule qu'on applique au rendu
        if "effects" in data and isinstance(data["effects"], dict):
            eff = sh.setdefault("effects", {})
            user = sh.setdefault("user_effects", {})
            for k, v in data["effects"].items():
                if k not in ("zoom", "shake", "vignette", "fade_in", "fade_out", "zone_flash", "negative_frames", "strobe"):
                    continue
                if v is None:
                    eff.pop(k, None)
                else:
                    eff[k] = v
                user[k] = v
        save(p)
        return p


BROWSER_OK = ("h264", "vp8", "vp9", "av1")


def make_web_proxy(pid, clip):
    """Les vidéos iPhone (HEVC) ne se lisent pas dans le navigateur : on fabrique une copie H.264 pour
    l'aperçu. Le rendu final, lui, utilise toujours le fichier original."""
    from .ffmpeg_utils import run

    d = pdir(pid)
    src = os.path.join(d, clip["file"])
    info = probe(src)
    if info.get("vcodec") in BROWSER_OK and clip["file"].lower().endswith((".mp4", ".webm", ".m4v")):
        return None
    web = f"clips/{clip['id']}_web.mp4"
    run(["-i", src, "-map", "0:v:0", "-map", "0:a:0?", "-vf", "scale='min(1080,iw)':-2,format=yuv420p",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-c:a", "aac", "-b:a", "128k",
         "-movflags", "+faststart", os.path.join(d, web)])
    return web


def ensure_web_proxies():
    """Au démarrage : crée les copies manquantes pour les clips déjà importés."""
    for name in os.listdir(ROOT):
        f = os.path.join(ROOT, name, "project.json")
        if not os.path.exists(f):
            continue
        try:
            p = load(name)
        except Exception:
            continue
        for cid, c in list(p.get("clips", {}).items()):
            if "web" in c:
                continue
            try:
                web = make_web_proxy(name, c)
            except Exception:
                web = None
            with lock(name):
                p2 = load(name)
                if cid in p2["clips"]:
                    p2["clips"][cid]["web"] = web
                    save(p2, touch=False)


def _normalize_image(src, out_jpg, max_side=2160):
    """Si src est une image (JPEG, PNG, HEIC/HEIF iPhone, WebP…, quelle que soit
    son extension), l'écrit en JPEG orienté et redimensionné, et renvoie out_jpg.
    Sinon (vidéo), renvoie None."""
    try:
        from PIL import Image, ImageOps
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except Exception:
            pass
        with open(src, "rb") as f:
            head = f.read(32)
        is_heif = head[4:8] == b"ftyp" and any(b in head[8:32] for b in (b"heic", b"heix", b"mif1", b"heim", b"hevc", b"avif"))
        if head[4:8] == b"ftyp" and not is_heif:
            return None  # mp4/mov
        im = Image.open(src)
        if getattr(im, "n_frames", 1) > 1 and not is_heif:
            return None  # GIF animé etc. : laissé à ffmpeg
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((max_side, max_side))
        im.save(out_jpg, quality=93)
        return out_jpg
    except Exception:
        return None


def add_clip(pid, filename, save_upload):
    cid = uuid.uuid4().hex[:8]
    ext = os.path.splitext(filename)[1].lower() or ".mp4"
    d = pdir(pid)
    rel = f"clips/{cid}{ext}"
    save_upload(os.path.join(d, rel))
    # photo reconnue par son contenu (pas par l'extension : une photo iPhone HEIC
    # renommée en .png reste une HEIC) → JPEG droit, en couleurs normales
    img_path = _normalize_image(os.path.join(d, rel), os.path.join(d, f"clips/{cid}_src.jpg"))
    if img_path:
        os.remove(os.path.join(d, rel))
        rel, ext = f"clips/{cid}_src.jpg", ".jpg"
    if img_path or ext in (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".heic", ".heif"):
        # une photo devient une vidéo de 6 s (image fixe)
        from .ffmpeg_utils import run
        vid = f"clips/{cid}.mp4"
        run(["-loop", "1", "-i", os.path.join(d, rel), "-t", "30", "-r", "30",
             "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p", "-c:v", "libx264", "-crf", "16",
             os.path.join(d, vid)])
        os.remove(os.path.join(d, rel))
        rel = vid
    info = probe(os.path.join(d, rel))
    thumb = f"clips/{cid}.jpg"
    try:
        thumbnail(os.path.join(d, rel), min(0.5, info["duration"] / 2), os.path.join(d, thumb))
    except Exception:
        thumb = None
    clip = {"id": cid, "name": filename, "file": rel, "duration": info["duration"], "width": info["width"],
            "height": info["height"], "thumb": thumb}
    try:
        clip["web"] = make_web_proxy(pid, clip)
    except Exception:
        clip["web"] = None
    with lock(pid):
        p = load(pid)
        p["clips"][cid] = clip
        save(p)
    return clip


def autofill(pid, clip_ids):
    """Place les clips donnés, dans l'ordre, dans les cases vides."""
    with lock(pid):
        p = load(pid)
        it = iter(clip_ids)
        for sh in p["shots"]:
            if sh["kind"] != "clip" or sh.get("continues"):
                continue
            slot = sh.get("slot") or {}
            if slot.get("clip_id"):
                continue
            cid = next(it, None)
            if cid is None:
                break
            slot.update({"clip_id": cid, "offset": 0.0})
            sh["slot"] = slot
        save(p)
        return p


def delete_clip(pid, cid):
    with lock(pid):
        p = load(pid)
        clip = p["clips"].pop(cid, None)
        for sh in p["shots"]:
            slot = sh.get("slot") or {}
            if slot.get("clip_id") == cid:
                slot["clip_id"] = None
            ov = slot.get("overlay") or {}
            if cid in (ov.get("burst") or []):
                ov["burst"] = [c for c in ov["burst"] if c != cid]
                if not ov["burst"]:
                    slot.pop("overlay", None)
            elif ov.get("clip_id") == cid:
                slot.pop("overlay", None)
        save(p)
    if clip:
        for f in (clip.get("file"), clip.get("thumb"), clip.get("web")):
            if f:
                try:
                    os.remove(os.path.join(pdir(pid), f))
                except OSError:
                    pass


def set_zone(pid, cid, t, rect, shape="auto", blend="normal", opacity=1.0, feather=0.02, shrink=0.0):
    """Enregistre la zone d'incrustation dessinée sur un clip et lance son suivi automatique."""
    from . import overlay

    rect = [float(np.clip(v, 0, 1)) for v in rect]
    if rect[2] < 0.01 or rect[3] < 0.01:
        raise ValueError("Zone trop petite.")

    def fn(prog):
        p = load(pid)
        clip = p["clips"][cid]
        track = f"clips/{cid}_zone.npz"
        src = os.path.join(pdir(pid), clip["file"])
        zshape, mask, mask_box = shape, None, None
        if shape == "auto":
            prog(0.03, "Détection du contour…")
            mask = f"clips/{cid}_mask.png"
            mask_box = overlay.detect_shape_mask(src, float(t), rect, os.path.join(pdir(pid), mask))
            if mask_box is None:  # échec : forme arrondie classique
                zshape, mask = "rounded", None
        color_model = None
        if mask:
            prog(0.06, "Couleurs du verre…")
            try:
                if overlay.build_color_model(src, float(t), rect, os.path.join(pdir(pid), mask), mask_box,
                                             os.path.join(pdir(pid), f"clips/{cid}_color.npy")):
                    color_model = f"clips/{cid}_color.npy"
            except Exception:
                color_model = None
        overlay.track_zone(src, float(t), rect, os.path.join(pdir(pid), track), progress=prog)
        with lock(pid):
            p = load(pid)
            p["clips"][cid]["zone"] = {"t": float(t), "rect": rect, "shape": zshape, "blend": blend,
                                       "opacity": float(opacity), "feather": float(feather), "track": track,
                                       "mask": mask, "mask_box": mask_box, "shrink": float(shrink),
                                       "color_model": color_model, "dynamic": True,
                                       "auto_failed": shape == "auto" and mask is None}
            save(p)
        return {"ok": True, "auto_failed": shape == "auto" and mask is None}

    return start_job("zone", pid, fn)


def zone_track(pid, cid):
    p = load(pid)
    z = (p["clips"].get(cid) or {}).get("zone")
    if not z:
        return None
    with np.load(os.path.join(pdir(pid), z["track"])) as d:
        return {"fps": float(d["fps"]), "boxes": np.round(d["boxes"], 4).tolist(), **{k: z[k] for k in z if k != "track"}}


def remove_zone(pid, cid):
    with lock(pid):
        p = load(pid)
        p["clips"][cid].pop("zone", None)
        save(p)
        return p


def duplicate(pid):
    src = load(pid)
    new_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    d = pdir(new_id)
    os.makedirs(os.path.join(d, "clips"))
    shutil.copytree(os.path.join(pdir(pid), "thumbs"), os.path.join(d, "thumbs"))
    for f in (src["reference"], "frames.npz"):
        shutil.copy2(os.path.join(pdir(pid), f), os.path.join(d, f))
    src.update({"id": new_id, "name": src["name"] + " (copie)", "created": time.time(), "clips": {},
                "custom_audio": None})
    src.pop("render", None)
    src.pop("guide", None)
    for sh in src["shots"]:
        sh.pop("slot", None)
    save(src)
    return src


def delete(pid):
    shutil.rmtree(pdir(pid), ignore_errors=True)


def run_render(pid):
    def fn(prog):
        p = load(pid)
        rev = p.get("rev", 0)
        fd = frame_data(pid)
        out = os.path.join(pdir(pid), "rendu.mp4")
        tmp = os.path.join(pdir(pid), "rendu_tmp.mp4")
        renderer.render(p, pdir(pid), fd, tmp, prog)
        os.replace(tmp, out)
        with lock(pid):
            p = load(pid)
            p["render"] = {"file": "rendu.mp4", "at": time.time(), "rev": rev}
            save(p, touch=False)
        return {"file": "rendu.mp4"}

    return start_job("rendu", pid, fn)


def run_guide(pid):
    def fn(prog):
        p = load(pid)
        out = os.path.join(pdir(pid), "modele.mp4")
        renderer.render_guide(p, pdir(pid), out, prog)
        with lock(pid):
            p = load(pid)
            p["guide"] = {"file": "modele.mp4", "at": time.time()}
            save(p, touch=False)
        return {"file": "modele.mp4"}

    return start_job("modele", pid, fn)


def shot_list_text(p):
    lines = [f"Modèle : {p['name']}", f"Durée totale : {p['meta'].get('duration', 0):.2f} s", ""]
    for i, sh in enumerate(p["shots"]):
        tags = sh.get("look_tags", []) + renderer.effect_labels(sh)
        kind = "" if sh["kind"] == "clip" else (" [ÉCRAN NOIR]" if sh["kind"] == "black" else " [ÉCRAN BLANC]")
        if sh.get("continues"):
            kind += " [SUITE DU PLAN PRÉCÉDENT]"
        lines.append(f"Plan {i + 1:>2} | {sh['start']:6.2f}s → {sh['end']:6.2f}s | {sh['duration']:.2f} s{kind}"
                     + (f" | {', '.join(tags)}" if tags else ""))
    return "\n".join(lines) + "\n"
