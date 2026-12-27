"""One in-flight command. The GUI pumps poll() without blocking the event loop."""
from time import monotonic

from .motion import AXES, check_pose, duration, label, move_to, place, pose_at, route, validate


class Controller:
    def __init__(self, cfg, write, log, clock=monotonic):
        self.cfg, self.write, self.log, self.clock = cfg, write, log, clock
        self.state = "连接中"
        self.position = self.point = None
        self.magnet = None
        self.pending = None
        self.queue = []
        self.counter = 0
        self.next_at = self.ping_at = 0
        self.last_rx = clock()
        self.deadline = self.last_rx + 6
        self.trial = None
        self.result = None

    @property
    def busy(self):
        return bool(self.pending or self.queue or self.next_at)

    def ready(self):
        if self.state != "已使能" or self.busy:
            raise ValueError("请先连接、确认使能，等待当前动作结束")

    def send(self, line):
        if line != "PING":
            self.log("→ " + line)
        try:
            self.write(line)
        except (OSError, RuntimeError) as exc:
            self.fault(str(exc), send_stop=False)

    def dispatch(self, action, args, seconds=2):
        self.counter += 1
        self.pending = action
        self.deadline = self.clock() + seconds
        self.send(" ".join(map(str, [action[0], self.counter] + args)))

    def arm(self):
        if self.state != "待使能" or self.busy:
            raise ValueError("请先完成连接")
        validate(self.cfg, self.cfg["mode"])
        home = pose_at(self.cfg, "HOME")
        args = [self.cfg["mag_pin"], int(self.cfg["active_high"])]
        for bounds, pos in zip(self.cfg["limits"], home):
            args.extend(bounds + [pos])
        self.dispatch(("ARM",), args)

    def run(self, actions):
        self.ready()
        self.result = None
        self.queue = list(actions)
        if not actions:
            self.log("已在目标点")
        self.poll()

    def goto(self, target, speed):
        self.ready()
        self.run(move_to(self.cfg, self.point, target, speed))

    def place(self, cell, speed):
        self.ready()
        self.run(place(cell, self.cfg, self.point, speed, self.magnet))

    def jog(self, target, values, speed):
        self.ready()
        check_pose(self.cfg, values)
        if self.point and self.point != target and self.cfg["poses"][target] == values:
            self.goto(target, speed)
            return
        # Only short, operator-triggered increments may leave a taught path.
        delta = max(abs(a-b) for a, b in zip(values, self.position))
        if delta > 30:
            raise ValueError("示教单次每轴最多 30 µs，请先读取当前位置再小步调整")
        point = target if self.cfg["poses"][target] == values else None
        self.run([("MOVE", point, duration(self.position, values, speed), values)])

    def try_edge(self, target, speed):
        self.ready()
        steps = route(self.point, target)
        if not steps:
            raise ValueError("已在该点，请选择相邻点位")
        end = steps[0]
        values = pose_at(self.cfg, end)
        if end.endswith("_L") and self.position == values:
            raise ValueError("高低位完全相同，请重新示教")
        self.trial = (self.point, end, speed)
        self.run([("MOVE", end, duration(self.position, values, speed), values)])

    def mag(self, on):
        if not on and self.state == "已停止" and not self.busy:
            self.dispatch(("MAG", False), [0])
        else:
            self.run([("MAG", on)])

    def stop(self):
        if self.state not in ("已使能", "待使能") or (self.state == "待使能" and not self.pending):
            return
        self.cancel()
        self.state = "停止中"
        self.dispatch(("STOP",), [])

    def resume(self):
        if self.state == "已停止" and not self.busy:
            self.dispatch(("RESUME",), [])

    def cancel(self):
        self.queue.clear()
        self.trial = self.result = self.pending = None
        self.next_at = 0

    def fault(self, message, send_stop=True):
        if self.state == "故障":
            return
        was_active = self.state in ("已使能", "停止中") or self.pending
        self.cancel()
        self.state = "故障"
        self.point = self.position = self.magnet = None
        self.log("故障 · " + message + "。已取消队列，请检查实物后重新连接。")
        if was_active and send_stop:
            self.counter += 1
            self.send("STOP " + str(self.counter))

    def feed(self, line):
        if self.state == "故障":
            return
        if line != "PONG":
            self.log("← " + line)
        self.last_rx = self.clock()
        if line == "PONG":
            return
        if line == "READY 1" and self.state == "连接中":
            return
        if line == "ARM4 1" and self.state == "连接中":
            self.state = "待使能"
            return
        if line.startswith("FAULT") or line.startswith("READY"):
            self.fault("控制器复位或硬件异常 " + line)
            return
        parts = line.split()
        if not self.pending or len(parts) < 2:
            self.fault("意外应答 " + line)
            return
        if self.pending[0] == "STOP" and parts[0] in ("DONE", "ERR") and parts[1] != str(self.counter):
            return  # A completion may already be in transit when STOP is pressed.
        if parts[1] != str(self.counter):
            self.fault("应答编号不匹配")
            return
        action = self.pending
        if action[0] == "STOP":
            try:
                if len(parts) != AXES + 3 or parts[0] != "HALT" or parts[-1] not in ("0", "1"):
                    raise ValueError("停止应答无效")
                values = list(map(int, parts[2:-1]))
                check_pose(self.cfg, values)
            except ValueError as exc:
                self.fault(str(exc), False)
                return
            self.position, self.point = values, None
            self.magnet = parts[-1] == "1"
            self.state = "已停止"
            self.pending = None
            self.log("保持当前输出。核对机械臂和持棋状态后再恢复示教。")
            return
        if parts != ["DONE", str(self.counter)]:
            self.fault("命令未完成 " + line)
            return
        self.pending = None
        wait = self.cfg["settle_ms"]
        if action[0] == "ARM":
            self.position = self.cfg["poses"]["HOME"][:]
            self.point, self.state, self.magnet = "HOME", "已使能", False
        elif action[0] == "RESUME":
            self.state = "已使能"
        elif action[0] == "MAG":
            self.magnet = action[1]
            wait = self.cfg["grip_ms" if self.magnet else "release_ms"]
        elif action[0] == "MOVE":
            self.point, self.position = action[1], action[3][:]
        self.next_at = self.clock() + wait / 1000

    def poll(self):
        now = self.clock()
        if self.state == "故障":
            return
        if self.state == "连接中":
            if now >= self.deadline:
                self.fault("握手超时，请检查端口和固件")
            return
        if (self.pending and now >= self.deadline) or now - self.last_rx > 2.5:
            self.fault("通信超时")
            return
        if now >= self.ping_at:
            self.ping_at = now + .35
            self.send("PING")
        if self.pending or now < self.next_at or self.state == "故障":
            return
        if self.next_at:
            self.next_at = 0
            if not self.queue:
                self.result, self.trial = self.trial, None
                self.log("执行结束 · " + label(self.point) + "（指令位置）")
        if self.queue:
            action = self.queue.pop(0)
            if action[0] == "MAG":
                self.dispatch(action, [int(action[1])])
            else:
                _, name, ms, values = action
                self.log("移动至 " + label(name))
                self.dispatch(action, [ms] + values, ms / 1000 + 2)
