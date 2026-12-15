"""Tai model embedding 384 chieu (paraphrase-multilingual-MiniLM-L12-v2) vao ./models.

Chay mot lan (`make models`); vllm-embedding mount thu muc nay read-only va chay offline.
Idempotent: da co config.json thi bo qua.
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
DEST = os.path.join(ROOT, "models", "paraphrase-multilingual-MiniLM-L12-v2")


def main() -> None:
    # file lon nhat la marker "da tai xong" (config.json co the tai som roi roi)
    if os.path.exists(os.path.join(DEST, "model.safetensors")) and \
            os.path.exists(os.path.join(DEST, "1_Pooling")):
        print(f"OK: da co model tai {DEST} (bo qua tai lai)")
        return
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        print("cai huggingface_hub tren host (lab yeu cau Python 3.11+ san co)...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "huggingface_hub"])
        from huggingface_hub import snapshot_download

    os.makedirs(DEST, exist_ok=True)
    snapshot_download(repo_id=MODEL, local_dir=DEST)
    assert os.path.exists(os.path.join(DEST, "config.json")), "tai model khong du"
    print(f"OK: model tai {DEST}")


if __name__ == "__main__":
    main()
