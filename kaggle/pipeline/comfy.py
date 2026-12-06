"""Pilote ComfyUI sans interface, un serveur par GPU, commandé par son API HTTP.

ComfyUI (GPL-3.0) et ComfyUI-GGUF (Apache 2.0) sont téléchargés à un commit fixé au début du job et utilisés comme
outils : rien n'en est redistribué. Les poids viennent des notebooks de cache montés en entrée (voir cache.py).

Les deux serveurs partagent la même installation (donc `models/`, et en particulier `models/embeddings`), mais chacun a
son dossier d'entrée (`in0`, `in1`) et de sortie (`out0`, `out1`). Passage d'un fichier d'un serveur à l'autre
(pipeline Wan à deux étages, §2.5 et §2.7 du document de conception) :
- `take` DÉPLACE un fichier produit (latent, conditionnement) vers `models/embeddings` (lu par ConditioningLoader)
  ou vers la racine du dossier d'entrée d'un serveur (lu par LoadLatent et LoadImage, qui ne voient pas les
  sous-dossiers) ;
- `share` COPIE un fichier (fiche de référence, image clé) dans le dossier d'entrée de plusieurs serveurs ;
- `find_conds` retrouve les fichiers de SaveConditioning, qui ne publie aucune sortie d'interface.
ComfyUI relit la liste d'un dossier de modèles quand sa date de modification change : un fichier ajouté après le
démarrage est accepté par la validation du graphe suivant."""
import contextlib
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid

from .common import TMP, copy_files, log, pip, sh

COMFY = ("https://github.com/comfyanonymous/ComfyUI", "e99239bf30d448c613b640a05e352dfe41d3834f")  # v0.47.3
GGUF = ("https://github.com/city96/ComfyUI-GGUF", "6ea2651e7df66d7585f6ffee804b20e92fb38b8a")
ROOT = os.path.join(TMP, "ComfyUI")
EMBEDDINGS = os.path.join(ROOT, "models", "embeddings")
SAGE = "sageattention==1.0.6"  # BSD-3, Triton pur ; gain sur T4 à mesurer (ComfyUI repasse en silence sur PyTorch)

