"""Board recognition on BGR frames. No camera, GUI or actuator imports."""
import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from time import monotonic
from typing import List, Optional

import cv2 as cv
import numpy as np

SIDE = 360
CELL = SIDE // 3
ORDER = (1, 3, 9, 7)
DEST = np.float32([[0, 0], [SIDE-1, 0], [SIDE-1, SIDE-1], [0, SIDE-1]])
# (UI caption, minimum, maximum, default)
SLIDERS = {
    "margin": ("格内缩进 %", 6, 16, 9),
    "blue_s": ("蓝底最低 S", 20, 120, 48),
    "dark_pct": ("黑棋相对亮度 %", 35, 82, 63),
    "white_v": ("白棋最低 V", 75, 235, 110),
    "white_s": ("白棋最高 S", 15, 130, 75),
    "area_pct": ("棋子最小占比 %", 8, 38, 19),
}
DEFAULTS = {k: spec[-1] for k, spec in SLIDERS.items()}
CONFIG = Path(__file__).resolve().parents[1] / "config" / "vision.json"


@dataclass
class Cell:
    value: Optional[int]
    black: float
    white: float
    blue: float
    reason: str = ""


@dataclass
class Result:
    status: str = "UNKNOWN"
    board: Optional[List[int]] = None
    reason: str = ""
    cells: list = field(default_factory=list)
    warped: Optional[np.ndarray] = None


def validate(points, size, params):
    if not isinstance(size, (tuple, list)) or len(size) != 2 or any(
            type(v) is not int or v < 90 or v > 16384 for v in size):
        raise ValueError("画面尺寸不支持")
    if not isinstance(params, dict) or params.keys() != SLIDERS.keys():
        raise ValueError("识别参数不完整")
    for key, (_, low, high, _) in SLIDERS.items():
        if type(params[key]) is not int or not low <= params[key] <= high:
            raise ValueError("参数超出范围 " + key)
    try:
        a = np.asarray(points, dtype=np.float32)
    except (ValueError, TypeError, OverflowError):
        raise ValueError("四角坐标无效")
    if a.shape != (4, 2) or not np.isfinite(a).all() or (a < 0).any() or (a >= size).any():
        raise ValueError("请在画面内标出棋盘四角")
    edges = np.roll(a, -1, axis=0) - a
    lengths = np.linalg.norm(edges, axis=1)
    if not cv.isContourConvex(a) or cv.contourArea(a) < 90**2 or lengths.min() < 60:
        raise ValueError("四角交叉、重叠或过小，请按 1 → 3 → 9 → 7 重新点选")
    unit = edges / lengths[:, None]
    if np.abs((unit * np.roll(unit, 1, axis=0)).sum(axis=1)).max() > .94:
        raise ValueError("角度过小，检查四角顺序或相机视角")
    return a


def save_profile(path, source, size, points, params, operator):
    pts = validate(points, size, params)
    data = dict(version=1, source=source, size=list(size), corners=pts.tolist(),
                params=dict(params), order=list(ORDER), operator=operator,
                updated=datetime.now().isoformat(timespec="seconds"))
    path = Path(path)
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=str(path.parent), delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(str(tmp), str(path))
    finally:
        if tmp.exists():
            tmp.unlink()


def load_profile(path, source, size):
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.get("version") != 1 or data.get("order") != list(ORDER):
        raise ValueError("视觉配置版本或角点顺序错误")
    if data.get("source") != source or data.get("size") != list(size):
        raise ValueError("来源或分辨率与配置不同，请重新标定")
    pts = validate(data.get("corners"), size, data.get("params"))
    return [tuple(p) for p in pts.tolist()], data["params"]


def _grid_visible(v):
    # Inner separators must remain on both expected axes after rectification.
    for a in (v, v.T):
        for n in (CELL, CELL*2):
            ref = (np.median(a[n-17:n-10]) + np.median(a[n+10:n+17])) * .5
            line = np.min(np.median(a[n-6:n+7], axis=1))
            if ref < 12 or line > ref*.83:
                return False
    return True


