import sys
import time
from copy import deepcopy
from functools import partial

from PyQt5 import QtWidgets as w
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QKeySequence

from .controller import Controller
from .motion import (CONFIG, change_pose, label, pose_at, proof, read_config,
                     route, save_config, validate)
from .serial_link import SerialLink, ports
from .settings import Settings
from .simulator import Simulator, fixture
from .vision_launch import open_vision


STYLE = """
QWidget {color:#172e3b; font: 10pt 'Microsoft YaHei UI';}
QWidget#root {background:#eff3f6;}
QFrame#card {background:white;border:1px solid #d9e2e8;border-radius:10px;}
QLabel#title {font-size:16pt;font-weight:bold;}
QLabel#heading {font-size:11pt;font-weight:bold;}
QLabel#muted {color:#506779;font-size:9pt;}
QLabel#status {font-weight:bold;color:#086658;}
QPushButton,QComboBox,QSpinBox,QLineEdit {background:#fff;border:1px solid #c8d5de;
 border-radius:5px;padding:5px 9px;min-height:20px;}
QPushButton:hover {background:#edf7f7;border-color:#23867c;}
QPushButton:pressed,QPushButton:checked {background:#d7efeb;color:#075b51;border:1px solid #228578;}
QPushButton#primary {background:#096d64;color:white;font-weight:bold;border:1px solid #096d64;}
QPushButton#primary:hover {background:#07574f;}
QPushButton#stop {background:#b33336;color:white;font-weight:bold;border:1px solid #b33336;}
QPushButton#stop:hover {background:#942124;}
QPushButton:disabled,QPushButton#primary:disabled,QSpinBox:disabled {background:#f0f3f5;color:#8797a3;border-color:#dee6eb;}
QPushButton#cell {font: bold 11pt 'Microsoft YaHei UI';}
QPushButton#nav {font-weight:bold;padding:6px 20px;}
QSlider::groove:horizontal {height:5px;border-radius:2px;background:#dce5ea;}
QSlider::sub-page:horizontal {background:#148376;border-radius:2px;}
QSlider::handle:horizontal {background:#10786e;width:14px;margin:-5px 0;border-radius:7px;}
QPlainTextEdit {background:#182d39;color:#e1f1f4;border:0;border-radius:7px;padding:7px;
 font:10pt 'Consolas','Microsoft YaHei UI';}
"""


def row(layout, *widgets):
    line = w.QHBoxLayout()
    line.setSpacing(8)
    for item in widgets:
        if item is None:
            line.addStretch()
        else:
            line.addWidget(item)
    layout.addLayout(line)
    return line


def caption(title, style="muted"):
    value = w.QLabel(title)
    value.setObjectName(style)
    return value


def card():
    box = w.QFrame()
    box.setObjectName("card")
    layout = w.QVBoxLayout(box)
    layout.setContentsMargins(16, 13, 16, 13)
    layout.setSpacing(9)
    return box, layout


