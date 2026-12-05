# Vocalia : notebook lancé automatiquement par le Worker. Ne pas modifier à la main.
# Les paramètres du job sont encodés ci-dessous ; le code du pipeline vient du repo public à un commit fixé.
import base64, io, json, os, sys, tarfile, urllib.request
JOB = json.loads(base64.b64decode("__JOB_B64__").decode("utf-8"))
CODE_B64 = "__CODE_B64__"
dst = "/tmp/vocalia_code"
os.makedirs(dst, exist_ok=True)
if CODE_B64.startswith("__"):
    url = "https://codeload.github.com/" + JOB.get("repo", "Jonathan8520/vocalia") + "/tar.gz/" + JOB["ref"]
    data = urllib.request.urlopen(url, timeout=120).read()
else:
    data = base64.b64decode(CODE_B64)
with tarfile.open(fileobj=io.BytesIO(data)) as t:
    t.extractall(dst, filter="data")
root = next(os.path.join(dst, d) for d in os.listdir(dst) if os.path.isdir(os.path.join(dst, d, "kaggle")))
sys.path.insert(0, os.path.join(root, "kaggle"))
from pipeline.run import main
main(JOB)
