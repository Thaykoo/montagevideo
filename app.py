"""ReelCopy — serveur local. Lancer avec ./lancer.sh puis ouvrir http://127.0.0.1:5077
Accessible aussi depuis un téléphone sur le même Wi-Fi (bouton « 📱 Téléphone »), protégé par un code."""
import os
import secrets
import socket
import subprocess
import sys
import webbrowser
from threading import Timer

from flask import Flask, Response, abort, jsonify, make_response, redirect, request, send_from_directory

from reelcopy import project as P
from reelcopy import renderer

HERE = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, static_folder=os.path.join(HERE, "static"), static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 ** 3  # 4 Go


PORT = int(os.environ.get("PORT", 5077))
LAN = os.environ.get("REELCOPY_LAN", "1") != "0"   # REELCOPY_LAN=0 : accessible seulement depuis cet ordinateur
CODE_FILE = os.path.join(HERE, ".code_acces")


def access_code():
    """Code secret demandé aux appareils autres que cet ordinateur (créé au premier lancement)."""
    if not os.path.exists(CODE_FILE):
        with open(CODE_FILE, "w") as f:
            f.write(secrets.token_urlsafe(9))
        os.chmod(CODE_FILE, 0o600)
    return open(CODE_FILE).read().strip()


def lan_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))  # aucun paquet envoyé : sert juste à trouver l'adresse sur le Wi-Fi
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


# ------------------------------------------------------------------ retour en arrière (↩ Annuler)
# Avant chaque modification d'un projet, on garde une copie de l'état d'avant (les 50 dernières) dans
# projets/<id>/historique/. « Annuler » remet la dernière copie.
import json
import re
import time

from flask import g

UNDO_KEEP = 50
UNDO_PATHS = re.compile(r"^/api/projects/([\w-]+)(/(shots/\d+(/merge)?|cut_music|split|clips(/\w+(/zone)?)?|audio))?$")


def _undo_dir(pid):
    return os.path.join(P.pdir(pid), "historique")


def _undo_files(pid):
    d = _undo_dir(pid)
    return sorted(f for f in os.listdir(d) if f.endswith(".json")) if os.path.isdir(d) else []


def _same_state(a, b):
    """Même projet, sans compter le numéro de version ni le dernier rendu."""
    try:
        a, b = json.loads(a), json.loads(b)
    except ValueError:
        return False
    for x in (a, b):
        x.pop("rev", None)
        x.pop("render", None)
    return a == b


