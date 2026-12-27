"""Offline regression checks for routing, interlocks and the simulated wire protocol."""
import tempfile
import unittest
from pathlib import Path

from pc.controller import Controller
from pc.motion import (POINTS, change_pose, duration, move_to, place,
                       read_config, route, save_config, validate)
from pc.simulator import Simulator, fixture


class Rig(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.tx = []
        self.sim = Simulator(lambda: self.now)
        self.cfg = fixture()
        self.ctrl = Controller(self.cfg, self.write, lambda _: None, lambda: self.now)
        self.ctrl.send("HELLO")
        self.advance(.05)
        self.assertEqual(self.ctrl.state, "待使能")
        self.assertIsNone(self.sim.position)
        self.ctrl.arm()
        self.advance(.3)

    def write(self, line):
        if line != "PING":
            self.tx.append(line)
        self.sim.write(line)

    def advance(self, seconds):
        for _ in range(round(seconds*100)):
            self.now += .01
            for line in self.sim.read():
                self.ctrl.feed(line)
            self.ctrl.poll()

    def test_all_cells_and_magnet_order(self):
        for i in range(1, 10):
            self.tx.clear()
            self.ctrl.place(i, 300)
            self.advance(12)
            self.assertFalse(self.ctrl.busy)
            self.assertEqual(self.ctrl.point, "HOME")
            self.assertEqual(self.sim.position, self.cfg["poses"]["HOME"])
            self.assertFalse(self.sim.magnet)
            expected = ["SAFE", "PICK_H", "PICK_L", "ON", "PICK_H", "SAFE",
                        f"{i}_H", f"{i}_L", "OFF", f"{i}_H", "SAFE", "HOME"]
            self.assertEqual(len(self.tx), len(expected))
            for line, key in zip(self.tx, expected):
                parts = line.split()
                if key in ("ON", "OFF"):
                    self.assertEqual([parts[0], parts[2]], ["MAG", str(int(key == "ON"))])
                else:
                    self.assertEqual(list(map(int, parts[3:])), self.cfg["poses"][key])

    def test_all_point_pairs(self):
        for a in POINTS:
            for b in POINTS:
                steps = move_to(self.cfg, a, b, 100)
                self.assertEqual([s[1] for s in steps], route(a, b))
                self.assertEqual((steps[-1][1] if steps else a), b)
        self.assertEqual(route("2_L", "9_L"), ["2_H", "SAFE", "9_H", "9_L"])
        self.assertGreater(duration([1100]*4, [1200]*4, 50), duration([1100]*4, [1200]*4, 400))

    def test_interruption_cancels_queue_and_holds(self):
        self.ctrl.place(5, 100)
        with self.assertRaises(ValueError):
            self.ctrl.place(2, 100)
        for _ in range(100):
            self.advance(.05)
            if self.sim.magnet:
                break
        self.advance(.45)
        self.assertIsNotNone(self.sim.move)
        self.assertTrue(self.sim.magnet)
        self.ctrl.stop()
        self.advance(10)
        self.assertTrue(self.sim.magnet)
        self.assertEqual(self.ctrl.position, self.sim.position)
        self.assertEqual(self.ctrl.state, "已停止")
        self.assertTrue(self.tx[-1].startswith("STOP "))
        self.ctrl.mag(False)
        self.advance(.5)
        self.assertFalse(self.sim.magnet)
        self.ctrl.resume()
        self.advance(.5)
        with self.assertRaises(ValueError):
            self.ctrl.goto("HOME", 100)

    def test_preflight_rejects_even_missing_return(self):
        del self.cfg["verified"]["9_L>9_H"]
        count = len(self.tx)
        with self.assertRaises(ValueError):
            self.ctrl.place(9, 150)
        self.assertEqual(count, len(self.tx))
        self.assertTrue(place(1, self.cfg, "HOME", 100))

    def test_limits_and_teach_increment(self):
        for value in (1531, 999, 2100):
            with self.assertRaises(ValueError):
                self.ctrl.jog("SAFE", [value]*4, 100)
        self.ctrl.jog("SAFE", [1510]*4, 100)
        self.advance(.6)
        self.assertEqual(self.ctrl.position, [1510]*4)
        self.assertIsNone(self.ctrl.point)

    def test_offline_edit_persistence_and_isolation(self):
        change_pose(self.cfg, "5_H", [1505]*4)
        self.assertEqual(len(self.cfg["verified"]), 38)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "simulation.json"
            save_config(path, self.cfg)
            self.assertEqual(read_config(path, "sim"), self.cfg)
            with self.assertRaises(ValueError):
                save_config(path.with_name("arm.json"), self.cfg)
        self.cfg["poses"]["SAFE"][0] = 999
        with self.assertRaises(ValueError):
            validate(self.cfg, "sim")

    def test_partial_hardware_home_only_loads_without_enabling(self):
        cfg = fixture()
        cfg.update(mode="hardware", limits=[[None, None] for _ in range(4)],
                   mag_pin=None, active_high=None, verified={})
        cfg["poses"] = dict.fromkeys(POINTS)
        cfg["poses"]["HOME"] = [2400, 2130, 520, 945]
        validate(cfg, "hardware", complete=False)
        tx = []
        controller = Controller(cfg, tx.append, lambda _: None)
        controller.feed("ARM4 1")
        with self.assertRaises(ValueError):
            controller.arm()
        self.assertEqual(tx, [])
        cfg.update(limits=[[1800,2400],[1500,2130],[520,1500],[945,1300]],
                   mag_pin=7, active_high=True)
        controller.arm()
        self.assertEqual(len(tx[0].split()), 16)
        self.assertEqual(list(map(int, tx[0].split()[6::3])), cfg["poses"]["HOME"])
        cfg["limits"][2][0] = 519
        with self.assertRaises(ValueError):
            validate(cfg, "hardware")

    def test_no_fifth_channel(self):
        with self.assertRaises(ValueError):
            self.ctrl.jog("SAFE", [1500]*5, 100)
        controller = Controller(self.cfg, self.write, lambda _: None)
        controller.feed("ARM5 1")
        self.assertEqual(controller.state, "故障")

    def test_timeout(self):
        self.ctrl.place(3, 300)
        self.now += 4
        self.ctrl.poll()
        self.advance(20)
        self.assertEqual(self.ctrl.state, "故障")
        self.assertEqual([s.split()[0] for s in self.tx], ["HELLO", "ARM", "MOVE", "STOP"])

    def test_unexpected_ready(self):
        self.ctrl.goto("PICK_L", 100)
        self.ctrl.feed("READY 1")
        self.advance(8)
        self.assertEqual(self.ctrl.state, "故障")
        self.assertFalse(self.ctrl.queue)

    def test_unverified_and_faster_routes(self):
        self.cfg["verified"]["HOME>SAFE"]["speed"] = 100
        with self.assertRaises(ValueError):
            self.ctrl.goto("SAFE", 101)
        self.ctrl.try_edge("5_L", 100)
        self.advance(2)
        self.assertEqual(self.ctrl.result, ("HOME", "SAFE", 100))

    def test_stale_ack(self):
        self.ctrl.place(1, 300)
        self.ctrl.feed("DONE 999")
        self.assertEqual(self.ctrl.state, "故障")
        self.assertFalse(self.ctrl.queue)


if __name__ == "__main__":
    unittest.main()
