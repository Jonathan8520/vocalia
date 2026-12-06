"""Job « video_bench » (jalon M3) : une image clé FLUX.2 klein puis 5 s animées par Wan 2.2 en 480p sur une T4,
puis deux plans en parallèle (un par T4). Mesure les temps, les pics de VRAM et de RAM, et contrôle chaque vidéo."""
import os
import shutil
import threading
import time

from . import comfy, video
from .common import TMP, WORK, log

DEFAULT_SHOTS = [
    {"key": "A", "image": "Warm hand-drawn cartoon illustration, a smiling grandmother with short grey hair and round glasses, "
                          "holding a birthday cake with lit candles in a cozy sunlit kitchen, soft pastel colors",
     "motion": "The grandmother smiles warmly and gently blows out the candles, the small flames flicker and go out, "
               "warm light, slow camera push-in"},
    {"key": "B", "image": "Cinematic photo, a young couple dancing slowly under string lights in a garden at dusk, "
                          "warm golden bokeh, shallow depth of field",
     "motion": "The couple sways and turns slowly while holding each other, the string lights twinkle, gentle handheld camera"},
    {"key": "C", "ref": "A", "image": "The same grandmother as in the reference image, same cartoon style, now sitting on a "
                                      "garden bench surrounded by flowers, sunny afternoon",
     "motion": "She waves happily at the camera and laughs, the flowers sway in the breeze, butterflies fly by"},
]


def run(job):
    p = job.params
    fmt = p.get("format", "16:9")
    seconds = float(p.get("seconds", 5))
    shots = p.get("shots") or DEFAULT_SHOTS
    kw, kh = video.SIZES[fmt]["key"]
    vw, vh = video.SIZES[fmt]["video"]
    frames = video.frames_for(seconds)
    out = os.path.join(WORK, "video_bench")
    os.makedirs(out, exist_ok=True)
    m = job.result["meta"]
    m.update({"format": fmt, "video_size": [vw, vh], "key_size": [kw, kh], "frames": frames, "fps": video.FPS})

    job.start("installation_comfyui")
    comfy.install()
    job.stop("installation_comfyui")
    missing = comfy.link_models()
    if missing:
        raise RuntimeError(f"Poids manquants dans les entrées du notebook : {missing}")

    job.start("demarrage_serveurs")
    servers = [comfy.Server(g, 8188 + g, TMP).start() for g in (0, 1)]
    for s in servers:
        s.wait_ready()
    job.stop("demarrage_serveurs")
    s0, s1 = servers

    keys = {}
    with comfy.GpuSampler() as gpu:
        try:
            # 1. Images clés sur le GPU 0 (la première inclut le chargement du modèle).
            for i, sh in enumerate(shots):
                refs = [s0.put_image(keys[sh["ref"]])] if sh.get("ref") else []
                job.start(f"image_cle_{sh['key']}")
                files = s0.run(video.keyframe_graph(sh["image"], kw, kh, seed=100 + i, refs=refs, prefix=f"key_{sh['key']}"), timeout=1800)
                job.stop(f"image_cle_{sh['key']}")
                src = files["save"][0]
                keys[sh["key"]] = os.path.join(out, f"key_{sh['key']}.png")
                shutil.move(src, keys[sh["key"]])  # /tmp et /kaggle/working sont deux disques
            s0.free()
            m["keyframes"] = gpu.report()

            # 2. Un plan seul (chargement à froid compris).
            first, rest = shots[0], shots[1:3]
            job.start(f"plan_{first['key']}_seul")
            res = _shot(s0, first, keys, vw, vh, frames, out, seed=7)
            job.stop(f"plan_{first['key']}_seul")
            m["shots"] = {first["key"]: res}
            m["single"] = gpu.report()

            # 3. Deux plans en parallèle, un par T4.
            if p.get("parallel", True) and len(rest) == 2:
                results, errors = {}, {}

                def work(server, shot, seed):
                    t = time.time()
                    try:
                        results[shot["key"]] = {**_shot(server, shot, keys, vw, vh, frames, out, seed), "seconds": round(time.time() - t, 1)}
                    except Exception as e:  # rapporté, puis relancé
                        errors[shot["key"]] = e

                job.start("deux_plans_en_parallele")
                th = [threading.Thread(target=work, args=(srv, sh, 11 + j)) for j, (srv, sh) in enumerate(zip((s0, s1), rest))]
                for t in th:
                    t.start()
                for t in th:
                    t.join()
                job.stop("deux_plans_en_parallele")
                m["shots"].update(results)
                m["parallel"] = gpu.report()
                if errors:
                    raise RuntimeError(f"Plans en échec : { {k: str(v)[:800] for k, v in errors.items()} }")
        finally:
            m["resources"] = gpu.report()
            for s in servers:
                s.stop()
    job.result["qa"] = {k: v["qa"] for k, v in m["shots"].items()}
    job.result["outputs"] = {"dir": "video_bench", "files": sorted(os.listdir(out))}
    log("QA :", job.result["qa"])


def _shot(server, shot, keys, vw, vh, frames, out, seed):
    name = server.put_image(keys[shot["key"]], f"key_{shot['key']}.png")
    t = time.time()
    files = server.run(video.i2v_graph(name, shot["motion"], vw, vh, frames, seed=seed, prefix=f"shot_{shot['key']}"), timeout=5400)
    gen = round(time.time() - t, 1)
    mp4 = video.encode(files["save"], os.path.join(out, f"shot_{shot['key']}.mp4"))
    for f in files["save"]:
        os.remove(f)
    sheet = video.contact_sheet(mp4, os.path.join(out, f"planche_{shot['key']}.png"))
    return {"generation_s": gen, "qa": video.qa(mp4, frames), "video": os.path.basename(mp4), "sheet": os.path.basename(sheet)}
