"""Pilote ComfyUI sans interface, un serveur par GPU, commandé par son API HTTP.

ComfyUI (GPL-3.0) et ComfyUI-GGUF (Apache 2.0) sont téléchargés à un commit fixé au début du job et utilisés comme
outils : rien n'en est redistribué. Les poids viennent des notebooks de cache montés en entrée (voir cache.py)."""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid

from .common import TMP, log, sh

COMFY = ("https://github.com/comfyanonymous/ComfyUI", "e99239bf30d448c613b640a05e352dfe41d3834f")  # v0.47.3
GGUF = ("https://github.com/city96/ComfyUI-GGUF", "6ea2651e7df66d7585f6ffee804b20e92fb38b8a")
ROOT = os.path.join(TMP, "ComfyUI")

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
}


def _clone(url, sha, dst):
    os.makedirs(dst, exist_ok=True)
    sh(f"git -C {dst} init -q && git -C {dst} fetch -q --depth 1 {url} {sha} && git -C {dst} checkout -q FETCH_HEAD", quiet=True)


def install():
    """Télécharge ComfyUI et ComfyUI-GGUF au commit fixé et installe leurs dépendances sans toucher à torch."""
    if os.path.exists(os.path.join(ROOT, "main.py")):
        return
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


def link_models(search_root="/kaggle/input"):
    """Relie chaque fichier de poids trouvé dans les entrées du notebook au bon dossier de ComfyUI.
    Renvoie la liste des fichiers manquants."""
    found = {}
    for root, _, files in os.walk(search_root, followlinks=True):
        for f in files:
            if f in MODEL_DIRS and f not in found:
                found[f] = os.path.join(root, f)
    for name, path in found.items():
        d = os.path.join(ROOT, "models", MODEL_DIRS[name])
        os.makedirs(d, exist_ok=True)
        dst = os.path.join(d, name)
        if not os.path.lexists(dst):
            os.symlink(path, dst)
    return sorted(set(MODEL_DIRS) - set(found))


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
        os.makedirs(self.out, exist_ok=True)
        os.makedirs(self.inp, exist_ok=True)
        args = [sys.executable, "main.py", "--listen", "127.0.0.1", "--port", str(self.port),
                "--disable-auto-launch", "--offline", "--database-url", "sqlite:///:memory:",
                "--output-directory", self.out, "--input-directory", self.inp, *extra]
        if self.gpu is None:
            args.append("--cpu")
        else:
            args += ["--cuda-device", str(self.gpu)]
        self.proc = subprocess.Popen(args, cwd=ROOT, stdout=open(self.logpath, "w"), stderr=subprocess.STDOUT)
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

    def run(self, graph, timeout=3600):
        """Exécute un graphe (format API) et renvoie les fichiers produits {nœud: [chemins]}."""
        try:
            r = self._req("/prompt", {"prompt": graph, "client_id": self.client})
        except urllib.error.HTTPError as e:
            raise ComfyError(f"Graphe refusé : {e.read().decode(errors='replace')[:3000]}") from None
        pid = r["prompt_id"]
        t0 = time.time()
        while True:
            if self.proc.poll() is not None:
                raise ComfyError(f"ComfyUI (GPU {self.gpu}) s'est arrêté pendant le calcul :\n{self.tail()}")
            h = self._req(f"/history/{pid}").get(pid)
            if h and h.get("status", {}).get("completed") is not None and (h["status"]["completed"] or h["status"].get("status_str") == "error"):
                break
            if time.time() - t0 > timeout:
                raise ComfyError(f"Délai dépassé ({timeout} s) :\n{self.tail()}")
            time.sleep(2)
        st = h["status"]
        if st.get("status_str") != "success":
            msgs = [m for m in st.get("messages", []) if m[0] == "execution_error"]
            detail = msgs[-1][1] if msgs else st
            if isinstance(detail, dict):
                detail = f"{detail.get('node_type')} : {detail.get('exception_type')} : {detail.get('exception_message')}"
            raise ComfyError(f"Échec ComfyUI : {detail}\n{self.tail(15)}")
        files = {}
        for node, out in h.get("outputs", {}).items():
            for item in out.get("images", []) + out.get("gifs", []) + out.get("videos", []):
                files.setdefault(node, []).append(os.path.join(self.out, item.get("subfolder", ""), item["filename"]))
        return files

    def free(self):
        """Décharge les modèles du GPU (avant de passer à un autre modèle)."""
        try:
            self._req("/free", {"unload_models": True, "free_memory": True})
        except Exception as e:  # pas bloquant
            log(f"free GPU {self.gpu} : {e}")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(30)
            except subprocess.TimeoutExpired:
                self.proc.kill()


class GpuSampler:
    """Relève la mémoire GPU et la RAM toutes les 2 s (pic par GPU), pendant que les serveurs calculent."""

    def __init__(self):
        self.peak = {}
        self.ram_peak = 0.0
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)

    def _loop(self):
        while not self._stop.is_set():
            try:
                out = subprocess.run("nvidia-smi --query-gpu=index,memory.used --format=csv,noheader,nounits",
                                     shell=True, capture_output=True, text=True, timeout=10).stdout
                for line in out.strip().splitlines():
                    i, mb = [x.strip() for x in line.split(",")]
                    self.peak[i] = max(self.peak.get(i, 0), int(mb))
                with open("/proc/meminfo") as f:
                    m = {l.split(":")[0]: int(l.split()[1]) for l in f}
                self.ram_peak = max(self.ram_peak, (m["MemTotal"] - m["MemAvailable"]) / 1e6)
            except Exception:
                pass
            self._stop.wait(2)

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join(5)

    def report(self):
        return {"vram_peak_gb": {k: round(v / 1024, 2) for k, v in self.peak.items()}, "ram_peak_gb": round(self.ram_peak, 1)}