# Fichiers de poids attendus -> dossier de modèles ComfyUI.
MODEL_DIRS = {
    "Wan2.2-I2V-A14B-HighNoise-Q4_K_M.gguf": "unet",
    "Wan2.2-I2V-A14B-LowNoise-Q4_K_M.gguf": "unet",
    "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors": "loras",
    "wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors": "loras",
    "umt5_xxl_fp8_e4m3fn_scaled.safetensors": "text_encoders",
    "wan_2.1_vae.safetensors": "vae",
    "flux-2-klein-4b.safetensors": "diffusion_models",
    "qwen_3_4b.safetensors": "text_encoders",
    "flux2-vae.safetensors": "vae",
    # Cache vocalia-poids-clip-outils : interpolation (nœuds natifs FrameInterpolationModelLoader) et agrandissement.
    "rife_v4.25.safetensors": "frame_interpolation",
    "rife_v4.26.safetensors": "frame_interpolation",
    "film_net_fp16.safetensors": "frame_interpolation",
    "realesr-animevideov3.pth": "upscale_models",
    # LoRA lightx2v « 1022 » (lightx2v/Wan2.2-Distill-Loras, Apache 2.0) : à comparer à la v1 au banc M3.
    "wan2.2_i2v_A14b_high_noise_lora_rank64_lightx2v_4step_1022.safetensors": "loras",
    "wan2.2_i2v_A14b_low_noise_lora_rank64_lightx2v_4step_1022.safetensors": "loras",
}
# Poids facultatifs : reliés s'ils sont trouvés, jamais exigés par défaut (le banc M3 tourne sans le cache des outils).
OPTIONAL = frozenset({
    "rife_v4.25.safetensors", "rife_v4.26.safetensors", "film_net_fp16.safetensors", "realesr-animevideov3.pth",
    "wan2.2_i2v_A14b_high_noise_lora_rank64_lightx2v_4step_1022.safetensors",
    "wan2.2_i2v_A14b_low_noise_lora_rank64_lightx2v_4step_1022.safetensors",
})
REQUIRED = tuple(sorted(set(MODEL_DIRS) - OPTIONAL))  # les 9 poids du banc M3 (video_bench)
# Poids obligatoires par phase du clip (à passer à link_models(required=...)). RIFE a des replis (FILM, minterpolate
# sur CPU, 16 i/s) : il reste facultatif, le pilote teste `available(...)`.
WEIGHTS = {
    "images": ("flux-2-klein-4b.safetensors", "qwen_3_4b.safetensors", "flux2-vae.safetensors"),
    "animation": ("Wan2.2-I2V-A14B-HighNoise-Q4_K_M.gguf", "Wan2.2-I2V-A14B-LowNoise-Q4_K_M.gguf",
                  "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors",
                  "wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors",
                  "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "wan_2.1_vae.safetensors"),
    "interpolation": ("rife_v4.25.safetensors",),
}


def server_flags(pinned=False, dynamic_vram=True, sage=False):
    """Options de lancement des serveurs du clip (§2.7) :
    --disable-metadata : sinon SaveImage et SaveLatent écrivent le prompt (donc des éléments de la description de la
      mère) dans les fichiers ; toujours mis par Server.start ;
    --disable-pinned-memory : chaque processus pourrait épingler jusqu'à ~15 Gio sur les 31 de la machine ;
    --disable-dynamic-vram : en réserve, si ComfyUI-GGUF recharge ou fuit avec DynamicVRAM (actif par défaut) ;
    --use-sage-attention : à mesurer (installer SAGE avant ; vérifier `sage_fallback`)."""
    flags = ["--disable-metadata"]
    if not pinned:
        flags.append("--disable-pinned-memory")
    if not dynamic_vram:
        flags.append("--disable-dynamic-vram")
    if sage:
        flags.append("--use-sage-attention")
    return flags


SERVER_FLAGS = server_flags()  # ["--disable-metadata", "--disable-pinned-memory"]


def _clone(url, sha, dst):
    os.makedirs(dst, exist_ok=True)
    sh(f"git -C {dst} init -q && git -C {dst} fetch -q --depth 1 {url} {sha} && git -C {dst} checkout -q FETCH_HEAD", quiet=True)


def install(sage=False):
    """Télécharge ComfyUI et ComfyUI-GGUF au commit fixé et installe leurs dépendances sans toucher à torch.
    sage : installe aussi SageAttention 1.0.6 (--no-deps : il s'appuie sur le triton fourni avec torch)."""
    if not os.path.exists(os.path.join(ROOT, "main.py")):
        _clone(*COMFY, ROOT)
        _clone(*GGUF, os.path.join(ROOT, "custom_nodes", "ComfyUI-GGUF"))
        frozen = sh(f"{sys.executable} -m pip freeze", quiet=True)
        pins = [l for l in frozen.splitlines() if l.split("==")[0].lower() in ("torch", "torchvision", "torchaudio", "numpy")]
        cons = os.path.join(TMP, "constraints.txt")
        with open(cons, "w") as f:
            f.write("\n".join(pins) + "\n")
        req = os.path.join(TMP, "comfy-req.txt")
        with open(os.path.join(ROOT, "requirements.txt")) as src, open(req, "w") as f:
            for line in src:
                if line.strip().split("=")[0].split(">")[0].split("<")[0].strip().lower() not in ("torch", "torchvision", "torchaudio"):
                    f.write(line)
        sh(f"{sys.executable} -m pip install -q --disable-pip-version-check -r {req} -c {cons} 'gguf>=0.13.0'", quiet=True)
    if sage:
        pip(SAGE, no_deps=True)


def link_models(search_root="/kaggle/input", required=None, copy=(), stats=None):
    """Relie chaque fichier de poids trouvé dans les entrées du notebook au bon dossier de ComfyUI.

    required : noms qui doivent être présents (par défaut REQUIRED, les 9 poids du banc M3) ; les poids facultatifs
    (RIFE, FILM, LoRA 1022…) sont reliés s'ils sont trouvés, sans jamais faire échouer.
    copy : noms à COPIER sur le disque local au lieu d'un lien symbolique (D14 : ComfyUI lit les poids par mmap, en
    lecture dispersée, ~2 Mo/s depuis le montage gcsfuse de /kaggle/input) : copie par gros blocs lus en parallèle
    (common.copy_files, 8 lecteurs, blocs de 256 Mo ; 222 Mo/s mesurés au banc M3), fichier « .part » puis
    renommage. stats : dictionnaire complété par {"files", "bytes", "s", "MBps"} de la copie.
    Renvoie la liste triée des fichiers manquants parmi `required`."""
    required = REQUIRED if required is None else tuple(required)
    found = {}
    for root, _, files in os.walk(search_root, followlinks=True):
        for f in files:
            if f in MODEL_DIRS and f not in found:
                found[f] = os.path.join(root, f)
    copies = []
    for name, path in found.items():
        d = os.path.join(ROOT, "models", MODEL_DIRS[name])
        os.makedirs(d, exist_ok=True)
        dst = os.path.join(d, name)
        if name in copy:
            if os.path.islink(dst):
                os.remove(dst)
            if not os.path.exists(dst):
                copies.append((path, dst))
        elif not os.path.lexists(dst):
            os.symlink(path, dst)
    if copies:
        t0 = time.time()
        total = copy_files([(s, d + ".part") for s, d in copies])
        for _, d in copies:
            os.replace(d + ".part", d)
        dt = max(time.time() - t0, 1e-3)
        log(f"Copie locale de {len(copies)} fichier(s) de poids : {total / 1e9:.2f} Go en {dt:.0f} s "
            f"({total / 1e6 / dt:.0f} Mo/s)")
        if stats is not None:
            stats.update({"files": len(copies), "bytes": total, "s": round(dt, 1), "MBps": round(total / 1e6 / dt, 1)})
    return sorted(set(required) - set(found))


def available(name):
    """Vrai si le poids `name` est relié dans les dossiers de modèles de ComfyUI (et lisible)."""
    d = MODEL_DIRS.get(name)
    return bool(d) and os.path.exists(os.path.join(ROOT, "models", d, name))


class ComfyError(RuntimeError):
    pass


class Server:
    """Un processus ComfyUI attaché à un GPU."""

    def __init__(self, gpu, port, work):
        self.gpu, self.port = gpu, port
        self.url = f"http://127.0.0.1:{port}"
        self.out = os.path.join(work, f"out{gpu}")
        self.inp = os.path.join(work, f"in{gpu}")
        self.logpath = os.path.join(work, f"comfy{gpu}.log")
        self.proc = None
        self.client = uuid.uuid4().hex

    def start(self, extra=()):
        """Lance le serveur. `--disable-metadata` est toujours mis (pas de prompt dans les fichiers produits) ;
        `extra` : options supplémentaires, par exemple SERVER_FLAGS ou server_flags(...) pour le clip."""
        os.makedirs(self.out, exist_ok=True)
        os.makedirs(self.inp, exist_ok=True)
        args = [sys.executable, "main.py", "--listen", "127.0.0.1", "--port", str(self.port),
                "--disable-auto-launch", "--offline", "--database-url", "sqlite:///:memory:",
                "--output-directory", self.out, "--input-directory", self.inp, "--disable-metadata",
                *[a for a in extra if a != "--disable-metadata"]]
        if self.gpu is None:
            args.append("--cpu")
        else:
            args += ["--cuda-device", str(self.gpu)]
        # journal ouvert en ajout : après un redémarrage (Clip.revive), la trace du plantage reste en tête
        self.proc = subprocess.Popen(args, cwd=ROOT, stdout=open(self.logpath, "a"), stderr=subprocess.STDOUT)
        return self

    def tail(self, n=40):
        try:
            with open(self.logpath, errors="replace") as f:
                return "".join(f.readlines()[-n:])
        except OSError:
            return ""

    def _req(self, path, data=None, timeout=30):
        body = json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(self.url + path, data=body, headers={"content-type": "application/json"} if body else {})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"null")

    def wait_ready(self, timeout=600):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self.proc.poll() is not None:
                raise ComfyError(f"ComfyUI (GPU {self.gpu}) s'est arrêté au démarrage :\n{self.tail()}")
            try:
                self._req("/system_stats", timeout=5)
                return round(time.time() - t0, 1)
            except (urllib.error.URLError, ConnectionError, TimeoutError):
                time.sleep(2)
        raise ComfyError(f"ComfyUI (GPU {self.gpu}) ne répond pas après {timeout} s :\n{self.tail()}")

    def put_image(self, path, name=None):
        """Copie une image dans le dossier d'entrée du serveur ; renvoie le nom à donner à LoadImage."""
        name = name or os.path.basename(path)
        shutil.copy(path, os.path.join(self.inp, name))
        return name

    def call(self, path, data=None, timeout=30, tries=1):
        """_req dont les erreurs réseau (connexion refusée ou coupée, délai, réponse illisible) deviennent des
        ComfyError, avec `tries` essais espacés de 2 s ; HTTPError (graphe refusé…) remonte telle quelle."""
        last = None
        for i in range(max(1, int(tries))):
            try:
                return self._req(path, data, timeout)
            except urllib.error.HTTPError:
                raise
            except (urllib.error.URLError, ConnectionError, TimeoutError, OSError, ValueError) as e:
                last = e
                if self.proc is not None and self.proc.poll() is not None:
                    break
                if i + 1 < tries:
                    time.sleep(2)
        raise ComfyError(f"ComfyUI (GPU {self.gpu}) injoignable ({path.split('/')[1] or path}) : "
                         f"{type(last).__name__}: {str(last)[:200]}")

    def cancel(self, pid, wait=60):
        """Arrête un graphe abandonné (délai dépassé) : retiré de la file s'il attend (POST /queue delete), interrompu
        s'il tourne (POST /interrupt avec son prompt_id), puis attente (au plus `wait` s) qu'il ne tourne plus, pour
        que le graphe suivant ne passe pas derrière lui. Jamais d'exception."""
        for path, body in (("/queue", {"delete": [pid]}), ("/interrupt", {"prompt_id": pid})):
            try:
                self._req(path, body, timeout=10)
            except Exception as e:  # noqa: BLE001 - pas bloquant
                log(f"ComfyUI (GPU {self.gpu}) : {path} impossible ({type(e).__name__})")
        t0 = time.time()
        while time.time() - t0 < wait:
            try:
                q = self._req("/queue", timeout=10)
            except Exception:  # noqa: BLE001
                return False
            items = (q or {}).get("queue_running", []) + (q or {}).get("queue_pending", []) if isinstance(q, dict) \
                else []
            if not any(isinstance(it, list) and len(it) > 1 and it[1] == pid for it in items):
                return True
            time.sleep(1)
        log(f"ComfyUI (GPU {self.gpu}) : graphe {pid[:8]} toujours en cours après l'interruption")
        return False

    def run(self, graph, timeout=3600):
        """Exécute un graphe (format API) et renvoie les fichiers produits {nœud: [chemins]} : images (SaveImage),
        gifs, vidéos et latents (SaveLatent). Les conditionnements (SaveConditioning) se retrouvent par find_conds.
        Toute panne devient une ComfyError : graphe refusé, échec d'exécution, serveur arrêté ou injoignable, délai
        dépassé (le graphe est alors retiré de la file ou interrompu, voir cancel)."""
        try:
            r = self.call("/prompt", {"prompt": graph, "client_id": self.client}, tries=2)
        except urllib.error.HTTPError as e:
            raise ComfyError(f"Graphe refusé : {e.read().decode(errors='replace')[:3000]}") from None
        pid = r.get("prompt_id") if isinstance(r, dict) else None
        if not pid:
            raise ComfyError(f"réponse inattendue de ComfyUI (GPU {self.gpu}) : {str(r)[:200]}")
        t0 = time.time()
        while True:
            if self.proc.poll() is not None:
                raise ComfyError(f"ComfyUI (GPU {self.gpu}) s'est arrêté pendant le calcul :\n{self.tail()}")
            try:
                hist = self.call(f"/history/{pid}", tries=3)
            except urllib.error.HTTPError as e:
                raise ComfyError(f"suivi du graphe impossible (HTTP {e.code})") from None
            h = hist.get(pid) if isinstance(hist, dict) else None
            status = h.get("status") if isinstance(h, dict) else None
            if isinstance(status, dict) and status.get("completed") is not None and \
                    (status["completed"] or status.get("status_str") == "error"):
                break
            if time.time() - t0 > timeout:
                self.cancel(pid)
                raise ComfyError(f"Délai dépassé ({timeout} s), graphe interrompu :\n{self.tail()}")
            time.sleep(2)
        st = h["status"]
        if st.get("status_str") != "success":
            msgs = [m for m in st.get("messages", []) if m[0] == "execution_error"]
            detail = msgs[-1][1] if msgs else st
            if isinstance(detail, dict):
                detail = f"{detail.get('node_type')} : {detail.get('exception_type')} : {detail.get('exception_message')}"
            raise ComfyError(f"Échec ComfyUI : {detail}\n{self.tail(15)}")
        files = {}
        for node, out in (h.get("outputs") or {}).items():
            for item in out.get("images", []) + out.get("gifs", []) + out.get("videos", []) + out.get("latents", []):
                files.setdefault(node, []).append(os.path.join(self.out, item.get("subfolder", ""), item["filename"]))
        return files

    def free(self, wait=True, timeout=120):
        """Décharge les modèles du GPU (avant de passer à un autre modèle). ComfyUI ne traite la demande (drapeaux
        lus par sa boucle d'exécution) qu'entre deux graphes : un graphe envoyé aussitôt après pourrait tourner avant
        le déchargement, puis perdre son propre modèle. wait : un graphe sans modèle (barrier_graph) est exécuté et
        attendu ; le déchargement est fait avant ou juste après lui, en tout cas avant le graphe suivant.
        Jamais d'exception ; faux si la demande ou l'attente a échoué."""
        try:
            self._req("/free", {"unload_models": True, "free_memory": True})
        except Exception as e:  # noqa: BLE001 - pas bloquant
            log(f"free GPU {self.gpu} : {e}")
            return False
        if not wait:
            return True
        try:
            self.run(barrier_graph(), timeout=timeout)
            return True
        except Exception as e:  # noqa: BLE001
            log(f"free GPU {self.gpu} : attente du déchargement impossible ({str(e)[:200]})")
            return False

    def save_log(self, dst_dir):
        """Copie le journal du serveur (temps « Prompt executed in », messages de déchargement) dans dst_dir ;
        renvoie le chemin ou None."""
        if not os.path.isfile(self.logpath):
            return None
        os.makedirs(dst_dir, exist_ok=True)
        dst = os.path.join(dst_dir, os.path.basename(self.logpath))
        try:
            shutil.copyfile(self.logpath, dst)
            return dst
        except OSError:
            return None

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(30)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def barrier_graph():
    """Graphe sans modèle ni fichier (PrimitiveString -> PreviewAny, nœuds de ComfyUI v0.47.3), valeur unique pour
    qu'il ne soit jamais servi par le cache : sert de point de synchronisation après /free."""
    return {"v": {"class_type": "PrimitiveString", "inputs": {"value": uuid.uuid4().hex}},
            "out": {"class_type": "PreviewAny", "inputs": {"source": ["v", 0]}}}


