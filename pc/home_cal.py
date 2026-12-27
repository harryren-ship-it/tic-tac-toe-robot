"""One-shot commissioning for a supported, unloaded CH0..3 arm."""
import json
import sys
from datetime import datetime
from time import monotonic

from PyQt5 import QtCore as q, QtWidgets as w

from .serial_link import SerialLink, ports
from .motion import CONFIG, _write_config, check_pose, read_config, label
from .bench import Cycle, check_site, wire_site, move_time
from .board_teach import BoardPanel
from .vision_launch import open_vision

JOG_LIMITS = ((1000, 2500), (1000, 2700), (500, 2000), (800, 2000))
CH2_PROBE_MIN = 300
DRAFT_LIMITS = JOG_LIMITS[:2] + ((CH2_PROBE_MIN, JOG_LIMITS[2][1]), JOG_LIMITS[3])
TEACH_HOME = (2400, 2130, 520, 945)  # Must match the approved firmware preset.
VERSIONS = tuple(f"CAL4 {i}" for i in range(1, 10))
FAST_FIRMWARE = ("CAL4 8", "CAL4 9")


def home_duration(values):
    return max(1.2, .020 * max(abs(v-h) for v,h in zip(values, TEACH_HOME)))


def at_low(cfg, values):
    return any(k.endswith("_L") and d["us"] == values
               for k,d in cfg.get("cell_drafts", {}).items()) or any(
                   k.endswith("_L") and pose == values for k,pose in cfg["poses"].items())


def probe_step(ch, old, target):
    return ch == 2 and old is not None and target < JOG_LIMITS[2][0] and target < old


def valid_step(ch, old, target, legacy=False, with_probe=False):
    if old is None or type(target) is not int or abs(target-old) not in (5, 10):
        return False
    if not 0 <= ch < len(JOG_LIMITS):
        return False
    if ch == 2 and target < JOG_LIMITS[2][0]:
        return with_probe and target >= CH2_PROBE_MIN and (target > old or old-target == 5)
    low, high = JOG_LIMITS[ch]
    outward = (target > 2000 and target > old) or (target < 1000 and target < old)
    return low <= target <= high and (not legacy or not outward or abs(target-old) == 5)