def _separators(gray):
    """Fit two long, narrow, dark strokes. A piece is wide and only spans one cell."""
    # Predict brightness from both sides of a stroke, scoring only local minima.
    v = gray.astype(np.float32)
    ref = np.minimum(np.roll(v, 11, axis=1), np.roll(v, -11, axis=1))
    contrast = np.clip((ref-v)/np.maximum(ref, 15), 0, .45)
    y = np.arange(10, SIDE-10, 4)
    # The outer frame is much fainter than the internal lines on the printed mat.
    # Search in rectified coordinates for small changes of position, tilt and size.
    drift = np.arange(-32,33,2)
    shift = np.arange(-45,46)
    dx = np.rint(drift[:,None]*(y-SIDE/2)/(SIDE/2)).astype(int)
    bank = dx[:,None,:] + shift[None,:,None]
    peaks = []
    for n in (CELL, 2*CELL):
        response = contrast[y, n+bank]
        scores = response.mean(axis=2)
        a,b = np.unravel_index(scores.argmax(), scores.shape)
        line = response[a,b]
        if scores[a,b] < .14 or np.mean(line > .12) < .64:
            return None
        if any(np.mean(part > .1) < .35 for part in np.array_split(line, 3)):
            return None
        # Average the ridge, so a perfectly flat dark stripe is not fit to its edge.
        wt = np.maximum(scores - scores[a,b]*.94, 0)
        peaks.append((n + np.average(shift,weights=wt.sum(axis=0)),
                      np.average(drift,weights=wt.sum(axis=1))/(SIDE/2)))
    (p,a),(r,b) = peaks
    if not .82*CELL < r-p < 1.18*CELL or abs(a-b) > .075:
        return None
    return (p+r)/2, (r-p)/CELL, (a+b)/2


def _align(frame, anchor):
    # In this view the remaining displacement is approximately affine. Infer
    # the outer corners from the four strong separators, keeping the original
    # perspective and the ordering of the taught grid.
    to_source = cv.getPerspectiveTransform(DEST, anchor)
    crop = cv.warpPerspective(frame, to_source, (SIDE,SIDE),
                              flags=cv.INTER_LINEAR | cv.WARP_INVERSE_MAP)
    gray = cv.GaussianBlur(cv.cvtColor(crop,cv.COLOR_BGR2GRAY),(5,5),1)
    xs, ys = _separators(gray), _separators(gray.T)
    if xs is None or ys is None:
        return None
    cx, sx, kx = xs
    cy, sy, ky = ys
    local = (DEST - SIDE/2) * (sx,sy) + (cx-SIDE/2,cy-SIDE/2)
    transform = np.array([[1,kx],[ky,1]])/(1-kx*ky)
    quad = np.float32(local @ transform.T + SIDE/2)
    return cv.perspectiveTransform(quad[:,None,:],to_source)[:,0,:]


def _outlines(frame, anchor):
    # Cold start. Normalize the camera and high-resolution screenshot to a
    # common working size before closing small gaps in the thin outer border.
    scale = min(1.,720/frame.shape[0],1400/frame.shape[1])
    small = cv.resize(frame,None,fx=scale,fy=scale,interpolation=cv.INTER_AREA)
    gray = cv.cvtColor(small,cv.COLOR_BGR2GRAY)
    kernel = cv.getStructuringElement(cv.MORPH_ELLIPSE,(17,17))
    ink = cv.morphologyEx(gray,cv.MORPH_BLACKHAT,kernel)
    for threshold in (15,9,22,5):
        binary = cv.morphologyEx(np.uint8(ink>threshold),cv.MORPH_CLOSE,np.ones((5,5),np.uint8))
        for c in cv.findContours(binary,cv.RETR_LIST,cv.CHAIN_APPROX_SIMPLE)[-2]:
            if not .018*gray.size < cv.contourArea(c) < .74*gray.size:
                continue
            poly = cv.approxPolyDP(c,.022*cv.arcLength(c,True),True)
            if len(poly)!=4 or not cv.isContourConvex(poly):
                continue
            pts = poly[:,0,:].astype(np.float32)/scale
            lens = np.linalg.norm(pts-np.roll(pts,1,axis=0),axis=1)
            if lens.min() < .63*lens.max():
                continue
            if anchor is None:
                # A bare square has no inherent orientation. Only accept the
                # known diamond layout, with distinct bottom/left/top/right.
                directions = (pts[:,1],-pts[:,0],-pts[:,1],pts[:,0])
                if any(np.diff(np.sort(d)[-2:])[0] < lens.mean()*.20 for d in directions):
                    continue
                ids = [d.argmax() for d in directions]
            else:
                distances = np.linalg.norm(anchor[:,None,:]-pts[None,:,:],axis=2)
                ids = distances.argmin(axis=1)
                if distances.min(axis=1).max() > lens.mean()*.38:
                    continue
            if len(set(ids))==4:
                yield pts[ids]


