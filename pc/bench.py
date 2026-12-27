"""One supervised, camera-free pickup cycle using the selected taught poses."""
import json

from .motion import check_pose, integer, label


def fast_trials(path, cfg, home, limits):
    """Reconstruct the last verified 3x dry/live pair per cell, never promote drafts."""
    if not path.exists():
        return {}
    signatures = {i:Cycle(cfg,i,home,limits,True,300).signature for i in range(1,10)}
    dry, verified = set(), {}
    try:
        with path.open(encoding="utf8") as records:
            for line in records:
                trial = json.loads(line)
                if trial.get("firmware")!="CAL4 9" or trial.get("empty_speed_pct")!=300:
                    continue
                cell = trial["cell"]
                if not integer(cell,1,9):
                    return {}
                verified.pop(cell,None)
                if (trial.get("operator_passed") is not True or
                        trial["route"] != json.loads(json.dumps(signatures[cell]))):
                    dry.discard(cell)
                elif trial["live"] is False:
                    dry.add(cell)
                elif trial["live"] is True and cell in dry:
                    verified[cell] = signatures[cell]
    except (OSError,ValueError,TypeError,AttributeError,KeyError):
        return {}
    return verified


def wire_site(cell):
    if cell == "PICK":
        return 10
    if not integer(cell, 1, 9):
        raise ValueError("请指定 1～9 号目标格")
    return cell


def check_site(cell, values, limits):
    site = wire_site(cell)
    check_pose({"limits": limits}, values)
    if values[2] < (425 if site in (3, 6, 9) else 500):
        raise ValueError("CH2 超出重放范围，右列最低 425 µs，其余位置最低 500 µs")


def move_time(a, b, home=False, speed=100):
    delta = max(abs(x-y) for x,y in zip(a,b))
    nominal_ms = delta * (20 if home else 15)
    return max(1200 if home else 800, (nominal_ms*100 + speed-1)//speed)/1000


class Cycle:
    def __init__(self, cfg, cell, home, limits, live, speed=100):
        if type(speed) is not int or speed not in (100, 150, 200, 300):
            raise ValueError("不支持的取放速度")
        self.speed = speed
        if not integer(cell, 1, 9):
            raise ValueError("请选择棋盘目标格")
        if cfg["poses"]["HOME"] != list(home):
            raise ValueError("HOME 与定稿不一致")
        if cfg.get("mag_pin") not in (None, 9) or cfg.get("active_high") is False:
            raise ValueError("配置与 D9 高电平吸合不一致，请先核对接线")
        self.cell, self.live = cell, live
        self.settle = max(0.4, cfg["settle_ms"]/1000)
        self.grip, self.release = cfg["grip_ms"]/1000, cfg["release_ms"]/1000
        poses = {"HOME":list(home)}
        for site in ("PICK", cell):
            for height in "HL":
                key = f"{site}_{height}"
                try:
                    values = cfg["cell_drafts"][key]["us"]
                    check_site(site, values, limits)
                    if cfg["limits"] != [[None,None]]*4:
                        check_pose(cfg, values)
                except (KeyError, TypeError, ValueError) as exc:
                    raise ValueError(f"{label(key)} 未记录或超限 · {exc}") from exc
                if values in poses.values():
                    raise ValueError(f"{label(key)} 与其他姿态重复")
                poses[key] = values[:]
        self.signature = (cell, tuple(tuple(v) for v in poses.values()),
                          self.settle, self.grip, self.release)
        if speed != 100:
            self.signature += (speed,)
        self.steps = []
        current = poses["HOME"]
        holding, seconds = False, 0
        for key in ("PICK_H","PICK_L","ON","PICK_H",f"{cell}_H",f"{cell}_L",
                    "OFF",f"{cell}_H","HOME"):
            if key in ("ON","OFF"):
                holding = key == "ON"
                if holding:
                    seconds += self.grip
                self.steps.append((key, None, self.grip if holding else self.release))
            else:
                target = poses[key]
                duration = move_time(current, target, key == "HOME",
                                     self.step_speed(len(self.steps), key))
                if holding:
                    seconds += duration + self.settle
                self.steps.append((key,target,duration))
                current = target
        if seconds >= 45:
            raise ValueError("预计吸合时间接近 50 秒保护上限，需先调整路线")
        self.stage = "准备"
        self.index = 0
        self.estimate = sum(t + (self.settle if pose is not None else 0)
                            for _, pose, t in self.steps)

    def step_speed(self, index, key):
        # PICK_H occurs twice. Only the first approach leaves HOME empty.
        if self.speed == 300 and key == f"{self.cell}_H" and index == 4:
            return 150
        return self.speed if key == "HOME" or (key == "PICK_H" and index == 0) else 100
