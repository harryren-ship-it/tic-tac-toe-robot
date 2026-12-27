"""No UI or serial dependencies. Each plan is fully checked before dispatch."""
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[1] / "config"
# CH0..CH3 only. These are outer bounds, never defaults for measured limits.
RUN_BOUNDS = ((1000, 2400), (1000, 2520), (520, 2000), (945, 2000))
AXES = len(RUN_BOUNDS)
SITES = ["PICK"] + [str(i) for i in range(1, 10)]
PARENT = {"SAFE": "HOME"}
for site in SITES:
    PARENT[site + "_H"] = "SAFE"
    PARENT[site + "_L"] = site + "_H"
POINTS = ["HOME"] + list(PARENT)


def label(key):
    if key in ("HOME", "SAFE", None):
        return {"HOME": "待机 HOME", "SAFE": "安全过渡 SAFE", None: "示教中间位"}[key]
    site, height = key.split("_")
    return ("取棋点" if site == "PICK" else site + " 号格") + (" · 高位" if height == "H" else " · 低位")


def integer(value, low, high):
    return type(value) is int and low <= value <= high


def check_pose(cfg, values):
    if not isinstance(values, list) or len(values) != AXES:
        raise ValueError("需要 CH0～CH3 四个脉宽值")
    for i, (v, bounds) in enumerate(zip(values, cfg["limits"])):
        if None in bounds or not integer(v, *bounds):
            raise ValueError(f"CH{i} 脉宽超出已设范围")


def validate(cfg, mode, complete=True):
    try:
        if cfg["version"] != 1 or cfg["mode"] != mode:
            raise ValueError("配置版本或设备类型错误")
        if set(cfg["poses"]) != set(POINTS) or not isinstance(cfg["verified"], dict):
            raise ValueError("配置缺少点位或路径表")
        for key in ("settle_ms", "grip_ms", "release_ms"):
            if not integer(cfg[key], 50, 5000):
                raise ValueError("等待时间应为 50～5000 ms")
        if len(cfg["limits"]) != AXES:
            raise ValueError("需要 CH0～CH3 四组限位")
        # Teaching checks the approved HOME separately. Controller.arm revalidates fully.
        if not complete and cfg["limits"] == [[None, None]] * AXES and all(
                cfg["poses"][key] is None for key in PARENT) and not cfg["verified"]:
            home = cfg["poses"]["HOME"]
            if home is not None:
                check_pose({"limits": RUN_BOUNDS}, home)
            return
        for i, (low, high) in enumerate(cfg["limits"]):
            floor, ceiling = RUN_BOUNDS[i]
            if not (integer(low, floor, ceiling-1) and integer(high, low + 1, ceiling)):
                raise ValueError(f"请填写 CH{i} 实测上下限，保护范围 {floor}～{ceiling} µs")
        if not integer(cfg["mag_pin"], 2, 12) or type(cfg["active_high"]) is not bool:
            raise ValueError("请先核对电磁铁驱动引脚和有效电平")
        if not cfg["operator"].strip():
            raise ValueError("请填写标定人")
        if cfg["poses"]["HOME"] is None:
            raise ValueError("请先设置与实物一致的 HOME")
        for pose in cfg["poses"].values():
            if pose is not None:
                check_pose(cfg, pose)
        for edge, record in cfg["verified"].items():
            a, b = edge.split(">")
            if a not in POINTS or b not in POINTS or route(a, b) != [b]:
                raise ValueError("验证记录中的路径无效")
            if not integer(record["speed"], 20, 500) or record != proof(cfg, a, b, record["speed"]):
                raise ValueError("点位或限位与验证记录不符，请重新验证")
    except (AttributeError, KeyError, TypeError, IndexError) as exc:
        raise ValueError("点位配置格式有误，请检查备份") from exc


def read_config(path, mode):
    cfg = json.loads(path.read_text(encoding="utf-8"))
    validate(cfg, mode, complete=False)
    return cfg


def save_config(path, cfg):
    mode = "sim" if path.name == "simulation.json" else "hardware"
    validate(cfg, mode)
    _write_config(path, cfg)


def _write_config(path, cfg):
    cfg["updated"] = datetime.now().isoformat(timespec="seconds")
    content = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
    previous = path.read_bytes() if path.exists() else None
    if previous is not None:
        path.with_suffix(".json.bak").write_bytes(previous)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(content.encode("utf-8"))
        temp.flush()
        os.fsync(temp.fileno())
    try:
        if (path.read_bytes() if path.exists() else None) != previous:
            raise ValueError("配置已被外部修改，请重新加载")
        os.replace(temp.name, path)
    finally:
        if os.path.exists(temp.name):
            os.unlink(temp.name)


def ancestry(key):
    if key not in POINTS:
        raise ValueError("当前为中间位，请先示教点动至已保存点位")
    chain = [key]
    while chain[-1] != "HOME":
        chain.append(PARENT[chain[-1]])
    return chain


def route(start, end):
    left, right = ancestry(start), ancestry(end)
    common = next(node for node in left if node in right)
    return left[1:left.index(common)+1] + list(reversed(right[:right.index(common)]))


def proof(cfg, start, end, speed):
    return dict(speed=speed, start=cfg["poses"][start], end=cfg["poses"][end],
                limits=cfg["limits"], settle=cfg["settle_ms"])


def change_pose(cfg, name, values):
    check_pose(cfg, values)
    if cfg["poses"][name] != values:
        cfg["poses"][name] = values[:]
        cfg["verified"] = {k: v for k, v in cfg["verified"].items() if name not in k.split(">")}


def pose_at(cfg, key):
    values = cfg["poses"][key]
    if values is None:
        raise ValueError(label(key) + " 还未示教")
    check_pose(cfg, values)
    return values


def duration(start, end, speed):
    if not integer(speed, 20, 500):
        raise ValueError("速度设置无效")
    # The cubic smoothstep peaks at 1.5 times the mean velocity.
    delta = max(abs(a-b) for a, b in zip(start, end))
    return max(300, (1500 * delta + speed - 1) // speed)


def move_to(cfg, start, end, speed):
    plan = []
    for node in route(start, end):
        a, b = pose_at(cfg, start), pose_at(cfg, node)
        if (start.endswith("_L") or node.endswith("_L")) and a == b:
            raise ValueError("高低位完全相同，请重新示教")
        record = cfg["verified"].get(start + ">" + node)
        if not record or record != proof(cfg, start, node, record["speed"]):
            raise ValueError("请先在示教页试走并确认 " + label(start) + " → " + label(node))
        if speed > record["speed"]:
            raise ValueError(f"此段只验证到 {record['speed']} µs/s，请降低速度或重新试走")
        plan.append(("MOVE", node, duration(a, b, speed), b))
        start = node
    return plan


def place(cell, cfg, start, speed, magnet=False):
    if not integer(cell, 1, 9) or magnet:
        raise ValueError("请选择 1～9 格，并确认电磁铁已关闭")
    plan = move_to(cfg, start, "HOME", speed)
    plan += move_to(cfg, "HOME", "PICK_L", speed)
    plan.append(("MAG", True))
    plan += move_to(cfg, "PICK_L", str(cell) + "_L", speed)
    plan.append(("MAG", False))
    plan += move_to(cfg, str(cell) + "_L", "HOME", speed)
    return plan
