"""Rendu : assemble tes clips selon le modèle (durées, transitions, look, zoom, texte, musique)."""
import os
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np

from . import color
from .ffmpeg_utils import iter_frames

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/montserrat/Montserrat-Black.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/ubuntu/Ubuntu-B.ttf",
]
FONT = next((f for f in FONT_CANDIDATES if os.path.exists(f)), None)
POSTER_FONT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fonts", "Anton-Regular.ttf")


FORMATS = {"9:16": (1080, 1920), "4:5": (1080, 1350), "1:1": (1080, 1080), "16:9": (1920, 1080)}


def output_size(meta, fmt="original"):
    if fmt in FORMATS:
        return FORMATS[fmt]
    w, h = meta["width"], meta["height"]
    short = min(w, h)
    k = 1080 / short
    return int(round(w * k / 2)) * 2, int(round(h * k / 2)) * 2


def _font_opt():
    return f"fontfile={FONT}:" if FONT else ""


def _drawtext(textfile, size, y_expr, box=False, style="classic", color=None, enable=None):
    """style : classic (blanc contour noir), impact (grosse police affiche, orange, ombre),
    cine (grosse police claire, ombre douce, comme les titres « posés » dans le décor)."""
    if style in ("impact", "cine") and os.path.exists(POSTER_FONT):
        col = color or ("0xF39A4A" if style == "impact" else "0xE8ECEF")
        opts = (f"drawtext=fontfile={POSTER_FONT}:textfile={textfile}:expansion=none:fontsize={size}:"
                f"fontcolor={col}:shadowcolor=black@{0.75 if style == 'impact' else 0.5}:"
                f"shadowx={max(2, size // 22)}:shadowy={max(2, size // 16)}:"
                f"borderw={max(1, size // 40)}:bordercolor=0x3a1d0a@0.6:line_spacing={size // 8}:"
                f"x=(w-text_w)/2:y={y_expr}")
    else:
        opts = (f"drawtext={_font_opt()}textfile={textfile}:expansion=none:fontsize={size}:fontcolor={color or 'white'}:"
                f"borderw={max(2, size // 12)}:bordercolor=black@0.85:line_spacing={size // 5}:"
                f"x=(w-text_w)/2:y={y_expr}")
    if box:
        opts += f":box=1:boxcolor=black@0.45:boxborderw={size // 3}"
    if enable:
        opts += f":enable='{enable}'"
    return opts


def text_stages(text, anim, start, length):
    """Découpe le texte selon l'animation : [(texte, début, fin)]. « words » = les mots s'ajoutent un à
    un (LOOK → LOOK AT → LOOK AT THIS), « word » = un mot à la fois, réparti sur la durée du plan."""
    words = text.split()
    if anim not in ("words", "word") or len(words) < 2:
        return [(text, None, None)]
    step = length / len(words)
    out = []
    for k in range(len(words)):
        a = start + k * step
        b = start + (k + 1) * step if k < len(words) - 1 else start + length + 1
        out.append((" ".join(words[:k + 1]) if anim == "words" else words[k], a, b))
    return out


def crop_filter(slot, W=None, H=None):
    """Recadrage choisi pour le plan (zoom dans l'image + position), appliqué avant la mise à l'échelle.
    Avec W, H (mode « Remplir l'écran ») : la fenêtre a déjà la forme de la vidéo finale, donc on peut
    déplacer l'image même sans zoomer (ex. vidéo en largeur mise en 9:16) ; c'est exactement ce que
    montre l'aperçu « ⛶ Agrandir » de l'interface. Sans W, H : zoom simple dans l'image."""
    z = min(4.0, max(1.0, float(slot.get("crop_zoom") or 1.0)))
    x = min(1.0, max(0.0, float(slot.get("crop_x", 0.5))))
    y = min(1.0, max(0.0, float(slot.get("crop_y", 0.5))))
    if W and H and slot.get("fit") != "contain":
        if z <= 1.005 and abs(x - 0.5) < 0.005 and abs(y - 0.5) < 0.005:
            return None
        a = W / H
        w = f"trunc(min(iw\\,ih*{a:.6f})/{z:.4f}/2)*2"
        h = f"trunc(min(ih\\,iw/{a:.6f})/{z:.4f}/2)*2"
        return f"crop={w}:{h}:(iw-ow)*{x:.4f}:(ih-oh)*{y:.4f}"
    if z <= 1.01:
        return None
    return f"crop=trunc(iw/{z:.4f}/2)*2:trunc(ih/{z:.4f}/2)*2:(iw-iw/{z:.4f})*{x:.4f}:(ih-ih/{z:.4f})*{y:.4f}"