def sage_fallback(server):
    """Vrai si ComfyUI a renoncé à SageAttention (« Error running sage attention ») : il repasse alors en silence sur
    l'attention de PyTorch, et l'option --use-sage-attention n'apporte rien sur ce GPU."""
    try:
        with open(server.logpath, errors="replace") as f:
            return "Error running sage attention" in f.read()
    except OSError:
        return False


# ---------------------------------------------------------------- passage de fichiers entre serveurs


def _dest_dir(dest):
    if isinstance(dest, Server):
        return dest.inp
    if dest == "embeddings":
        return EMBEDDINGS
    raise ValueError(f"destination inconnue : {dest!r} (\"embeddings\" ou un Server)")


def take(path, dest, name=None):
    """DÉPLACE un fichier produit par un serveur (latent, conditionnement) vers `dest` :
    - "embeddings" : models/embeddings, commun aux deux serveurs, lu par ConditioningLoader ;
    - un Server : RACINE de son dossier d'entrée (LoadLatent et LoadImage ne lisent pas les sous-dossiers).
    Nom par défaut : `<dossier parent>_<fichier>` (préfixe du plan et de la tentative compris, donc unique), par
    exemple out0/p007_t1/lat_00001_.latent -> p007_t1_lat_00001_.latent. Le fichier n'apparaît sous son nom final
    qu'une fois complet (renommage atomique). Renvoie le nom à donner au nœud."""
    d = _dest_dir(dest)
    name = name or f"{os.path.basename(os.path.dirname(path))}_{os.path.basename(path)}"
    if os.sep in name or name.startswith("."):
        raise ValueError(f"nom invalide : {name!r} (un fichier à la racine)")
    os.makedirs(d, exist_ok=True)
    dst = os.path.join(d, name)
    shutil.move(path, dst + ".part")
    os.replace(dst + ".part", dst)
    return name