def _verified(frame, pts):
    if pts is None:
        return False
    try:
        validate(pts,frame.shape[1::-1],DEFAULTS)
    except ValueError:
        return False
    board = cv.warpPerspective(frame,cv.getPerspectiveTransform(pts,DEST),(SIDE,SIDE))
    hsv = cv.cvtColor(cv.GaussianBlur(board,(11,11),2.4),cv.COLOR_BGR2HSV)
    if not _grid_visible(hsv[:,:,2]):
        return False
    # Reject unrelated quadrilaterals, heavy occlusion and off-frame guesses.
    blue = cv.inRange(hsv,(55,35,5),(137,255,255)) > 0
    return bool((blue.reshape(3,CELL,3,CELL).mean(axis=(1,3)) > .13).all())


def find_corners(frame, reference=None):
    """Return 1,3,9,7 outside corners in original pixels, or None if uncertain."""
    if (not isinstance(frame,np.ndarray) or frame.dtype!=np.uint8 or
            frame.ndim!=3 or frame.shape[2]!=3 or min(frame.shape[:2])<90):
        return None
    try:
        anchor = None
        if reference is not None:
            anchor = validate(reference,frame.shape[1::-1],DEFAULTS)
            pts = _align(frame,anchor)
            if _verified(frame,pts):
                return pts
        matches = []
        for proposal in _outlines(frame,anchor):
            # Weaker thresholds can attach a wire or a shadow to the same
            # outer frame. Prefer the first verified outline at that location.
            if any(np.linalg.norm(proposal-p,axis=1).max() < .23*np.sqrt(cv.contourArea(p))
                   for p in matches):
                continue
            pts = _align(frame,proposal)
            if not _verified(frame,pts):
                continue
            if matches and np.linalg.norm(pts-matches[0],axis=1).max() > 12:
                return None
            matches.append(pts)
        return matches[0] if matches else None
    except (cv.error, ValueError):
        return None


def classify(roi, p):
    h, s, v = cv.split(roi)
    background = (h >= 55) & (h <= 137) & (s >= p["blue_s"]) & (v >= 5)
    if background.mean() < .12:
        return Cell(None, 0, 0, float(background.mean()), "蓝底不足或被遮挡")
    # Estimate local board brightness without relying on one global exposure.
    ref = float(np.percentile(v[background], 70))
    if ref < 13:
        return Cell(None, 0, 0, float(background.mean()), "光线不足")
    # Dark but still saturated blue commonly occurs on the shaded board.
    threshold = ref*p["dark_pct"]/100
    dark = (v < threshold) & (~background | (s < 95) | (v < threshold*.70))
    white = (s <= p["white_s"]) & (v >= p["white_v"]) & (v > ref*.88)
    blue = background & ~dark & ~white
    b, w, sky = (float(a.mean()) for a in (dark, white, blue))

    def result(value, reason=""):
        return Cell(value, b, w, sky, reason)

    if min(b, w) > .07:
        return result(None, "黑白冲突")
    if max(b, w) < .075 and sky >= .87:
        return result(0)
    if max(b, w) < p["area_pct"]/100:
        return result(None, "颜色不明或占比偏小")
    if sky < .16 or max(b, w) > .76 or sky+b+w < .81:
        return result(None, "遮挡或面积异常")
    mask = np.uint8(dark if b > w else white)
    mask = cv.morphologyEx(mask, cv.MORPH_OPEN, np.ones((3, 3), np.uint8))
    contours = cv.findContours(mask, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)[-2]
    if not contours:
        return result(None, "轮廓不清")
    contour = max(contours, key=cv.contourArea)
    area = cv.contourArea(contour)
    x, y, width, height = cv.boundingRect(contour)
    perimeter = cv.arcLength(contour, True)
    if (area < .80*max(b, w)*mask.size or min(width, height) < .61*max(width, height)
            or 4*np.pi*area < .53*perimeter**2
            or abs(x+width/2-mask.shape[1]/2) > mask.shape[1]*.30
            or abs(y+height/2-mask.shape[0]/2) > mask.shape[0]*.30):
        return result(None, "轮廓偏离或不完整")
    return result(1 if b > w else 2)