class Session:
    def __init__(self, link, log, clock=monotonic):
        self.link, self.log, self.clock = link, log, clock
        self.values = [None] * len(JOG_LIMITS)
        self.state = "等待启动"
        self.pending = None
        self.expected = None
        self.low_finished = None
        self.cycle = self.finished = None
        self.approved = {}
        self.passed = {}
        self.magnet = False
        self.high_target = False
        self.serial = 0
        self.next_step = self.next_ping = 0
        self.next_probe = 0
        self.version = None
        self.saw_ready = False
        self.hello_count = 0
        self.deadline = clock() + 2.2

    def lock(self, message):
        moving = self.busy_motion
        if self.cycle:
            message += f" · {self.cycle.cell} 号格 {self.cycle.stage}。停止时会断磁，注意落棋"
            self.magnet = None
        self.cycle = self.finished = None
        self.state = "已锁定"
        self.pending = None
        self.low_finished = None
        if moving:
            self.values[:] = [None] * 4
            self.serial += 1
            try:
                self.send(f"STOP {self.serial}")
            except (RuntimeError, OSError):
                self.log("停止命令发送失败，请立即检查现场并断动力")
            message += "。走位中断，位置未知"
        self.log(message + "。已有输出可能保持，支撑并断动力后再复位。")

    def send(self, line):
        if line != "PING":
            self.log("→ " + line)
        self.link.write(line)

    @property
    def allowed(self):
        return (self.state == "可调试" and self.pending is None and self.cycle is None
                and self.next_step <= self.clock() < self.deadline)

    @property
    def can_home(self):
        return self.allowed and self.version in VERSIONS[1:] and all(v is None for v in self.values)

    @property
    def can_return(self):
        return (self.allowed and self.version in VERSIONS[5:] and None not in self.values
                and self.values != list(TEACH_HOME))

    @property
    def legacy(self):
        return self.version not in VERSIONS[2:]

    @property
    def supports_low(self):
        return self.version in VERSIONS[4:]

    @property
    def recalling(self):
        return self.pending is not None and len(self.pending) == 6

    @property
    def busy_motion(self):
        return self.recalling or self.cycle is not None

    @property
    def supports_cycle(self):
        return self.version in VERSIONS[6:]

    def start_cycle(self, cfg, cell, live, speed=100, *, game_signature=None):
        if not self.allowed or not self.supports_cycle or self.values != list(TEACH_HOME) or self.magnet is not False:
            raise ValueError("验收需要 CAL4 7 及以上，四轴已在 HOME，磁铁关闭")
        if speed == 300 and self.version != "CAL4 9":
            raise ValueError("快档需要 CAL4 9 固件")
        if speed != 100 and self.version not in FAST_FIRMWARE:
            raise ValueError("空手加速需要 CAL4 8 固件")
        run = Cycle(cfg, cell, TEACH_HOME, DRAFT_LIMITS, live, speed)
        if game_signature is not None:
            if not live or game_signature != run.signature:
                raise ValueError("整机点位或档位与本局路线不一致")
        elif live and self.approved.get(cell) != run.signature:
            raise ValueError("请先完成本格空跑并确认路径")
        if not live:
            self.approved.pop(cell, None)
        self.passed.pop(cell, None)
        self.cycle = run
        self.finished = None
        self.beat_deadline = self.clock() + .55
        self.next_ping = 0
        self.advance_cycle()

    def advance_cycle(self):
        run = self.cycle
        if run.index == len(run.steps):
            if self.magnet is not False or self.values != list(TEACH_HOME):
                self.lock("结束状态不符")
                return
            self.cycle, self.finished = None, run
            self.log(f"{run.cell} 号格指令结束，已回 HOME，请目视核对结果。")
            return
        key, target, seconds = run.steps[run.index]
        run.index += 1
        if key in ("ON", "OFF"):
            duty = 100 if key == "ON" else 0
            run.stage = ("吸合 100%" if duty else "释放 0%") if run.live else "空跑 · 不吸磁"
            if run.live:
                self.write_once("CALMAG", duty)
            else:
                self.next_step = self.clock() + seconds
        else:
            run.stage = label(key)
            site = 0 if key == "HOME" else 10 if key.startswith("PICK") else run.cell
            self._move(site, target, seconds, high=key.endswith("_H"),
                       speed=run.step_speed(run.index-1, key))
        self.log(f"{run.cell} 号格 {run.index}/{len(run.steps)} · {run.stage}")

    def recall_low(self, cell, drafts):
        if not self.allowed or not self.supports_low or None in self.values:
            raise ValueError("请使用 CAL4 5 或更新版本，并先确认四路指令")
        if cell == "PICK" and not self.supports_cycle:
            raise ValueError("取棋点重放需要 CAL4 7 及以上")
        if f"{cell}_L" not in drafts:
            raise ValueError("该格还没有低位草稿")
        target = drafts[f"{cell}_L"]["us"]
        check_site(cell, target, DRAFT_LIMITS)
        if self.values == target:
            self.low_finished = cell
            return
        if any(k.endswith("_L") and d["us"] == self.values for k, d in drafts.items()):
            raise ValueError("不能从另一格低位横移，请先手动抬离并核对路径")
        self._move(wire_site(cell), target, move_time(self.values, target))

    def begin_support(self, values):
        if not self.can_home or self.version not in VERSIONS[5:]:
            raise ValueError("支撑位保持需要 CAL4 6 和四路均未启动")
        check_pose({"limits": JOG_LIMITS}, values)
        self.write_once("CALHOLD", *values)

    def return_home(self, cfg):
        if not self.can_return or cfg["poses"]["HOME"] != list(TEACH_HOME):
            raise ValueError("慢速回 HOME 需要 CAL4 6、已确认的四路起点和定稿 HOME")
        if at_low(cfg, self.values):
            raise ValueError("当前在低位，请先手动抬离并核实整段回程净空")
        self._move(0, list(TEACH_HOME), home_duration(self.values))

    def _move(self, cell, target, seconds, high=False, speed=100):
        self.high_target = high
        self.serial += 1
        self.pending = (self.serial, cell, *target)
        now = self.clock()
        self.deadline = now + seconds + 1.5
        self.beat_deadline = now + .55
        self.next_ping = now
        try:
            cmd = ("CALHIGH" if high else "CALLOW") if cell else "CALRETURN"
            args = [self.serial, cell] + self.values + target if cell else [self.serial] + self.values
            if speed != 100:
                args.append(speed)
            self.send(cmd + " " + " ".join(map(str, args)))
        except (RuntimeError, OSError) as exc:
            self.lock(str(exc))

    def can_step(self, ch, target):
        if not self.allowed or not 0 <= ch < len(self.values):
            return False
        old = self.values[ch]
        if not valid_step(ch, old, target, self.legacy, self.version in VERSIONS[3:]):
            return False
        return not probe_step(ch, old, target) or self.clock() >= self.next_probe

    def start_bounds(self, ch):
        return (1000, 2000) if self.legacy else JOG_LIMITS[ch]

    def begin_home(self, values):
        if not self.can_home or values != list(TEACH_HOME):
            raise ValueError("需要新版固件、四路未启动，且配置与定稿 HOME 一致")
        self.write_once("CALHOME", *TEACH_HOME)

    def write_once(self, cmd, *args):
        self.serial += 1
        self.expected = {"CALHOME":"HOMEOK", "CALHOLD":"HOLDOK"}.get(cmd, "CALOK")
        self.pending = (self.serial, *args)
        self.deadline = self.clock() + 1.5
        try:
            self.send(cmd + " " + " ".join(map(str, self.pending)))
        except (RuntimeError, OSError) as exc:
            self.lock(str(exc))

    def change(self, ch, target, first=False, probe_confirmed=False):
        if not self.allowed or not 0 <= ch < len(JOG_LIMITS):
            raise ValueError("请等待握手或上次写入确认")
        old = self.values[ch]
        if first:
            low, high = self.start_bounds(ch)
            if old is not None or type(target) is not int or not low <= target <= high:
                raise ValueError(f"仅未启动的 CH{ch} 可首次输出 {low}～{high} µs")
        elif not self.can_step(ch, target):
            raise ValueError(f"CH{ch} 当前不能这样点动，请检查范围、步长、间隔和固件版本")
        elif probe_step(ch, old, target):
            if not probe_confirmed:
                raise ValueError("CH2 低于 500 µs 的每次下探都需确认")
            self.write_once("CALPROBE", ch, target)
            return
        self.write_once("CALSTART" if first else "CALSTEP", ch, target)

    def feed(self, line):
        if line != "PONG":
            self.log("← " + line)
        if line == "READY 1" and self.state in ("等待启动", "握手中"):
            self.saw_ready = True
            return
        if line in VERSIONS and self.state == "握手中":
            self.version = line
            self.state = "可调试"
            if not self.supports_cycle:
                self.log("取棋点可手动采集，取棋点重放与无视觉验收需 CAL4 7 或更新固件。")
            elif line == "CAL4 7":
                self.log("当前可按原速取放。空手加速需上传 CAL4 8 固件。")
        elif line == self.version and self.hello_count > 1 and not self.serial:
            self.hello_count -= 1  # Delayed duplicate from a handshake retry.
            return
        elif line == "PONG" and self.state == "可调试":
            if self.busy_motion:
                self.beat_deadline = self.clock() + .55
            if self.pending:
                return
        elif self.recalling and line == self._move_reply():
            self.values[:] = self.pending[2:]
            if not self.cycle and self.pending[1]:
                self.low_finished = "PICK" if self.pending[1] == 10 else self.pending[1]
            elif not self.cycle:
                self.log("慢速回 HOME 指令执行完毕，请目视核对实际姿态。")
            self.pending = None
            self.next_step = self.clock() + (self.cycle.settle if self.cycle else .4)
            self.next_probe = self.clock() + 1.1
        elif self.cycle and self.pending and len(self.pending) == 2 and line == "MAGOK %d %d" % self.pending:
            self.magnet = self.pending[1] == 100
            self.pending = None
            self.next_step = self.clock() + (self.cycle.grip if self.magnet else self.cycle.release)
        elif self.pending and len(self.pending) == 5 and line == self.expected + " %d %d %d %d %d" % self.pending:
            self.values[:] = self.pending[1:]
            self.pending = None
            self.next_step = self.clock() + .4
            self.next_probe = self.clock() + 1.1
            name = "支撑位" if self.expected == "HOLDOK" else "HOME"
            self.log(f"{name}保持指令已写入。通电前再次核对关节标记，未对齐不要通电。")
        elif self.pending and len(self.pending) == 3 and line == "CALOK %d %d %d" % self.pending:
            _, ch, us = self.pending
            self.values[ch] = us
            self.pending = None
            self.next_step = self.clock() + .4
            self.next_probe = self.clock() + 1.1
        else:
            hints = {"FAULT I2C": "检查 PCA9685 逻辑供电、地址 0x40 和 SDA/SCL",
                     "FAULT ALREADY_ARMED": "当前已有输出",
                     "READY 1": "控制板意外复位",
                     "CAL5 1": "当前为旧五轴固件，请上传四轴 arm_controller.ino",
                     "ERR 0 ID": "请上传带 HOME 标定功能的新版 arm_controller.ino"}
            self.lock(hints.get(line, "收到异常回复 " + line))
            return
        self.deadline = self.clock() + 2

    def _move_reply(self):
        idx, cell, *target = self.pending
        if cell:
            return ("HIGHOK " if self.high_target else "LOWOK ") + " ".join(map(str, self.pending))
        return "RETURNOK " + " ".join(map(str, [idx] + target))

    def tick(self):
        if self.state == "已锁定":
            return
        try:
            now = self.clock()
            if self.busy_motion and now >= self.beat_deadline:
                self.lock("走位心跳超时")
                return
            if now >= self.deadline and self.state == "可调试":
                self.lock("通信超时")
                return
            for line in self.link.read():
                self.feed(line)
                if self.state == "已锁定":
                    return
            if self.state == "等待启动" and now >= self.deadline:
                self.state = "握手中"
                self.deadline = now + 3
                self.next_hello = now
            if self.state == "握手中":
                if now >= self.deadline:
                    detail = ("仅收到 READY 1，检查固件和串口接收线" if self.saw_ready else
                              "未收到完整回复，检查 USB 数据线、板上电源和固件")
                    self.lock("握手超时，" + detail)
                    return
                if now >= self.next_hello and self.hello_count < 3:
                    self.hello_count += 1
                    self.next_hello = now + 1
                    self.send("CALHELLO")
            if self.cycle and not self.pending and now >= self.next_step:
                self.advance_cycle()
            if self.state == "可调试" and (not self.pending or self.busy_motion) and now >= self.next_ping:
                self.next_ping = now + (.15 if self.busy_motion else .4)
                self.send("PING")
        except (RuntimeError, OSError, UnicodeError) as exc:
            self.lock(str(exc))


