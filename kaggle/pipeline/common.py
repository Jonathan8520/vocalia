"""Outils communs : chemins, journal, minuteries, résultat JSON, installation de paquets."""
import json
import os
import shutil
import subprocess
import sys
import time
import traceback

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
        with open(os.path.join(WORK, "result.json"), "w") as f:
            json.dump(self.result, f, ensure_ascii=False, indent=1)

    def run(self, fn):
        try:
            fn(self)
            self.result["ok"] = True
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
