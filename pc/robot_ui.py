"""Hardware-only desk. No camera, COM or PWM is opened on launch."""
from datetime import datetime
import sys
from time import monotonic

import cv2 as cv
from PyQt5 import QtCore as q, QtGui as g, QtWidgets as w

from .robot import Robot, BUSY, SCANS, WHITE_STABLE, GAME_FIRMWARE
from PyQt5.QtSerialPort import QSerialPortInfo
from .serial_link import SerialLink
from .vision import CONFIG, BoardScanner, load_profile, Result
from .vision_camera import Camera, devices
from .vision_ui import Canvas, STYLE, label, button, panel, row
from .agent_ui import AgentPanel
from .agent_window import AgentWindow


def ports():
    return [p.portName() for p in QSerialPortInfo.availablePorts()
            if "蓝牙" not in p.description() and "bluetooth" not in p.description().lower()]


class RobotDesk(w.QWidget):
    def __init__(self, profile=CONFIG):
        super().__init__()
        self.setWindowTitle("三子棋机器人   /   整机对弈")
        self.setObjectName("desk")
        self.setStyleSheet(STYLE+"""
            QPushButton#stop {background:#b32831;color:white;font-weight:bold;}
            QPushButton#pause:enabled {background:#ffdb78;color:#493500;font-weight:bold;}
            QPlainTextEdit {background:#f7f9fb;border:1px solid #d4e2ea;padding:5px;}
        """)
        self.resize(1180,760)
        self.profile = profile
        self.camera = self.retiring = None
        self.seq = 0
        self.size_px = None
        self.result = Result()
        self.robot = Robot(self.log)
        base = w.QVBoxLayout(self)
        base.setContentsMargins(16,12,16,12)
        base.setSpacing(10)
        self.cam_list, self.com = w.QComboBox(), w.QComboBox()
        self.cam_list.setMinimumWidth(175)
        self.cam_btn = button("连接相机",self.toggle_camera)
        self.com_btn = button("连接串口",self.toggle_serial)
        self.refresh = button("刷新",self.discover)
        self.stop = button("停止  Esc",self.stop_run)
        self.stop.setObjectName("stop")
        w.QShortcut(g.QKeySequence("Esc"),self,activated=self.stop_run)
        self.agent_window=None
        self.agent_btn=button("智能助手   F9",self.open_agent,True)
        self.agent_btn.setToolTip("在独立窗口中打开智能助手")
        w.QShortcut(g.QKeySequence("F9"),self,activated=self.open_agent).setAutoRepeat(False)
        row(base,label("整机对弈","title"),self.agent_btn,None,self.cam_list,self.cam_btn,
            self.com,self.com_btn,self.refresh,self.stop)
        body = w.QHBoxLayout()
        base.addLayout(body,1)
        left,right = w.QVBoxLayout(),w.QVBoxLayout()
        body.addLayout(left,3)
        body.addLayout(right,2)
        live = panel(left,1)
        self.camera_info = label("未连接")
        row(live,label("实物棋盘","head"),None,self.camera_info)
        self.raw = Canvas()
        live.addWidget(self.raw,1)
        live.addWidget(label("角标方向    1 下   ·   3 左   ·   9 上   ·   7 右       金框为本轮黑棋目标"))
        status = panel(left)
        self.arm_info = label("未连接")
        self.home = button("写入 HOME",self.initialize)
        row(status,label("机械臂","head"),self.arm_info,None,self.home)
        self.trace = w.QPlainTextEdit()
        self.trace.setReadOnly(True)
        self.trace.setMaximumBlockCount(300)
        self.tabs=w.QTabWidget()
        self.agent=AgentPanel(self)
        host=w.QWidget()
        self.agent_slot=w.QVBoxLayout(host)
        self.agent_slot.setContentsMargins(0,0,0,0)
        self.agent_slot.addWidget(self.agent)
        self.agent_placeholder=button("智能助手已展开   ·   查看独立窗口",self.open_agent)
        self.agent_slot.addWidget(self.agent_placeholder,0,q.Qt.AlignCenter)
        self.agent_placeholder.hide()
        self.tabs.addTab(host,"智能助手")
        self.tabs.addTab(self.trace,"串口日志")
        self.tabs.setFixedHeight(225)
        self.tabs.currentChanged.connect(lambda _:self.agent.discard()
                                         if self.agent_window is None or not self.agent_window.isVisible() else None)
        status.addWidget(self.tabs)
        board = panel(right,1)
        self.board_status = label("待准备")
        row(board,label("透视校正","head"),None,self.board_status)
        self.square = Canvas(True)
        board.addWidget(self.square,1)
        self.history = label("")
        self.history.setAlignment(q.Qt.AlignCenter)
        board.addWidget(self.history)
        play = panel(right)
        self.phase_text = label("","title")
        self.hint = w.QLabel()
        self.hint.setWordWrap(True)
        self.hint.setMinimumHeight(62)
        self.progress = w.QProgressBar()
        self.progress.setFixedHeight(7)
        self.progress.setTextVisible(False)
        self.progress.setStyleSheet("QProgressBar{border:none;background:#e8eff2;}QProgressBar::chunk{background:#e59b17;}")
        for item in (self.phase_text,self.progress,self.hint):
            play.addWidget(item)
        self.speed_hint = label("")
        row(play,label("整局固定 3 倍","head"),None,self.speed_hint)
        self.new = button("准备 / 新局",self.prepare)
        self.resume = button("恢复",self.recover)
        self.pause = button("暂停自动运行",self.cancel)
        self.pause.setObjectName("pause")
        row(play,self.new,self.resume,self.pause)
        self.start = button("开始对弈  ·  授权黑棋先行",self.start_game,True)
        self.start.setMinimumHeight(35)
        self.start_key=w.QShortcut(g.QKeySequence("F6"),self,activated=self.start_game)
        self.start_key.setAutoRepeat(False)
        play.addWidget(self.start)
        base.addWidget(label("先补黑，再下白并立即撤手   ·   只识别九格，不检测手和取棋点。停止指令不能代替切断动力。"))
        self.discover()
        self.log("仅连接不会使能。支撑机械臂并断开动力后再打开串口。")
        self.render()
        self.timer = q.QTimer(self)
        self.timer.setTimerType(q.Qt.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.timer.start(20)
        self.video = q.QTimer(self)
        self.video.timeout.connect(self.poll)
        self.video.start(65)

    def open_agent(self):
        if self.agent_window is None:
            self.agent_window=AgentWindow(self)
        self.agent_window.present()

    def log(self,text):
        self.trace.appendPlainText(datetime.now().strftime("%H:%M:%S  ")+text)
        if hasattr(self,"tabs"):
            self.tabs.setTabToolTip(1,text)
            if any(word in text for word in ("锁定","失败","未发现","超时","异常","不符")):
                self.tabs.tabBar().setTabTextColor(1,g.QColor("#b32831"))

    def ask(self,text):
        return w.QMessageBox.question(self,"现场确认",text,w.QMessageBox.Yes|w.QMessageBox.No,
                                      w.QMessageBox.No)==w.QMessageBox.Yes

    def discover(self):
        if not self.camera:
            self.cam_list.clear()
            try:
                for dev in devices():
                    self.cam_list.addItem(f"{dev.index}  {dev.name}",dev)
                    if dev.name=="HD 720P Webcam":
                        self.cam_list.setCurrentIndex(self.cam_list.count()-1)
            except Exception as exc:
                self.log(str(exc))
        if not self.robot.arm:
            self.com.clear()
            self.com.addItems(ports())
            self.com.setCurrentText("COM3")
            if not self.com.count():
                self.log("未发现 USB 串口。接入 UNO 后点刷新。")

    def toggle_camera(self):
        if self.robot.phase in BUSY:
            return
        if self.camera:
            self.camera_off("已断开相机")
            return
        dev = self.cam_list.currentData()
        if not dev or self.retiring:
            return
        self.camera = Camera(dev)
        self.seq, self.size_px = 0,None
        self.opened = monotonic()
        self.camera_info.setText("连接中…")
        self.camera.start()
        self.render()

    def camera_off(self,reason):
        if self.camera:
            self.camera.stop()
            self.retiring,self.camera = self.camera,None
        self.robot.camera_failed(reason)
        self.raw.display(None)
        self.square.display(None)
        self.camera_info.setText("相机已断开")
        self.board_status.setText("无画面")
        self.log(reason)
        self.render()

    def poll(self):
        if self.retiring and not self.retiring.is_alive():
            self.retiring = None
        cam = self.camera
        if not cam:
            return
        data = cam.latest
        if cam.error or (not data and monotonic()-self.opened>12):
            self.camera_off(cam.error or "连接超时，请关闭占用镜头的软件")
            return
        if not data:
            return
        seq,stamp,image = data
        if monotonic()-stamp>1:
            self.camera_off("相机画面过期")
            return
        if seq==self.seq:
            return
        self.seq = seq
        r = self.robot
        try:
            size = image.shape[1::-1]
            if self.size_px is None:
                pts,p = load_profile(self.profile,cam.device.source,size)
                r.scanner = BoardScanner(pts,size,p,auto=True)
                self.size_px = size
                self.camera_info.setText(f"{cam.device.name}   {size[0]} × {size[1]}")
            if self.size_px!=size:
                raise ValueError("相机分辨率改变")
            out = r.frame(image,seq,stamp)
            self.result = out
            proposal=self.agent.pending[0] if self.agent.valid() else None
            self.raw.highlight = self.square.highlight = r.match.target or r.requested or proposal
            self.raw.display(image,r.scanner.points)
            self.square.display(out.warped,margin=r.scanner.params["margin"])
            self.board_status.setText("".join("·黑白"[v] for v in out.board) if out.status=="OK"
                                      else out.reason[:21])
            self.board_status.setToolTip(out.reason)
        except (ValueError,TypeError,KeyError,OSError,cv.error) as exc:
            self.camera_off("读盘失败 · "+str(exc)+"。请核对相机和视觉配置。")
        self.render()

    def toggle_serial(self):
        r = self.robot
        if r.phase in BUSY:
            return
        if r.arm:
            if r.phase in ("等待","等白棋","待指定"):
                r.cancel()
            if self.ask("断开不保证关闭输出。已支撑机械臂、断开动力并确认停稳？"):
                r.detach()
        elif self.com.currentText() and self.ask("打开串口可能复位 UNO。已支撑机械臂并断开舵机和电磁铁动力？"):
            try:
                r.connect(SerialLink(self.com.currentText()))
            except OSError as exc:
                self.log("串口连接失败 · "+str(exc))
        self.render()

    def attempt(self, action):
        try:
            action()
        except (ValueError,OSError) as exc:
            self.log(str(exc))
            self.tabs.setCurrentWidget(self.trace)
        self.render()

    def initialize(self):
        if self.ask("已断开动力、可靠支撑并将四轴对齐定稿 HOME 标记？\n"
                    "仅写入保持值，无测角或慢启动，未对齐可能突跳。请确认使用已验收的九格路线。"):
            self.attempt(self.robot.home)

    def prepare(self):
        r = self.robot
        if not self.new.isEnabled() or r.phase in BUSY:
            return
        if self.ask("将清除当前棋局。确认动力已接通，实物稳定在 HOME，磁铁关闭，九格清空，"
                    "支架与棋盘未移动，沿用原九格点位？\n准备只验空，不会取棋。验空后请核对格号，整局使用 3 倍档。"):
            self.attempt(r.new)

    def start_game(self):
        if (self.start.isEnabled() and not self.agent.pending and not self.isMinimized()
                and not w.QApplication.activeModalWidget()):
            self.attempt(self.robot.press)

    def recover(self):
        r = self.robot
        extra = ("请先将实物纠正为 "+str(list(r.match.expected))+"。只重拍，不重抓。"
                 if r.match.expected else "若已有合法白棋，请先补黑并撤手。恢复后棋盘稳定即自动取棋。")
        if self.ask("请确认已通电、机械臂停稳在 HOME、磁铁关闭且人员已撤离。\n"+extra):
            self.attempt(r.recover)

    def cancel(self):
        self.robot.cancel()
        self.render()

    def stop_run(self):
        if self.robot.arm:
            self.robot.stop()
            self.render()

    def tick(self):
        self.robot.tick()
        self.render()

    def render(self):
        r = self.robot
        s, m, phase = r.arm,r.match,r.phase
        busy = phase in BUSY
        cam = self.camera is not None
        self.cam_list.setEnabled(not cam)
        self.cam_btn.setText("断开相机" if cam else "连接相机")
        self.cam_btn.setEnabled(not busy and not self.retiring and self.cam_list.count()>0)
        self.com.setEnabled(not s)
        self.com_btn.setText("断开串口" if s else "连接串口")
        self.com_btn.setEnabled(not busy and self.com.count()>0 and not (s and s.pending))
        self.refresh.setEnabled(not busy and (not s or not cam))
        self.home.setEnabled(bool(s and s.can_home and s.version==GAME_FIRMWARE and not busy))
        ready = bool(r.at_home and r.scanner)
        self.speed_hint.setText("横移 1.5 倍 · 升降原速" if s and s.version==GAME_FIRMWARE else "需连接 CAL4 9")
        self.start.setText(f"开始对弈 F6  ·  3 倍  ·  {r.mode}")
        self.new.setEnabled(ready and phase in ("待准备","暂停","结束","等待"))
        self.resume.setEnabled(ready and phase=="暂停" and m.phase!="done")
        self.pause.setEnabled(phase in SCANS+("等待","等白棋","待指定"))
        self.start.setEnabled(r.can_start and not self.agent.pending)
        self.stop.setEnabled(bool(s and s.state!="已锁定"))
        self.arm_info.setText("未连接" if not s else (s.version or "")+" · "+
                              ("HOME 指令已确认" if r.at_home else s.state if not s.cycle else s.cycle.stage))
        self.history.setText("   ".join(("黑" if i%2==0 else "白")+str(c)
                                         for i,c in enumerate(m.moves)) or "已确认棋谱将在这里显示")
        title,tip = phase,""
        progress = 0
        if s and s.state=="已锁定":
            title,tip = "控制器已锁定","位置或磁铁状态未知。检查现场，断动力并支撑，复位后重连。"
        elif phase=="暂停":
            title = "已暂停"+(f"  ·  黑 {m.target} 待复核" if m.target else "")
            tip = r.message+("。纠正后恢复，只重拍。" if m.target else "。检查后点恢复。")
        elif phase=="结束":
            title,tip = "本局结束  ·  "+m.result,"本局已锁定。清空九格后点「准备 / 新局」。"
        elif phase=="待准备":
            if not r.scanner:
                tip = "关闭其他相机窗口，连接已标定的外接摄像头。"
            elif not s:
                tip = "支撑机械臂，断开舵机和电磁铁动力后连接串口。"
            elif not s.version:
                tip = "等待 UNO 握手。"
            elif s.version!=GAME_FIRMWARE:
                tip = "整机固定 3 倍，需要 CAL4 9 固件。"
            elif r.at_home:
                tip = "核对支撑与关节标记后接通动力，确认 HOME 稳定、九格清空，再点「准备 / 新局」。"
            else:
                tip = "保持断动力，支撑并对齐 HOME 后点击「写入 HOME」，等指令确认。"
        elif phase=="等待":
            title="空盘已确认"
            tip="PICK 放一黑并撤手。按 F6 以当前模式开局，或直接报格号后按 F8，也可在 F9 棋盘点格开局。"
        elif phase=="待指定":
            title,tip="待指定黑棋落点","PICK 补黑并撤手。在智能助手报格号后按 F8，或单击 F9 棋盘空格直接复核。"
        elif phase=="等白棋":
            title,tip = "先补黑，再下白","先在 PICK 放好一颗黑棋，再放白棋并立即撤手。棋局稳定即自动取棋。"
            if r.candidate is not None:
                progress = min(100,round(100*(r.last_clear-r.first_clear)/WHITE_STABLE))
                title,tip = "正在核对变化","请远离工作区。若新增一枚合法白棋，核对通过立即取棋。"
            elif self.result.status!="OK":
                title,tip = "等待画面清晰","遮挡时不会启动。保持先补黑再下白的顺序，画面恢复后自动重读。"
            if r.mode=="指定落子":
                title,tip="轮到你下白棋","请下一枚白棋并撤手。识别通过后等待你指定下一枚黑棋。"
        elif phase=="取放" and s and s.cycle:
            run = s.cycle
            progress = round(100*run.index/len(run.steps))
            title,tip = f"黑棋 → {m.target} 号格",f"{run.index}/9  {run.stage} · 空手 {run.speed//100} 倍。请勿伸手，等提示再补黑。"
        elif phase in SCANS:
            title = phase+"  ·  正在读取九格"
            tip = "请勿提前放白棋。短时遮挡会自动重读，整盘确认后再补黑。" if phase!="盘前" else "请远离工作区，核空通过即开始取棋。"
            if phase=="指定复核":
                tip=f"正在核对黑棋 {r.requested} 号格，整盘一致后自动运动，请远离工作区。"
            elif phase=="盘前" and r.mode=="指定落子":
                tip="核空后等待指定格号。"
        color = "#b53223" if busy or phase=="暂停" or (phase=="等白棋" and r.candidate is not None) or (s and s.state=="已锁定") else "#006c61"
        if self.phase_text.styleSheet()!="color:"+color:
            self.phase_text.setStyleSheet("color:"+color)
        self.phase_text.setText(title)
        self.hint.setText(tip)
        self.progress.setValue(progress)

    def changeEvent(self,event):
        super().changeEvent(event)
        if event.type()==q.QEvent.WindowStateChange and self.isMinimized() and hasattr(self,"robot"):
            self.robot.cancel()

    def closeEvent(self,event):
        r = self.robot
        if r.phase=="取放" or (r.arm and r.arm.pending):
            self.log("指令执行中，暂不关闭。需要停止请按 Esc。")
            event.ignore()
            return
        r.cancel()
        if r.arm:
            if not self.ask("关闭窗口不会切断动力。确认已支撑机械臂并断动力？"):
                event.ignore()
                return
            r.detach()
        for cam in (self.camera,self.retiring):
            if cam:
                cam.stop()
                cam.join(1.5)
        if self.agent_window is not None and self.agent_window.isVisible():
            self.agent_window.close()
        event.accept()


if __name__=="__main__":
    w.QApplication.setAttribute(q.Qt.AA_EnableHighDpiScaling)
    app = w.QApplication(sys.argv)
    desk = RobotDesk()
    desk.show()
    if "--agent" in sys.argv:
        desk.open_agent()
    sys.exit(app.exec_())
