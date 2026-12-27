"""Keep OpenCV and camera acquisition outside both arm control processes."""
import sys
from pathlib import Path

from PyQt5.QtCore import QProcess
from PyQt5.QtWidgets import QMessageBox


def open_vision(parent):
    if not QProcess.startDetached(sys.executable, ["-B", "-m", "pc.vision_ui"],
                                  str(Path(__file__).resolve().parents[1])):
        QMessageBox.warning(parent, "视觉调试", "启动失败，请运行项目目录中的启动视觉调试.cmd。")
