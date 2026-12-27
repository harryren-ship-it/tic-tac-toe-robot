"""No USB device is opened. Only the approved teaching HOME is a bench preset."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pc.home_cal import Session, Window, save_draft, w, TEACH_HOME, home_duration
from pc.motion import POINTS, read_config
from pc.settings import Settings


class FakeCalibration:
    def __init__(self, version="CAL4 3"):
        self.version = version
        self.tx = []
        self.rx = ["READY 1"]
        self.channels = {}
        self.move = None
        self.high = False
        self.mag = 0
        self.last_site = None

    def finish_low(self):
        idx, cell, values = self.move
        self.channels = {str(i): int(v) for i,v in enumerate(values)}
        self.move = None
        prefix = ["RETURNOK", idx] if cell == "HOME" else ["LOWOK",idx,cell]
        if self.high:
            prefix[0] = "HIGHOK"
        self.last_site = (cell, self.high)
        self.high = False
        self.rx.append(" ".join(prefix + values))

    def write(self, line):
        self.tx.append(line)
        if line == "CALHELLO":
            self.rx.append(self.version)
        elif line == "PING":
            self.rx.append("PONG")
        elif line.startswith("CALHOLD "):
            assert self.version in ("CAL4 6","CAL4 7","CAL4 8","CAL4 9") and not self.channels
            _, idx, *values = line.split()
            assert len(values) == 4
            for v, (lo,hi) in zip(values, ((1000,2500),(1000,2700),(500,2000),(800,2000))):
                assert lo <= int(v) <= hi
            self.channels = {str(i): int(v) for i,v in enumerate(values)}
            self.rx.append("HOLDOK " + line.split(" ", 1)[1])
        elif line.startswith("CALRETURN "):
            assert self.version in ("CAL4 6","CAL4 7","CAL4 8","CAL4 9") and self.move is None and not self.mag
            _, idx, *start = line.split()
            if len(start)==5:
                assert self.version in ("CAL4 8","CAL4 9")
                assert start.pop() in (("150","200","300") if self.version=="CAL4 9" else ("150","200"))
                assert self.last_site[1] and self.last_site[0] in list("123456789")
            assert list(map(int,start)) == [self.channels[str(i)] for i in range(4)]
            self.move = (idx, "HOME", list(map(str,TEACH_HOME)))
        elif line.startswith("CALMAG "):
            _,idx,duty = line.split()
            assert self.version in ("CAL4 7","CAL4 8","CAL4 9") and self.move is None
            assert duty in ("0","100")
            assert duty == "0" or self.last_site == ("10",False)
            self.mag = int(duty)
            self.rx.append("MAGOK " + idx + " " + duty)
        elif line.startswith(("CALLOW ", "CALHIGH ")):
            assert self.version in ("CAL4 5","CAL4 6","CAL4 7","CAL4 8","CAL4 9") and self.move is None
            _,idx,cell,*args = line.split()
            self.high = line.startswith("CALHIGH ")
            if len(args)==9:
                pct=args.pop()
                assert self.version in ("CAL4 8","CAL4 9") and self.high
                if cell=="10":
                    assert not self.mag and list(map(int,args[:4]))==list(TEACH_HOME)
                    assert pct in ("150","200") or (self.version=="CAL4 9" and pct=="300")
                else:
                    assert self.version=="CAL4 9" and pct=="150" and self.last_site==("10",True)
            assert len(args) == 8 and 1 <= int(cell) <= 10
            assert self.version in ("CAL4 7","CAL4 8","CAL4 9") or (not self.high and cell != "10")
            assert list(map(int,args[:4])) == [self.channels[str(i)] for i in range(4)]
            lo2 = 425 if int(cell) % 3 == 0 else 500
            for v, (lo,hi) in zip(args[4:], ((1000,2500),(1000,2700),(lo2,2000),(800,2000))):
                assert lo <= int(v) <= hi
            self.move = (idx,cell,args[4:])
        elif line.startswith("STOP "):
            assert self.version in ("CAL4 5","CAL4 6","CAL4 7","CAL4 8","CAL4 9")
            self.move = None
            self.mag = 0
        elif line.startswith("CALHOME "):
            assert self.version != "CAL4 1"
            _, idx, *values = line.split()
            assert not self.channels and values == ["2400", "2130", "520", "945"]
            self.channels = {str(i): int(v) for i, v in enumerate(values)}
            self.rx.append("HOMEOK " + line.split(" ", 1)[1])
        else:
            cmd, idx, ch, us = line.split()
            assert cmd in ("CALSTART", "CALSTEP", "CALPROBE")
            assert (ch not in self.channels) == (cmd == "CALSTART")
            assert ch in ("0", "1", "2", "3")
            legacy = self.version in ("CAL4 1", "CAL4 2")
            extended = cmd != "CALSTART" or not legacy
            low = {"2": 500, "3": 800}.get(ch, 1000) if extended else 1000
            high = {"0": 2500, "1": 2700}.get(ch, 2000) if extended else 2000
            if self.version in ("CAL4 4", "CAL4 5", "CAL4 6", "CAL4 7","CAL4 8","CAL4 9") and ch == "2" and cmd != "CALSTART":
                low = 300
            if cmd == "CALPROBE":
                assert ch == "2" and int(us) < 500 and self.channels[ch]-int(us) == 5
            assert low <= int(us) <= high
            if cmd == "CALSTEP":
                assert abs(self.channels[ch]-int(us)) in (5,10)
                if int(us) < 500:
                    assert int(us) > self.channels[ch]
                if legacy and int(us) > 2000 and int(us) > self.channels[ch]:
                    assert int(us)-self.channels[ch] == 5
                if legacy and int(us) < 1000 and int(us) < self.channels[ch]:
                    assert int(us)-self.channels[ch] == -5
            self.channels[ch] = int(us)
            self.rx.append(f"CALOK {idx} {ch} {us}")

    def read(self):
        rows, self.rx = self.rx, []
        return rows

    def close(self):
        self.rx.clear()


class CalTests(unittest.TestCase):
    def setUp(self):
        self.connect_fake("CAL4 3")

    def connect_fake(self, version):
        self.now = 0
        self.fake = FakeCalibration(version)
        self.s = Session(self.fake, lambda msg: None, lambda: self.now)
        self.s.tick()
        self.assertFalse(self.s.allowed)
        self.now = 2.3
        self.s.tick()
        self.s.tick()
        self.assertTrue(self.s.allowed)
        self.assertFalse(self.fake.channels)

    @patch("pc.home_cal.ports", return_value=[])
    def test_support_save_hold_then_separate_slow_return(self, _):
        app = w.QApplication.instance() or w.QApplication([])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "arm.json"
            cfg = dict(version=1, mode="hardware", limits=[[None,None]]*4,
                       poses=dict.fromkeys(POINTS), operator="", updated="", verified={},
                       active_high=None, mag_pin=None, grip_ms=200, release_ms=200, settle_ms=100)
            cfg["poses"]["HOME"] = list(TEACH_HOME)
            path.write_text(json.dumps(cfg), encoding="utf-8")
            start = [2300,2130,520,945]
            self.connect_fake("CAL4 6")
            win = Window(board=True, path=path)
            win.session = self.s
            win.ask = lambda _: True
            for i, v in enumerate(start):
                self.s.change(i, v, True)
                win.tick()
                self.now += .5
            win.tick()
            before = self.fake.tx[:]
            win.save_support.click()
            self.assertEqual(self.fake.tx, before)
            stored = read_config(path,"hardware")
            self.assertEqual(stored["teach_support"]["us"], start)
            self.assertEqual(stored["poses"], cfg["poses"])
            win.session = None
            win.close()
            self.connect_fake("CAL4 6")
            win = Window(board=True, path=path)
            win.session = self.s
            win.render()
            self.assertFalse(win.home_btn.isEnabled())
            win.origin.setCurrentIndex(win.origin.findData("support"))
            win.ask = lambda _: False
            win.home_btn.click()
            self.assertFalse(self.fake.channels)
            win.ask = lambda _: True
            win.home_btn.click()
            self.assertEqual(self.fake.tx[-1],"CALHOLD 1 2300 2130 520 945")
            win.tick()
            for _ in range(12):
                self.now += .4
                win.tick()
            self.assertEqual(self.s.values,start)
            self.assertIsNone(self.fake.move)
            win.ask = lambda _: False
            win.home_btn.click()
            self.assertIsNone(self.fake.move)
            win.ask = lambda _: True
            win.home_btn.click()
            self.assertEqual(self.fake.tx[-1],"CALRETURN 2 2300 2130 520 945")
            self.assertEqual(home_duration(start),2)
            self.assertEqual(home_duration([2395,2130,520,945]),1.2)
            for _ in range(10):
                self.now += .2
                win.tick()
                self.assertTrue(self.s.recalling)
                self.assertFalse(win.board.save.isEnabled())
                self.assertFalse(win.home_btn.isEnabled())
            self.fake.finish_low()
            win.tick()
            self.assertEqual(self.s.values,list(TEACH_HOME))
            self.assertEqual(win.board.key(),"5_L")
            win.session = None
            win.close()
            app.processEvents()

    def test_return_interlocks_and_stop(self):
        cfg = {"poses":{"HOME":list(TEACH_HOME)}}
        start = [2300,2130,520,945]
        with self.assertRaises(ValueError):
            self.s.begin_support(start)
        self.connect_fake("CAL4 6")
        with self.assertRaises(ValueError):
            self.s.return_home(cfg)
        with self.assertRaises(ValueError):
            self.s.begin_support([2300,2130,495,945])
        self.s.begin_support(start)
        self.s.tick()
        self.now += .5
        cfg["cell_drafts"] = {"2_L":{"us":start}}
        with self.assertRaises(ValueError):
            self.s.return_home(cfg)
        cfg["cell_drafts"] = {}
        self.s.return_home(cfg)
        self.now += .6
        self.s.tick()
        self.assertEqual(self.fake.tx[-1],"STOP 3")
        self.assertIsNone(self.fake.move)
        self.assertEqual(self.s.values,[None]*4)
        self.assertEqual(self.s.state,"已锁定")

    def test_wrong_hold_reply_never_enables_return(self):
        self.connect_fake("CAL4 6")
        self.s.begin_support([2300,2130,520,945])
        self.fake.rx = ["HOMEOK 1 2300 2130 520 945"]
        self.s.tick()
        self.assertEqual(self.s.state,"已锁定")
        self.assertFalse(self.s.can_return)

    def test_probe_requires_new_version_single_step_and_confirmation(self):
        for version in ("CAL4 3", "CAL4 4"):
            self.connect_fake(version)
            for val in (300, 495, 499):
                with self.assertRaises(ValueError):
                    self.s.change(2, val, True, probe_confirmed=True)
            self.s.change(2, 500, True)
            self.s.tick()
            self.now += .5
            with self.assertRaises(ValueError):
                self.s.change(2, 495, probe_confirmed=True)
            self.now += .7
            with self.assertRaises(ValueError):
                self.s.change(2, 495)
            for val in (300, 490, 499):
                with self.assertRaises(ValueError):
                    self.s.change(2, val, probe_confirmed=True)
            self.assertEqual(self.s.can_step(2, 495), version == "CAL4 4")
            self.assertFalse(any(t.startswith("CALPROBE") for t in self.fake.tx))

    def test_probe_full_range_and_retreat(self):
        self.connect_fake("CAL4 4")
        self.s.begin_home(list(TEACH_HOME))
        self.s.tick()
        for us in (510, 500):
            self.now += .5
            self.s.change(2, us)
            self.s.tick()
        for us in range(495, 299, -5):
            self.now += 1.2
            self.s.change(2, us, probe_confirmed=True)
            self.assertEqual(self.s.values[2], us+5)
            self.assertTrue(self.fake.tx[-1].startswith("CALPROBE "))
            self.assertFalse(self.s.can_step(2, us))
            self.s.tick()
            self.assertEqual(self.s.values[2], us)
        self.assertEqual(self.s.values, [2400,2130,300,945])
        self.now += 1.2
        with self.assertRaises(ValueError):
            self.s.change(2, 295, probe_confirmed=True)
        for us in (305, 315):
            self.s.change(2, us)
            self.assertTrue(self.fake.tx[-1].startswith("CALSTEP "))
            self.s.tick()
            self.now += .5
        self.assertEqual(self.s.values[2], 315)

    @patch("pc.home_cal.ports", return_value=[])
    def test_probe_buttons_and_extended_draft(self, _):
        self.connect_fake("CAL4 4")
        app = w.QApplication.instance() or w.QApplication([])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "arm.json"
            cfg = dict(version=1, mode="hardware", limits=[[None,None]]*4,
                       poses=dict.fromkeys(POINTS), operator="", updated="", verified={},
                       active_high=None, mag_pin=None, grip_ms=200, release_ms=200, settle_ms=100)
            cfg["poses"]["HOME"] = list(TEACH_HOME)
            path.write_text(json.dumps(cfg), encoding="utf-8")
            win = Window(board=True, path=path)
            win.session = self.s
            for i, us in enumerate((1500,1500,500,1500)):
                self.s.change(i, us, True)
                win.tick()
                self.now += .5
            win.tick()
            minus10, minus5, plus5, plus10 = win.rows[2][3]
            self.assertFalse(minus5.isEnabled())
            self.now += .7
            win.tick()
            self.assertFalse(minus10.isEnabled())
            self.assertTrue(minus5.isEnabled())
            win.ask = lambda _: False
            tx = self.fake.tx[:]
            minus5.click()
            self.assertEqual(self.fake.tx, tx)
            win.ask = lambda _: True
            minus5.click()
            minus5.click()
            self.assertEqual(self.fake.tx[len(tx):], ["CALPROBE 5 2 495"])
            win.tick()
            self.now += .5
            win.tick()
            self.assertTrue(plus5.isEnabled() and plus10.isEnabled())
            self.assertFalse(minus5.isEnabled())
            win.board.cells[6].click()
            win.board.save.click()
            win.session = None
            win.close()
            restored = Window(board=True,path=path)
            self.assertEqual(restored.board.drafts["6_L"]["us"][2],495)
            self.assertIsNone(read_config(path,"hardware")["poses"]["6_L"])
            restored.close()
            app.processEvents()

    def test_retry_handshake_only_and_read_queued_reply(self):
        for ready in (False, True):
            log = []
            f = FakeCalibration()
            f.rx = ["READY 1"] if ready else []
            self.now = 0
            s = Session(f, log.append, lambda: self.now)
            for self.now in (2.3, 2.5, 3.4, 4.5, 5.4):
                s.tick()
                f.rx.clear()
            self.assertEqual(f.tx, ["CALHELLO"]*3)
            self.assertEqual(s.state, "已锁定")
            self.assertIn("仅收到 READY" if ready else "未收到完整回复", log[-1])
        self.now = 0
        f = FakeCalibration()
        s = Session(f, log.append, lambda: self.now)
        self.now = 2.3
        s.tick()
        f.rx.clear()
        self.now = 3.4
        s.tick()
        f.rx.append("CAL4 3")
        self.now = 5.4
        s.tick()
        self.assertTrue(s.can_home)
        self.assertEqual(f.tx, ["CALHELLO","CALHELLO","PING"])

    def test_legacy_manual_only(self):
        f = FakeCalibration()
        s = Session(f, lambda msg: None, lambda: self.now)
        self.now += 2.3
        s.tick()
        f.rx = ["CAL4 1"]
        s.tick()
        self.assertTrue(s.allowed)
        with self.assertRaises(ValueError):
            s.begin_home(list(TEACH_HOME))
        s.change(0, 1500, True)
        s.tick()
        self.assertEqual(s.values[0], 1500)

    def test_home_ack_required_and_no_retry(self):
        with self.assertRaises(ValueError):
            self.s.begin_home([1500]*4)
        self.s.begin_home(list(TEACH_HOME))
        self.fake.rx = ["PONG"]
        self.s.tick()
        self.now += 1.6
        self.s.tick()
        self.assertEqual(self.s.state, "已锁定")
        self.assertEqual(self.s.values, [None]*4)
        self.assertEqual(sum(t.startswith("CALHOME") for t in self.fake.tx),1)

    def test_home_bad_echo_or_manual_first(self):
        for reply in ("HOMEOK 2 2400 2130 520 945", "HOMEOK 1 2400 2130 525 945", "CALOK 1 0 2400"):
            f = FakeCalibration()
            s = Session(f, lambda msg: None, lambda: self.now)
            self.now += 2.3
            s.tick()
            s.tick()
            s.begin_home(list(TEACH_HOME))
            f.rx = [reply]
            s.tick()
            self.assertEqual(s.state, "已锁定")
            self.assertEqual(s.values, [None]*4)
    def test_manual_first_disables_home(self):
        self.s.change(0, 1500, True)
        self.s.tick()
        self.now += .5
        self.assertTrue(self.s.allowed)
        self.assertFalse(self.s.can_home)

    @patch("pc.home_cal.ports", return_value=[])
    def test_board_home_confirm_then_jog(self, _):
        app = w.QApplication.instance() or w.QApplication([])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "arm.json"
            cfg = dict(version=1, mode="hardware", limits=[[None,None]]*4,
                       poses=dict.fromkeys(POINTS), operator="", updated="", verified={},
                       active_high=None, mag_pin=None, grip_ms=200, release_ms=200, settle_ms=100)
            cfg["poses"]["HOME"] = list(TEACH_HOME)
            path.write_text(json.dumps(cfg), encoding="utf-8")
            win = Window(board=True, path=path)
            win.session = self.s
            win.render()
            self.assertFalse(win.home_btn.isEnabled())
            win.origin.setCurrentIndex(win.origin.findData("home"))
            win.ask = lambda _: False
            win.home_btn.click()
            self.assertFalse(self.fake.channels)
            win.ask = lambda _: True
            win.home_btn.click()
            self.assertEqual(self.s.values, [None]*4)
            self.assertFalse(win.home_btn.isEnabled())
            win.tick()
            self.now += .5
            win.tick()
            self.assertEqual(self.s.values, list(TEACH_HOME))
            self.assertFalse(win.home_btn.isEnabled())
            win.rows[2][3][2].click()
            win.tick()
            self.assertEqual(self.s.values, [2400,2130,525,945])
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), cfg)
            win.session = None
            win.close()
            app.processEvents()

    def test_four_channels_and_draft(self):
        for ch in range(4):
            self.s.change(ch, 1300+ch*10, True)
            self.assertIsNone(self.s.values[ch])
            with self.assertRaises(ValueError):
                self.s.change(ch, 1400, True)
            self.s.tick()
            self.assertFalse(self.s.allowed)
            self.now += .5
        self.s.change(3, 1325)
        self.s.tick()
        self.assertEqual(self.s.values, [1300,1310,1320,1325])
        with tempfile.TemporaryDirectory() as tmp:
            path = save_draft(self.s.values, Path(tmp))
            draft = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(draft["home_us"], self.s.values)
            self.assertEqual(draft["channels"], [0, 1, 2, 3])
            self.assertFalse((Path(tmp)/"arm.json").exists())

    def test_reject_unsafe_input(self):
        for ch, value, first in [(0,999,True),(3,2001,True),(4,1300,True),
                                 (-1,1300,True),(2,1300,False)]:
            with self.assertRaises(ValueError):
                self.s.change(ch, value, first)
        self.s.change(2, 1300, True)
        self.s.tick()
        self.now += .5
        for val, first in [(1400,True),(1320,False),(1301,False)]:
            with self.assertRaises(ValueError):
                self.s.change(2, val, first)

    def test_legacy_high_limits(self):
        self.connect_fake("CAL4 1")
        for ch in range(4):
            with self.assertRaises(ValueError):
                self.s.change(ch, 2005, True)
            self.s.change(ch, 2000, True)
            self.s.tick()
            self.now += .5
            with self.assertRaises(ValueError):
                self.s.change(ch, 2010)
            if ch not in (0, 1):
                with self.assertRaises(ValueError):
                    self.s.change(ch, 2005)
        for ch, limit in ((0, 2500), (1, 2700)):
            for us in range(2005, limit+1, 5):
                self.s.change(ch, us)
                self.s.tick()
                self.now += .5
            self.assertEqual(self.s.values[ch], limit)
            with self.assertRaises(ValueError):
                self.s.change(ch, limit+5)
            self.s.change(ch, limit-10)
            self.s.tick()
            self.now += .5
        self.assertEqual(self.s.values, [2490, 2690, 2000, 2000])

    def test_legacy_low_limits(self):
        self.connect_fake("CAL4 2")
        for ch in range(4):
            with self.assertRaises(ValueError):
                self.s.change(ch, 995, True)
            self.s.change(ch, 1000, True)
            self.s.tick()
            self.now += .5
            with self.assertRaises(ValueError):
                self.s.change(ch, 990)
            if ch not in (2, 3):
                with self.assertRaises(ValueError):
                    self.s.change(ch, 995)
        for ch, limit in ((2, 500), (3, 800)):
            for us in range(995, limit-1, -5):
                self.s.change(ch, us)
                self.s.tick()
                self.now += .5
            self.assertEqual(self.s.values[ch], limit)
            with self.assertRaises(ValueError):
                self.s.change(ch, limit-5)
            self.s.change(ch, limit+10)
            self.s.tick()
            self.now += .5
        self.assertEqual(self.s.values, [1000, 1000, 510, 810])

    @patch("pc.home_cal.ports", return_value=[])
    def test_legacy_extended_confirmation_and_retreat(self, _):
        self.connect_fake("CAL4 2")
        app = w.QApplication.instance() or w.QApplication([])
        win = Window()
        win.session = self.s
        for ch, boundary, step in [(0, 2000, 5), (1, 2500, 5), (2, 1000, -5), (2, 700, -5), (3, 1000, -5)]:
            self.fake.channels[str(ch)] = self.s.values[ch] = boundary
            win.render()
            keys = win.rows[ch][3]
            self.assertFalse(keys[3 if step > 0 else 0].isEnabled())
            btn = keys[2 if step > 0 else 1]
            win.ask = lambda _: False
            btn.click()
            self.assertEqual(self.fake.channels[str(ch)], boundary)
            win.ask = lambda _: True
            btn.click()
            win.tick()
            self.assertEqual(self.s.values[ch], boundary+step)
            self.now += .5
            win.tick()
            self.assertTrue(keys[0 if step > 0 else 3].isEnabled())
        win.session = None
        win.close()
        app.processEvents()

    def test_timeout_never_retries(self):
        self.s.change(0, 1300, True)
        self.fake.rx = ["PONG"]
        self.s.tick()
        self.now += 1.6
        self.s.tick()
        self.assertEqual(self.s.state, "已锁定")
        self.assertIsNone(self.s.values[0])
        self.assertEqual(sum(s.startswith("CALSTART") for s in self.fake.tx),1)

    @patch("pc.home_cal.ports", return_value=[])
    def test_board_capture_and_import(self, _):
        app = w.QApplication.instance() or w.QApplication([])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "arm.json"
            cfg = dict(version=1, mode="hardware", limits=[[None,None]]*4,
                       poses=dict.fromkeys(POINTS), operator="", updated="", verified={},
                       active_high=None, mag_pin=None, grip_ms=200, release_ms=200, settle_ms=100)
            cfg["poses"]["HOME"] = [1500]*4
            path.write_text(json.dumps(cfg), encoding="utf-8")
            win = Window(board=True, path=path)
            win.session = self.s
            win.ask = lambda _: True
            panel = win.board
            win.render()
            self.assertFalse(panel.save.isEnabled())
            self.assertEqual(panel.key(), "5_L")
            for i in range(4):
                self.s.change(i, 1300, True)
                win.tick()
                self.now += .5
            for i in range(1,10):
                panel.cells[i].click()
                self.assertEqual(panel.key(), f"{i}_L")
                for index, suffix in ((1, "L"), (0, "H")):
                    panel.height.setCurrentIndex(index)
                    self.s.change(0, self.s.values[0]+5)
                    win.render()
                    self.assertFalse(panel.save.isEnabled())
                    win.tick()
                    self.now += .5
                    win.tick()
                    before = self.fake.tx[:]
                    panel.save.click()
                    self.assertEqual(panel.drafts[f"{i}_{suffix}"]["us"],self.s.values)
                    self.assertEqual(self.fake.tx, before)
                panel.cells[i].click()
                self.assertEqual(panel.key(), f"{i}_H")
                panel.height.setCurrentIndex(1)
            self.assertEqual(len(panel.drafts),18)
            win.session = None
            win.close()
            restored = Window(board=True,path=path)
            self.assertEqual(restored.board.drafts,panel.drafts)
            restored.close()
            stored = read_config(path,"hardware")
            self.assertEqual(stored["poses"],cfg["poses"])
            self.assertFalse(stored["verified"])
            dlg = Settings(None,stored)
            for lo,hi,home in dlg.axes:
                lo.setText("1200")
                hi.setText("1600")
            dlg.pin.setCurrentIndex(1)
            dlg.level.setCurrentIndex(1)
            dlg.operator.setText("offline")
            self.assertFalse(dlg.import_cells.isChecked())
            dlg.import_cells.setChecked(True)
            dlg.axes[0][0].setText("1350")
            with patch.object(w.QMessageBox,"warning") as warn:
                dlg.commit()
                warn.assert_called_once()
            self.assertFalse(hasattr(dlg,"result_cfg"))
            dlg.axes[0][0].setText("1200")
            dlg.commit()
            self.assertEqual(dlg.result_cfg["poses"]["HOME"],[1500]*4)
            for key,record in panel.drafts.items():
                self.assertEqual(dlg.result_cfg["poses"][key],record["us"])
            self.assertFalse(dlg.result_cfg["verified"])
            self.assertEqual(self.fake.tx, before)
            app.processEvents()

    def test_reset_fault_and_mismatched_reply(self):
        for line in ("READY 1","CALOK 1 4 1300","FAULT I2C","ERR 1 RATE"):
            fake = FakeCalibration()
            s = Session(fake, lambda msg: None, lambda: self.now)
            self.now += 2.3
            s.tick()
            s.tick()
            s.change(0, 1300, True)
            fake.rx = [line]
            s.tick()
            self.assertIsNone(s.values[0])
            self.assertFalse(s.allowed)
            self.assertEqual(s.state, "已锁定")

    @patch("pc.home_cal.ports", return_value=[])
    def test_window_buttons(self, _):
        app = w.QApplication.instance() or w.QApplication([])
        win = Window()
        win.session = self.s
        win.ask = lambda _: False
        win.render()
        field, start, value, buttons = win.rows[2]
        self.assertEqual(field.text(), "")
        field.setText("1300")
        start.click()
        self.assertFalse(self.fake.channels)
        win.ask = lambda _: True
        start.click()
        win.tick()
        self.now += .5
        win.tick()
        buttons[2].click()
        win.tick()
        self.assertEqual(value.text(), "1305")
        self.assertEqual(self.fake.channels, {"2":1305})
        self.now += .5
        win.tick()
        first, go, pulse, keys = win.rows[1]
        first.setText("2000")
        go.click()
        win.tick()
        self.now += .5
        win.tick()
        self.assertTrue(keys[3].isEnabled())
        win.ask = lambda _: False
        keys[3].click()
        win.tick()
        self.assertEqual(pulse.text(), "2010")
        win.freeze.click()
        self.assertFalse(any(b.isEnabled() for b in buttons))
        win.session = None
        win.close()
        app.processEvents()

    def test_new_firmware_start_and_step_limits(self):
        for ch, (lo, hi) in enumerate(((1000,2500),(1000,2700),(500,2000),(800,2000))):
            for invalid in (lo-1, hi+1):
                with self.assertRaises(ValueError):
                    self.s.change(ch, invalid, True)
            edge, step = (hi, 10) if ch < 2 else (lo, -10)
            self.s.change(ch, edge-step, True)
            self.s.tick()
            self.now += .5
            self.s.change(ch, edge)
            self.s.tick()
            self.now += .5
            self.assertEqual(self.s.values[ch], edge)
            with self.assertRaises(ValueError):
                self.s.change(ch, edge+step)

    @patch("pc.home_cal.ports", return_value=[])
    def test_extended_first_input_and_low_first(self, _):
        app = w.QApplication.instance() or w.QApplication([])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "arm.json"
            cfg = dict(version=1, mode="hardware", limits=[[None,None]]*4,
                       poses=dict.fromkeys(POINTS), operator="", updated="", verified={},
                       active_high=None, mag_pin=None, grip_ms=200, release_ms=200, settle_ms=100)
            cfg["poses"]["HOME"] = list(TEACH_HOME)
            path.write_text(json.dumps(cfg), encoding="utf-8")
            win = Window(board=True, path=path)
            win.session = self.s
            win.render()
            win.ask = lambda _: True
            for ch, value in enumerate([1815, 2510, 680, 1235]):
                field, start, *_ = win.rows[ch]
                field.setText(str(value))
                start.click()
                win.tick()
                self.now += .5
                win.tick()
            self.assertEqual(self.s.values, [1815,2510,680,1235])
            for ch, index in ((1,3),(2,0)):
                win.rows[ch][3][index].click()
                win.tick()
                self.now += .5
                win.tick()
            self.assertEqual(self.s.values, [1815,2520,670,1235])
            win.board.save.click()
            saved = read_config(path, "hardware")
            self.assertEqual(set(saved["cell_drafts"]), {"5_L"})
            self.assertEqual(saved["cell_drafts"]["5_L"]["us"], self.s.values)
            self.assertIsNone(saved["poses"]["5_H"])
            win.session = None
            win.close()
            app.processEvents()
