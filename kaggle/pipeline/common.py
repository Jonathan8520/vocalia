"""Outils communs : chemins, journal, minuteries, résultat JSON, avancement envoyé au Worker, installation de paquets."""
import contextlib
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.request

WORK = "/kaggle/working" if os.path.isdir("/kaggle") else os.path.abspath("out")
TMP = "/tmp/vocalia"
os.makedirs(WORK, exist_ok=True)
os.makedirs(TMP, exist_ok=True)


def log(*args):
    print(time.strftime("[%H:%M:%S]"), *args, flush=True)


def sh(cmd, check=True, quiet=False):
    """Lance une commande shell, renvoie sa sortie (stdout+stderr)."""
    r = subprocess.run(cmd, shell=True, text=True, capture_output=True)
    out = (r.stdout or "") + (r.stderr or "")
    if not quiet and out.strip():
        print(out[-4000:], flush=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"Commande échouée ({r.returncode}) : {cmd}\n{out[-3000:]}")
    return out


def pip(*pkgs, no_deps=False):
    args = " ".join(f'"{p}"' for p in pkgs)
    sh(f"{sys.executable} -m pip install -q --disable-pip-version-check {'--no-deps' if no_deps else ''} {args}", quiet=True)


def find_input_dir(name):
    """Cherche un dossier `name` dans /kaggle/input (sorties d'un autre notebook, dataset...)."""
    base = "/kaggle/input"
    if not os.path.isdir(base):
        return None
    for root, dirs, _ in os.walk(base):
        if name in dirs:
            return os.path.join(root, name)
        if root.count(os.sep) - base.count(os.sep) > 4:
            dirs[:] = []
    return None


def copy_allowed(src):
    return os.environ.get("VOCALIA_LOCAL_COPY", "1") != "0" and src.startswith("/kaggle/input")


def copy_files(pairs, workers=8, chunk=256 << 20):
    """Copie des fichiers [(source, destination)] en gros blocs lus en parallèle ; renvoie le nombre d'octets.

    Mesuré le 2026-12-06 (notebook vocalia-sonde-lecture) : le cache monté dans /kaggle/input est un montage
    gcsfuse, très lent en lecture aléatoire (mmap, ce que font safetensors et GGUF : ~2 Mo/s équivalent, 25 min
    pour charger ACE-Step) mais correct en lecture séquentielle (~140 Mo/s, ~180 Mo/s à 4 lecteurs)."""
    from concurrent.futures import ThreadPoolExecutor
    tasks, total = [], 0
    for s, d in pairs:
        size = os.path.getsize(s)
        os.makedirs(os.path.dirname(d), exist_ok=True)
        with open(d, "wb") as fh:
            fh.truncate(size)
        total += size
        tasks += [(s, d, off, min(chunk, size - off), size) for off in range(0, size, chunk)]

    def piece(t):
        s, d, off, n, _ = t
        fs, fd = os.open(s, os.O_RDONLY), os.open(d, os.O_WRONLY)
        try:
            pos = off
            while pos < off + n:
                buf = os.pread(fs, min(off + n - pos, 16 << 20), pos)
                if not buf:
                    raise IOError(f"lecture interrompue : {s} à l'octet {pos}")
                os.pwrite(fd, buf, pos)
                pos += len(buf)
        finally:
            os.close(fs)
            os.close(fd)

    # Les blocs de plusieurs fichiers alternent, pour que les lecteurs travaillent en même temps sur des fichiers différents.
    tasks.sort(key=lambda t: (t[2], -t[4]))
    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(piece, tasks))
    return total


def local_copy(src, dst):
    """Copie un dossier de poids du cache monté (/kaggle/input) vers le disque local (~1 min par 10 Go) et renvoie
    `dst`. Renvoie `src` tel quel s'il n'est pas dans /kaggle/input ou si VOCALIA_LOCAL_COPY=0."""
    if not copy_allowed(src):
        return src
    done = os.path.join(dst, ".vocalia-copie-complete")
    if os.path.exists(done):
        return dst
    t0 = time.time()
    pairs = []
    for root, _, files in os.walk(src, followlinks=True):
        rel = os.path.relpath(root, src)
        os.makedirs(os.path.join(dst, rel), exist_ok=True)
        pairs += [(os.path.join(root, f), os.path.normpath(os.path.join(dst, rel, f))) for f in files]
    total = copy_files(pairs)
    open(done, "w").close()
    dt = max(time.time() - t0, 1e-3)
    log(f"Copie locale de {os.path.basename(src.rstrip('/'))} : {total / 1e9:.2f} Go en {dt:.0f} s ({total / 1e6 / dt:.0f} Mo/s)")
    return dst


def link_tree(src, dst):
    """Recrée l'arborescence `src` dans `dst` avec des liens symboliques vers les fichiers (src en lecture seule)."""
    for root, _, files in os.walk(src):
        rel = os.path.relpath(root, src)
        os.makedirs(os.path.join(dst, rel), exist_ok=True)
        for f in files:
            s, d = os.path.join(root, f), os.path.join(dst, rel, f)
            if os.path.lexists(d):
                continue
            if f.endswith((".py", ".json", ".txt", ".md")):
                shutil.copy(s, d)  # petits fichiers modifiables
            else:
                os.symlink(s, d)


USER_AGENT = "Mozilla/5.0 (compatible)"  # en-tête générique, comme clip.py


def post_json(url, body, timeout=10):
    """POST JSON sur un lien signé du Worker ; réponse JSON (ou None). Le lien n'est jamais journalisé."""
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"content-type": "application/json", "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read(4096) or b"null")


