"""One isolated, reusable offline CPU recognizer. Child reads only in-memory PCM."""
import atexit
import json
from pathlib import Path
import re
import subprocess
import sys
from threading import Lock, Timer

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "models" / "sense_runtime"
MODEL = ROOT / "models" / "sensevoice"
_lock = Lock()
_child = None


def _serve():
    # Keep native DLLs, model load and inference outside the Qt/serial process.
    sys.path.insert(0, str(RUNTIME))
    import numpy as np
    import sherpa_onnx
    engine = sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model="models/sensevoice/model.int8.onnx", tokens="models/sensevoice/tokens.txt",
        language="zh", use_itn=True, num_threads=2, provider="cpu")
    source = sys.stdin.buffer
    while True:
        line = source.readline(16)
        if not line:
            return
        size = int(line)
        if not 0 < size <= 16000 * 2 * 30 or size % 2:
            return
        audio = source.read(size)
        if len(audio) != size:
            return
        stream = engine.create_stream()
        samples = np.frombuffer(audio, dtype="<i2").astype(np.float32) / 32768.
        stream.accept_waveform(16000, samples)
        engine.decode_stream(stream)
        result = json.dumps(stream.result.text, ensure_ascii=True).encode("ascii")
        sys.stdout.buffer.write(result + b"\n")
        sys.stdout.buffer.flush()
        del audio, samples, stream


def _start():
    global _child
    if _child is not None and _child.poll() is None:
        return _child
    if not all((MODEL / f).is_file() for f in ("tokens.txt", "model.int8.onnx")):
        raise RuntimeError("缺少 SenseVoice 模型，请检查 models/sensevoice。")
    if not (RUNTIME / "sherpa_onnx").is_dir():
        raise RuntimeError("未安装本地识别组件，请检查 models/sense_runtime。")
    try:
        _child = subprocess.Popen(
            [sys.executable, "-B", "-m", "pc.sensevoice"], cwd=str(ROOT),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError:
        raise RuntimeError("无法启动离线识别进程，请检查 Python 环境。") from None
    return _child


def warmup():
    with _lock:
        _start()


def shutdown():
    global _child
    p, _child = _child, None
    if p is not None and p.poll() is None:
        p.kill()
        p.wait(timeout=3)


def normalize(text):
    text = text.strip()
    if not re.search(r"[\w\u4e00-\u9fff]", text):
        raise RuntimeError("SenseVoice 没有识别到语音，请重试。")
    # Only the isolated board phrase, never a question, negation or general download.
    return re.sub(r"^下载\s*([1-9一二三四五六七八九])\s*号格([。！!]?)$", r"下在\1号格\2", text)


def transcribe(pcm):
    if not pcm or len(pcm) % 2 or len(pcm) > 30 * 32000:
        raise RuntimeError("录音长度无效，请重试。")
    with _lock:
        p = _start()
        timer = Timer(45, p.kill)
        timer.daemon = True
        timer.start()
        try:
            p.stdin.write(("%d\n" % len(pcm)).encode("ascii"))
            p.stdin.write(pcm)
            p.stdin.flush()
            text = json.loads(p.stdout.readline(16384))
            if not isinstance(text, str):
                raise ValueError()
        except (OSError, ValueError):
            shutdown()
            raise RuntimeError("SenseVoice 加载或识别失败，请检查本地模型和运行环境。") from None
        finally:
            timer.cancel()
    return normalize(text)


if __name__ == "__main__":
    _serve()
else:
    atexit.register(shutdown)
