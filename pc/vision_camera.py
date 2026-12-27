"""DirectShow discovery and single-slot frame capture. No serial activity."""
import hashlib
import threading
from time import monotonic, sleep
from typing import NamedTuple

import cv2 as cv
from cv2_enumerate_cameras import enumerate_cameras


class Device(NamedTuple):
    index: int
    name: str
    source: str


def devices():
    items = []
    for info in enumerate_cameras(cv.CAP_DSHOW):
        identity = info.path or f"{info.name}:{info.index}"
        token = hashlib.sha256(identity.encode("utf8")).hexdigest()[:16]
        items.append(Device(info.index, info.name, f"{info.name}@{token}"))
    return items


class Camera(threading.Thread):
    def __init__(self, device):
        super().__init__(daemon=True)
        self.device = device
        self.stopping = threading.Event()
        self.latest = None
        self.error = ""

    def run(self):
        cap = None
        try:
            if self.device not in devices():
                raise RuntimeError("设备列表已变化，请刷新后重选")
            cap = cv.VideoCapture(self.device.index, cv.CAP_DSHOW)
            if not cap.isOpened():
                raise RuntimeError("无法打开摄像头，请关闭系统相机等占用程序")
            cap.set(cv.CAP_PROP_FRAME_WIDTH, 1280)
            cap.set(cv.CAP_PROP_FRAME_HEIGHT, 720)
            seq = 0
            while not self.stopping.is_set():
                ok, frame = cap.read()
                if not ok or frame is None or not frame.size:
                    raise RuntimeError("摄像头取帧失败，请检查连接后重连")
                seq += 1
                self.latest = (seq, monotonic(), frame)
        except Exception as exc:
            self.error = str(exc) or "摄像头异常"
        finally:
            if cap is not None:
                cap.release()

    def stop(self):
        self.stopping.set()

    def scan(self, scanner, timeout=2.0):
        """Blocking one-shot API for future callers outside the GUI thread."""
        from .vision import Result
        started = monotonic()
        scanner.reset()
        last = None
        result = Result(reason="尚未收到新帧")
        while monotonic()-started < timeout:
            if self.stopping.is_set() or self.error or not self.is_alive():
                return Result(reason=self.error or "摄像头未连接")
            frame = self.latest
            if frame and frame[0] != last and frame[1] >= started:
                last = frame[0]
                result = scanner.update(frame[2], last, frame[1])
                if result.status == "OK" and monotonic()-started < timeout:
                    return result
            sleep(.01)
        return Result(reason="扫描超时 · " + result.reason)