TEXT_Y = {"top": "h*0.14", "upper": "h*0.30-text_h/2", "center": "(h-text_h)/2", "bottom": "h*0.78-text_h"}


def clip_stats(path, start, duration, width=160):
    """Stats de couleur d'une portion de clip (≈ 4 images/s)."""
    from .ffmpeg_utils import probe

    info = probe(path)
    h = max(2, int(round(width * info["height"] / max(info["width"], 1) / 2)) * 2)
    acc = np.zeros(color.STAT_LEN)
    n = 0
    for rgb in iter_frames(path, width, h, 4, start=start, duration=max(duration, 0.3)):
        acc += color.frame_stats(rgb)
        n += 1
    if n == 0:
        for rgb in iter_frames(path, width, h, 4, start=0, duration=2):
            acc += color.frame_stats(rgb)
            n += 1
    return acc, n


def plan_timeline(shots):
    """Longueur de chaque segment, en tenant compte du chevauchement des fondus enchaînés."""
    out = []
    for i, sh in enumerate(shots):
        din = sh["transition"]["duration"] if (i > 0 and sh["transition"]["type"] == "dissolve") else 0.0
        nxt = shots[i + 1] if i + 1 < len(shots) else None
        dout = nxt["transition"]["duration"] if (nxt and nxt["transition"]["type"] == "dissolve") else 0.0
        # un fondu ne peut pas dépasser la moitié des plans qu'il relie
        din = min(din, sh["duration"] * 0.9, shots[i - 1]["duration"] * 0.9) if din else 0.0
        if nxt and dout:
            dout = min(dout, sh["duration"] * 0.9, nxt["duration"] * 0.9)
        out.append({"pre": din / 2, "post": dout / 2, "length": sh["duration"] + din / 2 + dout / 2, "din": din})
    return out


def overlay_delay(sh, slot, project, pdir):
    """Départ (s) de la vidéo incrustée dans le plan : un nombre, ou « auto » = dès que le verre apparaît."""
    ov = slot.get("overlay") or {}
    d = ov.get("delay")
    if not d:
        return 0.0
    if d != "auto":
        return max(0.0, min(float(d), sh["duration"] - 0.1))
    clip = project["clips"].get(slot.get("clip_id"))
    zone = (clip or {}).get("zone") or {}
    if not zone.get("color_model") or not zone.get("track"):
        return 0.0
    from . import overlay

    z = dict(zone, color_model_abs=os.path.join(pdir, zone["color_model"]))
    speed = float(slot.get("speed") or 1.0)
    try:
        t = overlay.lens_appear_time(os.path.join(pdir, clip["file"]), float(slot.get("offset") or 0.0),
                                     sh["duration"] * speed, os.path.join(pdir, zone["track"]), z,
                                     after=float(ov.get("delay_after", 0.05)))
    except Exception:
        return 0.0
    return min(t / speed, sh["duration"] - 0.1)


def resolve_slots(shots, clips, delays=None):
    """Clip réellement utilisé par chaque plan : un plan « suite » sans clip reprend le clip du plan
    précédent là où il s'était arrêté (idem pour la vidéo incrustée). delays : {plan: départ de la vidéo
    incrustée} — la suite reprend alors là où la vidéo incrustée s'est vraiment arrêtée."""
    delays = delays or {}
    out = []
    for i, sh in enumerate(shots):
        slot = dict(sh.get("slot") or {})
        if slot.get("overlay") and i in delays:
            slot["overlay"] = {**slot["overlay"], "_delay": delays[i]}
        prev = out[i - 1] if i > 0 else None
        pov = (prev or {}).get("overlay") or {}
        if slot.get("follow_mode") == "overlay" and pov.get("clip_id") in clips and not (slot.get("clip_id") in clips):
            # on « plonge » dans le masque : la vidéo des lunettes continue en plein écran
            adv = shots[i - 1]["duration"] - float(pov.get("_delay") or 0.0)  # la vidéo incrustée n'est pas accélérée
            slot["clip_id"] = pov["clip_id"]
            slot["offset"] = float(pov.get("offset") or 0.0) + adv
            slot["auto"] = "overlay"
            slot.pop("overlay", None)
            out.append(slot)
            continue
        follow = sh.get("continues") and slot.get("follow", True) and prev is not None
        if follow and not (slot.get("clip_id") in clips) and prev.get("clip_id") in clips:
            adv = shots[i - 1]["duration"] * float(prev.get("speed") or 1.0)
            for k in ("speed", "apply_zoom", "apply_shake", "fit", "overlay_look", "crop_zoom", "crop_x", "crop_y"):  # le filtre reste propre à chaque plan
                if k in prev and k not in slot:
                    slot[k] = prev[k]
            slot["clip_id"] = prev["clip_id"]
            slot["offset"] = float(prev.get("offset") or 0.0) + adv
            slot["auto"] = True
        ov = slot.get("overlay") or {}
        if follow and not (ov.get("clip_id") in clips) and not ov.get("burst") and prev \
                and (prev.get("overlay") or {}).get("clip_id") in clips and not (prev.get("overlay") or {}).get("burst") \
                and slot.get("clip_id") == prev.get("clip_id"):
            pov = prev["overlay"]
            adv = shots[i - 1]["duration"] - float(pov.get("_delay") or 0.0)  # vidéo incrustée : vitesse normale
            slot["overlay"] = {**pov, "offset": float(pov.get("offset") or 0.0) + adv, "auto": True}
        out.append(slot)
    return out


