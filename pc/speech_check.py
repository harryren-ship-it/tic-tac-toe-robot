"""Local button-triggered microphone vs. recognition check. No robot or network."""
import base64
import io
import json
import sys
import wave
from threading import Thread, Event

import numpy as np
from PyQt5 import QtCore as q, QtWidgets as w

from .speech import _run
from .microphone import RATE, chunks, db_level
from contextlib import closing
from . import sensevoice

SECONDS = 8


def record(progress,stop):
    data=bytearray()
    with closing(chunks(Event(),stop)) as parts:
        for block in parts:
            data.extend(block)
            progress(len(data)/(2*RATE),db_level(block))
            if len(data)>=RATE*2*SECONDS:
                break
    if stop.is_set():
        return b""
    if len(data)<RATE*2*(SECONDS-1):
        raise RuntimeError("录音数据不足，请检查默认麦克风、权限或独占占用。")
    return bytes(data)


def to_wave(pcm):
    fp=io.BytesIO()
    with wave.open(fp,"wb") as stream:
        stream.setparams((1,2,RATE,0,"NONE","not compressed"))
        stream.writeframes(pcm)
    return fp.getvalue()


def levels(pcm):
    x=np.frombuffer(pcm,dtype="<i2").astype(float)/32768
    blocks=x[:len(x)//800*800].reshape(-1,800)
    db=10*np.log10(np.maximum(np.mean(blocks**2,axis=1),1e-10))
    return dict(quiet=round(float(np.median(db[2:16])),1),
                speech=round(float(np.percentile(db[20:],95)),1),
                peak=round(float(20*np.log10(max(np.max(abs(x)),1e-5))),1),
                clipped=round(float(np.mean(abs(x)>.998)*100),2))


_LISTEN = """
$engine = [System.Speech.Recognition.SpeechRecognitionEngine]::new($culture)
$engine.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
$choices = [System.Speech.Recognition.Choices]::new()
$choices.Add([string[]]@('自主对弈','语音操控','指定落子','认真模式','普通模式','友好陪练',
    '现在的棋局','查询棋局','为什么下这里','重新开局','开始新游戏','下在中间'))
foreach ($digit in '一二三四五六七八九'.ToCharArray()) {
    $choices.Add([string[]]@("下在${digit}号格","放在${digit}号格","放到${digit}号","下${digit}号"))
}
$builder = [System.Speech.Recognition.GrammarBuilder]::new()
$builder.Culture=$culture
$builder.Append($choices)
$engine.LoadGrammar([System.Speech.Recognition.Grammar]::new($builder))
"""


def compare(wav):
    script="""
$bytes=[Convert]::FromBase64String([Console]::In.ReadToEnd())
foreach($long in @($false,$true)){
""" + _LISTEN + """
    if($long){
        $engine.EndSilenceTimeout=[TimeSpan]::FromMilliseconds(1300)
        $engine.EndSilenceTimeoutAmbiguous=[TimeSpan]::FromMilliseconds(1600)
    }
    $stream=[IO.MemoryStream]::new($bytes)
    $engine.SetInputToWaveStream($stream)
    $r=$engine.Recognize([TimeSpan]::FromSeconds(6))
    $result=@{text=[string]$r.Text; score=[double]$r.Confidence; end=0}
    if($r -and $r.Audio){$result.end=($r.Audio.AudioPosition+$r.Audio.Duration).TotalSeconds}
    [Console]::WriteLine(($result | ConvertTo-Json -Compress))
    $engine.Dispose()
    $stream.Dispose()
}
"""
    return [json.loads(line) for line in _run(script,base64.b64encode(wav).decode(),35).splitlines()]


class Check(w.QWidget):
    update_status=q.pyqtSignal(str)
    volume=q.pyqtSignal(int)
    audio=q.pyqtSignal(bytes)
    done=q.pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("三子棋  ·  SenseVoice 离线试音")
        self.setMinimumWidth(610)
        self.setStyleSheet("""
            QWidget {font: 11pt 'Microsoft YaHei UI'; background:#f4f7fa;color:#163047;}
            QLabel#title {font-size:19pt; font-weight:bold;}
            QLabel#status {font-size:14pt; font-weight:bold; color:#006b60;}
            QPushButton {padding:8px 15px;border:1px solid #9ab7bc;border-radius:5px;background:white;}
            QPushButton#main {color:white;background:#006e62;}
            QPushButton:disabled, QPushButton#main:disabled {color:#7d8c9a;background:#e1e9ed;}
            QPlainTextEdit {border:1px solid #ccd9e2;background:white;padding:8px;}
        """)
        col=w.QVBoxLayout(self)
        col.setSpacing(12)
        col.setContentsMargins(22,20,22,20)
        title=w.QLabel("SenseVoice 离线试音")
        title.setObjectName("title")
        col.addWidget(title)
        col.addWidget(w.QLabel("点击后先安静 1 秒，看到「请说话」再读，中间停半秒。"))
        col.addWidget(w.QLabel("“切换到自主对弈，  把难度调成普通。”"))
        self.status=w.QLabel("等待点击  ·  当前未录音")
        self.status.setObjectName("status")
        col.addWidget(self.status)
        self.meter=w.QProgressBar()
        self.meter.setTextVisible(False)
        self.meter.setFixedHeight(12)
        self.meter.setStyleSheet("QProgressBar{border:0;background:#dbe9eb;border-radius:5px;}"
                                 "QProgressBar::chunk{background:#008a73;border-radius:5px;}")
        self.meter.setValue(0)
        self.volume.connect(self.meter.setValue)
        col.addWidget(self.meter)
        line=w.QHBoxLayout()
        self.start=w.QPushButton("开始 8 秒试音")
        self.start.setObjectName("main")
        self.play=w.QPushButton("回听录音")
        self.play.setEnabled(False)
        self.start.clicked.connect(self.begin)
        self.play.clicked.connect(self.playback)
        line.addWidget(self.start)
        line.addWidget(self.play)
        col.addLayout(line)
        self.output=w.QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setPlaceholderText("这里将显示收音电平、识别原文和置信度。可回听检查声音是否完整。")
        self.output.setFixedHeight(242)
        col.addWidget(self.output)
        col.addWidget(w.QLabel("只用默认麦克风。本地处理，不保存录音、不联网、不控制机械臂。"))
        self.update_status.connect(self.status.setText)
        self.audio.connect(self.show_audio)
        self.done.connect(self.finished)
        self.stop=Event()
        self.wav=None

    def begin(self):
        self.start.setEnabled(False)
        self.play.setEnabled(False)
        self.wav=None
        self.output.clear()
        self.status.setText("正在打开麦克风…")
        Thread(target=self.run,daemon=True).start()

    def run(self):
        def progress(t,db):
            self.volume.emit(max(0,min(100,round((db+60)*100/60))))
            self.update_status.emit("请保持安静，正在测底噪…" if t<1 else
                                    f"请说话  ·  剩余 {max(0,SECONDS-t):.1f} 秒")
        try:
            sensevoice.warmup()
            pcm=record(progress,self.stop)
            if not pcm:
                return
            self.audio.emit(pcm)
            try:
                answer="SenseVoice   "+sensevoice.transcribe(pcm)
            except RuntimeError as exc:
                answer=str(exc)
            try:
                original,longer=compare(to_wave(pcm))
            except RuntimeError:
                self.done.emit(answer+"\n旧版中文语音组件不可用。")
                return
            def line(name,item):
                score=item["score"]
                accept="通过" if score>=.35 else "原版会拒绝"
                return f"{name}   置信度 {score:.2f}  ·  {accept}\n{item['text'] or '无识别结果'}"
            self.done.emit(answer+"\n\n"+line("旧版识别",original)+"\n\n"+line("延长停顿",longer))
        except Exception as exc:
            self.done.emit("测试失败  "+str(exc))

    def show_audio(self,pcm):
        self.meter.setValue(0)
        self.wav=to_wave(pcm)
        self.status.setText("录音已停止  ·  正在本地识别…")
        self.output.setPlainText("底噪 {quiet}   说话强度 {speech}   峰值 {peak} dBFS   近削波 {clipped}%\n".format(**levels(pcm)))

    def finished(self,text):
        self.status.setText("试音结束  ·  未发送任何指令")
        self.meter.setValue(0)
        if text:
            self.output.appendPlainText(text)
        self.start.setEnabled(True)
        self.play.setEnabled(bool(self.wav))

    def playback(self):
        import winsound
        self.start.setEnabled(False)
        self.play.setEnabled(False)
        self.status.setText("正在回听…")
        def play():
            try:
                winsound.PlaySound(self.wav,winsound.SND_MEMORY)
                self.done.emit("")
            except RuntimeError:
                self.done.emit("无法回听，请检查扬声器。")
        Thread(target=play,daemon=True).start()

    def closeEvent(self,event):
        self.stop.set()
        super().closeEvent(event)


if __name__=="__main__":
    w.QApplication.setAttribute(q.Qt.AA_EnableHighDpiScaling)
    app=w.QApplication(sys.argv)
    gui=Check()
    gui.show()
    sys.exit(app.exec_())
