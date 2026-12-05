# Sonde Vocalia : mesure l'environnement Kaggle (GPU, versions, disque, réseau).
# Ne contient aucune donnée personnelle.
import json, os, platform, shutil, subprocess, sys, time

def sh(cmd):
    r = subprocess.run(cmd, shell=True, text=True, capture_output=True)
    return (r.stdout + r.stderr).strip()

info = {"python": sys.version, "platform": platform.platform()}
info["nvidia_smi"] = sh("nvidia-smi --query-gpu=name,memory.total,driver_version,compute_cap --format=csv,noheader")
info["cpu_count"] = os.cpu_count()
info["ram"] = sh("free -g | head -2")
for p in ["/kaggle/working", "/tmp", "/kaggle/input"]:
    try:
        u = shutil.disk_usage(p); info[f"disk_{p}"] = f"free {u.free/1e9:.1f} GB / total {u.total/1e9:.1f} GB"
    except Exception as e:
        info[f"disk_{p}"] = str(e)
for mod in ["torch", "torchaudio", "torchvision", "transformers", "diffusers", "accelerate", "vllm",
            "bitsandbytes", "xformers", "flash_attn", "huggingface_hub", "librosa", "soundfile", "triton"]:
    try:
        m = __import__(mod); info[f"v_{mod}"] = getattr(m, "__version__", "?")
    except Exception as e:
        info[f"v_{mod}"] = f"absent ({type(e).__name__})"
try:
    import torch
    info["cuda"] = torch.version.cuda
    info["gpus"] = [torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())]
    info["bf16_supported"] = torch.cuda.is_bf16_supported() if torch.cuda.is_available() else None
except Exception as e:
    info["torch_err"] = str(e)
info["ffmpeg"] = sh("ffmpeg -version | head -1")
info["git_clone"] = sh("cd /tmp && timeout 60 git clone -q --depth 1 https://github.com/ace-step/ACE-Step-1.5 ace && echo ok")
t = time.time()
try:
    from huggingface_hub import hf_hub_download
    p = hf_hub_download("ACE-Step/Ace-Step1.5", "Qwen3-Embedding-0.6B/model.safetensors", local_dir="/tmp/hf")
    sz = os.path.getsize(p)
    dt = time.time() - t
    info["hf_download"] = f"{sz/1e9:.2f} GB en {dt:.1f} s = {sz/1e6/dt:.0f} Mo/s"
except Exception as e:
    info["hf_download"] = f"erreur {e}"
t = time.time()
info["pip_install_test"] = sh("pip install -q --no-deps vector-quantize-pytorch 2>&1 | tail -2; echo done")
info["pip_time_s"] = round(time.time() - t, 1)
print(json.dumps(info, indent=1, ensure_ascii=False))
os.makedirs("/kaggle/working", exist_ok=True)
with open("/kaggle/working/sonde.json", "w") as f:
    json.dump(info, f, indent=1, ensure_ascii=False)
