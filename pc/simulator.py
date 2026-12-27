"""Virtual serial endpoint. Synthetic poses never enter the hardware profile."""
from time import monotonic

from .motion import PARENT, SITES, proof


def fixture():
    poses = {"HOME": [1500]*4, "SAFE": [1500, 1450, 1500, 1500]}
    for i, site in enumerate(SITES):
        high = [1420 + i*15, 1460 + 10*(i//3), 1500, 1500]
        poses[site+"_H"] = high
        poses[site+"_L"] = [high[0], high[1]+45, 1470, 1500]
    cfg = dict(version=1, mode="sim", limits=[[1100, 1900] for _ in range(4)],
               operator="模拟", updated="", mag_pin=7, active_high=True,
               poses=poses, verified={}, settle_ms=100, grip_ms=200, release_ms=200)
    for child, parent in PARENT.items():
        for a, b in ((child, parent), (parent, child)):
            cfg["verified"][a+">"+b] = proof(cfg, a, b, 500)
    return cfg


class Simulator:
    def __init__(self, clock=monotonic):
        self.clock = clock
        self.replies = []
        self.position = None
        self.magnet = False
        self.move = None
        self.held = False

    def write(self, line):
        parts = line.split()
        cmd = parts[0]
        if cmd == "HELLO":
            self.replies.append("ARM4 1")
            return
        if cmd == "PING":
            self.replies.append("PONG")
            return
        idx = parts[1]
        args = list(map(int, parts[2:]))
        if cmd == "STOP":
            self.update()
            self.move = None
            self.held = True
            self.replies.append("HALT " + idx + " " + " ".join(map(str, self.position + [int(self.magnet)])))
            return
        if cmd == "ARM":
            if len(args) != 14:
                self.replies.append("ERR " + idx + " FORMAT")
                return
            self.limits = list(zip(args[2::3], args[3::3]))
            self.position = args[4::3]
        elif cmd == "RESUME":
            self.held = False
        elif cmd == "MAG":
            self.magnet = bool(args[0])
        elif cmd == "MOVE":
            if len(args) != 5 or self.held or self.move or not all(lo <= v <= hi for v, (lo, hi) in zip(args[1:], self.limits)):
                self.replies.append("ERR " + idx + " LIMIT")
                return
            self.move = (idx, self.clock(), args[0]/1000, self.position, args[1:])
            return
        else:
            self.replies.append("ERR " + idx + " FORMAT")
            return
        self.replies.append("DONE " + idx)

    def update(self):
        if self.move:
            idx, start, seconds, a, b = self.move
            t = min(1, (self.clock() - start) / seconds)
            k = t*t*(3 - 2*t)
            self.position = [round(x+(y-x)*k) for x, y in zip(a, b)]
            if t >= 1:
                self.move = None
                self.replies.append("DONE " + idx)

    def read(self):
        self.update()
        replies, self.replies = self.replies, []
        return replies
