"""Human placement harness for the camera. Nothing here can operate the arm."""
import json
from datetime import datetime
from pathlib import Path
from time import monotonic

from PyQt5 import QtWidgets as w

from .game import Match, BLACK_WON, WHITE_WON, DRAW


class GamePanel(w.QFrame):
    def __init__(self, log_dir):
        super().__init__()
        self.log_dir = Path(log_dir)
        self.setObjectName("panel")
        self.match = Match()
        self.logfile = None
        self.since = None
        self.ready = False
        self.error = ""
        self.last_reason = ""
        layout = w.QVBoxLayout(self)
        layout.setContentsMargins(15,12,15,12)
        layout.setSpacing(8)
        header = w.QHBoxLayout()
        layout.addLayout(header)
        self.title = w.QLabel("电脑执黑先手   ·   你执白")
        self.title.setObjectName("head")
        header.addWidget(self.title)
        header.addStretch()
        self.new = w.QPushButton("重新开局")
        self.new.clicked.connect(self.restart)
        header.addWidget(self.new)
        self.advice = w.QLabel()
        self.advice.setStyleSheet("font-size:17pt;font-weight:bold;color:#006c61;")
        self.info = w.QLabel()
        self.info.setWordWrap(True)
        self.info.setMinimumHeight(43)
        self.history = w.QLabel()
        self.history.setObjectName("fine")
        self.history.setWordWrap(True)
        self.action = w.QPushButton()
        self.action.setObjectName("go")
        self.action.setMinimumHeight(37)
        self.action.clicked.connect(self.request)
        for item in (self.advice,self.info,self.history):
            layout.addWidget(item)
        layout.addStretch()
        layout.addWidget(self.action)
        self.render()

    def render(self):
        match = self.match
        phase = match.phase
        if phase == "start":
            title, hint, button = ("等待开局", "清空九格，手离开画面后点击开始。首手从中心与四角随机选择。",
                                   "确认空盘，开始对弈")
        elif phase == "black":
            title = f"请把黑棋放到 {match.target} 号格"
            hint = "按金色方框代放一枚黑棋。先确认黑棋，再下白棋。"
            button = f"黑棋已放，核对 {match.target} 号格"
        elif phase == "white":
            title, hint, button = ("轮到你下白棋", "任选一个空格放一枚白棋，手离开后点击下方按钮。",
                                   "白棋已下，请电脑回应")
        else:
            title = {BLACK_WON:"黑棋获胜", WHITE_WON:"白棋获胜", DRAW:"平局"}[match.result]
            hint, button = "本局已结束。清空棋盘后可以开始下一局。", "本局结束"
        if self.since is not None:
            hint,button = "正在检查点击后的连续三帧，请勿移动棋子。","正在核对九格…"
        elif not self.ready and phase!="done":
            hint = "请先连接外接摄像头并核对格号，静态图片不参与对弈。"
        self.advice.setText(title)
        self.info.setText(self.error or hint)
        self.info.setStyleSheet("color:#a44319;" if self.error else "color:#375669;")
        self.action.setText(button)
        self.action.setEnabled(self.ready and self.since is None and phase!="done")
        self.new.setEnabled(self.since is None and phase!="start")
        moves = "  ".join(("黑" if i%2==0 else "白")+str(cell)
                          for i,cell in enumerate(match.moves))
        self.history.setText(moves or "人工代放模式   ·   无机械臂动作")

    def restart(self):
        if self.since is not None:
            return
        if self.match.phase not in ("done","start") and w.QMessageBox.question(
                self,"重新开局","放弃当前棋局？清盘后仍需点击按钮开始。",
                w.QMessageBox.Yes|w.QMessageBox.No,w.QMessageBox.No)!=w.QMessageBox.Yes:
            return
        self.match = Match()
        self.logfile = None
        self.error = ""
        self.render()

    def set_ready(self, ready):
        if ready != self.ready:
            self.ready = ready
            self.since = None
            self.error = ""
            self.render()

    def request(self):
        if not self.ready or self.since is not None or self.match.phase=="done":
            return
        self.since = monotonic()
        self.error = self.last_reason = ""
        self.render()

    def record(self, before, observed):
        now = datetime.now()
        if self.logfile is None:
            self.logfile = self.log_dir/(now.strftime("%Y%m%d_%H%M%S_%f")+".jsonl")
        entry = dict(time=now.isoformat(timespec="milliseconds"), phase=before,
                     observed=observed, confirmed=self.match.board, target=self.match.target,
                     expected=self.match.expected, moves=self.match.moves, result=self.match.result,
                     error=self.error)
        try:
            self.log_dir.mkdir(exist_ok=True, parents=True)
            with self.logfile.open("a",encoding="utf8") as stream:
                stream.write(json.dumps(entry,ensure_ascii=False)+"\n")
        except OSError:
            self.history.setToolTip("对局日志写入失败")
            self.title.setText("本局日志未写入")

    def timeout(self):
        if self.since is not None and monotonic()-self.since >= 2:
            self.since = None
            self.error = "读盘超时，请重试。" + self.last_reason[:38]
            self.record(self.match.phase,None)
            self.render()

    def observe(self, result, stamp):
        self.timeout()
        if self.since is None or stamp is None or stamp < self.since:
            return
        if result.status!="OK" or result.board is None:
            self.last_reason = result.reason
            return
        self.since = None
        before = self.match.phase
        try:
            self.match.submit(result.board)
        except ValueError as exc:
            self.error = str(exc)
        self.record(before,result.board)
        self.render()