def add_strobe_backgrounds(shots, slots, project, pdir):
    """Décors de l'effet « fond qui défile » : ceux choisis pour le plan, sinon automatiquement
    les vidéos/photos des AUTRES plans (comme dans les modèles : on revoit les plans du début)."""
    clips = project["clips"]
    for i, sh in enumerate(shots):
        if not (sh.get("effects") or {}).get("strobe"):
            continue
        slot = slots[i]
        chosen = [c for c in (slot.get("strobe_clips") or []) if c in clips]
        bg = [(os.path.join(pdir, clips[c]["file"]), 0.0, None) for c in chosen]
        if not bg:
            # chaque autre plan (vidéo + moment) devient un décor ; doublons et plans « suite » ignorés
            seen = {(slot.get("clip_id"), round(float(slot.get("offset") or 0.0), 1))}
            for j, o in enumerate(slots):
                c = o.get("clip_id")
                key = (c, round(float(o.get("offset") or 0.0), 1))
                if j != i and c in clips and key not in seen and not o.get("auto"):
                    seen.add(key)
                    bg.append((os.path.join(pdir, clips[c]["file"]), key[1], crop_filter(o)))
        slot["_strobe_bg"] = bg


def burst_ids(ov, project):
    return [c for c in (ov.get("burst") or []) if c in project["clips"]]