def analyze(frame, points, params=None):
    """Single-frame diagnosis, caller provides source coordinates in ORDER."""
    if (not isinstance(frame, np.ndarray) or frame.dtype != np.uint8 or
            frame.ndim != 3 or frame.shape[2] != 3 or not frame.size):
        return Result(reason="没有有效的 BGR 画面")
    p = DEFAULTS if params is None else params
    try:
        pts = validate(points, frame.shape[1::-1], p)
        matrix = cv.getPerspectiveTransform(pts, DEST)
        board = cv.warpPerspective(frame, matrix, (SIDE, SIDE))
        hsv = cv.cvtColor(cv.GaussianBlur(board, (11, 11), 2.4), cv.COLOR_BGR2HSV)
        if not _grid_visible(hsv[:, :, 2]):
            return Result(reason="格线位置或清晰度异常，请检查遮挡与标定", warped=board)
        m = round(CELL*p["margin"]/100)
        cells = []
        for i in range(9):
            x, y = i%3*CELL, i//3*CELL
            cells.append(classify(hsv[y+m:y+CELL-m, x+m:x+CELL-m], p))
        bad = [f"{i} 号{cell.reason}" for i, cell in enumerate(cells, 1) if cell.value is None]
        if bad:
            return Result(reason="，".join(bad), cells=cells, warped=board)
        return Result("OK", [c.value for c in cells], "", cells, board)
    except (ValueError, cv.error) as exc:
        return Result(reason=str(exc))


class BoardScanner:
    """Only fresh frames count. Never publish the last board on a failed scan."""
    def __init__(self, points, size, params=None, auto=True):
        self.size = tuple(size)
        self.params = dict(DEFAULTS if params is None else params)
        self.auto = auto
        self.points = None if auto and points is None else validate(points, self.size, self.params).copy()
        self.reference = self.points
        self.relocated = False
        self.reset()

    def reset(self):
        self.previous = self.last_seq = self.last_time = None
        self.count = 0
        self.search_after = 0

    def inspect(self, frame, live=False):
        """Use fixed corners while the grid fits. Never chase piece-color errors."""
        result = (analyze(frame,self.points,self.params) if self.points is not None
                  else Result(reason="等待自动定位棋盘"))
        if not self.auto or result.cells or (self.points is not None and result.warped is None):
            return result
        result.reason = "未找到可靠格线，请检查遮挡、光线或手动标定"
        if live and monotonic() < self.search_after:
            return result
        candidate = find_corners(frame,self.reference)
        if candidate is None:
            self.search_after = monotonic()+.25
            return result
        corrected = analyze(frame,candidate,self.params)
        if corrected.board is None:
            return result
        self.points = candidate
        if self.reference is None:
            self.reference = candidate
        self.relocated = True
        self.count = 0
        self.previous = None
        return corrected

    def update(self, frame, seq, captured=None):
        now = monotonic()
        stamp = now if captured is None else captured
        if (self.last_seq is not None and seq <= self.last_seq) or not 0 <= now-stamp <= 1:
            self.count = 0
            return Result(reason="画面过期或重复")
        if self.last_time is not None and stamp-self.last_time > 1:
            self.count = 0
        self.last_seq, self.last_time = seq, stamp
        if not isinstance(frame, np.ndarray) or frame.shape[1::-1] != self.size:
            self.count = 0
            return Result(reason="取帧失败或分辨率变更")
        result = self.inspect(frame,live=True)
        if result.board is None:
            self.count = 0
            return result
        current = tuple(result.board)
        self.count = min(3, self.count+1) if current == self.previous else 1
        self.previous = current
        if self.count < 3:
            return Result(reason=f"等待稳定 {self.count}/3", cells=result.cells, warped=result.warped)
        return result
