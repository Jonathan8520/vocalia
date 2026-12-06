"""Point d'entrée : exécute un job décrit par un dictionnaire de paramètres."""
import json
import sys

from .common import Job, gpu_report, log


def main(params):
    log("Job", params.get("type"), params.get("id"))
    log(gpu_report())
    kind = params.get("type")
    if kind == "song":
        from .song import run
    elif kind in ("lyrics", "lyrics_bench", "translate_bench"):
        from .lyrics import run
    elif kind == "clip":
        from .clip import run
    elif kind == "pron_bench":
        from .pron_bench import run
    elif kind == "video_bench":
        from .video_bench import run
    elif kind == "warmup":
        from .cache import run
    else:
        raise SystemExit(f"Type de job inconnu : {kind}")
    Job(params).run(run)


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as f:
        main(json.load(f))
