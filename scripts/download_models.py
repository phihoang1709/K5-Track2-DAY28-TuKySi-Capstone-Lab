"""Tai model embedding 384 chieu (multilingual-e5-small) vao ./models.

Chay mot lan (`make models`); vllm-embedding mount thu muc nay read-only va chay offline.
Idempotent: da co file lon + pooling config thi bo qua.
Luu y: spec thi du `paraphrase-multilingual-MiniLM-L12-v2` nhung model do max_position=128
(mau thuan voi --max-model-len 512) -> dung multilingual-e5-small (384 chieu, 512 position,
da ngon ngu kem tieng Viet, thoa ca hai dieu kien).
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL = "intfloat/multilingual-e5-small"
DEST = os.path.join(ROOT, "models", "multilingual-e5-small")


def main() -> None:
    # file lon nhat la marker "da tai xong" (config.json co the tai som roi roi)
    if os.path.exists(os.path.join(DEST, "model.safetensors")) and \
            os.path.exists(os.path.join(DEST, "tokenizer_config.json")):
        print(f"OK: da co model tai {DEST} (bo qua tai lai)")
        return
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        print("cai huggingface_hub tren host (lab yeu cau Python 3.11+ san co)...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "huggingface_hub"])
        from huggingface_hub import snapshot_download

    os.makedirs(DEST, exist_ok=True)
    # vLLM uses safetensors. Skip the extra ONNX, OpenVINO and PyTorch copies.
    snapshot_download(repo_id=MODEL, local_dir=DEST, allow_patterns=[
        "model.safetensors", "*.json", "sentencepiece.bpe.model",
    ])
    assert os.path.exists(os.path.join(DEST, "config.json")), "tai model khong du"
    print(f"OK: model tai {DEST}")


if __name__ == "__main__":
    main()
