"""Independent PyQt vision desk. Only the selected video device is opened."""
import getpass
import json
import sys
from datetime import datetime
from pathlib import Path
from time import monotonic

import cv2 as cv
import numpy as np
from PyQt5 import QtCore as q, QtGui as g, QtWidgets as w

from .vision import (BoardScanner, CONFIG, DEFAULTS, ORDER, Result, SLIDERS,
                     load_profile, save_profile, validate)
from .vision_camera import Camera, devices
from .game_ui import GamePanel

SAMPLES = CONFIG.parents[1] / "experiments" / "vision"
STYLE = """
QWidget {font:10pt 'Microsoft YaHei UI';color:#16333e;}
QWidget#desk {background:#edf2f5;}
QFrame#panel {background:white;border:1px solid #d8e2e7;border-radius:10px;}
QLabel#title {font-size:16pt;font-weight:bold;}
QLabel#head {font-size:11pt;font-weight:bold;}
QLabel#fine {font-size:9pt;color:#496475;}
QLabel#value {font: bold 13pt Consolas;color:#00685d;}
QPushButton,QComboBox {background:white;border:1px solid #b9cbd2;border-radius:5px;padding:5px 10px;min-height:20px;}
QPushButton:hover {background:#e5f6f2;border-color:#118578;}
QPushButton#go {background:#006e64;color:white;font-weight:bold;border-color:#006e64;}
QPushButton#go:hover {background:#008476;}
QPushButton:disabled,QPushButton#go:disabled,QComboBox:disabled {background:#edf1f3;color:#869ba5;border-color:#dce5e9;}
QSlider::groove:horizontal {height:5px;border-radius:2px;background:#dce6ec;}
QSlider::sub-page:horizontal {background:#208f82;border-radius:2px;}
QSlider::handle:horizontal {background:#00766c;width:13px;margin:-5px 0;border-radius:6px;}
"""


def label(text, style="fine"):
    item = w.QLabel(text)
    item.setObjectName(style)
    return item


def button(text, slot, primary=False):
    item = w.QPushButton(text)
    if primary:
        item.setObjectName("go")
    item.clicked.connect(lambda _: slot())
    return item


def row(parent, *items):
    layout = w.QHBoxLayout()
    layout.setSpacing(8)
    for item in items:
        if item is None:
            layout.addStretch(1)
        else:
            layout.addWidget(item)
    parent.addLayout(layout)
    return layout


def panel(parent, stretch=0):
    box = w.QFrame()
    box.setObjectName("panel")
    layout = w.QVBoxLayout(box)
    layout.setContentsMargins(14, 12, 14, 12)
    layout.setSpacing(8)
    parent.addWidget(box, stretch)
    return layout