def render_segment(i, shot, tl, project, pdir, workdir, W, H, fps, strength, fd, slot):
    seg = os.path.join(workdir, f"seg_{i:03d}.mp4")
    L = tl["length"]
    clip = project["clips"].get(slot.get("clip_id")) if slot.get("clip_id") else None
    ref_stats = fd["stats"]
    eff = shot.get("effects", {})
    vf = []
    inputs = []
    strobe_bg = slot.get("_strobe_bg") if eff.get("strobe") and slot.get("strobe", True) else None

    if shot["kind"] in ("black", "white") and not clip:
        inputs = ["-f", "lavfi", "-i", f"color=c={shot['kind']}:s={W}x{H}:r={fps}:d={L:.3f}"]
    elif not clip and not strobe_bg:
        # case vide : carte avec le numéro du plan
        with open(os.path.join(workdir, f"ph_{i:03d}.txt"), "w", encoding="utf-8") as f:
            f.write(f"PLAN {i + 1}\n{shot['duration']:.1f} s")
        inputs = ["-f", "lavfi", "-i", f"color=c=0x1d2027:s={W}x{H}:r={fps}:d={L:.3f}"]
        vf.append(_drawtext(f"ph_{i:03d}.txt", int(H * 0.05), "(h-text_h)/2"))
    else:
        speed = float(slot.get("speed") or 1.0)
        start = max(0.0, float(slot.get("offset") or 0.0) - tl["pre"] * speed)
        src_len = L * speed
        src_file = os.path.join(pdir, clip["file"]) if clip else None
        if clip and clip.get("duration") and start > clip["duration"] - 0.15:
            start = max(0.0, clip["duration"] - 0.15)  # clip trop court : on fige la fin
        # --- filtres de look (N&B, look copié…) du plan
        look_vf = []
        mode = slot.get("filter", "auto")
        if not slot.get("apply_look", True) or strobe_bg:
            mode = "none"  # fond qui défile : chaque décor garde ses couleurs
        if mode == "bw":
            look_vf.append("hue=s=0,eq=contrast=1.12")
        elif mode == "negative":
            look_vf.append("negate")
        elif mode == "negative_bw":
            look_vf.append("hue=s=0,negate")
        if mode == "auto" and strength > 0 and shot["kind"] == "clip":
            lo, hi = shot["look_range"]
            keep = slice(lo, hi)
            st = ref_stats[keep]
            if "neg" in fd:
                m = ~fd["neg"][keep]
                if m.any():
                    st = st[m]
            dst = st.sum(0)
            src, _ = clip_stats(src_file, float(slot.get("offset") or 0.0), src_len)
            lut = color.build_lut(src, dst, strength)
            color.write_cube(lut, os.path.join(workdir, f"lut_{i:03d}.cube"))
            look_vf.append(f"lut3d=file=lut_{i:03d}.cube:interp=tetrahedral")

        ov = slot.get("overlay") or {}
        zone = clip.get("zone") if clip else None
        if strobe_bg:
            from . import strobe

            st = eff["strobe"]
            cut = bool(slot.get("strobe_cutout", st.get("cutout", True))) and clip is not None
            sfilt = slot.get("subject_filter") or ("bw" if st.get("subject_bw") else "none")
            out = os.path.join(workdir, f"strobe_{i:03d}.mp4")
            strobe.render(out, W, H, fps, src_len, float(slot.get("strobe_interval") or st["interval"]),
                          strobe_bg, (src_file, start, crop_filter(slot)) if cut else None, sfilt)
            inputs = ["-i", out]
        elif (ov.get("clip_id") in project["clips"] or burst_ids(ov, project)) and zone and zone.get("track"):
            from . import overlay

            comp = os.path.join(workdir, f"comp_{i:03d}.mp4")
            burst = burst_ids(ov, project)
            if burst:
                # rafale : les photos/vidéos choisies défilent dans le masque (une toutes les ~2 images)
                from . import strobe

                bfile = os.path.join(workdir, f"burst_{i:03d}.mp4")
                strobe.render(bfile, 1280, 1280, fps, src_len + 0.6, float(ov.get("burst_interval") or 0.067),
                              [(os.path.join(pdir, project["clips"][c]["file"]), 0.0) for c in burst])
                ins, ins_start = {"file": bfile, "duration": src_len + 0.6}, 0.0
            else:
                ins = project["clips"][ov["clip_id"]]
                ins_start = max(0.0, float(ov.get("offset") or 0.0) - tl["pre"] * speed)
            if ins.get("duration") and ins_start > ins["duration"] - 0.15:
                ins_start = max(0.0, ins["duration"] - 0.15)
            keep_colors = slot.get("overlay_look", "original") != "match"
            main_src, main_start, track_start = src_file, start, None
            if keep_colors and look_vf:
                # on applique le look à la vidéo principale seulement : la vidéo incrustée garde ses couleurs
                graded = os.path.join(workdir, f"graded_{i:03d}.mp4")
                _run_in(workdir, ["-ss", f"{start:.3f}", "-t", f"{src_len + 0.6:.3f}", "-i", src_file,
                                  "-vf", ",".join(look_vf + ["format=yuv420p"]), "-an", "-c:v", "libx264",
                                  "-preset", "veryfast", "-crf", "14", os.path.basename(graded)])
                main_src, main_start, track_start = graded, 0.0, start
                look_vf = []
            overlay.composite(main_src, main_start, L, os.path.join(pdir, zone["track"]),
                              os.path.join(pdir, ins["file"]), ins_start, comp, fps,
                              shape=zone.get("shape", "ellipse"), blend=zone.get("blend", "normal"),
                              opacity=float(zone.get("opacity", 1.0)), feather=float(zone.get("feather", 0.08)),
                              mask_png=os.path.join(pdir, zone["mask"]) if zone.get("mask") else None,
                              mask_box=zone.get("mask_box"), shrink=float(zone.get("shrink", 0.0)),
                              track_start=track_start, framing=ov,
                              zone_flash=float((eff.get("zone_flash") or {}).get("duration", 0)) + tl["pre"] if eff.get("zone_flash") else 0.0,
                              color_model=os.path.join(pdir, zone["color_model"])
                              if zone.get("color_model") and zone.get("dynamic", True) else None,
                              mask_src=(src_file, start) if main_src != src_file else None,
                              delay=float(ov.get("_delay") or 0.0) + (tl["pre"] if ov.get("_delay") else 0.0),
                              popout=float(ov.get("popout") or 0.0), main_speed=speed,
                              popout_big=bool(ov.get("popout_big")))
            inputs = ["-i", comp]
            speed = 1.0  # l'accéléré/ralenti du clip principal est déjà appliqué dans l'incrustation
        else:
            inputs = ["-ss", f"{start:.3f}", "-t", f"{src_len + 0.5:.3f}", "-i", src_file]
        vf.append("setpts=(PTS-STARTPTS)/%.4f" % speed)
        cf = crop_filter(slot, W, H) if not strobe_bg else None
        if cf:
            vf.append(cf)
        if slot.get("fit") == "contain":
            vf.append(f"scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black")
        else:
            vf.append(f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H}")
        vf.append(f"fps={fps}")
        vf.append(f"tpad=stop_mode=clone:stop_duration={L:.3f}")
        nf = max(2, int(round(L * fps)))
        z = eff.get("zoom")
        if z and slot.get("apply_zoom", True):
            a = float(z["amount"])
            p = f"(on/{nf - 1})"
            if "from" in z:  # zoom continu sur plusieurs plans
                zf, zt = float(z["from"]), float(z["to"])
                zexpr = f"{zf:.5f}+({zt - zf:.5f})*{p}"
            else:
                ease = f"(1-pow(1-{p},2))"  # démarrage rapide, fin douce (comme les zooms des templates)
                zexpr = f"1+{a - 1:.4f}*{ease}" if z["direction"] == "in" else f"{a:.4f}-{a - 1:.4f}*{ease}"
            vf.append(f"scale={W * 2}:{H * 2}:flags=bicubic")
            vf.append(f"zoompan=z='{zexpr}':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={W}x{H}:fps={fps}")
        sk = eff.get("shake")
        if sk and slot.get("apply_shake", True):
            c = 1 + 2.5 * float(sk["amount"])
            vf.append(f"crop=w=iw/{c:.4f}:h=ih/{c:.4f}:"
                      f"x='(iw-ow)/2*(1+sin(n*12.9898+1.7))':y='(ih-oh)/2*(1+sin(n*78.233+0.3))'")
            vf.append(f"scale={W}:{H}")
        vf.extend(look_vf)
        for a_, b_ in eff.get("negative_frames", []):
            a_, b_ = a_ + tl["pre"], b_ + tl["pre"]
            vf.append(f"negate=enable='between(t,{a_:.3f},{b_ - 0.001:.3f})'")
        vg = eff.get("vignette")
        if vg and slot.get("apply_look", True) and slot.get("filter", "auto") == "auto":
            ang = min(1.1, max(0.35, 0.25 + float(vg["amount"]) * 1.7))
            vf.append(f"vignette=angle={ang:.3f}")

    # zoom qui traverse : le plan d'avant fonce en zoom, celui-ci arrive zoomé et se dézoome d'un coup
    zin = _zoom_through(i, shot, project, L, fps, W, H, "in", slot, pdir)
    if zin:
        vf.extend(zin)
    zout = _zoom_through(i, shot, project, L, fps, W, H, "out", slot, pdir)
    if zout:
        vf.extend(zout)

    # transitions d'entrée et fondus
    ttype = shot["transition"]["type"]
    if i > 0 and ttype in ("flash", "dip_black"):
        d = min(float(shot["transition"]["duration"]), L * 0.6)
        vf.append(f"fade=t=in:st=0:d={d:.3f}:color={'white' if ttype == 'flash' else 'black'}")
    elif "fade_in" in eff:
        d = min(float(eff["fade_in"]["duration"]), L * 0.6)
        vf.append(f"fade=t=in:st=0:d={d:.3f}:color={eff['fade_in']['color']}")
    if "fade_out" in eff:
        d = min(float(eff["fade_out"]["duration"]), L * 0.6)
        vf.append(f"fade=t=out:st={L - d:.3f}:d={d:.3f}:color={eff['fade_out']['color']}")

    txt = (slot.get("text") or "").strip()
    if txt:
        size = int(H * float(slot.get("text_size") or 0.045))
        style = slot.get("text_style") or "classic"
        if style in ("impact", "cine"):
            txt = txt.upper()
        y = TEXT_Y.get(slot.get("text_pos"), TEXT_Y["center"])
        for k, (part, a, b) in enumerate(text_stages(txt, slot.get("text_anim"), tl["pre"], shot["duration"])):
            name = f"txt_{i:03d}_{k}.txt"
            with open(os.path.join(workdir, name), "w", encoding="utf-8") as f:
                f.write(part)
            en = None if a is None else f"between(t,{a:.3f},{b:.3f})"
            vf.append(_drawtext(name, size, y, style=style, color=slot.get("text_color") or None, enable=en))

    vf.append("setsar=1,format=yuv420p")
    _run_in(workdir, [*inputs, "-vf", ",".join(vf), "-t", f"{L:.3f}", "-r", str(fps), "-an",
                      "-c:v", "libx264", "-preset", "fast", "-crf", "13", os.path.basename(seg)])
    return seg


