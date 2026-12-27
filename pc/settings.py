from copy import deepcopy

from PyQt5 import QtWidgets as w

from .motion import check_pose, label, validate


class Settings(w.QDialog):
    def __init__(self, parent, cfg):
        super().__init__(parent)
        self.setWindowTitle("设备参数 • 断开连接后设置")
        self.cfg = cfg
        layout = w.QVBoxLayout(self)
        layout.setSpacing(12)
        layout.addWidget(w.QLabel("PCA9685  /  0x40  /  50 Hz     脉宽单位 µs"))
        layout.addWidget(w.QLabel("CH4 末端旋转停用。逐轴填写实测安全区间。使能时将直接输出 HOME。"))
        grid = w.QGridLayout()
        layout.addLayout(grid)
        self.axes = []
        for j, title in enumerate(("通道", "下限", "上限", "待机 HOME")):
            grid.addWidget(w.QLabel(title), 0, j)
        for i, limits in enumerate(cfg["limits"]):
            grid.addWidget(w.QLabel("CH" + str(i)), i+1, 0)
            fields = []
            home = cfg["poses"]["HOME"]
            for j, value in enumerate(limits + [home[i] if home else None]):
                field = w.QLineEdit("" if value is None else str(value))
                field.setPlaceholderText("待实测")
                grid.addWidget(field, i+1, j+1)
                fields.append(field)
            self.axes.append(fields)
        form = w.QFormLayout()
        layout.addLayout(form)
        self.pin = w.QComboBox()
        self.pin.addItem("请选择驱动信号线", None)
        for pin in range(2, 13):
            self.pin.addItem("D" + str(pin), pin)
            if pin == cfg["mag_pin"]:
                self.pin.setCurrentIndex(self.pin.count()-1)
        self.level = w.QComboBox()
        self.level.addItems(["请确认有效电平", "高电平吸合", "低电平吸合"])
        if cfg["active_high"] is not None:
            self.level.setCurrentIndex(1 if cfg["active_high"] else 2)
        form.addRow("电磁铁驱动引脚", self.pin)
        form.addRow("电磁铁驱动逻辑", self.level)
        self.operator = w.QLineEdit(cfg["operator"])
        form.addRow("标定人 / 台架", self.operator)
        self.waits = {}
        for key, title in (("settle_ms", "到位等待"), ("grip_ms", "吸合等待"), ("release_ms", "释放等待")):
            spin = w.QSpinBox()
            spin.setRange(50, 5000)
            spin.setValue(cfg[key])
            spin.setSuffix(" ms")
            form.addRow(title, spin)
            self.waits[key] = spin
        self.import_cells = w.QCheckBox("导入九宫格与取棋点草稿（清除路径验证记录）")
        if cfg["mode"] == "hardware" and cfg.get("cell_drafts"):
            layout.addWidget(self.import_cells)
        layout.addWidget(w.QLabel("修改设备参数将清除路径验证记录，保留范围内的已存点位。"))
        save = w.QPushButton("核对并保存")
        save.setObjectName("primary")
        save.clicked.connect(self.commit)
        layout.addWidget(save)

    def commit(self):
        try:
            cfg = deepcopy(self.cfg)
            rows = [[int(box.text()) for box in group] for group in self.axes]
            cfg["limits"] = [row[:2] for row in rows]
            cfg["poses"]["HOME"] = [row[2] for row in rows]
            cfg["operator"] = self.operator.text().strip()
            cfg["mag_pin"] = self.pin.currentData()
            cfg["active_high"] = [None, True, False][self.level.currentIndex()]
            for k, spin in self.waits.items():
                cfg[k] = spin.value()
            if self.import_cells.isChecked() and cfg["mode"] == "hardware":
                for key, draft in cfg.get("cell_drafts", {}).items():
                    if key not in {f"{i}_{h}" for i in [*range(1, 10), "PICK"] for h in "HL"}:
                        raise ValueError("九宫格草稿键名无效")
                    try:
                        check_pose(cfg, draft["us"])
                    except (KeyError, ValueError, TypeError) as exc:
                        raise ValueError(f"{label(key)} 草稿不能导入，请核对四轴值与实测限位") from exc
                    cfg["poses"][key] = draft["us"][:]
                cfg["verified"] = {}
            if cfg != self.cfg:
                cfg["verified"] = {}
            validate(cfg, cfg["mode"])
            self.result_cfg = cfg
            self.accept()
        except ValueError as exc:
            msg = str(exc)
            if "invalid literal" in msg:
                msg = "请完整填写四轴实测值（整数 µs）"
            w.QMessageBox.warning(self, "检查参数", msg)
