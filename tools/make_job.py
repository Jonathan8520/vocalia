#!/usr/bin/env python3
"""Fabrique un dossier de notebook Kaggle à partir de paramètres JSON (développement).

  python tools/make_job.py params.json dossier_sortie [--inline | --ref <commit>]

--inline embarque le code local de kaggle/ (pas besoin de pousser sur GitHub pour tester).
"""
import argparse, base64, io, json, os, tarfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def code_tar_b64():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        t.add(os.path.join(ROOT, "kaggle"), arcname="vocalia/kaggle",
              filter=lambda ti: None if "__pycache__" in ti.name or ti.name.endswith(".pyc") else ti)
    return base64.b64encode(buf.getvalue()).decode()


def build(params, inline=True, ref=None):
    tpl = open(os.path.join(ROOT, "kaggle", "bootstrap.py")).read()
    if ref:
        params = dict(params, ref=ref)
    src = tpl.replace("__JOB_B64__", base64.b64encode(json.dumps(params, ensure_ascii=False).encode()).decode())
    if inline:
        src = src.replace('CODE_B64 = "__CODE_B64__"', f'CODE_B64 = "{code_tar_b64()}"')
    return src


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("params")
    ap.add_argument("out")
    ap.add_argument("--ref")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "main.py"), "w") as f:
        f.write(build(json.load(open(a.params)), inline=not a.ref, ref=a.ref))
    print("Notebook prêt :", os.path.join(a.out, "main.py"))