ZOOM_THROUGH = 1.9  # agrandissement maximal au moment de la coupe


def _lens_center(slot, project, pdir, L):
    """Centre (0-1) du verre du masque à la fin du plan, si une vidéo est incrustée dans le masque."""
    ov = slot.get("overlay") or {}
    clip = project["clips"].get(slot.get("clip_id"))
    zone = (clip or {}).get("zone") or {}
    if not (ov.get("clip_id") or ov.get("burst")) or not zone.get("track"):
        return None
    try:
        import numpy as np
        z = np.load(os.path.join(pdir, zone["track"]))
        boxes, tfps = z["boxes"], float(z["fps"])
        speed = float(slot.get("speed") or 1.0)
        t = float(slot.get("offset") or 0.0) + L * speed
        if clip.get("duration"):
            t = min(t, clip["duration"] - 0.05)  # vidéo figée : dernière image
        cx, cy, bw, bh = boxes[int(np.clip(round(t * tfps), 0, len(boxes) - 1))]
        mx, my, mw, mh = zone.get("mask_box") or (0, 0, 1, 1) if zone.get("shape") == "auto" else (0, 0, 1, 1)
        return (float(cx - bw / 2 + (mx + mw / 2) * bw), float(cy - bh / 2 + (my + mh / 2) * bh))
    except Exception:
        return None