class Desk(w.QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("root")
        self.setWindowTitle("三子棋机器人  |  四轴调试台")
        self.setStyleSheet(STYLE)
        self.resize(1090, 798)
        self.ctrl = self.link = None
        self.hello_at = None
        self.mode = "hardware"
        self.target = "HOME"
        self.editing = False
        self.pending_proof = None
        self.last_view = None
        self.cfg = read_config(CONFIG / "arm.json", "hardware")
        self.saved = deepcopy(self.cfg)
        layout = w.QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)
        self.nav = [self.button(text, partial(self.page, i), "nav")
                    for i, text in enumerate(("点位控制", "点位编辑 · 示教"))]
        for button in self.nav:
            button.setCheckable(True)
        self.nav[0].setChecked(True)
        self.stop_button = self.button("■  停止   Esc", self.stop, "stop")
        self.stop_button.setMinimumWidth(145)
        vision_btn = self.button("视觉调试", partial(open_vision, self), "nav")
        row(layout, caption("四轴调试台", "title"), None, *self.nav, vision_btn, None, self.stop_button)
        w.QShortcut(QKeySequence("Escape"), self, self.stop)

        status_bar = w.QHBoxLayout()
        layout.addLayout(status_bar)
        self.port = w.QComboBox()
        self.port.setMinimumWidth(146)
        self.port.addItem("选择设备", "")
        self.port.addItem("模拟控制器", "sim")
        self.port.currentIndexChanged.connect(self.choose_device)
        self.refresh = self.button("查找串口", self.scan)
        self.connect_btn = self.button("连接", self.connect_port)
        self.enable = self.button("确认使能", self.arm, "primary")
        self.setup_btn = self.button("设备参数", self.settings)
        self.state_label = caption("", "status")
        self.mode_label = caption("")
        for widget in (self.port, self.refresh, self.connect_btn, self.enable, self.setup_btn,
                       self.state_label):
            status_bar.addWidget(widget)
        status_bar.addStretch()
        status_bar.addWidget(self.mode_label)
        self.build_panel(layout)

        row(layout, caption("通信与运行日志", "heading"), None,
            self.button("清空日志", lambda: self.console.clear()))
        self.console = w.QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setMaximumBlockCount(600)
        self.console.setMinimumHeight(76)
        layout.addWidget(self.console, 1)
        self.load_target()
        self.render()
        self.log("未连接。离线体验请选择模拟控制器。真机先填写设备参数，再查找串口。")
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(20)

    def button(self, title, fn, style=""):
        b = w.QPushButton(title)
        b.setObjectName(style)
        b.clicked.connect(lambda checked=False: self.guard(fn))
        return b

    def guard(self, fn):
        try:
            fn()
        except (ValueError, OSError, RuntimeError) as exc:
            self.log("未执行 · " + str(exc))
            w.QMessageBox.warning(self, "请检查", str(exc))
        self.render()

    def build_panel(self, layout):
        center = w.QHBoxLayout()
        layout.addLayout(center, 4)
        left, controls = card()
        right, board = card()
        center.addWidget(left, 6)
        center.addWidget(right, 5)
        self.left_title = caption("四轴指令位置", "heading")
        self.location = caption("", "status")
        row(controls, self.left_title, None, self.location)
        self.axes = []
        for i in range(len(self.cfg["limits"])):
            slide = w.QSlider(Qt.Horizontal)
            slide.setMinimumWidth(130)
            spin = w.QSpinBox()
            spin.setButtonSymbols(w.QAbstractSpinBox.NoButtons)
            spin.setMinimumWidth(72)
            spin.setKeyboardTracking(False)
            slide.valueChanged.connect(spin.setValue)
            spin.valueChanged.connect(slide.setValue)
            minus = self.button("−", partial(spin.stepBy, -1))
            plus = self.button("+", partial(spin.stepBy, 1))
            for b in (minus, plus):
                b.setFixedWidth(36)
            self.axes.append((slide, spin, minus, plus))
            row(controls, caption("CH" + str(i), "heading"), slide, minus, spin, plus, caption("µs"))
        self.read_current = self.button("读入指令位置", self.current_values)
        self.jog = self.button("执行微调", self.jog_step, "primary")
        self.save_btn = self.button("保存到所选点", self.save_point)
        self.hint = caption("")
        controls.addWidget(self.hint)
        row(controls, self.read_current, self.jog, self.save_btn)
        self.path_title = caption("取放路线", "heading")
        self.path_view = caption("")
        self.path_view.setWordWrap(True)
        controls.addWidget(self.path_title)
        controls.addWidget(self.path_view)
        self.speed = w.QSlider(Qt.Horizontal)
        self.speed.setRange(20, 500)
        self.speed.setValue(100)
        self.rate = caption("100 µs/s", "heading")
        self.speed.valueChanged.connect(lambda v: self.rate.setText(str(v) + " µs/s"))
        controls.addStretch()
        row(controls, caption("峰值速度", "heading"), self.speed, self.rate)
        self.magnet_state = caption("", "status")
        self.mag_on = self.button("吸合", lambda: self.ctrl.mag(True))
        self.mag_off = self.button("释放", lambda: self.ctrl.mag(False))
        row(controls, caption("电磁铁", "heading"), self.magnet_state, None, self.mag_on, self.mag_off)

        self.board_title = caption("", "heading")
        self.height = w.QComboBox()
        self.height.addItems(["高位", "低位"])
        self.height.currentIndexChanged.connect(self.height_changed)
        row(board, self.board_title, None, self.height)
        grid = w.QGridLayout()
        grid.setSpacing(7)
        board.addLayout(grid, 1)
        self.points = {}
        for i in range(1, 10):
            b = self.button(str(i), partial(self.select, str(i)), "cell")
            b.setMinimumHeight(49)
            b.setSizePolicy(w.QSizePolicy.Expanding, w.QSizePolicy.Expanding)
            b.setCheckable(True)
            grid.addWidget(b, (i-1)//3, (i-1)%3)
            self.points[str(i)] = b
        for key in ("PICK", "SAFE", "HOME"):
            b = self.button(key, partial(self.select, key))
            b.setCheckable(True)
            self.points[key] = b
        row(board, self.points["PICK"], self.points["SAFE"], self.points["HOME"])
        self.detail = caption("")
        self.detail.setWordWrap(True)
        self.detail.setMinimumHeight(40)
        board.addWidget(self.detail)
        self.auto = self.button("自动取放棋", self.auto_place, "primary")
        self.cell = w.QComboBox()
        self.cell.addItems([f"落到 {i} 号格" for i in range(1,10)])
        self.cell.currentIndexChanged.connect(lambda _: self.render())
        self.auto_label = caption("完整流程", "heading")
        row(board, self.auto_label, self.cell, self.auto)
        self.reload = self.button("加载点位", self.load_target)
        self.trial = self.button("试走下一段", self.try_edge)
        self.verify = self.button("确认此段通过", self.verify_edge, "primary")
        row(board, self.reload, self.trial, self.verify)

    def log(self, msg):
        self.console.appendPlainText(time.strftime("%H:%M:%S  ") + msg)

    def ask(self, title, msg):
        return w.QMessageBox.question(self, title, msg, w.QMessageBox.Yes | w.QMessageBox.No,
                                      w.QMessageBox.No) == w.QMessageBox.Yes

    @property
    def path(self):
        return CONFIG / ("arm.json" if self.mode == "hardware" else "simulation.json")

    def choose_device(self):
        if self.ctrl:
            return
        mode = "sim" if self.port.currentData() == "sim" else "hardware"
        if mode == self.mode:
            return
        try:
            if mode == "sim" and not (CONFIG / "simulation.json").exists():
                cfg = fixture()
            else:
                cfg = read_config(CONFIG / ("simulation.json" if mode == "sim" else "arm.json"), mode)
        except (OSError, ValueError) as exc:
            self.port.blockSignals(True)
            self.port.setCurrentIndex(0 if self.mode == "hardware" else 1)
            self.port.blockSignals(False)
            self.log("切换失败 · " + str(exc))
            return
        self.mode, self.cfg = mode, cfg
        self.saved = deepcopy(cfg) if self.path.exists() else None
        self.pending_proof = None
        self.target = "HOME"
        self.load_target()
        self.log("已加载 " + self.path.name)
        self.render()

    def scan(self):
        self.port.setCurrentIndex(0)
        while self.port.count() > 2:
            self.port.removeItem(2)
        for name in ports():
            self.port.addItem(name, name)
        self.log(f"发现 {self.port.count()-2} 个串口，请手动选择")

    def settings(self):
        dialog = Settings(self, self.cfg)
        if dialog.exec_():
            self.commit(dialog.result_cfg)
            self.load_target()

    def commit(self, cfg):
        previous = read_config(self.path, self.mode) if self.path.exists() else None
        if previous != self.saved:
            raise ValueError("另一窗口修改了配置，请先断开并重新打开调试台")
        save_config(self.path, cfg)
        self.saved = deepcopy(cfg)
        self.cfg = cfg
        if self.ctrl:
            self.ctrl.cfg = cfg
        self.log("已保存 " + self.path.name + "  " + cfg["updated"])

    def connect_port(self):
        if self.ctrl:
            if self.mode == "hardware" and self.ctrl.state not in ("连接中", "待使能"):
                if not self.ask("断开串口", "断开不会切断动力，磁铁可能保持吸合。已妥善支撑并处理持棋状态？"):
                    return
            self.disconnect()
            return
        name = self.port.currentData()
        if not name:
            raise ValueError("请先选择模拟控制器或实际串口")
        self.link = Simulator() if self.mode == "sim" else SerialLink(name)
        self.ctrl = Controller(self.cfg, self.link.write, self.log)
        self.hello_at = time.monotonic() + (0 if self.mode == "sim" else 2.2)
        self.log("打开 " + name + "，等待握手")

    def disconnect(self):
        if self.ctrl:
            self.ctrl.stop()
        if isinstance(self.link, SerialLink):
            self.link.close()
        self.ctrl = self.link = self.hello_at = self.pending_proof = None
        self.log("已断开")
        self.load_target()

    def arm(self):
        if self.ctrl.state == "已停止":
            if self.ask("恢复示教", "请确认实物与停止时的指令姿态一致，持棋状态正常。恢复后需小步到达已存点位。"):
                self.ctrl.resume()
            return
        validate(self.cfg, self.mode)
        if self.mode == "hardware":
            cfg = self.cfg
            msg = ("使能会立即输出 CH0～CH3 的 HOME 脉宽，CH4 停用，磁铁关闭。\n"
                   + str(cfg["poses"]["HOME"]) + " µs\n"
                   + f"磁铁 D{cfg['mag_pin']}，" + ("高" if cfg["active_high"] else "低") + "电平吸合。\n"
                   + "已核对通道、实际姿态与 HOME 一致、支撑可靠且工作区无人？")
            if not self.ask("首次输出确认", msg):
                return
        self.ctrl.arm()

    def stop(self):
        self.pending_proof = None
        if self.ctrl:
            self.ctrl.stop()
            self.render()

    def tick(self):
        c = self.ctrl
        if not c:
            return
        if self.hello_at is not None and time.monotonic() >= self.hello_at:
            self.hello_at = None
            c.send("HELLO")
        try:
            if c.state != "故障":
                for line in self.link.read():
                    c.feed(line)
                c.poll()
        except (OSError, UnicodeError, RuntimeError) as exc:
            c.fault(str(exc))
        if c.result:
            self.pending_proof, c.result = c.result, None
            self.log("试走结束。观察实物，确认无碰撞、无干涉后再记录通过。")
        if c.state != "已使能":
            self.pending_proof = None
        view = (c.state, c.point, c.busy, c.magnet, c.counter, self.pending_proof)
        if view != self.last_view:
            self.last_view = view
            self.render()

    def page(self, index):
        self.editing = bool(index)
        self.load_target()
        self.render()

    def height_changed(self):
        if "_" in self.target:
            self.target = self.target.split("_")[0] + self.suffix()
            self.load_target()
        self.render()

    def suffix(self):
        return "_L" if self.height.currentIndex() else "_H"

    def select(self, key):
        self.target = key if key in ("HOME", "SAFE") else key + self.suffix()
        if key.isdigit():
            self.cell.setCurrentIndex(int(key)-1)
        self.load_target()
        self.render()
        if not self.editing:
            self.pending_proof = None
            self.ctrl.goto(self.target, self.speed.value())

    def values(self, pose):
        for i, (slide, spin, _, _) in enumerate(self.axes):
            low, high = self.cfg["limits"][i]
            for widget in (spin, slide):
                reference = pose[i] if pose else 0
                widget.setRange(low or reference, high or reference)
            spin.setSpecialValueText("—" if not pose else "")
            spin.setValue(pose[i] if pose else (low or 0))
            slide.setValue(spin.value())

    def load_target(self):
        pose = self.cfg["poses"][self.target]
        if pose is None and self.ctrl:
            pose = self.ctrl.position
        self.values(pose or self.cfg["poses"]["HOME"])

    def current_values(self):
        self.ctrl.ready()
        self.values(self.ctrl.position)

    def inputs(self):
        return [spin.value() for _, spin, _, _ in self.axes]

    def jog_step(self):
        self.pending_proof = None
        self.ctrl.jog(self.target, self.inputs(), self.speed.value())

    def save_point(self):
        c = self.ctrl
        c.ready()
        values = self.inputs()
        if values != c.position:
            raise ValueError("请先执行微调并核对实际姿态，或读入指令位置")
        name = self.target
        if not self.ask("保存点位", f"确认实际姿态对应 {label(name)}？\n{values} µs\n修改将使相邻路径需要重新验证。"):
            return
        c.ready()
        cfg = deepcopy(self.cfg)
        change_pose(cfg, name, values)
        self.commit(cfg)
        self.pending_proof = None
        c.point = name

    def try_edge(self):
        c = self.ctrl
        c.ready()
        steps = route(c.point, self.target)
        if not steps:
            raise ValueError("已在此点，请选择另一点")
        nxt = steps[0]
        values = pose_at(self.cfg, nxt)
        speed = self.speed.value()
        if self.ask("单段试走", f"{label(c.point)} → {label(nxt)}\n{values} µs，峰值 {speed} µs/s\n"
                    "此段需要现场验证。已检查沿途空间、支撑和断动力手段？"):
            self.pending_proof = None
            c.try_edge(self.target, speed)

    def verify_edge(self):
        if not self.pending_proof:
            return
        self.ctrl.ready()
        a, b, speed = self.pending_proof
        cfg = deepcopy(self.cfg)
        cfg["verified"][a+">"+b] = proof(cfg, a, b, speed)
        self.commit(cfg)
        self.pending_proof = None
        self.log("已确认单向路径 " + label(a) + " → " + label(b))

    def auto_place(self):
        cell = self.cell.currentIndex()+1
        if self.ask("自动取放", f"确认取棋点有一枚棋子，{cell} 号格为空，手已离开工作区？"):
            self.pending_proof = None
            self.ctrl.place(cell, self.speed.value())

    def render(self):
        c = self.ctrl
        free = bool(c and c.state == "已使能" and not c.busy)
        idle = not c or not c.busy
        edit = self.editing
        self.nav[0].setChecked(not edit)
        self.nav[1].setChecked(edit)
        self.port.setEnabled(not c)
        self.refresh.setEnabled(not c)
        self.setup_btn.setEnabled(not c)
        self.connect_btn.setText("断开" if c else "连接")
        self.connect_btn.setEnabled(idle)
        self.enable.setText("恢复示教" if c and c.state == "已停止" else "确认使能")
        self.enable.setEnabled(bool(c and idle and c.state in ("待使能", "已停止")))
        self.state_label.setText((c.state + (" · 执行中" if c.busy else "")) if c else "未连接")
        self.mode_label.setText(("模拟数据" if self.mode == "sim" else "实机配置") +
                                f"   /   已验证 {len(self.cfg['verified'])} / 42 段")
        self.left_title.setText("编辑四轴脉宽" if edit else "四轴指令位置")
        self.location.setText(label(c.point) if c and c.position else "尚未输出")
        self.hint.setText("每轴单次微调 ≤ 30 µs，滑动后按执行才运动。" if edit else
                          "显示最后完成的指令值。切换到示教页可微调。")
        self.path_title.setVisible(not edit)
        self.path_view.setVisible(not edit)
        cell = self.cell.currentIndex()+1
        self.path_view.setText(f"待机 → 安全过渡 → 取棋点高位 → 下降吸棋 → 抬升\n"
                               f"安全过渡 → {cell} 号格高位 → 下降放棋 → 抬升 → 安全过渡 → 待机")
        self.magnet_state.setText("未知" if not c or c.magnet is None else ("吸合" if c.magnet else "关闭"))
        self.mag_on.setEnabled(free and not c.magnet)
        self.mag_off.setEnabled(bool(c and idle and c.magnet and c.state in ("已使能", "已停止")))
        self.speed.setEnabled(idle)
        if not edit:
            self.values(c.position if c else None)
        for widgets in self.axes:
            for widget in widgets:
                widget.setEnabled(edit and free)
        for widget in (self.read_current, self.jog, self.save_btn, self.reload, self.trial, self.verify):
            widget.setVisible(edit)
            widget.setEnabled(free)
        self.reload.setEnabled(idle)
        self.verify.setEnabled(free and bool(self.pending_proof))
        self.trial.setEnabled(free and c.point is not None)
        for widget in (self.auto, self.cell, self.auto_label):
            widget.setVisible(not edit)
        self.auto.setEnabled(free and not c.magnet and c.point is not None)
        self.board_title.setText("选择要编辑的点位" if edit else "点击点位执行已验证路径")
        self.height.setEnabled(idle)
        for key, button in self.points.items():
            name = key if key in ("HOME", "SAFE") else key + self.suffix()
            saved = self.cfg["poses"][name] is not None
            button.setChecked(name == self.target)
            button.setEnabled(idle and (edit or (free and saved and c.point is not None)))
            if key.isdigit():
                button.setText(key + ("  已存" if saved else "  待教"))
            else:
                button.setText({"HOME":"待机", "SAFE":"安全过渡", "PICK":"取棋点"}[key] + ("" if saved else " · 待教"))
        detail = label(self.target)
        if edit and self.pending_proof:
            a, b, speed = self.pending_proof
            detail = f"待确认  {label(a)} → {label(b)}   {speed} µs/s"
        elif edit and c and c.point and c.point != self.target:
            nxt = route(c.point, self.target)[0]
            record = self.cfg["verified"].get(c.point + ">" + nxt)
            detail += "   /   下一段至 " + label(nxt) + (f" · 已验 {record['speed']} µs/s" if record else " · 待验证")
        elif edit:
            detail += "   /   " + ("已保存" if self.cfg["poses"][self.target] else "未标定，读入当前位置后微调")
        else:
            detail += "   /   换格时经高位和安全过渡位，低位需明确选择。"
        self.detail.setText(detail)

    def closeEvent(self, event):
        if self.ctrl and self.ctrl.state != "故障" and self.ctrl.busy:
            self.stop()
            event.ignore()
            return
        if self.ctrl:
            self.connect_port()
            if self.ctrl:
                event.ignore()
                return
        event.accept()


def main():
    w.QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    app = w.QApplication(sys.argv)
    app.setStyle("Fusion")
    try:
        window = Desk()
    except (ValueError, OSError) as exc:
        w.QMessageBox.critical(None, "读取配置失败", str(exc) + "\n请检查 config/arm.json 或恢复备份。")
        return 1
    window.show()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
