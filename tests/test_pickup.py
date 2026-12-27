"""Acceptance harness. All motion and results stay in a temporary directory."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pc.home_cal import Session, Window, TEACH_HOME, Cycle, DRAFT_LIMITS, q, w
from pc.motion import POINTS, read_config
from test_home_cal import FakeCalibration


class Pickup(unittest.TestCase):
    def setUp(self):
        self.app = w.QApplication.instance() or w.QApplication([])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"config"/"arm.json"
        self.path.parent.mkdir()
        self.cfg = dict(version=1, mode="hardware", limits=[[None,None]]*4,
                        poses=dict.fromkeys(POINTS), operator="", updated="", verified={},
                        active_high=None, mag_pin=None, grip_ms=500, release_ms=500, settle_ms=400)
        self.cfg["poses"]["HOME"] = list(TEACH_HOME)
        d = self.cfg["cell_drafts"] = {}
        for i in range(1,10):
            for h, height in (("H",2350),("L",2490)):
                d[f"{i}_{h}"] = {"us":[1600+10*i,height,425 if i%3==0 else 650,1250],"time":"test"}
        for h, height in (("H",2300),("L",2450)):
            d[f"PICK_{h}"] = {"us":[1900,height,1000,1300],"time":"synthetic"}
        self.path.write_text(json.dumps(self.cfg),encoding="utf-8")
        with patch("pc.home_cal.ports",return_value=[]):
            self.win = Window(board=True,path=self.path)
        self.win.timer.stop()
        self.b = self.win.board
        self.win.ask = lambda _: True
        self.fake = FakeCalibration("CAL4 7")
        self.now = 0
        self.s = self.win.session = Session(self.fake,self.win.log,lambda:self.now)
        self.tick(2.3)
        self.tick()
        self.s.begin_home(list(TEACH_HOME))
        self.tick()
        self.tick(.5)

    def tearDown(self):
        self.win.session = None
        self.win.close()
        self.app.processEvents()

    def tick(self, duration=.1):
        self.now += duration
        self.win.tick()

    def pump(self, until_mag=False):
        due = None
        for _ in range(2000):
            if self.fake.move and due is None:
                due = self.now + self.s.cycle.steps[self.s.cycle.index-1][2]
            if due is not None and self.now >= due:
                self.fake.finish_low()
                due = None
            self.tick()
            self.assertEqual(self.s.state,"可调试")
            if until_mag and self.s.magnet:
                return
            if self.s.cycle is None:
                self.assertFalse(until_mag)
                self.assertEqual(self.s.values,list(TEACH_HOME))
                self.assertEqual(self.fake.mag,0)
                return
        self.fail("cycle did not finish")

    def test_result_dialog_keeps_polling_and_detects_real_loss(self):
        # At HOME after the final settle, simulate the dialog's nested Qt loop.
        run = self.s.cycle = Cycle(self.cfg, 5, TEACH_HOME, DRAFT_LIMITS, False)
        run.index = len(run.steps)
        self.s.beat_deadline = self.now + .55
        start = len(self.fake.tx)
        outer = q.QEventLoop()
        def confirm(_):
            waiting = q.QEventLoop()
            def advance():
                self.now += .25
                if self.now >= until:
                    waiting.quit()
            until = self.now + 3
            delay = q.QTimer()
            delay.timeout.connect(advance)
            delay.start(15)
            waiting.exec_()
            delay.stop()
            outer.quit()
            return True
        self.win.ask = confirm
        self.win.timer.start(3)
        q.QTimer.singleShot(2000, outer.quit)
        outer.exec_()
        self.win.timer.stop()
        self.tick()
        self.assertEqual(self.s.state, "可调试")
        self.assertIn(5, self.s.approved)
        self.assertGreaterEqual(self.fake.tx[start:].count("PING"), 4)
        self.assertTrue(all(cmd == "PING" for cmd in self.fake.tx[start:]))
        self.fake.rx.clear()
        self.tick(2.1)
        self.assertEqual(self.s.state, "已锁定")

    def test_first_pick_capture_after_nine_pairs(self):
        d = self.cfg["cell_drafts"]
        for key in ("PICK_H", "PICK_L"):
            del d[key]
        self.path.write_text(json.dumps(self.cfg), encoding="utf-8")
        with patch("pc.home_cal.ports",return_value=[]):
            fresh = Window(board=True,path=self.path)
        fresh.timer.stop()
        self.addCleanup(fresh.close)
        fresh.ask = lambda _: True
        fresh.session = self.s
        try:
            self.assertEqual(fresh.board.key(),"PICK_L")
            self.assertIn("18 / 20",fresh.board.progress.text())
            for index, height in ((1,2450),(0,2300)):
                self.s.values[:] = [1900,height,1000,1300]
                fresh.board.height.setCurrentIndex(index)
                fresh.render()
                fresh.board.save.click()
            self.assertIn("20 / 20",fresh.board.progress.text())
            saved = read_config(self.path,"hardware")["cell_drafts"]
            self.assertEqual({k:saved[k] for k in d},d)
            self.assertEqual(saved["PICK_L"]["us"],[1900,2450,1000,1300])
            self.assertEqual(saved["PICK_H"]["us"],[1900,2300,1000,1300])
        finally:
            fresh.session = None

    def test_capture_pick_and_recall(self):
        self.b.cells["PICK"].click()
        self.assertEqual(self.b.key(),"PICK_L")
        self.b.recall.click()
        self.assertEqual(self.fake.move[1],"10")
        self.fake.finish_low()
        self.tick()
        self.tick(.5)
        self.assertEqual(self.b.key(),"PICK_H")
        self.win.rows[1][3][0].click()
        self.tick()
        self.tick(.5)
        self.b.save.click()
        data = read_config(self.path,"hardware")["cell_drafts"]
        self.assertEqual(data["PICK_H"]["us"],[1900,2440,1000,1300])
        self.assertEqual({k:v for k,v in data.items() if k!="PICK_H"},
                         {k:v for k,v in self.cfg["cell_drafts"].items() if k!="PICK_H"})

    def test_fast_speed_requires_cal9_dry_then_live(self):
        self.s.version=self.fake.version="CAL4 9"
        self.win.render()
        self.win.speed.setCurrentIndex(3)
        self.assertFalse(self.win.live_run.isEnabled())
        self.win.dry_run.click()
        self.pump()
        self.win.live_run.click()
        self.pump()
        self.assertIn(5,self.s.passed)
        from pc.bench import fast_trials
        path=self.path.parent.parent/"experiments"/"pickup_trials.jsonl"
        self.assertEqual(fast_trials(path,self.cfg,TEACH_HOME,DRAFT_LIMITS),self.s.passed)

    def test_empty_speed_is_bounded_and_requires_new_dry_run(self):
        self.assertFalse(self.win.speed.isEnabled())
        with self.assertRaises(ValueError):
            self.s.start_cycle(self.cfg,5,False,150)
        self.s.version = self.fake.version = "CAL4 8"
        self.win.render()
        self.assertTrue(self.win.speed.isEnabled())
        with self.assertRaises(ValueError):
            self.s.start_cycle(self.cfg,5,False,300)
        normal = Cycle(self.cfg,5,TEACH_HOME,DRAFT_LIMITS,False)
        for index, speed in enumerate((150,200),1):
            self.win.speed.setCurrentIndex(index)
            self.assertFalse(self.win.live_run.isEnabled())
            self.win.dry_run.click()
            self.assertFalse(self.win.speed.isEnabled())
            run = self.s.cycle
            self.assertEqual(run.steps[1:-1], normal.steps[1:-1])
            for i in (0,-1):
                self.assertAlmostEqual(run.steps[i][2], normal.steps[i][2]*100/speed,delta=.001)
            self.pump()
            with self.assertRaises(ValueError):
                self.s.start_cycle(self.cfg,5,True,100)
            start = len(self.fake.tx)
            self.win.live_run.click()
            self.pump()
            commands = [c.split() for c in self.fake.tx[start:] if c!="PING"]
            self.assertEqual([len(c) for c in commands],[12,11,3,11,11,11,3,11,7])
            for i in (0,-1):
                self.assertEqual(commands[i][-1],str(speed))
            self.assertIn(5,self.s.passed)

    def test_all_nine_confirm_and_order(self):
        for i in range(1,10):
            self.b.cells[i].click()
            self.win.render()
            self.assertFalse(self.win.live_run.isEnabled())
            start = len(self.fake.tx)
            self.win.dry_run.click()
            self.assertFalse(self.b.save.isEnabled())
            self.assertFalse(self.b.cells["PICK"].isEnabled())
            self.pump()
            self.assertFalse(any(t.startswith("CALMAG") for t in self.fake.tx[start:]))
            self.assertTrue(self.win.live_run.isEnabled())
            start = len(self.fake.tx)
            self.win.live_run.click()
            self.win.live_run.click()
            self.pump()
            commands=[line.split() for line in self.fake.tx[start:] if line!="PING"]
            self.assertEqual([t[0] for t in commands],
                             ["CALHIGH","CALLOW","CALMAG","CALHIGH","CALHIGH",
                              "CALLOW","CALMAG","CALHIGH","CALRETURN"])
            self.assertEqual([t[2] for t in commands[:-1]],
                             ["10","10","100","10",str(i),str(i),"0",str(i)])
        self.assertEqual(len(self.s.passed),9)
        path=self.path.parent.parent/"experiments"/"pickup_trials.jsonl"
        self.assertEqual(len(path.read_text().splitlines()),18)
        self.assertEqual(read_config(self.path,"hardware"),self.cfg)

    def test_block_missing_invalid_stale_and_no_approval(self):
        before = self.fake.tx[:]
        with self.assertRaises(ValueError):
            self.s.start_cycle(self.cfg,5,True)
        self.win.ask=lambda _:False
        self.win.dry_run.click()
        self.assertEqual(self.fake.tx,before)
        self.cfg["cell_drafts"].pop("PICK_L")
        with self.assertRaises(ValueError):
            self.s.start_cycle(self.cfg,5,False)
        self.assertEqual(self.fake.tx,before)
        self.win.ask=lambda _:True
        self.win.dry_run.click()
        self.pump()
        changed=read_config(self.path,"hardware")
        changed["cell_drafts"]["5_L"]["us"][0]+=5
        with self.assertRaises(ValueError):
            self.s.start_cycle(changed,5,True)
        changed["cell_drafts"]["PICK_L"]["us"][2]=499
        with self.assertRaises(ValueError):
            self.s.start_cycle(changed,5,False)

    def test_stop_while_holding(self):
        self.win.dry_run.click()
        self.pump()
        self.win.live_run.click()
        self.pump(True)
        self.assertEqual(self.fake.mag,100)
        self.win.freeze.click()
        self.assertEqual(self.fake.mag,0)
        self.assertEqual(self.s.state,"已锁定")
        self.assertIsNone(self.s.cycle)
        self.assertFalse(self.s.passed)
        self.assertTrue(self.fake.tx[-1].startswith("STOP "))

    def test_bad_reply_does_not_advance(self):
        self.win.dry_run.click()
        self.fake.rx.append("LOWOK 2 10 1900 2300 1000 1300")
        self.tick()
        self.assertEqual(self.s.state,"已锁定")
        self.assertIsNone(self.s.cycle)
        self.assertFalse(self.s.approved)
        self.assertEqual(self.fake.mag,0)