def summary(values):
    return "HOME 草稿 (µs)    " + "    ".join(
        f"CH{i}={v if v is not None else '未测'}" for i, v in enumerate(values))


def save_draft(values, directory):
    if len(values) != len(JOG_LIMITS):
        raise ValueError("仅记录 CH0～CH3")
    if all(v is None for v in values):
        raise ValueError("还没有已确认的指令")
    now = datetime.now()
    directory.mkdir(exist_ok=True, parents=True)
    path = directory / ("home_" + now.strftime("%Y%m%d_%H%M%S_%f") + ".json")
    with path.open("x", encoding="utf-8") as out:
        json.dump(dict(time=now.isoformat(), channels=list(range(len(JOG_LIMITS))), home_us=values,
                       status="指令草稿，待实物确认"), out, indent=2, ensure_ascii=False)
    return path


class Window(w.QWidget):
    def __init__(self, board=False, path=None):
        super().__init__()
        self.session = None
        self.board = None
        path = path or CONFIG / "arm.json"
        self.path = path
        name = "九宫格示教" if board else "HOME 逐轴标定"
        self.setWindowTitle(name + "  |  CH0 – CH3 · CH4 停用")
        self.setMinimumWidth(800)
        self.setStyleSheet("""
            QWidget {font: 10pt "Microsoft YaHei UI"; color:#18313c; background:#f4f7f9}
            QPushButton,QLineEdit,QComboBox {border:1px solid #b5c7cf; background:white;
                border-radius:5px; padding:6px 10px}
            QPushButton:hover {background:#d8eeeb}
            QPushButton#go {background:#00695f; color:white}
            QPushButton#lock {background:#a5372d; color:white}
            QPushButton:disabled,QPushButton#go:disabled,QPushButton#lock:disabled,
            QLineEdit:disabled {color:#81949d; background:#e8eef1; border-color:#d9e3e7}
            QPlainTextEdit {background:#18313c; color:#dbecef; border:none; padding:6px}
            QLabel#title {font-size:16pt; font-weight:bold}
            QLabel#warning {background:#fff1d9; color:#743800; padding:10px}
        """)
        outer = w.QHBoxLayout(self)
        outer.setContentsMargins(16, 12, 16, 12)
        outer.setSpacing(16)
        main = w.QVBoxLayout()
        outer.addLayout(main, 1)
        main.setSpacing(8 if board else 12)
        title = w.QLabel(name)
        title.setObjectName("title")
        header = w.QHBoxLayout()
        header.addWidget(title)
        header.addStretch()
        if board:
            vision_btn = w.QPushButton("视觉调试")
            vision_btn.clicked.connect(lambda: open_vision(self))
            header.addWidget(vision_btn)
        main.addLayout(header)
        home = self.support = None
        try:
            cfg = read_config(path, "hardware")
            home = cfg["poses"]["HOME"]
            if "teach_support" in cfg:
                values = cfg["teach_support"]["us"]
                check_pose({"limits": JOG_LIMITS}, values)
                if not at_low(cfg, values):
                    self.support = values
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.support = None
        self.home = home
        home_row = w.QHBoxLayout()
        main.addLayout(home_row)
        self.origin = w.QComboBox()
        self.origin.addItem("起点未确认", None)
        self.origin.addItem("已对齐 HOME", "home")
        if self.support:
            self.origin.addItem("已对齐支撑位", "support")
        home_row.addWidget(self.origin)
        self.home_btn = w.QPushButton("按起点保持")
        self.home_btn.setObjectName("go")
        self.home_btn.clicked.connect(self.initialize_home)
        home_row.addWidget(self.home_btn)
        self.reference = w.QLabel()
        home_row.addWidget(self.reference)
        home_row.addStretch()
        self.save_support = w.QPushButton("记录支撑位")
        self.save_support.clicked.connect(self.record_support)
        home_row.addWidget(self.save_support)
        warning = w.QLabel("首上电无角度反馈，先断动力、支撑并核对四轴标记。姿态不明或下垂时不要接通动力。\n"
                           "保持指令会直接输出。通电稳定后才可慢速回 HOME。异常时用外部开关断动力。")
        warning.setObjectName("warning")
        main.addWidget(warning)
        bar = w.QHBoxLayout()
        main.addLayout(bar)
        self.port = w.QComboBox()
        self.port.setMinimumWidth(105)
        self.refresh = w.QPushButton("刷新串口")
        self.refresh.clicked.connect(self.scan)
        self.connect_btn = w.QPushButton("连接")
        self.connect_btn.setObjectName("go")
        self.connect_btn.clicked.connect(self.toggle)
        self.status = w.QLabel()
        self.freeze = w.QPushButton("锁定点动  Esc")
        self.freeze.setObjectName("lock")
        self.freeze.clicked.connect(self.lock)
        w.QShortcut("Esc", self, self.lock)
        for item in (self.port, self.refresh, self.connect_btn, self.status):
            bar.addWidget(item)
        bar.addStretch()
        bar.addWidget(self.freeze)
        self.scan()
        grid = w.QGridLayout()
        grid.setSpacing(9)
        main.addLayout(grid)
        for j, name in enumerate(("通道及常规范围 / µs", "首次脉宽 / µs", "", "已确认 / µs")):
            grid.addWidget(w.QLabel(name), 0, j, q.Qt.AlignCenter)
        grid.addWidget(w.QLabel("单次微调 / µs"), 0, 4, 1, 4, q.Qt.AlignCenter)
        self.rows = []
        for i in range(len(JOG_LIMITS)):
            field = w.QLineEdit()
            field.setPlaceholderText("手动输入")
            field.setMaximumWidth(140)
            start = w.QPushButton("启动这一路")
            start.setObjectName("go")
            start.clicked.connect(lambda _, ch=i: self.start(ch))
            value = w.QLabel("—")
            value.setAlignment(q.Qt.AlignCenter)
            value.setStyleSheet("font: bold 13pt Consolas; color:#00695f")
            buttons = []
            for step in (-10, -5, 5, 10):
                btn = w.QPushButton(f"{step:+d}")
                btn.clicked.connect(lambda _, ch=i, d=step: self.adjust(ch, d))
                buttons.append(btn)
            self.rows.append((field, start, value, buttons))
            low, high = JOG_LIMITS[i]
            for j, item in enumerate([w.QLabel(f"CH{i}   {low}～{high}"), field, start, value] + buttons):
                grid.addWidget(item, i+1, j)
        self.range_hint = w.QLabel()
        main.addWidget(self.range_hint)
        if board:
            speed_row = w.QHBoxLayout()
            main.addLayout(speed_row)
            speed_row.addWidget(w.QLabel("空手往返"))
            self.speed = w.QComboBox()
            for percent in (100, 150, 200, 300):
                self.speed.addItem(f"{percent/100:g} 倍", percent)
            self.speed.currentIndexChanged.connect(self.speed_changed)
            speed_row.addWidget(self.speed)
            self.speed_hint = w.QLabel()
            speed_row.addWidget(self.speed_hint)
            speed_row.addStretch()
            row = w.QHBoxLayout()
            main.addLayout(row)
            self.test_status = w.QLabel()
            self.dry_run = w.QPushButton("空跑")
            self.live_run = w.QPushButton("带棋取放")
            self.live_run.setObjectName("go")
            self.dry_run.clicked.connect(lambda: self.run_cycle(False))
            self.live_run.clicked.connect(lambda: self.run_cycle(True))
            row.addWidget(self.test_status)
            row.addStretch()
            row.addWidget(self.dry_run)
            row.addWidget(self.live_run)
        if not board:
            row = w.QHBoxLayout()
            main.addLayout(row)
            self.save = w.QPushButton("保存草稿并复制参数")
            self.save.clicked.connect(self.record)
            row.addWidget(self.save)
            row.addWidget(w.QLabel("可分次记录，未测通道留空。不会改动正式配置。"))
            row.addStretch()
        self.console = w.QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setMaximumBlockCount(300)
        self.console.setFixedHeight(100 if board else 120)
        main.addWidget(self.console)
        if board:
            self.board = BoardPanel(self, path, DRAFT_LIMITS)
            outer.addWidget(self.board)
        self.log("请关闭占用串口的窗口。连接后不会自动启动舵机。")
        if self.board and self.board.cell == "PICK":
            self.log("九格已采齐，当前选中取棋点 PICK。磁铁断电时先记录低位，再抬升记录高位。")
        if home != list(TEACH_HOME):
            self.log("配置缺失或与定稿 HOME 不同，已禁用一键初始化。")
        self.timer = q.QTimer(self)
        # Return from the timer event before opening a result dialog. Its
        # nested Qt loop must still receive ticks to poll PING/PONG.
        self.timer.timeout.connect(self.tick, q.Qt.QueuedConnection)
        self.timer.start(40)
        self.origin.currentIndexChanged.connect(self.render)
        self.render()

    def scan(self):
        self.port.clear()
        self.port.addItem("选择串口", None)
        for name in ports():
            self.port.addItem(name, name)

    def log(self, msg):
        self.console.appendPlainText(datetime.now().strftime("%H:%M:%S  ") + msg)

    def ask(self, msg):
        return w.QMessageBox.question(self, "现场确认", msg, w.QMessageBox.Yes | w.QMessageBox.No,
                                       w.QMessageBox.No) == w.QMessageBox.Yes

    def toggle(self):
        if self.session:
            if self.can_leave():
                self.session.link.close()
                self.session = None
                if self.board is not None:
                    self.speed.setCurrentIndex(0)
                self.origin.setCurrentIndex(0)
                for field, *_ in self.rows:
                    field.clear()
                self.log("已断开，重新开始前请在断动力状态复位 UNO。")
        else:
            name = self.port.currentData()
            if not name:
                self.log("请先选择串口")
                return
            if not self.ask("开串口可能复位 UNO，机械臂可能下坠。已支撑并断开舵机和电磁铁动力？"):
                return
            try:
                self.origin.setCurrentIndex(0)
                self.session = Session(SerialLink(name), self.log)
                self.log("打开 " + name + "，等待标定握手")
            except (RuntimeError, OSError) as exc:
                self.log(str(exc))
        self.render()

    def record_support(self):
        s = self.session
        if not s or not s.can_return:
            return
        values = s.values[:]
        try:
            check_pose({"limits": JOG_LIMITS}, values)
            cfg = read_config(self.path, "hardware")
            if at_low(cfg, values):
                raise ValueError("请勿使用取放低位作为支撑位")
            if not self.ask(f"将当前四轴指令 {values} µs 记为支撑位，替换先前记录。\n"
                            "请确认已通电、实物稳定且与指令一致，支架和关节标记可以重复定位。\n"
                            "仅保存起点，不移动，也不会更改 HOME 或九格。"):
                return
            if (self.session is not s or not s.can_return or values != s.values
                    or read_config(self.path, "hardware") != cfg):
                raise ValueError("姿态或配置已变化，请重新核对")
            cfg["teach_support"] = {"us": values, "time": datetime.now().isoformat(timespec="seconds")}
            _write_config(self.path, cfg)
            self.support = values
            if self.origin.findData("support") < 0:
                self.origin.addItem("已对齐支撑位", "support")
            self.log("已记录支撑位，下次上电前需要核对四轴标记。")
        except (OSError, ValueError) as exc:
            self.log("未保存支撑位 · " + str(exc))

    def initialize_home(self):
        s = self.session
        if not s or self.home != list(TEACH_HOME) or not (s.can_home or s.can_return):
            return
        start = s.values[:]
        returning = s.can_return
        origin = self.origin.currentData()
        if returning:
            prompt = (f"从 {start} 同步慢速回 HOME，预计 {home_duration(start):.1f} 秒。\n"
                      "确认舵机已通电并稳定保持、实际姿态与指令一致、支架不阻挡且回程已试过？\n"
                      "不会自动抬高或避障。若断电、下垂或被挪动，请取消并重新对齐。")
        elif origin in ("support", "home"):
            ref = self.support if origin == "support" else self.home
            prompt = (f"仅写入已对齐的{'支撑位' if origin == 'support' else 'HOME'}保持指令 {ref} µs。\n"
                      "首上电不能限速，四轴不对齐时可能突跳。未对齐请取消。\n"
                      "是否已断开舵机和电磁铁动力、可靠支撑并逐轴核对实物标记？")
        else:
            return
        if not self.ask(prompt):
            return
        try:
            cfg = read_config(self.path, "hardware")
            if (self.session is not s or start != s.values or self.origin.currentData() != origin
                    or cfg["poses"]["HOME"] != self.home):
                raise ValueError("会话或 HOME 配置已变化，请重新打开示教工具核对")
            if returning:
                s.return_home(cfg)
            elif origin == "support":
                record = cfg.get("teach_support")
                if (not isinstance(record, dict) or record.get("us") != self.support
                        or at_low(cfg, self.support)):
                    raise ValueError("支撑位记录已变，请核对后重新打开示教工具")
                s.begin_support(self.support)
            else:
                s.begin_home(self.home)
        except (OSError, ValueError) as exc:
            self.log(str(exc))
        self.render()

    def start(self, ch):
        raw = self.rows[ch][0].text().strip()
        low, high = self.session.start_bounds(ch)
        if len(raw) not in (3, 4) or not raw.isdecimal() or not low <= int(raw) <= high:
            self.log(f"请填写 CH{ch} 已核实的首次脉宽，当前固件允许 {low}～{high} µs。")
            return
        if self.ask(f"CH{ch} 将直接输出 {raw} µs，可能突跳。其他已启动通道继续保持。\n"
                    "已核对通道、支撑和初始姿态，确认起点安全或已脱开负载，且工作区无人？"):
            self.request(ch, int(raw), True)

    def adjust(self, ch, step):
        s = self.session
        old = s.values[ch]
        target = old + step
        if not s.can_step(ch, target):
            return
        if probe_step(ch, old, target):
            if not self.ask(f"CH2 单步试调  {old} → {target} µs，本次只减 5 µs。\n"
                            "请确认上一步仍跟随、连杆有余量、无顶压或持续异响，且能立即断动力。\n"
                            "无角度或电流反馈，软件无法检测堵转。只执行这一步？"):
                return
            if s is self.session and s.values[ch] == old:
                self.request(ch, target, False, probe_confirmed=True)
            return
        if self.session.legacy and (old <= 2000 < target or old <= 2500 < target
                                    or old >= 1000 > target or old >= 700 > target):
            if not self.ask(f"CH{ch} 将由 {old} 调至 {target} µs。实机安全范围未知。\n"
                            "确认舵机允许该脉宽、机构仍有余量且可立即断动力？\n"
                            "若不再跟随、持续嗡鸣或有干涉，立即断动力检查。"):
                return
        self.request(ch, target, False)

    def request(self, ch, target, first, probe_confirmed=False):
        try:
            self.session.change(ch, target, first, probe_confirmed=probe_confirmed)
        except ValueError as exc:
            self.log(str(exc))
        self.render()

    def lock(self):
        if self.session and self.session.state != "已锁定":
            self.session.lock("手动锁定，最后一条已发送指令仍可能生效")
            self.render()

    def record(self):
        values = self.session.values[:]
        try:
            path = save_draft(values, CONFIG / "home_drafts")
        except (OSError, ValueError) as exc:
            self.log(str(exc))
            return
        w.QApplication.clipboard().setText(summary(values))
        self.log(summary(values))
        self.log("已复制并保存 " + str(path))

    def can_leave(self):
        if self.session.busy_motion:
            self.lock()
            self.log("已请求停止，请先确认停稳，再断开连接。")
            return False
        return self.ask("断开不会关闭输出，未保存的数值会丢失。已保存所需参数、支撑并断开动力？")

    def closeEvent(self, event):
        if self.session:
            if not self.can_leave():
                event.ignore()
                return
            self.session.link.close()
        event.accept()

    def speed_changed(self):
        if self.session:
            self.session.approved.clear()
            self.session.passed.clear()
            self.log(f"空手往返改为 {self.speed.currentText()}。本档需重新空跑，历史记录保留。")
            self.render()

    def run_cycle(self, live):
        s, cell = self.session, self.board.cell
        if not s or not s.allowed or cell == "PICK":
            return
        try:
            cfg = read_config(self.path, "hardware")
            if cfg.get("cell_drafts") != self.board.drafts:
                raise ValueError("点位已变化，请重新打开示教窗口")
            speed = self.speed.currentData()
            run = Cycle(cfg, cell, TEACH_HOME, DRAFT_LIMITS, live, speed)
            transfer = "高位横移 1.5 倍，升降原速" if speed==300 else "升降和持棋保持原速"
            check = ("取棋点已放一枚棋子，目标格为空，D9 驱动高电平吸合，电磁铁已接通？"
                     if live else "请清空取棋点和棋盘，确认高位间移动有净空。本轮不吸磁。")
            if not self.ask(f"{'带棋验收' if live else '空跑'} · HOME → 取棋 → {cell} 号格 → HOME\n"
                            f"空手往返 {speed/100:g} 倍，整轮预计 {run.estimate:.1f} 秒。{transfer}。\n"
                            f"{check}\n四轴实际已在 HOME，沿途无干涉、人员已离开且可立即断动力？\n"
                            "不会自动避障。Esc 请求停止并断磁，持棋可能掉落。"):
                return
            if (s is not self.session or cell != self.board.cell or self.speed.currentData() != speed
                    or read_config(self.path, "hardware") != cfg):
                raise ValueError("会话、格号、速度或点位变化，请重试")
            s.start_cycle(cfg, cell, live, speed)
        except (OSError, ValueError) as exc:
            self.log("未开始验收 · " + str(exc))
        self.render()

    def finish_cycle(self, s):
        run, s.finished = s.finished, None
        self.render()
        check = ("棋子已吸起并留在指定格内，未碰移其他棋子，磁铁已释放，机械臂回到 HOME？"
                 if run.live else "取棋、抬升、转移、落子及回程均无干涉，带棋也有足够净空，已回 HOME？")
        passed = self.ask(f"{run.cell} 号格 · {'带棋验收' if run.live else '空跑核对'}\n{check}")
        if s is not self.session or s.state != "可调试":
            return
        try:
            cfg = read_config(self.path, "hardware")
            if Cycle(cfg, run.cell, TEACH_HOME, DRAFT_LIMITS, run.live, self.speed.currentData()).signature != run.signature:
                raise ValueError("参数已更改，本轮不记通过")
            if passed:
                (s.passed if run.live else s.approved)[run.cell] = run.signature
            else:
                s.approved.pop(run.cell, None)
            result = "通过" if passed else "未通过，先检查实物并重新空跑"
            self.log(f"{run.cell} 号格 · {'带棋' if run.live else '空跑'} · {result}")
            directory = self.path.parent.parent / "experiments"
            directory.mkdir(exist_ok=True)
            with (directory / "pickup_trials.jsonl").open("a", encoding="utf-8") as out:
                item = dict(time=datetime.now().isoformat(timespec="seconds"), firmware=s.version,
                            cell=run.cell, live=run.live, operator_passed=passed, route=run.signature,
                            empty_speed_pct=run.speed)
                out.write(json.dumps(item) + "\n")
        except (OSError, ValueError) as exc:
            self.log("验收记录未写入 · " + str(exc))

    def tick(self):
        if self.session:
            self.session.tick()
            if self.session.finished:
                self.finish_cycle(self.session)
            self.render()

    def render(self):
        s = self.session
        ok = bool(s and s.allowed)
        if s and s.low_finished is not None and self.board is not None:
            cell = s.low_finished
            s.low_finished = None
            self.board.select(cell)
            self.board.height.setCurrentIndex(0)
            self.log(f"{label(str(cell) + '_L')}指令已确认，已切到高位记录。核对实物后点动 CH1，观察高度与对中。")
        self.port.setEnabled(not s)
        self.refresh.setEnabled(not s)
        self.connect_btn.setText("断开" if s else "连接")
        self.status.setText(("等待回复" if s.pending else s.state) if s else "未连接")
        started = bool(s and None not in s.values)
        self.origin.setEnabled(bool(s and s.can_home))
        origin = self.origin.currentData()
        support = not started and origin == "support"
        ref = self.support if support else self.home
        name = "支撑位" if support else "HOME"
        self.reference.setText(name + "  " + " / ".join(map(str, ref)) + " µs" if ref else "无有效配置")
        can_hold = bool(s and s.can_home and (origin == "home" or (support and s.version in VERSIONS[5:])))
        self.home_btn.setText("慢速回 HOME" if started else "按起点保持")
        self.home_btn.setEnabled(bool(s and self.home == list(TEACH_HOME) and (can_hold or s.can_return)))
        self.save_support.setEnabled(bool(s and s.can_return))
        if not s or not s.version:
            hint = "连接后显示当前固件支持的首次脉宽和步长。"
        elif s.legacy:
            hint = f"旧版 {s.version}  ·  首次限 1000～2000 µs，超出后向外限 5 µs。"
        elif s.cycle:
            run = s.cycle
            self.status.setText(f"{'带棋' if run.live else '空跑'} {run.index}/9")
            hint = f"{run.cell} 号格 · {run.stage} · Esc 停止并断磁，注意落棋"
        elif s.recalling:
            site = s.pending[1]
            self.status.setText("走向取棋低位" if site == 10 else f"走向 {site} 号低位" if site else "慢速回 HOME")
            hint = "走位中 · 观察全程，Esc 请求停止并锁定。异常时用外部开关断动力。"
        elif s.version in VERSIONS[3:]:
            hint = "CH2 首次 ≥500 µs，向下试调至 300 µs 每次 −5、逐次确认，回退 +5 / +10。"
            if s.values[2] == CH2_PROBE_MIN:
                hint = "CH2 已到 300 µs 指令下限，只可回退。若有干涉、嗡鸣或不跟随，立即断动力。"
        else:
            hint = "CAL4 3  ·  首次输入与左侧各轴范围一致，全程可调 ±5 / ±10 µs。无角度回读。"
        self.range_hint.setText(hint)
        self.freeze.setText("停止走位  Esc" if s and s.busy_motion else "锁定点动  Esc")
        self.freeze.setEnabled(bool(s and s.state != "已锁定"))
        if self.board is not None:
            self.board.update_ready()
            cell = self.board.cell
            slots = self.board.drafts
            adjustable = bool(s and s.version in FAST_FIRMWARE)
            self.speed.model().item(3).setEnabled(bool(s and s.version=="CAL4 9"))
            self.speed.setEnabled(ok and adjustable)
            self.speed_hint.setText("3 倍档高位横移 1.5 倍 · 先空跑" if self.speed.currentData()==300 else "换档后重新空跑 · 3 倍需 CAL4 9"
                                    if adjustable else "加速需要连接 CAL4 8 固件")
            ready = bool(ok and s.supports_cycle and s.values == list(TEACH_HOME)
                         and cell != "PICK" and self.board.isEnabled()
                         and all(f"{k}_{h}" in slots for k in (cell,"PICK") for h in "HL"))
            self.dry_run.setEnabled(ready)
            self.live_run.setEnabled(ready and cell in s.approved)
            self.dry_run.setText("空跑" if cell == "PICK" else f"空跑 {cell} 号格")
            self.live_run.setText("带棋取放" if cell == "PICK" else f"放到 {cell} 号格")
            if not s or not s.supports_cycle:
                detail = "需 CAL4 7 或更新固件"
            elif s.state == "已锁定":
                detail = "已锁定，请核对磁铁和实物"
            elif s.cycle:
                detail = "磁铁 100%" if s.magnet else "磁铁 0%"
            elif cell == "PICK":
                detail = "验收时请选择 1～9 号格"
            elif "PICK_H" not in slots or "PICK_L" not in slots:
                detail = "请先记录取棋高低位"
            elif not ready:
                detail = "需回 HOME 并备齐本格点位"
            else:
                detail = "本格已空跑" if cell in s.approved else "先空跑，确认后带棋"
            self.test_status.setText(f"无视觉验收  本次 {len(s.passed) if s else 0}/9  ·  {detail}")
            self.test_status.setToolTip("本次连接通过的格号：" + (", ".join(map(str, sorted(s.passed))) if s else ""))
        else:
            self.save.setEnabled(bool(s and not s.pending and any(s.values)))
        for i, (field, start, value, buttons) in enumerate(self.rows):
            v = s.values[i] if s else None
            field.setEnabled(ok and v is None)
            start.setEnabled(ok and v is None)
            value.setText("…" if s and s.recalling else str(v) if v else "—")
            for btn, step in zip(buttons, (-10, -5, 5, 10)):
                btn.setEnabled(ok and v is not None and s.can_step(i, v+step))


if __name__ == "__main__":
    w.QApplication.setAttribute(q.Qt.AA_EnableHighDpiScaling)
    app = w.QApplication(sys.argv)
    window = Window(board="--board" in sys.argv)
    window.show()
    sys.exit(app.exec_())