@app.before_request
def undo_before():
    m = UNDO_PATHS.match(request.path)
    if request.method not in ("PATCH", "POST", "DELETE") or not m:
        return None
    if request.method == "DELETE" and not m.group(2):
        return None  # suppression du modèle entier : pas d'historique
    path = os.path.join(P.pdir(m.group(1)), "project.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            g.undo = (m.group(1), f.read())
    return None


@app.after_request
def undo_after(resp):
    u = g.pop("undo", None)
    if u and resp.status_code < 300:
        pid, before = u
        try:
            with open(os.path.join(P.pdir(pid), "project.json"), encoding="utf-8") as f:
                now = f.read()
            if not _same_state(before, now):
                os.makedirs(_undo_dir(pid), exist_ok=True)
                with open(os.path.join(_undo_dir(pid), f"{time.time_ns()}.json"), "w", encoding="utf-8") as f:
                    f.write(before)
                for old in _undo_files(pid)[:-UNDO_KEEP]:
                    os.remove(os.path.join(_undo_dir(pid), old))
                # la réponse a été préparée avant cette copie : on met à jour le nombre d'annulations
                data = resp.get_json(silent=True) if resp.is_json else None
                if isinstance(data, dict) and "undo_count" in data:
                    data["undo_count"] = len(_undo_files(pid))
                    resp.set_data(json.dumps(data))
        except OSError:
            pass
    return resp


def phone_url():
    return f"http://{lan_ip()}:{PORT}/?code={access_code()}"


@app.before_request
def check_access():
    if request.remote_addr in ("127.0.0.1", "::1"):
        return None
    code = access_code()
    if request.args.get("code") == code:  # lien du QR code : on retient l'appareil
        resp = make_response(redirect(request.path))
        resp.set_cookie("reelcopy", code, max_age=10 * 365 * 86400, samesite="Lax", httponly=True)
        return resp
    if request.cookies.get("reelcopy") == code:
        return None
    return Response("<h2 style='font-family:sans-serif'>ReelCopy : scanne le QR code du bouton « 📱 Téléphone » "
                    "sur l'ordinateur pour te connecter.</h2>", 403)


def err(msg, code=400):
    return jsonify({"error": msg}), code


def full(p):
    # départ retardé (en secondes) de la vidéo du masque : la suite au plan d'après reprend au bon moment
    delays = {}
    for i, sh in enumerate(p["shots"]):
        d = ((sh.get("slot") or {}).get("overlay") or {}).get("delay")
        if d and d != "auto":
            delays[i] = max(0.0, min(float(d), sh["duration"] - 0.1))
    resolved = renderer.resolve_slots(p["shots"], p["clips"], delays)
    for sh, r in zip(p["shots"], resolved):
        sh["effect_labels"] = renderer.effect_labels(sh)
        sh["resolved"] = r
    p["font_ok"] = renderer.FONT is not None
    p["undo_count"] = len(_undo_files(p["id"]))
    return p


@app.errorhandler(Exception)
def on_error(e):
    from werkzeug.exceptions import HTTPException

    if isinstance(e, HTTPException):
        return e
    app.logger.exception(e)
    return err(str(e), 500)


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/manifest.webmanifest")
def manifest():
    return jsonify({
        "name": "ReelCopy", "short_name": "ReelCopy", "lang": "fr",
        "description": "Refais n'importe quelle vidéo avec tes propres clips",
        "start_url": "/", "scope": "/", "display": "standalone", "orientation": "portrait",
        "background_color": "#0f1115", "theme_color": "#0f1115",
        "icons": [{"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}],
    })


@app.get("/sw.js")
def service_worker():
    return send_from_directory(app.static_folder, "sw.js", mimetype="application/javascript", max_age=0)


@app.get("/api/phone")
def phone():
    """Lien et QR code pour ouvrir ReelCopy sur le téléphone."""
    if not LAN:
        return jsonify({"lan": False})
    import io

    import qrcode
    import qrcode.image.svg

    url = phone_url()
    buf = io.BytesIO()
    qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, border=1).save(buf)
    svg = buf.getvalue().decode()
    return jsonify({"lan": True, "url": url, "qr": svg[svg.find("<svg"):]})


def git(*args):
    return subprocess.run(["git", *args], cwd=HERE, capture_output=True, text=True, timeout=120)


@app.post("/api/update")
def update():
    """Récupère la dernière version publiée sur GitHub puis redémarre (les projets ne bougent pas)."""
    if not os.path.isdir(os.path.join(HERE, ".git")):
        return err("Ce dossier n'est pas relié à GitHub")
    before = git("rev-parse", "HEAD").stdout.strip()
    r = git("pull", "--ff-only", "origin", "main")
    if r.returncode:
        return err("Mise à jour impossible : " + (r.stderr or r.stdout).strip()[-400:])
    after = git("rev-parse", "HEAD").stdout.strip()
    if before == after:
        return jsonify({"changed": False})
    if git("diff", "--name-only", before, after).stdout.split().count("requirements.txt"):
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"], cwd=HERE)
    Timer(0.8, lambda: os.execv(sys.executable, [sys.executable, *sys.argv])).start()
    return jsonify({"changed": True, "version": after[:7]})


@app.get("/api/projects")
def projects():
    return jsonify(P.list_projects())


@app.post("/api/projects")
def create():
    f = request.files.get("video")
    if not f or not f.filename:
        return err("Aucune vidéo reçue.")
    p = P.create(request.form.get("name", "").strip(), f.filename, f.save)
    jid = P.run_analysis(p["id"], float(request.form.get("sensitivity", 1.0)))
    return jsonify({"id": p["id"], "job": jid})


@app.get("/api/projects/<pid>")
def get_project(pid):
    try:
        return jsonify(full(P.load(pid)))
    except FileNotFoundError:
        abort(404)


@app.delete("/api/projects/<pid>")
def delete_project(pid):
    P.delete(pid)
    return jsonify({"ok": True})


@app.post("/api/projects/<pid>/duplicate")
def duplicate(pid):
    return jsonify(P.duplicate(pid))


@app.post("/api/projects/<pid>/reanalyze")
def reanalyze(pid):
    s = float((request.json or {}).get("sensitivity", 1.0))
    return jsonify({"job": P.run_analysis(pid, max(0.3, min(3.0, s)))})


@app.patch("/api/projects/<pid>")
def patch_project(pid):
    data = request.json or {}
    with P.lock(pid):
        p = P.load(pid)
        if "name" in data:
            p["name"] = str(data["name"])[:120]
        opts = p.setdefault("options", {})
        for k in ("audio", "look_strength", "audio_offset", "format"):
            if k in data:
                opts[k] = data[k]
        P.save(p)
    return jsonify(full(p))


@app.patch("/api/projects/<pid>/shots/<int:i>")
def patch_shot(pid, i):
    return jsonify(full(P.update_shot(pid, i, request.json or {})))


@app.post("/api/projects/<pid>/shots/<int:i>/merge")
def merge(pid, i):
    try:
        return jsonify(full(P.merge_with_next(pid, i)))
    except ValueError as e:
        return err(str(e))


@app.post("/api/projects/<pid>/cut_music")
def cut_music(pid):
    try:
        d = request.json or {}
        return jsonify(full(P.cut_to_music(pid, d.get("every", 1), d.get("per", 0), bool(d.get("auto")))))
    except ValueError as e:
        return err(str(e))


@app.post("/api/projects/<pid>/split")
def split(pid):
    try:
        return jsonify(full(P.split_at(pid, float((request.json or {})["time"]))))
    except ValueError as e:
        return err(str(e))


@app.post("/api/projects/<pid>/clips")
def add_clips(pid):
    files = request.files.getlist("clips")
    if not files:
        return err("Aucun clip reçu.")
    added = []
    files.sort(key=lambda f: (f.filename or "").lower())  # IMG_1936, IMG_1937… : l'ordre des photos
    for f in files:
        try:
            added.append(P.add_clip(pid, f.filename, f.save))
        except Exception as e:
            return err(f"{f.filename} : {e}")
    make_strips_later(pid, added)
    target = request.form.get("shot")
    strobe_target = request.form.get("strobe_shot")
    if strobe_target not in (None, "") and added:
        # photos de la rafale « fond qui défile » : elles remplacent la vidéo du plan et passent à la suite
        i = int(strobe_target)
        cur = (P.load(pid)["shots"][i].get("slot") or {}).get("strobe_clips") or []
        P.update_shot(pid, i, {"strobe_clips": cur + [c["id"] for c in added], "strobe_cutout": False})
        return jsonify(full(P.load(pid)))
    burst_target = request.form.get("burst_shot")
    if burst_target not in (None, "") and added:
        i = int(burst_target)
        cur = (P.load(pid)["shots"][i].get("slot") or {}).get("overlay") or {}
        P.update_shot(pid, i, {"overlay": {**cur, "burst": (cur.get("burst") or []) + [c["id"] for c in added]}})
        return jsonify(full(P.load(pid)))
    ov_target = request.form.get("overlay_shot")
    if ov_target not in (None, "") and added:
        # vidéos pour la zone (lunettes…) : une par plan, à partir de ce plan, tant que c'est le même clip principal
        p = full(P.load(pid))
        i = int(ov_target)
        main = p["shots"][i]["resolved"].get("clip_id")
        # découpe musicale : les vidéos vont seulement sur les passages forts (les calmes gardent le masque nu)
        skip_calm = p["shots"][i].get("music") == "fort"
        for c in added:
            while skip_calm and i < len(p["shots"]) and p["shots"][i].get("music") == "calme" \
                    and p["shots"][i]["resolved"].get("clip_id") == main:
                i += 1
            if i >= len(p["shots"]) or p["shots"][i]["resolved"].get("clip_id") != main:
                break
            P.update_shot(pid, i, {"overlay": {"clip_id": c["id"], "offset": 0.0}})
            i += 1
    elif target is not None and target != "" and added:
        P.update_shot(pid, int(target), {"clip_id": added[0]["id"], "offset": 0.0})
        if len(added) > 1:
            P.autofill(pid, [c["id"] for c in added[1:]])
    elif request.form.get("autofill") == "1":
        P.autofill(pid, [c["id"] for c in added])
    return jsonify(full(P.load(pid)))


@app.delete("/api/projects/<pid>/clips/<cid>")
def del_clip(pid, cid):
    P.delete_clip(pid, cid)
    return jsonify(full(P.load(pid)))


@app.post("/api/projects/<pid>/clips/<cid>/zone")
def set_zone(pid, cid):
    d = request.json or {}
    try:
        jid = P.set_zone(pid, cid, d.get("t", 0), d["rect"], d.get("shape", "auto"), d.get("blend", "normal"),
                         d.get("opacity", 1.0), d.get("feather", 0.02), d.get("shrink", 0.0))
    except (ValueError, KeyError) as e:
        return err(str(e))
    return jsonify({"job": jid})


@app.get("/api/projects/<pid>/clips/<cid>/frame")
def clip_frame(pid, cid):
    from reelcopy.ffmpeg_utils import FFMPEG
    import subprocess

    p = P.load(pid)
    c = p["clips"].get(cid)
    if not c:
        abort(404)
    t = max(0.0, min(float(request.args.get("t", 0)), max(0.0, c["duration"] - 0.05)))
    w = max(160, min(1600, int(request.args.get("w", 960))))
    proc = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-ss", f"{t:.3f}",
                           "-i", os.path.join(P.pdir(pid), c["file"]), "-frames:v", "1",
                           "-vf", f"scale={w}:-2", "-f", "image2", "-c:v", "mjpeg", "-q:v", "3", "-"],
                          capture_output=True, timeout=60)
    if proc.returncode != 0 or not proc.stdout:
        return err("Image illisible", 500)
    return Response(proc.stdout, mimetype="image/jpeg", headers={"Cache-Control": "max-age=3600"})