def _zoom_through(i, shot, project, L, fps, W, H, side, slot=None, pdir=""):
    """Filtres de la liaison « zoom qui traverse ».
    side="out" : le plan suivant a la transition → ce plan finit en fonçant en zoom (accélération).
                 S'il y a une vidéo dans le masque, on plonge DANS le verre (×6 vers le verre) :
                 le plan suivant (la suite de cette vidéo en plein écran) arrive comme si on y entrait.
    side="in"  : ce plan a la transition → il commence zoomé et revient à ×1 (démarrage brutal, fin douce).
    Un léger flou de vitesse entoure la coupe."""
    shots = project["shots"]
    slot = slot or {}
    if side == "in":
        if i == 0 or shot["transition"]["type"] != "zoom":
            return None
        d = float(shot["transition"].get("duration") or 0.3)
        prev = shots[i - 1].get("slot") or {}
        if (prev.get("overlay") or {}).get("clip_id") or (prev.get("overlay") or {}).get("burst"):
            return None  # après la plongée dans le verre : le plan démarre directement, sans 2e zoom
        zmax = ZOOM_THROUGH
    else:
        if i + 1 >= len(shots) or shots[i + 1]["transition"]["type"] != "zoom":
            return None
        d = float(shots[i + 1]["transition"].get("duration") or 0.3)
        zmax = ZOOM_THROUGH
    center = _lens_center(slot, project, pdir, L) if side == "out" else None
    if center:
        zmax, d = 6.0, max(d, 0.45)  # plongée dans le verre : plus fort et un peu plus long
    d = max(0.1, min(d, L * 0.6))
    nf = max(2, int(round(L * fps)))
    nd = max(2, int(round(d * fps)))
    if side == "in":
        p = f"min(1,on/{nd})"
        z = f"1+{zmax - 1:.3f}*pow(1-{p},2)"
        blur = f"lt(t,{min(d, 0.1):.3f})"
    else:
        p = f"max(0,(on-{nf - nd})/{nd})"
        # croissance exponentielle : on accélère en entrant, sans à-coup
        z = f"exp({__import__('math').log(zmax):.4f}*pow({p},2))"
        blur = f"gte(t,{L - min(d, 0.12):.3f})"
    cx, cy = center or (0.5, 0.5)
    x = f"max(0,min(iw-iw/zoom,{cx:.4f}*iw-iw/zoom/2))"
    y = f"max(0,min(ih-ih/zoom,{cy:.4f}*ih-ih/zoom/2))"
    return [f"scale={W * 2}:{H * 2}:flags=bicubic",
            f"zoompan=z='{z}':d=1:x='{x}':y='{y}':s={W}x{H}:fps={fps}",
            f"gblur=sigma=6:enable='{blur}'"]