def share(path, servers, name=None):
    """COPIE un fichier (fiche de référence, image de départ…) à la racine du dossier d'entrée de chaque serveur ;
    renvoie le nom commun à donner à LoadImage. À utiliser pour un fichier nécessaire aux deux serveurs."""
    name = name or os.path.basename(path)
    for s in servers:
        dst = os.path.join(s.inp, name)
        os.makedirs(s.inp, exist_ok=True)
        shutil.copyfile(path, dst + ".part")
        os.replace(dst + ".part", dst)
    return name


def find_conds(server, prefix):
    """Fichiers écrits par SaveConditioning(filename_prefix=prefix) dans la sortie du serveur (aucune sortie
    d'interface ne les annonce) : `<out>/<prefix>_NNNNN_.safetensors`, triés par numéro. Le motif est strict : le
    préfixe « s1 » ne ramasse pas les fichiers du préfixe « s1_b »."""
    pat = re.compile(re.escape(os.path.basename(prefix)) + r"_(\d{5,})_\.safetensors")
    found = []
    for p in glob.glob(os.path.join(glob.escape(server.out), glob.escape(prefix) + "_*_.safetensors")):
        m = pat.fullmatch(os.path.basename(p))
        if m:
            found.append((int(m.group(1)), p))
    return [p for _, p in sorted(found)]