def make_strip(pid, c, n=16):
    """Bande de n images de toute la vidéo (timeline pour choisir le moment), calculée une fois.
    On saute directement à chaque moment dans la copie légère : pas de lecture de toute la vidéo."""
    from concurrent.futures import ThreadPoolExecutor
    import subprocess

    import cv2
    import numpy as np
    from reelcopy.ffmpeg_utils import FFMPEG

    out = os.path.join(P.pdir(pid), "clips", f"{c['id']}_strip.jpg")
    if os.path.exists(out):
        return out
    dur = max(0.1, float(c["duration"]))
    src = os.path.join(P.pdir(pid), c.get("web") or c["file"])
    if not os.path.exists(src):
        src = os.path.join(P.pdir(pid), c["file"])

    def thumb(k):
        t = min(dur - 0.05, (k + 0.5) * dur / n)
        r = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, t):.3f}", "-i", src,
                            "-frames:v", "1", "-an", "-vf", "scale=-2:120,crop=min(iw\\,68):120",
                            "-f", "image2", "-c:v", "mjpeg", "-"], capture_output=True, timeout=60)
        im = cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR) if r.stdout else None
        return cv2.resize(im, (68, 120)) if im is not None else np.zeros((120, 68, 3), np.uint8)

    with ThreadPoolExecutor(4) as ex:
        tiles = list(ex.map(thumb, range(n)))
    tmp = out + ".tmp.jpg"
    if not cv2.imwrite(tmp, np.hstack(tiles), [cv2.IMWRITE_JPEG_QUALITY, 80]):
        return None
    os.replace(tmp, out)
    return out


