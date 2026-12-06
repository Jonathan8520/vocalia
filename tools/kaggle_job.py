#!/usr/bin/env python3
"""Outil local (développement) : pousse un script sur Kaggle, attend la fin, récupère sorties et logs.

Sécurité :
- Le token est lu dans VOCALIA_KAGGLE_TOKEN (compte Kaggle de la mère), jamais ailleurs.
- L'outil refuse de travailler si le compte authentifié est celui de Jonathan.
- Aucun nom d'utilisateur Kaggle n'est écrit dans le repo : il est lu via l'API.

Usage :
  python tools/kaggle_job.py whoami
  python tools/kaggle_job.py quota
  python tools/kaggle_job.py run <dossier> --slug vocalia-sonde [--gpu] [--internet] [--source owner/kernel ...]
  python tools/kaggle_job.py status <slug>
  python tools/kaggle_job.py output <slug> [-p dossier] [--pattern REGEX]   (REGEX : fichiers à télécharger, ex. "result\\.json")
  python tools/kaggle_job.py logs <slug>
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

FORBIDDEN_USERS = {"jonathan8520"}


def _env():
    tok = os.environ.get("VOCALIA_KAGGLE_TOKEN")
    if not tok:
        sys.exit("VOCALIA_KAGGLE_TOKEN absent : refus (le token de l'environnement n'est pas celui de la mère).")
    env = {k: v for k, v in os.environ.items() if not k.startswith("KAGGLE_")}
    env["KAGGLE_API_TOKEN"] = tok
    env["KAGGLE_CONFIG_DIR"] = tempfile.mkdtemp(prefix="kcfg-")
    return env


def _kaggle(args, env, check=True, capture=True):
    r = subprocess.run(["kaggle", *args], env=env, text=True, capture_output=capture)
    if check and r.returncode != 0:
        sys.exit(f"kaggle {' '.join(args)} a échoué :\n{r.stdout}\n{r.stderr}")
    return r


def whoami(env):
    out = _kaggle(["config", "view"], env).stdout
    for line in out.splitlines():
        if "username:" in line:
            user = line.split("username:", 1)[1].strip()
            if user.lower() in FORBIDDEN_USERS:
                sys.exit("Compte Kaggle de Jonathan détecté : refus (CLAUDE.md, section 2).")
            return user
    sys.exit("Impossible de lire le nom d'utilisateur Kaggle.")


def cmd_run(a, env):
    user = whoami(env)
    work = tempfile.mkdtemp(prefix="kpush-")
    for name in os.listdir(a.folder):
        src = os.path.join(a.folder, name)
        if os.path.isfile(src):
            shutil.copy(src, work)
    code_file = a.code or ("main.py" if os.path.exists(os.path.join(work, "main.py")) else
                           next(f for f in os.listdir(work) if f.endswith(".py")))
    meta = {
        "id": f"{user}/{a.slug}",
        "title": a.slug.replace("-", " "),
        "code_file": code_file,
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": bool(a.gpu),
        "enable_internet": bool(a.internet),
        "dataset_sources": a.dataset or [],
        "kernel_sources": a.source or [],
        "model_sources": a.model or [],
        "competition_sources": [],
    }
    if a.gpu:
        meta["machine_shape"] = "NvidiaTeslaT4"
    with open(os.path.join(work, "kernel-metadata.json"), "w") as f:
        json.dump(meta, f, indent=1)
    t0 = time.time()
    args = ["kernels", "push", "-p", work]
    if a.timeout:
        args += ["--timeout", str(a.timeout)]
    r = _kaggle(args, env)
    print(r.stdout.strip())
    if a.no_wait:
        return
    cmd_wait(a, env, t0)


def cmd_wait(a, env, t0=None):
    user = whoami(env)
    t0 = t0 or time.time()
    last = None
    while True:
        r = _kaggle(["kernels", "status", f"{user}/{a.slug}"], env, check=False)
        st = (r.stdout + r.stderr).strip()
        if st != last:
            print(f"[{int(time.time()-t0)} s] {st}", flush=True)
            last = st
        low = st.lower()
        if any(s in low for s in ("complete", "error", "cancel")) and "running" not in low and "queued" not in low:
            break
        time.sleep(20)
    print(f"Durée mesurée côté client : {int(time.time()-t0)} s")
    if a.out:
        os.makedirs(a.out, exist_ok=True)
        _kaggle(["kernels", "output", f"{user}/{a.slug}", "-p", a.out, "-o", "-q"], env, check=False)
        print(f"Sorties dans {a.out}")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("whoami")
    sub.add_parser("quota")
    r = sub.add_parser("run")
    r.add_argument("folder")
    r.add_argument("--slug", required=True)
    r.add_argument("--code")
    r.add_argument("--gpu", action="store_true")
    r.add_argument("--internet", action="store_true")
    r.add_argument("--source", action="append", help="kernel source owner/slug")
    r.add_argument("--dataset", action="append")
    r.add_argument("--model", action="append")
    r.add_argument("--timeout", type=int)
    r.add_argument("--no-wait", action="store_true")
    r.add_argument("-o", "--out")
    w = sub.add_parser("wait")
    w.add_argument("slug")
    w.add_argument("-o", "--out")
    s = sub.add_parser("status")
    s.add_argument("slug")
    o = sub.add_parser("output")
    o.add_argument("slug")
    o.add_argument("-p", "--path", default=".")
    o.add_argument("--pattern", help="expression régulière : seuls les fichiers correspondants sont téléchargés "
                                     "(moins de requêtes, utile quand Kaggle limite le débit)")
    l = sub.add_parser("logs")
    l.add_argument("slug")
    a = p.parse_args()
    env = _env()
    if a.cmd == "whoami":
        user = whoami(env)
        print("Compte vérifié (pas celui de Jonathan), longueur du nom :", len(user))
    elif a.cmd == "quota":
        whoami(env)
        print(_kaggle(["quota"], env).stdout)
    elif a.cmd == "run":
        cmd_run(a, env)
    elif a.cmd == "wait":
        cmd_wait(a, env)
    elif a.cmd == "status":
        print(_kaggle(["kernels", "status", f"{whoami(env)}/{a.slug}"], env).stdout)
    elif a.cmd == "output":
        extra = ["--file-pattern", a.pattern] if a.pattern else []
        print(_kaggle(["kernels", "output", f"{whoami(env)}/{a.slug}", "-p", a.path, "-o", *extra], env).stdout)
    elif a.cmd == "logs":
        r = _kaggle(["kernels", "logs", f"{whoami(env)}/{a.slug}"], env, check=False)
        print(r.stdout[-20000:], r.stderr[-2000:])


if __name__ == "__main__":
    main()