class Canvas(w.QWidget):
    picked = q.pyqtSignal(float, float)

    def __init__(self, corrected=False):
        super().__init__()
        self.corrected = corrected
        self.highlight = None
        self.image = None
        self.points = []
        self.margin = 9
        self.setMinimumSize(214 if corrected else 420, 214 if corrected else 235)
        self.setSizePolicy(w.QSizePolicy.Expanding, w.QSizePolicy.Expanding)

    def display(self, frame, points=(), margin=9):
        self.points = list(points)
        self.margin = margin
        if frame is None:
            self.image = None
        else:
            rgb = cv.cvtColor(frame, cv.COLOR_BGR2RGB)
            h, width = rgb.shape[:2]
            self.image = g.QImage(rgb.data, width, h, rgb.strides[0], g.QImage.Format_RGB888).copy()
        self.update()

    def target(self):
        iw, ih = self.image.width(), self.image.height()
        scale = min(self.width()/iw, self.height()/ih)
        return q.QRectF((self.width()-iw*scale)/2, (self.height()-ih*scale)/2,
                        iw*scale, ih*scale)

    def mousePressEvent(self, event):
        if self.image is None or event.button() != q.Qt.LeftButton:
            return
        r, pos = self.target(), event.localPos()
        if r.contains(pos):
            self.picked.emit(min(self.image.width()-1, (pos.x()-r.x())*self.image.width()/r.width()),
                             min(self.image.height()-1, (pos.y()-r.y())*self.image.height()/r.height()))

    def target_polygon(self, r):
        """Map a numbered square back through the camera's perspective."""
        i = self.highlight - 1
        x, y = i % 3, i // 3
        poly = np.float32([[[x+.09,y+.09],[x+.91,y+.09],
                            [x+.91,y+.91],[x+.09,y+.91]]]) / 3
        if not self.corrected:
            transform = cv.getPerspectiveTransform(np.float32([[0,0],[1,0],[1,1],[0,1]]),
                                                   np.float32(self.points))
            poly = cv.perspectiveTransform(poly,transform)
            poly /= np.float32([self.image.width(),self.image.height()])
        return g.QPolygonF([q.QPointF(r.x()+u*r.width(),r.y()+v*r.height()) for u,v in poly[0]])

    def paintEvent(self, event):
        p = g.QPainter(self)
        p.setRenderHint(g.QPainter.Antialiasing)
        p.setRenderHint(g.QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), g.QColor("#162934"))
        if self.image is None:
            p.setPen(g.QColor("#cbdee4"))
            p.drawText(self.rect(), q.Qt.AlignCenter,
                       "等待四角标定" if self.corrected else "连接外接摄像头，或打开实拍样例")
            return
        r = self.target()
        p.drawImage(r, self.image)
        pen = g.QPen(g.QColor("#5fffe0"), 1.7)
        p.setPen(pen)
        tags = []
        if self.corrected:
            side = r.width()/3
            d = side*self.margin/100
            pen.setStyle(q.Qt.DashLine)
            pen.setWidthF(1)
            p.setPen(pen)
            for i in range(9):
                x, y = r.x()+i%3*side, r.y()+i//3*side
                p.drawRect(q.QRectF(x+d, y+d, side-2*d, side-2*d))
                tags.append((i+1, q.QPointF(x+11, y+11)))
        else:
            for num, (x, y) in zip(ORDER, self.points):
                tags.append((num, q.QPointF(r.x()+x*r.width()/self.image.width(),
                                           r.y()+y*r.height()/self.image.height())))
            for i in range(1, len(tags)):
                p.drawLine(tags[i-1][1], tags[i][1])
            if len(tags)==4:
                p.drawLine(tags[-1][1], tags[0][1])
        if self.highlight and (self.corrected or len(self.points)==4):
            poly = self.target_polygon(r)
            p.setPen(g.QPen(g.QColor("#543712"), 5))
            p.drawPolygon(poly)
            p.setBrush(g.QColor(255,207,46,55))
            p.setPen(g.QPen(g.QColor("#ffda38"), 3))
            p.drawPolygon(poly)
        p.setFont(g.QFont("Consolas", 10, g.QFont.Bold))
        for num, pos in tags:
            p.setBrush(g.QColor("#0b4747"))
            p.setPen(g.QColor("#74ffdf"))
            p.drawEllipse(pos, 9, 9)
            p.setPen(q.Qt.white)
            p.drawText(q.QRectF(pos.x()-9, pos.y()-9, 18, 18), q.Qt.AlignCenter, str(num))