def make_strips_later(pid, clips):
    """Prépare les bandes d'images des vidéos importées, en arrière-plan (prêtes quand on ouvre la timeline)."""
    import threading

    def run():
        for c in clips:
            try:
                make_strip(pid, c)
            except Exception:
                pass
    threading.Thread(target=run, daemon=True).start()


@app.get("/api/projects/<pid>/clips/<cid>/strip")
def clip_strip(pid, cid):
    c = P.load(pid)["clips"].get(cid)
    if not c:
        abort(404)
    out = make_strip(pid, c)
    if not out:
        return err("Bande d'images impossible", 500)
    return send_from_directory(os.path.dirname(out), os.path.basename(out), mimetype="image/jpeg", max_age=3600)


@app.get("/api/projects/<pid>/clips/<cid>/zone")
def get_zone(pid, cid):
    return jsonify(P.zone_track(pid, cid))


@app.delete("/api/projects/<pid>/clips/<cid>/zone")
def del_zone(pid, cid):
    return jsonify(full(P.remove_zone(pid, cid)))


@app.post("/api/projects/<pid>/audio")
def custom_audio(pid):
    f = request.files.get("audio")
    if not f:
        return err("Aucun fichier audio.")
    ext = os.path.splitext(f.filename)[1].lower() or ".mp3"
    name = "musique" + ext
    f.save(os.path.join(P.pdir(pid), name))
    with P.lock(pid):
        p = P.load(pid)
        p["custom_audio"] = name
        p["options"]["audio"] = "custom"
        P.save(p)
    return jsonify(full(p))


