"""Teach the board and fixed pickup site. Selecting and saving never move the arm."""
from copy import deepcopy
from datetime import datetime

from PyQt5 import QtWidgets as w

from .bench import check_site
from .motion import RUN_BOUNDS, _write_config, check_pose, label, read_config, validate


class BoardPanel(w.QFrame):
    def __init__(self, desk, path, limits):
        super().__init__(desk)
        self.desk, self.path, self.limits = desk, path, limits
        self.cell = 5
        self.setObjectName("board")
        self.setStyleSheet("""
            QFrame#board {background:white; border:1px solid #c9d9df; border-radius:8px}
            QFrame#board QLabel {background:white}
            QPushButton#square {padding:5px; font-size:11pt; font-weight:bold}
            QPushButton#square:checked {background:#00695f; color:white; border-color:#00695f}
            QLabel#progress {color:#00695f; font-weight:bold; font-size:12pt}
        """)
        layout = w.QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(8)
        self.progress = w.QLabel()
        self.progress.setObjectName("progress")
        layout.addWidget(self.progress)
        layout.addWidget(w.QLabel("俯视方向 · 点格子只选位置"))
        grid = w.QGridLayout()
        layout.addLayout(grid)
        self.cells = {}
        for i in range(1, 10):
            btn = w.QPushButton()
            btn.setObjectName("square")
            btn.setCheckable(True)
            btn.setMinimumSize(72, 57)
            btn.clicked.connect(lambda _, cell=i: self.select(cell))
            grid.addWidget(btn, (i-1)//3, (i-1)%3)
            self.cells[i] = btn
        pick = w.QPushButton()
        pick.setObjectName("square")
        pick.setCheckable(True)
        pick.clicked.connect(lambda: self.select("PICK"))
        grid.addWidget(pick, 3, 0, 1, 3)
        self.cells["PICK"] = pick
        self.height = w.QComboBox()
        self.height.addItems(["高位  ·  目标正上方", "低位  ·  棋子上表面"])
        self.height.setCurrentIndex(1)
        layout.addWidget(self.height)
        self.reference = w.QLabel()
        self.reference.setWordWrap(True)
        layout.addWidget(self.reference)
        self.recall = w.QPushButton()
        self.recall.clicked.connect(self.go_low)
        layout.addWidget(self.recall)
        layout.addStretch()
        self.hint = w.QLabel()
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.save = w.QPushButton()
        self.save.setObjectName("go")
        self.save.clicked.connect(self.record)
        layout.addWidget(self.save)
        layout.addWidget(w.QLabel("选格和保存均不会移动机械臂。"))
        try:
            cfg = read_config(path, "hardware")
            self.drafts = cfg.get("cell_drafts", {})
            for key, record in self.drafts.items():
                if key not in {f"{i}_{h}" for i in self.cells for h in "HL"}:
                    raise ValueError("九宫格草稿键名无效")
                check_pose({"limits": limits}, record["us"])
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            self.desk.log("无法读取实机配置，禁止保存 · " + str(exc))
            self.drafts = {}
            self.setEnabled(False)
        if all(f"{i}_{h}" in self.drafts for i in range(1,10) for h in "HL") and (
                "PICK_L" not in self.drafts or "PICK_H" not in self.drafts):
            self.cell = "PICK"
            self.height.setCurrentIndex(0 if "PICK_L" in self.drafts else 1)
        self.height.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def key(self):
        return f"{self.cell}_" + ("L" if self.height.currentIndex() else "H")

    def select(self, cell):
        self.cell = cell
        self.refresh()
        self.desk.render()

    def refresh(self):
        self.progress.setText(f"采点进度    {len(self.drafts)} / 20")
        for i, btn in self.cells.items():
            high = "高" if f"{i}_H" in self.drafts else "·"
            low = "低" if f"{i}_L" in self.drafts else "·"
            btn.setText(f"取棋点 PICK     {high}   {low}" if i == "PICK" else f"{i}\n{high}   {low}")
            btn.setChecked(i == self.cell)
        key = self.key()
        rows = []
        for h, name in (("H", "高"), ("L", "低")):
            entry = self.drafts.get(f"{self.cell}_{h}")
            values = "  ".join(map(str, entry["us"])) if entry else "未采集"
            rows.append(f"{name}    {values}")
        self.reference.setText("已存草稿  CH0 → CH3（µs）\n" + "\n".join(rows))
        self.recall.setText(f"走到{label(str(self.cell) + '_L')} → 示教高位")
        self.save.setText(("更新 " if key in self.drafts else "记录 ") + label(key))
        self.update_ready()

    def update_ready(self):
        s = self.desk.session
        moving = bool(s and s.busy_motion)
        for btn in self.cells.values():
            btn.setEnabled(not moving)
        self.height.setEnabled(not moving)
        low = f"{self.cell}_L"
        if moving:
            tip = "走位中，请观察机械臂"
        elif low not in self.drafts:
            tip = "该格还没有低位记录"
        elif self.cell == "PICK" and (not s or not s.supports_cycle):
            tip = "取棋点重放需要 CAL4 7 或更新固件"
        elif not s or not s.supports_low:
            tip = "需连接 CAL4 5 或更新固件"
        elif not s.allowed or None in s.values:
            tip = "等待四路指令确认"
        elif any(k.endswith("_L") and k != low and d["us"] == s.values for k,d in self.drafts.items()):
            tip = "请先手动抬离上一格低位，确认路径有净空"
        else:
            tip = ""
        self.recall.setEnabled(not tip)
        self.recall.setToolTip(tip or "核对并确认后，低速走到已保存的低位")
        if not s or not s.allowed:
            reason = "等待连接或指令确认" if not s or s.state != "已锁定" else "已锁定，不可采点"
        elif None in s.values:
            reason = "等待四路均有已确认的指令值"
        elif any(r["us"] == s.values for key, r in self.drafts.items() if key != self.key()):
            reason = "姿态与其他点相同，请核对位置"
        else:
            reason = ""
        self.save.setEnabled(not reason)
        if moving:
            self.hint.setText("正在走位，按 Esc 请求停止")
        elif s and s.values == self.drafts.get(low, {}).get("us") and self.key().endswith("_H"):
            self.hint.setText("已选高位，先微调 CH1，确认抬升并保持对中")
        else:
            self.hint.setText(reason or "目视确认姿态稳定、对准目标后记录")
        return not reason

    def go_low(self):
        s, cell = self.desk.session, self.cell
        if not self.recall.isEnabled() or not s or not s.allowed:
            return
        start = s.values[:]
        target = self.drafts[f"{cell}_L"]["us"][:]
        if start != target:
            prompt = (f"低速走到{label(str(cell) + '_L')}，随后切换到高位记录？\n"
                      f"起点 {start} µs\n目标 {target} µs\n"
                      "四轴同时插补，不会自动抬升或避障。\n"
                      "请确认实物与起点相符、这段路径已经试过、棋盘和工作区已清空、"
                      "磁铁断电且可随时断动力。路径不确定请取消，先手动点动。")
            if not self.desk.ask(prompt):
                return
        try:
            if s is not self.desk.session or cell != self.cell or s.values != start or not s.allowed:
                raise ValueError("会话或起点已变化")
            cfg = read_config(self.path, "hardware")
            if cfg.get("cell_drafts") != self.drafts or self.drafts[f"{cell}_L"]["us"] != target:
                raise ValueError("点位已变化，请重新打开示教工具核对")
            s.recall_low(cell, self.drafts)
        except (OSError, ValueError) as exc:
            self.desk.log("未走位 · " + str(exc))
        self.desk.render()

    def record(self):
        if not self.isEnabled() or not self.update_ready():
            return
        s = self.desk.session
        key, values = self.key(), s.values[:]
        text = f"确认实际姿态对应 {label(key)}？\nCH0 → CH3  {values} µs\n"
        if key in self.drafts:
            text += "将替换原草稿 " + str(self.drafts[key]["us"]) + "。\n"
        try:
            check_site(self.cell, values, self.limits)
        except ValueError as exc:
            text += f"只能保存草稿，无法重放或验收。{exc}\n"
        if any(not lo <= v <= hi for v, (lo, hi) in zip(values, RUN_BOUNDS)):
            text += "有数值超出正式调试台范围。无视觉验收会另行检查示教范围。\n"
        if not self.desk.ask(text + "仅保存，机械臂不会移动。"):
            return
        if s is not self.desk.session or key != self.key() or not self.update_ready() or s.values != values:
            self.desk.log("状态已变化，未保存点位")
            return
        try:
            check_pose({"limits": self.limits}, values)
            cfg = read_config(self.path, "hardware")
            if cfg.get("cell_drafts", {}) != self.drafts:
                raise ValueError("另一窗口修改了草稿，请重新加载")
            drafts = deepcopy(self.drafts)
            drafts[key] = {"us": values, "time": datetime.now().isoformat(timespec="seconds")}
            cfg["cell_drafts"] = drafts
            validate(cfg, "hardware", complete=False)
            _write_config(self.path, cfg)
        except (OSError, ValueError) as exc:
            self.desk.log("未保存 · " + str(exc))
            return
        self.drafts = drafts
        for table in (s.approved, s.passed):
            if self.cell == "PICK":
                table.clear()
            else:
                table.pop(self.cell, None)
        self.desk.log(f"已记录 {label(key)}  {values} µs")
        self.refresh()