class VisionDesk(w.QWidget):
    def __init__(self, config=CONFIG, play=False):
        super().__init__()
        self.config = Path(config)
        self.camera = self.retiring = None
        self.frame = self.scanner = self.pending = None
        self.points = []
        self.source = self.source_name = ""
        self.size_px = None
        self.seq = 0
        self.result = Result()
        self.setWindowTitle("三子棋机器人   /   视觉调试")
        self.setObjectName("desk")
        self.setStyleSheet(STYLE)
        self.resize(1160, 740)
        layout = w.QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        self.selector = w.QComboBox()
        self.selector.setMinimumWidth(205)
        self.refresh = button("刷新", self.discover)
        self.connect_btn = button("连接相机", self.toggle, True)
        self.image_btn = button("打开图片", self.open_image)
        self.demo = button("实拍样例", lambda: self.open_image(SAMPLES/"board_sample.png", True))
        self.heading = label("棋盘视觉调试", "title")
        self.play_mode = w.QPushButton("人机对弈")
        self.play_mode.setCheckable(True)
        row(layout, self.heading, self.play_mode, None, self.selector, self.refresh,
            self.connect_btn, self.image_btn, self.demo)
        body = w.QHBoxLayout()
        layout.addLayout(body, 1)
        left, right = w.QVBoxLayout(), w.QVBoxLayout()
        body.addLayout(left, 3)
        body.addLayout(right, 2)
        feed = panel(left, 1)
        self.stream = label("未连接")
        self.auto = w.QCheckBox("自动找角")
        self.auto.setChecked(True)
        self.auto.setToolTip("优先沿用已确认的编号方向，格线偏移时自动重新定位。关闭后固定当前四角。")
        self.auto.toggled.connect(self.toggle_auto)
        self.mark = button("手动标定", self.begin)
        self.undo = button("撤销", self.undo_corner)
        self.cancel = button("取消", self.cancel_mark)
        row(feed, label("原始画面", "head"), self.stream, None, self.auto, self.mark, self.undo, self.cancel)
        self.raw = Canvas()
        self.raw.picked.connect(self.pick)
        feed.addWidget(self.raw, 1)
        self.guide = label("")
        feed.addWidget(self.guide)
        output = panel(left)
        self.status = label("", "head")
        self.copy_btn = button("复制数组", self.copy)
        self.snap = button("留存样本", self.snapshot)
        row(output, label("识别结果", "head"), self.status, None, self.copy_btn, self.snap)
        self.chips = []
        strip = w.QHBoxLayout()
        strip.setSpacing(5)
        output.addLayout(strip)
        for i in range(9):
            item = w.QLabel()
            item.setAlignment(q.Qt.AlignCenter)
            item.setMinimumHeight(42)
            self.chips.append(item)
            strip.addWidget(item, 1)
        self.array = label("", "value")
        self.reason = label("")
        self.reason.setWordWrap(True)
        self.reason.setMinimumHeight(24)
        output.addWidget(self.array)
        output.addWidget(self.reason)
        inspect = panel(right, 1)
        row(inspect, label("透视校正", "head"), None, label("虚线内为识别区"))
        detail = w.QHBoxLayout()
        inspect.addLayout(detail, 1)
        self.square = Canvas(True)
        detail.addWidget(self.square, 1)
        self.stats = w.QGridLayout()
        self.stats.setHorizontalSpacing(7)
        self.stats.setVerticalSpacing(1)
        detail.addLayout(self.stats)
        self.numbers = []
        for j, col in enumerate(("格", "黑 %", "白 %", "蓝 %")):
            self.stats.addWidget(label(col), 0, j, q.Qt.AlignCenter)
        for i in range(9):
            self.stats.addWidget(label(str(i+1)), i+1, 0, q.Qt.AlignCenter)
            line = [label("—") for _ in range(3)]
            for j, item in enumerate(line):
                item.setMinimumWidth(30)
                self.stats.addWidget(item, i+1, j+1, q.Qt.AlignCenter)
            self.numbers.append(line)
        adjust = panel(right)
        self.tuning = adjust.parentWidget()
        defaults = button("默认阈值", lambda: self.apply_params(DEFAULTS))
        self.load_btn = button("加载", self.load)
        self.save_btn = button("保存配置", self.save, True)
        row(adjust, label("识别参数", "head"), None, defaults, self.load_btn, self.save_btn)
        grid = w.QGridLayout()
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        adjust.addLayout(grid)
        self.sliders = {}
        for i, (key, (name, low, high, default)) in enumerate(SLIDERS.items()):
            slider = w.QSlider(q.Qt.Horizontal)
            slider.setRange(low, high)
            slider.setValue(default)
            self.sliders[key] = slider
            number = label(str(default))
            number.setFixedWidth(30)
            number.setAlignment(q.Qt.AlignRight | q.Qt.AlignVCenter)
            slider.valueChanged.connect(lambda v, field=number: field.setText(str(v)))
            slider.valueChanged.connect(self.tune)
            grid.addWidget(label(name), i, 0)
            grid.addWidget(slider, i, 1)
            grid.addWidget(number, i, 2)
        adjust.addWidget(label("0 空格     1 黑棋     2 白棋     ? 不确定"))
        self.game = GamePanel(SAMPLES.parent/"games")
        right.addWidget(self.game)
        self.game.hide()
        self.play_mode.toggled.connect(self.switch_mode)
        self.game.action.clicked.connect(self.start_read)
        self.game.new.clicked.connect(lambda: self.show_result(self.result))
        self.note = label("独立视觉模式   ·   不连接 Arduino，不发送运动指令")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.loading = False
        self.discover()
        self.show_result(Result(reason="请选择相机或实拍样例"))
        self.controls()
        self.timer = q.QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(50)
        self.play_mode.setChecked(play)

    def switch_mode(self, playing):
        self.heading.setText("人机对弈 · 人工代放" if playing else "棋盘视觉调试")
        self.setWindowTitle("三子棋机器人   /   " + self.heading.text())
        self.play_mode.setText("视觉调试" if playing else "人机对弈")
        self.tuning.setVisible(not playing)
        self.game.setVisible(playing)
        self.image_btn.setVisible(not playing)
        self.demo.setVisible(not playing)
        self.controls()
        self.show_result(self.result)

    def start_read(self):
        if self.game.since is not None and self.scanner is not None:
            self.scanner.reset()
            self.show_result(Result(reason="等待按键后的新帧"))

    def discover(self):
        self.selector.clear()
        try:
            items = devices()
            for dev in items:
                self.selector.addItem(f"{dev.index}   {dev.name}", dev)
                if dev.name == "HD 720P Webcam":
                    self.selector.setCurrentIndex(self.selector.count()-1)
            self.connect_btn.setEnabled(bool(items))
            if not items:
                self.note.setText("没有发现摄像头，请接好 USB 后刷新")
        except Exception as exc:
            self.note.setText(f"读取视频设备失败 · {exc}")
            self.connect_btn.setEnabled(False)

    def controls(self):
        active = self.camera is not None
        available = self.frame is not None
        selecting = self.pending is not None
        self.play_mode.setEnabled(not selecting)
        self.selector.setEnabled(not active)
        self.refresh.setEnabled(not active)
        self.demo.setEnabled(not active and not selecting)
        self.image_btn.setEnabled(not active and not selecting)
        self.connect_btn.setText("断开相机" if active else "连接相机")
        self.connect_btn.setEnabled(active or (not selecting and self.retiring is None and self.selector.count()>0))
        self.mark.setEnabled(available and not selecting)
        self.auto.setEnabled(not selecting)
        self.cancel.setEnabled(selecting)
        self.undo.setEnabled(bool(self.pending))
        self.save_btn.setEnabled(available and not selecting and len(self.points)==4 and self.source!="sample")
        self.load_btn.setEnabled(available and not selecting)
        self.snap.setEnabled(available and not selecting)
        self.raw.setCursor(q.Qt.CrossCursor if selecting else q.Qt.ArrowCursor)
        if selecting:
            self.guide.setText(f"请点 {ORDER[len(self.pending)]} 号格的外角    ·    1 下 → 3 左 → 9 上 → 7 右")
        elif self.auto.isChecked():
            self.guide.setText("格线偏移时自动找角    ·    1 下 → 3 左 → 9 上 → 7 右    ·    不会自动写入配置")
        else:
            self.guide.setText("固定四角    ·    按机械臂格号选外角 1 → 3 → 9 → 7")

    def clear_source(self):
        self.source = self.source_name = ""
        self.frame = self.size_px = self.scanner = self.pending = None
        self.seq, self.points = 0, []
        self.raw.display(None)
        self.stream.setText("未连接")
        self.show_result(Result(reason="没有有效画面"))

    def toggle(self):
        if self.camera:
            self.disconnect("已断开摄像头")
            return
        dev = self.selector.currentData()
        if not dev or self.retiring:
            return
        self.clear_source()
        self.source, self.source_name = dev.source, dev.name
        self.camera = Camera(dev)
        self.started = monotonic()
        self.stream.setText("连接中…")
        self.note.setText("正在打开 " + dev.name)
        self.camera.start()
        self.controls()

    def disconnect(self, reason):
        self.camera.stop()
        self.retiring, self.camera = self.camera, None
        self.clear_source()
        self.note.setText(reason)
        self.show_result(Result(reason=reason))
        self.controls()

    def poll(self):
        self.game.timeout()
        if self.retiring and not self.retiring.is_alive():
            self.retiring = None
            self.controls()
        if not self.camera:
            return
        item = self.camera.latest
        if self.camera.error:
            self.disconnect(self.camera.error)
        elif not item:
            if monotonic()-self.started > 12:
                self.disconnect("连接超时，请检查设备或关闭占用摄像头的软件")
        elif monotonic()-item[1] > 1:
            self.disconnect("画面已过期，请重新连接")
        elif item[0] != self.seq:
            self.seq, stamp, self.frame = item
            self.process(stamp)

    def open_image(self, path=None, sample=False):
        if not path:
            path = w.QFileDialog.getOpenFileName(self, "选择棋盘照片", str(SAMPLES),
                                                  "照片 (*.png *.jpg *.jpeg *.bmp)")[0]
        if not path:
            return
        try:
            image = cv.imdecode(np.fromfile(str(path), np.uint8), cv.IMREAD_COLOR)
            if image is None:
                raise ValueError("无效图片")
        except (OSError, ValueError, cv.error) as exc:
            self.clear_source()
            self.note.setText(f"图片读取失败 · {exc}")
            self.controls()
            return
        self.clear_source()
        self.source = "sample" if sample else "image"
        self.source_name = "实拍样例" if sample else "离线图片"
        self.frame = image
        self.process()

    def profile_path(self):
        if self.source in ("image", "sample"):
            return self.config.with_name("vision_" + self.source + ".json")
        return self.config

    def params(self):
        return {key: s.value() for key, s in self.sliders.items()}

    def apply_params(self, values):
        self.loading = True
        for k, slider in self.sliders.items():
            slider.setValue(values[k])
        self.loading = False
        self.tune()

    def tune(self):
        if self.loading:
            return
        self.scanner = None
        if self.frame is not None and self.pending is None:
            self.note.setText("样例试调不写入相机配置" if self.source=="sample" else
                              "参数已调整，确认识别效果后保存配置")
            self.recompute()

    def load(self):
        try:
            points, params = load_profile(self.profile_path(), self.source, self.size_px)
        except (ValueError, OSError) as exc:
            self.note.setText("当前来源无配置，使用自动找角或手动标定" if isinstance(exc, FileNotFoundError)
                              else "未加载 · " + str(exc))
            return
        self.points = points
        self.apply_params(params)
        if self.source == "sample":
            self.note.setText("实拍样例   ·   4 号白棋，5 号黑棋。此页试调不会覆盖相机配置。")
        else:
            self.note.setText("已加载 " + self.profile_path().name + "   ·   请核对角标与格线")
        self.controls()

    def save(self):
        if self.pending is not None or self.frame is None or self.source=="sample":
            return
        try:
            save_profile(self.profile_path(), self.source, self.size_px, self.points,
                         self.params(), getpass.getuser())
            self.note.setText("已保存四角和识别参数   ·   " + self.profile_path().name)
        except (ValueError, OSError) as exc:
            self.note.setText("保存失败 · " + str(exc))

    def toggle_auto(self):
        self.controls()
        if self.frame is not None:
            self.note.setText("自动找角已开启" if self.auto.isChecked() else "已固定当前四角")
            self.recompute()

    def begin(self):
        self.pending = []
        self.scanner = None
        self.note.setText("按棋盘实物编号依次点四个外角，第四次点击后预览校正结果")
        self.recompute()
        self.controls()

    def pick(self, x, y):
        if self.pending is None:
            return
        self.pending.append((round(x, 2), round(y, 2)))
        if len(self.pending)==4:
            try:
                validate(self.pending, self.size_px, self.params())
            except ValueError as exc:
                self.pending.pop()
                self.note.setText(str(exc))
            else:
                self.points, self.pending = self.pending, None
                self.note.setText("实拍样例校正预览" if self.source=="sample" else
                                  "已校正，请核对格号与网格后保存配置")
        self.recompute()
        self.controls()

    def undo_corner(self):
        if self.pending:
            self.pending.pop()
            self.recompute()
            self.controls()

    def cancel_mark(self):
        self.pending = None
        self.note.setText("已取消本次标定，恢复原四角")
        self.recompute()
        self.controls()

    def recompute(self):
        self.scanner = None
        self.process()

    def process(self, stamp=None):
        if self.game.since is not None and stamp is not None and stamp < self.game.since:
            return
        size = self.frame.shape[1::-1]
        if self.size_px != size:
            self.points = []
            self.pending = self.scanner = None
            self.size_px = size
            self.stream.setText(f"{self.source_name}   {size[0]} × {size[1]}")
            self.loading = True
            for key, slider in self.sliders.items():
                slider.setValue(DEFAULTS[key])
            self.loading = False
            self.load()
            self.controls()
        auto = self.auto.isChecked()
        if self.pending is not None or (not self.points and not auto):
            result = Result(reason="请完成四角标定")
        else:
            if self.scanner is None:
                self.scanner = BoardScanner(self.points or None, size, self.params(), auto=auto)
            if self.camera is None:
                result = self.scanner.inspect(self.frame)
            elif stamp is not None:
                result = self.scanner.update(self.frame, self.seq, stamp)
            else:
                result = Result(reason="等待相机新帧")
            if self.scanner.relocated:
                current = self.scanner.points.tolist()
                if self.points != current:
                    self.points = current
                    self.controls()
                    self.guide.setText("已自动对齐四角    ·    1 下 → 3 左 → 9 上 → 7 右")
                    self.note.setText("已找到棋盘。请核对格号，自动定位不会覆盖已保存的标定。")
        self.raw.display(self.frame, self.points if self.pending is None else self.pending)
        if self.game.since is not None and stamp is not None:
            self.game.observe(result,stamp)
        self.show_result(result)

    def show_result(self, result):
        self.result = result
        self.game.set_ready(self.play_mode.isChecked() and self.camera is not None and
                            self.pending is None and self.scanner is not None and self.frame is not None)
        target = self.game.match.target if self.game.ready and result.cells else None
        self.raw.highlight = self.square.highlight = target
        self.raw.update()
        self.square.display(result.warped, margin=self.sliders["margin"].value())
        ok = result.status=="OK"
        self.copy_btn.setEnabled(ok)
        if ok:
            self.status.setText("稳定 · 3 帧一致" if self.camera else "单张图片")
            self.array.setText(str(result.board))
            self.reason.setText("按 1 → 9 输出    ·    0 空格    1 黑棋    2 白棋")
        else:
            self.status.setText("未输出")
            self.array.setText("UNKNOWN")
            self.reason.setText(result.reason[:49] + ("…" if len(result.reason)>49 else ""))
        self.reason.setToolTip(result.reason)
        self.status.setStyleSheet("color:#087166" if ok else "color:#995618")
        for i, chip in enumerate(self.chips):
            cell = result.cells[i] if result.cells else None
            value = cell.value if cell else None
            name, bg, fg = {None:("?", "#fff2d9","#914912"), 0:("空","#e3f3f1","#056558"),
                            1:("黑","#203340","white"), 2:("白","white","#152e39")}[value]
            chip.setText(f"{i+1}  {name}")
            border = "3px solid #eba900" if i+1 == target else "1px solid #cbdcdf"
            chip.setStyleSheet(f"background:{bg};color:{fg};border:{border};"
                               "border-radius:6px;font-weight:bold;")
            chip.setToolTip(cell.reason if cell else result.reason)
            fractions = (cell.black,cell.white,cell.blue) if cell else (None,)*3
            for field, fraction in zip(self.numbers[i],fractions):
                field.setText("—" if fraction is None else str(round(fraction*100)))

    def copy(self):
        if self.result.board is not None:
            w.QApplication.clipboard().setText(json.dumps(self.result.board))
            self.note.setText("已复制按 1～9 排列的棋盘数组")

    def snapshot(self):
        if self.frame is None:
            return
        directory = SAMPLES/datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        try:
            directory.mkdir(parents=True)
            for key, frame in (("raw",self.frame),("corrected",self.result.warped)):
                if frame is not None:
                    cv.imencode(".png",frame)[1].tofile(str(directory/(key+".png")))
            if self.result.warped is not None:
                if not self.square.grab().save(str(directory/"roi.png")):
                    raise OSError("无法保存格号预览")
            info = dict(source=self.source, size=self.size_px, corners=self.points,
                        params=self.params(), status=self.result.status, board=self.result.board,
                        reason=self.result.reason, truth=None)
            (directory/"result.json").write_text(json.dumps(info,ensure_ascii=False,indent=2),encoding="utf-8")
            self.note.setText("已保存样本   ·   experiments/vision/" + directory.name)
        except (OSError, cv.error, ValueError) as exc:
            self.note.setText("留样失败 · " + str(exc))

    def closeEvent(self, event):
        for reader in (self.camera, self.retiring):
            if reader:
                reader.stop()
                reader.join(1.5)
        event.accept()


if __name__=="__main__":
    w.QApplication.setAttribute(q.Qt.AA_EnableHighDpiScaling)
    app = w.QApplication(sys.argv)
    desk = VisionDesk(play="--play" in sys.argv)
    desk.show()
    sys.exit(app.exec_())