class Stopped(Exception):
    """Arrêt propre demandé par le site (réponse {"stop": true} sur progress_url : création supprimée, ou job qui
    n'est plus le sien), levé au début d'une étape (Progress.begin) ; Job.run l'écrit dans result.json."""

    def __init__(self, where):
        super().__init__(f"arrêt demandé par le site (avant l'étape {where})")
        self.where = where


class Progress:
    """Avancement d'un job envoyé au Worker : POST {step, done, total} sur params["progress_url"] (lien signé), par un
    fil à part (file bornée, messages dans l'ordre) : un Worker lent ou injoignable ne bloque jamais le calcul, une
    erreur réseau ne fait jamais échouer le job. Aucun contenu : une étape et des nombres. Sans lien (Worker plus
    ancien, banc d'essai) : rien n'est envoyé. Même principe que Clip.progress (clip.py).
    Une réponse {"stop": true} (création supprimée) arme self.stop : le job s'arrête au début de l'étape suivante
    (begin, point de contrôle)."""
    WAIT_S = 5.0    # réponse attendue au début d'une étape (ordre d'arrêt du site), au plus
    CLOSE_S = 10.0  # derniers messages envoyés à la fin du job, au plus

    def __init__(self, url, post=None, size=32):
        self.url = url if isinstance(url, str) and url.startswith(("https://", "http://")) else None
        self.post = post or post_json
        self.stop = False
        self._q = queue.Queue(maxsize=size) if self.url else None
        self._t = None
        self._lock = threading.Lock()

    def send(self, step, done=None, total=None):
        """Met un message en file (jamais bloquant ; file pleine : message sauté)."""
        if self._q is None:
            return
        body = {"step": step}
        for k, v in (("done", done), ("total", total)):
            if v is not None:
                body[k] = int(v)
        with self._lock:
            if self._t is None:
                self._t = threading.Thread(target=self._loop, daemon=True)
                self._t.start()
        try:
            self._q.put_nowait(body)
        except queue.Full:
            log("Avancement : file pleine, message sauté")

    def _loop(self):
        while True:
            body = self._q.get()
            try:
                if body is None:
                    return
                try:
                    r = self.post(self.url, body)
                except Exception as e:  # réseau, Worker en panne, lien expiré : le job continue
                    log(f"Avancement non transmis ({type(e).__name__})")
                    continue
                if isinstance(r, dict) and r.get("stop") is True and not self.stop:
                    log("Le site demande l'arrêt : arrêt propre au début de l'étape suivante")
                    self.stop = True
            finally:
                self._q.task_done()

    def drain(self, timeout):
        """Attend (au plus `timeout` s) que les messages en file soient envoyés et leurs réponses lues."""
        t_end = time.time() + timeout
        while self._q is not None and self._q.unfinished_tasks and time.time() < t_end:
            time.sleep(0.01)

    def begin(self, step, done=None, total=None, wait=None):
        """Début d'une étape et point de contrôle : message envoyé, réponse attendue au plus `wait` s (WAIT_S), puis
        Stopped si le site a demandé l'arrêt (à cette réponse ou à une précédente)."""
        self.send(step, done, total)
        self.drain(self.WAIT_S if wait is None else wait)
        if self.stop:
            raise Stopped(step)

    def close(self, timeout=None):
        """Fin du job : derniers messages envoyés (au plus `timeout` s, CLOSE_S), puis fil arrêté."""
        if self._q is None or self._t is None:
            return
        self.drain(self.CLOSE_S if timeout is None else timeout)
        with contextlib.suppress(queue.Full):
            self._q.put_nowait(None)
        self._t.join(1)


class Job:
    """Accumule le résultat d'un job et l'écrit dans result.json (lu par le Worker)."""

    def __init__(self, params):
        self.params = params
        self.t0 = time.time()
        self.result = {"ok": False, "type": params.get("type"), "id": params.get("id"),
                       "timings": {}, "outputs": {}, "qa": {}, "meta": {}, "error": None}
        self._marks = {}

    def start(self, name):
        self._marks[name] = time.time()
        log(f"▶ {name}")

    def stop(self, name):
        dt = round(time.time() - self._marks.pop(name), 1)
        self.result["timings"][name] = dt
        log(f"✔ {name} : {dt} s")
        self.save()
        return dt

    def save(self):
        self.result["timings"]["total"] = round(time.time() - self.t0, 1)
        with open(os.path.join(WORK, "result.json"), "w", encoding="utf-8") as f:
            json.dump(self.result, f, ensure_ascii=False, indent=1)

    def run(self, fn):
        try:
            fn(self)
            self.result["ok"] = not self.result.get("partial", False)
        except Stopped as e:  # création supprimée : arrêt propre, sans trace d'erreur (ok reste false)
            log("Arrêt demandé par le site, avant l'étape", e.where)
            self.result["stopped"] = e.where
            self.result["error"] = f"Stopped: {e}"
        except Exception as e:  # le Worker lit l'erreur dans result.json
            traceback.print_exc()
            self.result["error"] = f"{type(e).__name__}: {e}"[:2000]
        finally:
            self.save()
            log("Résultat :", json.dumps({k: self.result[k] for k in ("ok", "error", "timings")}, ensure_ascii=False))


def gpu_report():
    try:
        return sh("nvidia-smi --query-gpu=index,name,memory.used,memory.total --format=csv,noheader", quiet=True).strip()
    except Exception as e:
        return str(e)


def peak_vram_gb():
    try:
        import torch
        return {f"cuda:{i}": round(torch.cuda.max_memory_allocated(i) / 1e9, 2) for i in range(torch.cuda.device_count())}
    except Exception:
        return {}