@app.post("/api/projects/<pid>/undo")
def undo(pid):
    files = _undo_files(pid)
    if not files:
        return err("Rien à annuler.")
    last = os.path.join(_undo_dir(pid), files[-1])
    with P.lock(pid):
        with open(last, encoding="utf-8") as f:
            old = json.load(f)
        cur = P.load(pid)
        # les vidéos importées depuis restent dans la liste ; une vidéo supprimée revient si son fichier existe
        clips = {k: c for k, c in (old.get("clips") or {}).items() if os.path.exists(os.path.join(P.pdir(pid), c["file"]))}
        clips.update(cur.get("clips") or {})
        old["clips"] = clips
        old["render"] = cur.get("render")
        old["rev"] = cur.get("rev", 0)
        P.save(old)
        os.remove(last)
    return jsonify(full(P.load(pid)))


@app.post("/api/projects/<pid>/render")
def render(pid):
    return jsonify({"job": P.run_render(pid)})


@app.post("/api/projects/<pid>/guide")
def guide(pid):
    return jsonify({"job": P.run_guide(pid)})


@app.get("/api/projects/<pid>/plans.txt")
def plans(pid):
    p = P.load(pid)
    return Response(P.shot_list_text(p), mimetype="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="plans-{pid}.txt"'})


@app.post("/api/shutdown")
def shutdown():
    """Bouton « Quitter » : arrête le serveur."""
    Timer(0.5, lambda: os._exit(0)).start()
    return jsonify({"ok": True})


@app.get("/api/jobs/<jid>")
def job(jid):
    j = P.JOBS.get(jid)
    return jsonify(j) if j else err("Tâche inconnue", 404)


@app.get("/files/<pid>/<path:path>")
def files(pid, path):
    resp = send_from_directory(P.pdir(pid), path, conditional=True)
    if request.args.get("dl"):
        resp.headers["Content-Disposition"] = f'attachment; filename="{request.args["dl"]}"'
    resp.headers["Cache-Control"] = "no-cache"
    return resp


if __name__ == "__main__":


    port = PORT
    url = f"http://127.0.0.1:{port}"
    with socket.socket() as sock:
        if sock.connect_ex(("127.0.0.1", port)) == 0:  # déjà lancé : on ouvre juste la page
            print(f"ReelCopy tourne déjà → {url}")
            webbrowser.open(url)
            sys.exit(0)
    print(f"\n  ReelCopy est lancé → {url}\n  Laisse cette fenêtre ouverte pendant que tu l'utilises.\n  Pour arrêter : ferme cette fenêtre (ou Ctrl+C).\n")
    if LAN:
        print(f"  Sur ton téléphone (même Wi-Fi) → {phone_url()}\n")
    import threading

    threading.Thread(target=P.ensure_web_proxies, daemon=True).start()
    if "--no-browser" not in sys.argv:
        Timer(1.2, lambda: webbrowser.open(url)).start()
    app.run(host="0.0.0.0" if LAN else "127.0.0.1", port=port, threaded=True, debug=False)