def take_conds(server, prefix, keys, dest="embeddings"):
    """Après `video.text_cond_graph(textes, kind, prefix)` : déplace le conditionnement de chaque clé vers `dest` et
    renvoie {clé: nom pour ConditioningLoader}. Erreur si un fichier manque."""
    names, missing = {}, []
    for k in keys:
        files = find_conds(server, f"{prefix}/{k}")
        if not files:
            missing.append(k)
            continue
        names[k] = take(files[-1], dest)
    if missing:
        raise ComfyError(f"conditionnements absents pour {missing[:5]}{'…' if len(missing) > 5 else ''}")
    return names


def discard(name, dest):
    """Supprime un fichier déposé par take ou share (latent consommé, conditionnement d'un plan terminé)."""
    try:
        os.remove(os.path.join(_dest_dir(dest), name))
    except FileNotFoundError:
        pass


# ---------------------------------------------------------------- mesures


def _rss_gb(pid):
    try:
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1e6
    except (OSError, ValueError):
        pass
    return 0.0


class GpuSampler:
    """Relève la mémoire GPU, la RAM de la machine et la RAM de chaque serveur toutes les 2 s (pics), pendant que
    les serveurs calculent. `phase(nom)` relève en plus les pics d'une phase (meta.resources du clip, §4.4)."""

    def __init__(self, servers=(), interval=2.0):
        self.peak = {}
        self.ram_peak = 0.0
        self.rss_peak = {}
        self.phases = {}
        self.servers = list(servers)
        self.interval = interval
        self._open = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)

    def _sample(self):
        vram, ram, rss = {}, 0.0, {}
        try:
            out = subprocess.run("nvidia-smi --query-gpu=index,memory.used --format=csv,noheader,nounits",
                                 shell=True, capture_output=True, text=True, timeout=10).stdout
            for line in out.strip().splitlines():
                i, mb = [x.strip() for x in line.split(",")]
                vram[i] = int(mb)
        except Exception:
            pass
        try:
            with open("/proc/meminfo") as f:
                m = {l.split(":")[0]: int(l.split()[1]) for l in f}
            ram = (m["MemTotal"] - m["MemAvailable"]) / 1e6
        except Exception:
            pass
        for s in self.servers:
            if s.proc is not None and s.proc.poll() is None:
                rss[str(s.gpu)] = _rss_gb(s.proc.pid)
        return vram, ram, rss

    @staticmethod
    def _merge(acc, vram, ram, rss):
        for k, v in vram.items():
            acc["peak"][k] = max(acc["peak"].get(k, 0), v)
        acc["ram"] = max(acc["ram"], ram)
        for k, v in rss.items():
            acc["rss"][k] = max(acc["rss"].get(k, 0.0), v)

    def _loop(self):
        while not self._stop.is_set():
            self.sample_once()
            self._stop.wait(self.interval)

    def sample_once(self):
        vram, ram, rss = self._sample()
        with self._lock:
            for k, v in vram.items():
                self.peak[k] = max(self.peak.get(k, 0), v)
            self.ram_peak = max(self.ram_peak, ram)
            for k, v in rss.items():
                self.rss_peak[k] = max(self.rss_peak.get(k, 0.0), v)
            for acc in self._open:
                self._merge(acc, vram, ram, rss)

    @contextlib.contextmanager
    def phase(self, name):
        acc = {"peak": {}, "ram": 0.0, "rss": {}}
        with self._lock:
            self._open.append(acc)
        try:
            yield self
        finally:
            self.sample_once()
            with self._lock:
                self._open = [a for a in self._open if a is not acc]
            self.phases[name] = self._report(acc["peak"], acc["ram"], acc["rss"])

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join(5)

    @staticmethod
    def _report(peak, ram, rss):
        r = {"vram_peak_gb": {k: round(v / 1024, 2) for k, v in peak.items()}, "ram_peak_gb": round(ram, 1)}
        if rss:
            r["server_rss_peak_gb"] = {k: round(v, 2) for k, v in rss.items()}
        return r

    def report(self):
        r = self._report(self.peak, self.ram_peak, self.rss_peak)
        if self.phases:
            r["phases"] = dict(self.phases)
        return r