def _run_in(cwd, args):
    import subprocess

    from .ffmpeg_utils import FFMPEG, FFmpegError

    proc = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *args], cwd=cwd,
                          capture_output=True, text=True, timeout=1800)
    if proc.returncode != 0:
        raise FFmpegError(proc.stderr.strip()[-1500:])


def chosen_only(shot):
    """Le plan tel que l'utilisateur l'a réglé, sans rien d'ajouté tout seul : les effets repérés dans
    la vidéo modèle (zoom, tremblement, vignettage, flashs, fondus…), son look copié et ses transitions
    ne sont PAS appliqués. Seuls comptent les réglages choisis à la main (filtre, transition, effets
    cochés, recadrage, vitesse…)."""
    sh = dict(shot)
    sh["effects"] = {k: v for k, v in (shot.get("user_effects") or {}).items() if v is not None}
    if not shot.get("user_transition"):
        sh["transition"] = {"type": "cut", "duration": 0.0}
    slot = dict(shot.get("slot") or {})
    if slot.get("filter", "auto") == "auto":
        slot["filter"] = "none"
    sh["slot"] = slot
    return sh


def render(project, pdir, fd, out_path, progress=lambda p, m="": None):
    project = dict(project, shots=[chosen_only(sh) for sh in project["shots"]])
    meta = project["meta"]
    shots = project["shots"]
    opts = project.get("options", {})
    W, H = output_size(meta, project.get("options", {}).get("format", "original"))
    fps = round(meta["fps"], 3)
    if fps > 50:
        fps = 60
    strength = float(opts.get("look_strength", 1.0))
    workdir = os.path.join(pdir, "work")
    shutil.rmtree(workdir, ignore_errors=True)
    os.makedirs(workdir)

    tls = plan_timeline(shots)
    delays = {}
    for k, sh in enumerate(shots):
        sl = sh.get("slot") or {}
        if (sl.get("overlay") or {}).get("delay"):
            delays[k] = overlay_delay(sh, sl, project, pdir)
    slots = resolve_slots(shots, project["clips"], delays)
    add_strobe_backgrounds(shots, slots, project, pdir)
    segs = [None] * len(shots)
    done = 0
    workers = max(1, min(4, (os.cpu_count() or 2) // 3))
    with ThreadPoolExecutor(workers) as ex:
        futs = {ex.submit(render_segment, i, sh, tls[i], project, pdir, workdir, W, H, fps, strength, fd, slots[i]): i
                for i, sh in enumerate(shots)}
        for fu in as_completed(futs):
            i = futs[fu]
            try:
                segs[i] = fu.result()
            except Exception as e:  # message clair pour l'interface
                raise RuntimeError(f"Plan {i + 1} : {e}") from e
            done += 1
            progress(0.05 + 0.8 * done / len(shots), f"Plan {done}/{len(shots)} prêt")

    progress(0.88, "Assemblage final…")
    total = sum(sh["duration"] for sh in shots)
    args = []
    for s in segs:
        args += ["-i", os.path.basename(s)]
    # groupes de coupes franches (concat) reliés par des fondus enchaînés (xfade)
    parts = []
    for i in range(len(segs)):
        parts.append(f"[{i}:v]settb=AVTB,fps={fps},setsar=1[s{i}]")
    groups = [[0]]
    for i in range(1, len(shots)):
        if tls[i]["din"] > 0:
            groups.append([i])
        else:
            groups[-1].append(i)
    glabels, glens = [], []
    for g_i, g in enumerate(groups):
        lab = f"g{g_i}"
        if len(g) == 1:
            parts.append(f"[s{g[0]}]null[{lab}]")
        else:
            parts.append("".join(f"[s{k}]" for k in g) + f"concat=n={len(g)}:v=1:a=0[{lab}]")
        glabels.append(lab)
        glens.append(sum(tls[k]["length"] for k in g))
    cur, acc = glabels[0], glens[0]
    for g_i in range(1, len(groups)):
        d = tls[groups[g_i][0]]["din"]
        lab = f"x{g_i}"
        parts.append(f"[{cur}][{glabels[g_i]}]xfade=transition=fade:duration={d:.3f}:offset={acc - d:.3f}[{lab}]")
        cur, acc = lab, acc - d + glens[g_i]
    parts.append(f"[{cur}]format=yuv420p[vout]")

    audio = opts.get("audio", "original")
    amap = []
    if audio == "original" and meta.get("has_audio"):
        args += ["-i", os.path.join(pdir, project["reference"])]
        amap = ["-map", f"{len(segs)}:a:0", "-c:a", "aac", "-b:a", "192k"]
    elif audio == "custom" and project.get("custom_audio"):
        args += ["-ss", f"{float(opts.get('audio_offset', 0)):.3f}", "-i", os.path.join(pdir, project["custom_audio"])]
        amap = ["-map", f"{len(segs)}:a:0", "-c:a", "aac", "-b:a", "192k", "-af", f"afade=t=out:st={max(0, total - 0.4):.3f}:d=0.4"]

    _run_in(workdir, [*args, "-filter_complex", ";".join(parts), "-map", "[vout]", *amap,
                      "-t", f"{total:.3f}", "-c:v", "libx264", "-preset", "slow", "-crf", "16",
                      "-pix_fmt", "yuv420p", "-movflags", "+faststart", os.path.abspath(out_path)])
    progress(1.0, "Terminé")
    return out_path


def render_guide(project, pdir, out_path, progress=lambda p, m="": None):
    """Vidéo modèle : la vidéo d'origine avec, sur chaque plan, son numéro, sa durée et ses effets."""
    meta = project["meta"]
    W, H = output_size(meta)
    workdir = os.path.join(pdir, "work_guide")
    shutil.rmtree(workdir, ignore_errors=True)
    os.makedirs(workdir)
    vf = [f"scale={W}:{H}", "setsar=1"]
    size = int(H * 0.032)
    for i, sh in enumerate(project["shots"]):
        tags = list(sh.get("look_tags", []))
        tags += effect_labels(sh)
        lines = [f"PLAN {i + 1}  -  {sh['duration']:.2f} s"]
        if sh["kind"] != "clip":
            lines.append("Écran noir" if sh["kind"] == "black" else "Écran blanc")
        if sh.get("continues"):
            tags.insert(0, "Suite du plan")
        # retour à la ligne pour ne pas dépasser de l'écran
        line, max_chars = "", max(18, int(W / (size * 0.62)))
        for tg in tags[:6]:
            cand = (line + " · " + tg) if line else tg
            if len(cand) > max_chars and line:
                lines.append(line)
                line = tg
            else:
                line = cand
        if line:
            lines.append(line)
        with open(os.path.join(workdir, f"g_{i:03d}.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        vf.append(_drawtext(f"g_{i:03d}.txt", size, "h*0.06", box=True) +
                  f":enable='between(t,{sh['start']:.3f},{sh['end'] - 0.001:.3f})'")
    vf.append("format=yuv420p")
    progress(0.2, "Création de la vidéo modèle…")
    _run_in(workdir, ["-i", os.path.join(pdir, project["reference"]), "-vf", ",".join(vf),
                      "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac",
                      "-movflags", "+faststart", os.path.abspath(out_path)])
    progress(1.0, "Terminé")
    return out_path


def effect_labels(shot):
    eff, out = shot.get("effects", {}), []
    t = shot["transition"]["type"]
    if t == "dissolve":
        out.append(f"Fondu enchaîné {shot['transition']['duration']:.1f}s")
    elif t == "flash":
        out.append("Flash blanc")
    elif t == "dip_black":
        out.append("Flash noir")
    elif t == "zoom":
        out.append("Zoom qui traverse")
    if "zoom" in eff:
        z = eff["zoom"]
        pct = round((z["amount"] - 1) * 100)
        if z.get("group"):
            if pct >= 1:
                out.append(f"Zoom continu {pct}%")
        else:
            out.append(f"Zoom {'avant' if z['direction'] == 'in' else 'arrière'} {pct}%")
    if eff.get("negative_frames"):
        out.append(f"Flash négatif ×{len(eff['negative_frames'])}")
    if eff.get("zone_flash"):
        out.append("Flash dans le masque")
    if eff.get("strobe"):
        st = eff["strobe"]
        out.append(("Détourage + fond qui défile" if st.get("cutout") else "Montage éclair")
                   + f" (change toutes les {st['interval']:.2f}s)")
    if "shake" in eff:
        out.append("Tremblement")
    if "fade_in" in eff:
        out.append("Fondu d'entrée " + ("blanc" if eff["fade_in"]["color"] == "white" else "noir"))
    if "fade_out" in eff:
        out.append("Fondu de sortie " + ("blanc" if eff["fade_out"]["color"] == "white" else "noir"))
    return out
