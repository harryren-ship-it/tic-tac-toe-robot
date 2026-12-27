# 本地中文语音识别

开发机已部署。交付包与 GitHub 不附带模型权重或开发机的二进制库。需要语音时，先完成[基础环境安装](../README.md)，然后在根目录执行 `.venv\Scripts\python.exe -B models/setup_voice.py`。使用系统 Python 时执行 `python -B models/setup_voice.py`。脚本按下表固定版本下载并核对文件，已通过校验的文件会跳过。离线安装可预先放好下列文件并安装匹配的运行库。

- `sense_runtime/` 存放适配本机 Windows x64、Python 3.7 的 [sherpa-onnx 1.10.46](https://pypi.org/project/sherpa-onnx/1.10.46/) 和 ONNX Runtime。换 Python 版本时需要与之匹配的二进制包。重新安装到空目录的命令为 `python -m pip install --only-binary=:all: --target models/sense_runtime sherpa-onnx==1.10.46`，在大作业目录执行。
- `sensevoice/` 存放 [SenseVoice INT8 的固定版本](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/tree/2365baeacb507f821a0c8120fcee3d484dba7a07)。[上游说明](https://k2-fsa.github.io/sherpa/onnx/sense-voice/pretrained.html)与[原模型说明及许可证](https://huggingface.co/FunAudioLLM/SenseVoiceSmall)。重新分发前请检查相应许可。

| 文件 | 字节 | 本机校验 SHA-256 |
| --- | ---: | --- |
| [model.int8.onnx](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/2365baeacb507f821a0c8120fcee3d484dba7a07/model.int8.onnx) | 239233841 | `c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51` |
| [tokens.txt](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/2365baeacb507f821a0c8120fcee3d484dba7a07/tokens.txt) | 315894 | `f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc` |

可断网双击 [麦克风自检.cmd](../调试工具/麦克风自检.cmd) 检查。录音按钮只采集一次，不启动串口或相机。使用方法见[智能助手](../docs/智能助手.md)。
