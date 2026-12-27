"""SenseVoice offline input, unchanged Windows speech synthesis."""
import subprocess
from . import microphone, sensevoice

_COMMON = """
$ErrorActionPreference='Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Speech
$culture = [Globalization.CultureInfo]::GetCultureInfo('zh-CN')
"""
_SAY = """
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
$cn = $voice.GetInstalledVoices($culture) | Where-Object Enabled | Select-Object -First 1
if (!$cn) {throw 'Missing Chinese voice'}
$voice.SelectVoice($cn.VoiceInfo.Name)
"""


def _run(script,text="",timeout=15):
    try:
        p = subprocess.run(["powershell.exe","-NoLogo","-NoProfile","-NonInteractive",
                            "-Command",_COMMON+script],input=text.encode("utf-8"),
                           stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,
                           creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError,subprocess.TimeoutExpired):
        raise RuntimeError("语音服务未就绪或超时，请用文字。") from None
    if p.returncode:
        raise RuntimeError("请检查 Windows 中文语音组件、音频设备和麦克风权限。")
    return p.stdout.decode("utf-8-sig").strip()


def listen(finish,cancel,progress,decoding):
    if cancel.is_set():
        return ""
    sensevoice.warmup()
    if cancel.is_set():
        return ""
    pcm=microphone.capture(finish,cancel,progress)
    if not pcm or cancel.is_set():
        return ""
    decoding()
    return sensevoice.transcribe(pcm)


def speak(text):
    _run(_SAY+"$voice.Speak([Console]::In.ReadToEnd())\n$voice.Dispose()",text[:320],90)
