"""Install the optional SenseVoice runtime and verify the pinned model on Windows."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
import shutil

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / "sense_runtime"
MODEL = ROOT / "sensevoice"
URL = ("https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/"
       "resolve/2365baeacb507f821a0c8120fcee3d484dba7a07/")
FILES = {
    "model.int8.onnx": "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51",
    "tokens.txt": "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc",
}


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def check_model(name, expected, check_only):
    path = MODEL / name
    if not path.exists():
        if check_only:
            raise RuntimeError("Missing " + name)
        MODEL.mkdir(parents=True, exist_ok=True)
        print("Downloading", name, flush=True)
        with NamedTemporaryFile(dir=str(MODEL), delete=False) as temp:
            tmp = Path(temp.name)
        try:
            with urlopen(URL + name, timeout=90) as response, tmp.open("wb") as f:
                shutil.copyfileobj(response, f, 1024 * 1024)
            if digest(tmp) != expected:
                raise RuntimeError("Unexpected SHA-256 for " + name)
            tmp.rename(path)
        finally:
            if tmp.exists():
                tmp.unlink()
    if digest(path) != expected:
        raise RuntimeError("Checksum mismatch. Back up and move this file before retrying: " + str(path))
    print("Verified", name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="only check local files and imports")
    args = parser.parse_args()
    if not (RUNTIME / "sherpa_onnx").is_dir():
        if args.check:
            raise RuntimeError("Runtime missing")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "--only-binary=:all:",
                               "--no-deps", "--target", str(RUNTIME), "sherpa-onnx==1.10.46"])
    sys.path.insert(0, str(RUNTIME))
    import sherpa_onnx
    if not hasattr(sherpa_onnx.OfflineRecognizer, "from_sense_voice"):
        raise RuntimeError("This runtime lacks SenseVoice support")
    for name, expected in FILES.items():
        check_model(name, expected, args.check)
    print("SenseVoice files ready. Run the microphone check next.")


if __name__ == "__main__":
    main()
