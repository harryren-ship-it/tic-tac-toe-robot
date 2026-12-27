"""Supervised low recall, with a simulated serial port and temporary config only."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pc.home_cal import Session, Window, TEACH_HOME, w
from pc.motion import POINTS, read_config
from test_home_cal import FakeCalibration


class LowRecall(unittest.TestCase):
    def setUp(self):
        self.app = w.QApplication.instance() or w.QApplication([])
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "arm.json"
        cfg = dict(version=1, mode="hardware", limits=[[None,None]]*4,
                   poses=dict.fromkeys(POINTS), operator="", updated="", verified={},
                   active_high=None, mag_pin=None, grip_ms=200, release_ms=200, settle_ms=100)
        cfg["poses"]["HOME"] = list(TEACH_HOME)
        cfg["cell_drafts"] = {"5_L":{"us":[1815,2520,670,1235],"time":"test"},
                              "6_L":{"us":[1800,2470,425,1435],"time":"test"}}
        self.path.write_text(json.dumps(cfg), encoding="utf-8")
        self.snapshot = self.path.read_bytes()
        with patch("pc.home_cal.ports", return_value=[]):
            self.win = Window(board=True, path=self.path)
        self.win.timer.stop()
        self.panel = self.win.board
        self.win.ask = lambda _: True
        self.now = 0
        self.fake = FakeCalibration("CAL4 5")
        self.s = self.win.session = Session(self.fake,self.win.log,lambda: self.now)
        self.advance(2.3)
        self.advance(0)
        self.assertFalse(self.panel.recall.isEnabled())
        self.s.begin_home(list(TEACH_HOME))
        self.advance(0)
        self.advance(.5)

    def tearDown(self):
        self.win.session = None
        self.win.close()
        self.app.processEvents()

    def advance(self, seconds):
        self.now += seconds
        self.win.tick()

    def test_recall_confirm_then_jog_and_save_high(self):
        before = self.fake.tx[:]
        self.panel.cells[6].click()
        self.win.ask = lambda _: False
        self.panel.recall.click()
        self.assertEqual(self.fake.tx, before)
        self.win.ask = lambda _: True
        self.panel.recall.click()
        self.assertTrue(self.s.recalling)
        self.assertEqual(self.fake.tx[-1], "CALLOW 2 6 2400 2130 520 945 1800 2470 425 1435")
        self.assertEqual(self.s.values,list(TEACH_HOME))
        self.assertFalse(self.panel.save.isEnabled())
        self.assertFalse(self.panel.recall.isEnabled())
        self.assertFalse(self.panel.cells[5].isEnabled())
        self.assertFalse(self.win.rows[1][3][1].isEnabled())
        self.assertEqual(self.panel.key(),"6_L")
        for _ in range(45):
            self.advance(.2)
        self.assertTrue(self.s.recalling)
        self.fake.finish_low()
        self.advance(.05)
        self.advance(.45)
        self.assertEqual(self.panel.key(),"6_H")
        self.assertEqual(self.s.values,[1800,2470,425,1435])
        self.assertFalse(self.panel.save.isEnabled())
        self.assertEqual(self.path.read_bytes(),self.snapshot)
        self.assertEqual(sum(t.startswith("CALLOW ") for t in self.fake.tx),1)
        self.win.rows[1][3][1].click()
        self.advance(.05)
        self.advance(.45)
        self.panel.save.click()
        cfg = read_config(self.path,"hardware")
        self.assertEqual(cfg["cell_drafts"]["6_H"]["us"],[1800,2465,425,1435])
        self.assertEqual(cfg["cell_drafts"]["6_L"],json.loads(self.snapshot)["cell_drafts"]["6_L"])
        self.assertIsNone(cfg["poses"]["6_H"])
        self.assertFalse(cfg["verified"])

    def test_stale_target_old_version_and_missing_draft(self):
        before = self.fake.tx[:]
        self.panel.cells[1].click()
        self.assertFalse(self.panel.recall.isEnabled())
        self.panel.cells[5].click()
        self.s.version = "CAL4 4"
        self.win.render()
        self.assertFalse(self.panel.recall.isEnabled())
        self.s.version = "CAL4 5"
        self.win.render()
        cfg = json.loads(self.snapshot)
        cfg["cell_drafts"]["5_L"]["us"][0] += 5
        self.path.write_text(json.dumps(cfg), encoding="utf-8")
        self.panel.recall.click()
        self.assertEqual(self.fake.tx,before)

    def test_already_there_no_motion_and_no_crossing(self):
        self.s.values = self.panel.drafts["5_L"]["us"][:]
        before = self.fake.tx[:]
        self.panel.recall.click()
        self.assertEqual(self.panel.key(),"5_H")
        self.panel.cells[6].click()
        self.assertFalse(self.panel.recall.isEnabled())
        with self.assertRaises(ValueError):
            self.s.recall_low(6,self.panel.drafts)
        self.assertEqual(self.fake.tx,before)

    def check_stopped(self):
        self.assertEqual(self.s.state,"已锁定")
        self.assertEqual(self.s.values,[None]*4)
        self.assertIsNone(self.fake.move)
        self.assertEqual(self.fake.tx[-1],"STOP 3")
        self.assertFalse(self.panel.save.isEnabled())
        self.assertEqual(self.panel.key(),"5_L")
        self.assertEqual(self.path.read_bytes(), self.snapshot)

    def test_esc(self):
        self.panel.recall.click()
        self.win.freeze.click()
        self.check_stopped()

    def test_mismatched_echo(self):
        self.panel.recall.click()
        self.fake.rx.append("LOWOK 2 5 1815 2525 670 1235")
        self.advance(.05)
        self.check_stopped()

    def test_heartbeat_timeout(self):
        self.panel.recall.click()
        self.advance(.6)
        self.check_stopped()

    def test_pong_does_not_replace_completion(self):
        self.panel.recall.click()
        for _ in range(60):
            self.advance(.2)
        self.check_stopped()
