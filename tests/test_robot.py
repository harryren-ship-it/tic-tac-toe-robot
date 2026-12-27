"""No USB access. Replay the actual approved routes with simulated time and images."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pc.robot import Robot, ARM, SCAN_TIMEOUT, TEACH_HOME, DRAFT_LIMITS, Cycle
from pc.game import BLANK, DRAW, BLACK_WON, WHITE_WON
from pc.vision import BoardScanner, DEFAULTS, DEST, save_profile
from pc.vision_camera import Device
from pc.robot_ui import RobotDesk, w
from test_home_cal import FakeCalibration
from test_vision import scene


class Integration(unittest.TestCase):
    def setUp(self):
        self.now = 10.
        self.seq = 0
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.log = []
        p = patch("pc.vision.monotonic",lambda:self.now)
        p.start()
        self.addCleanup(p.stop)
        self.r = Robot(self.log.append,lambda:self.now,directory=self.path)
        self.r.scanner = BoardScanner(DEST,(360,360),DEFAULTS,auto=False)
        self.link = FakeCalibration("CAL4 9")
        self.r.connect(self.link)
        self.advance(2.7)
        self.assertTrue(self.r.arm.can_home)
        self.assertFalse(self.actions())
        self.r.home()
        self.advance(.7)
        self.assertTrue(self.r.at_home)

    def actions(self):
        return [l for l in self.link.tx if l.split()[0] not in ("CALHELLO","PING")]

    def advance(self,dt):
        # Keep the CAL4 heartbeat running on the UI's independent timer.
        target = self.now + dt
        while self.now < target:
            self.now = min(self.now+.1,target)
            self.r.tick()

    def feed(self,b,n=3):
        image = scene(b)
        for _ in range(n):
            self.advance(.07)
            self.seq += 1
            self.r.frame(image,self.seq,self.now)

    def ready(self,speed=300):
        self.r.new()
        self.feed(BLANK,2)
        self.assertEqual(self.r.phase,"验空")
        self.feed(BLANK,1)
        self.assertEqual(self.r.phase,"等待")
        self.assertEqual(len(self.actions()),1)
        self.assertTrue(self.r.press(speed))
        self.assertFalse(self.r.press())

    def take(self,b,choice=5):
        first=self.r.phase=="盘前"
        self.feed(b,2)
        self.assertEqual(self.r.phase,"盘前" if first else "等白棋")
        with patch("pc.game.random.choice",return_value=choice):
            self.feed(b,1 if first else 16)
        self.assertEqual(self.r.phase,"取放")
        self.assertFalse(self.r.press())
        with self.assertRaises(ValueError):
            self.r.new()
        with self.assertRaises(ValueError):
            self.r.recover()

    def finish(self):
        start = self.now
        while self.r.phase=="取放":
            self.assertLess(self.now-start,50)
            if self.link.move:
                run=self.r.arm.cycle
                self.advance(run.steps[run.index-1][2])
                self.link.finish_low()
            self.advance(.1)
        self.assertTrue(self.r.at_home)
        self.assertEqual(self.link.mag,0)
        self.assertEqual(self.actions()[-1].split()[0],"CALRETURN")
        self.assertEqual(self.actions()[-1].split()[-1],str(self.r.game_speed))
        if self.r.phase=="盘后":
            self.seq+=1
            self.r.frame(scene(self.r.match.expected),self.seq,self.r.since-.01)
            self.assertEqual(self.r.scanner.count,0)

    def test_invalid_speed_does_not_start_or_change_mode(self):
        self.r.new()
        self.feed(BLANK)
        for speed in (200,100,301,True):
            with self.assertRaises(ValueError):
                self.r.press(speed)
        self.assertEqual(self.r.phase,"等待")
        self.assertIsNone(self.r.game_speed)
        self.assertEqual(len(self.actions()),1)

    def play_draw(self,speed):
        self.ready(speed)
        b = list(BLANK)
        for i,(black,white) in enumerate([(1,5),(3,2),(8,4),(6,9),(7,None)]):
            self.take(b,1)
            self.assertEqual(self.r.arm.cycle.speed,speed)
            self.assertEqual(self.r.match.target,black)
            self.finish()
            b[black-1]=1
            self.feed(b,2)
            self.assertEqual(self.r.phase,"盘后")
            self.feed(b,1)
            if white:
                self.assertEqual(self.r.phase,"等白棋")
                self.feed(b)
                self.assertEqual(self.r.phase,"等白棋")
                b[white-1]=2
                self.feed(b)
        self.assertEqual(self.r.phase,"结束")
        self.assertEqual(self.r.match.result,DRAW)
        self.assertFalse(self.r.press())
        self.assertEqual(len(self.actions()),46)
        self.assertEqual(sum(l.startswith("CALMAG") for l in self.actions()),10)
        self.assertNotIn("BEEP"," ".join(self.link.tx))
        self.assertEqual(json.loads(self.r.file.read_text(encoding="utf8").splitlines()[-1])["result"],DRAW)
        self.r.new()
        self.feed(BLANK,6)
        self.assertEqual(self.r.phase,"等待")
        self.assertEqual(len(self.actions()),46)

    def test_pause_change_occlusion_and_wrong_board(self):
        self.ready()
        self.r.cancel()
        self.advance(10)
        self.assertEqual(len(self.actions()),1)
        self.r.recover()
        self.feed(BLANK)
        self.r.press()
        self.feed([1]+[0]*8,19)
        self.assertEqual(self.r.phase,"暂停")
        self.assertEqual(len(self.actions()),1)
        self.r.recover()
        self.feed(BLANK)
        self.r.press()
        self.take(BLANK)
        self.finish()
        for b in (BLANK,[1]+[0]*8,[2,0,0,0,1,0,0,0,0]):
            self.feed(b,19)
            self.assertEqual(self.r.phase,"暂停")
            self.assertEqual(self.r.match.target,5)
            self.assertFalse(self.r.press())
            self.r.recover()
        self.feed(self.r.match.expected)
        self.assertEqual(len(self.actions()),10)
        self.feed([2,2,0,0,1,0,0,0,0],19)
        self.assertEqual(self.r.phase,"暂停")
        self.r.recover()
        self.feed([2,0,0,0,1,0,0,0,0])
        self.assertEqual(self.r.phase,"等白棋")
        self.advance(1.2)
        self.feed([2,0,0,0,1,0,0,0,0],1)
        self.assertEqual(self.r.phase,"等白棋")
        self.assertEqual(len(self.actions()),10)

    def test_win_and_no_automatic_restart(self):
        self.ready()
        b=list(BLANK)
        for white in (4,9,2,None):
            self.take(b)
            b[self.r.match.target-1]=1
            self.finish()
            self.feed(b)
            if white:
                b[white-1]=2
                self.feed(b)
        self.assertEqual(self.r.match.result,BLACK_WON)
        self.assertEqual(self.r.phase,"结束")
        self.feed(BLANK,5)
        self.assertFalse(self.r.press())

    def test_white_win_end_input(self):
        self.r.phase="等白棋"
        self.r.game_speed=300
        self.r.home_checked=True
        self.r.match.moves=[1,4,2,5,9]
        self.r.confirmed=self.r.match.board=(1,1,0,2,2,0,0,0,1)
        self.feed([1,1,0,2,2,2,0,0,1],19)
        self.assertEqual(self.r.match.result,WHITE_WON)
        self.assertEqual(self.r.phase,"结束")
        self.assertEqual(len(self.actions()),1)

    def test_link_timeout_after_dispatch_no_repeat_after_reconnect(self):
        self.ready()
        self.take(BLANK)
        self.now+=.7
        self.r.tick()
        self.assertEqual(self.r.phase,"暂停")
        self.assertTrue(self.actions()[-1].startswith("STOP "))
        with self.assertRaises(ValueError):
            self.r.recover()
        self.r.detach()
        self.link=FakeCalibration("CAL4 9")
        self.r.connect(self.link)
        self.advance(2.7)
        self.r.home()
        self.advance(.7)
        self.r.recover()
        self.feed(self.r.match.expected)
        self.assertEqual(self.r.phase,"等白棋")
        self.assertEqual(len(self.actions()),1)

    def test_camera_failure_during_movement_no_repeat(self):
        self.ready()
        self.take(BLANK)
        scanner=self.r.scanner
        self.r.camera_failed("离线")
        self.finish()
        self.assertEqual(self.r.phase,"暂停")
        self.r.scanner=scanner
        self.r.recover()
        self.feed(self.r.match.expected)
        self.assertEqual(self.r.phase,"等白棋")
        self.assertEqual(len(self.actions()),10)

    def test_changed_pose_blocked_before_send(self):
        self.ready()
        self.r.path = self.path/"arm.json"
        cfg=json.loads(ARM.read_text(encoding="utf8"))
        cfg["cell_drafts"]["1_H"]["us"][0]+=1
        self.r.path.write_text(json.dumps(cfg),encoding="utf8")
        self.feed(BLANK)
        self.assertEqual(self.r.phase,"暂停")
        self.assertEqual(len(self.actions()),1)

    def obscure(self):
        frame=scene(BLANK)
        frame[:]=0
        self.advance(.1)
        self.seq+=1
        self.r.frame(frame,self.seq,self.now)

    def test_auto_resume_after_occlusion_but_never_use_old_white(self):
        self.ready()
        self.obscure()
        self.assertEqual(self.r.phase,"盘前")
        self.take(BLANK)
        self.finish()
        self.obscure()
        self.feed(BLANK,5)
        self.feed(self.r.match.expected)
        self.assertEqual(self.r.phase,"等白棋")
        b=[2,0,0,0,1,0,0,0,0]
        self.feed(b,13)
        self.obscure()
        self.assertIsNone(self.r.candidate)
        self.feed(b,12)
        self.assertEqual(len(self.actions()),10)
        self.feed(b,6)
        self.assertEqual(self.r.phase,"取放")
        self.assertEqual(len(self.actions()),11)

    def test_timeout_still_blocks_and_pause_cancels(self):
        self.ready()
        self.obscure()
        self.advance(SCAN_TIMEOUT+.1)
        self.assertEqual(self.r.phase,"暂停")
        self.assertEqual(len(self.actions()),1)
        self.r.recover()
        self.feed(BLANK)
        self.r.press()
        self.take(BLANK)
        self.finish()
        self.feed(self.r.match.expected)
        b=[2,0,0,0,1,0,0,0,0]
        self.feed(b,8)
        self.r.cancel()
        self.feed(b,20)
        self.assertEqual(len(self.actions()),10)

    def test_every_fast_dry_and_live_cycle(self):
        self.r.detach()
        self.link=FakeCalibration("CAL4 9")
        self.r.connect(self.link)
        self.advance(2.7)
        self.r.home()
        self.advance(.7)
        s=self.r.arm
        cfg=self.r.check_routes()
        for cell in range(1,10):
            for live in (False,True):
                s.start_cycle(cfg,cell,live,300)
                run=s.cycle
                normal=Cycle(cfg,cell,TEACH_HOME,DRAFT_LIMITS,live,200)
                self.assertEqual([i for i in range(9) if run.steps[i]!=normal.steps[i]],[0,4,8])
                start=self.now
                while s.cycle:
                    self.assertLess(self.now-start,45)
                    if self.link.move:
                        self.advance(run.steps[run.index-1][2])
                        self.link.finish_low()
                    self.advance(.1)
                self.assertTrue(self.r.at_home)
                self.assertIs(s.finished,run)
                self.assertEqual(self.link.mag,0)
                if not live:
                    s.approved[cell]=run.signature

    def connect_cal9(self):
        self.r.detach()
        self.link=FakeCalibration("CAL4 9")
        self.r.connect(self.link)
        self.advance(2.7)
        self.r.home()
        self.advance(.7)

    def test_direct_full_speed_without_trials(self):
        self.connect_cal9()
        self.play_draw(300)
        commands=[line.split() for line in self.actions()[1:]]
        for i in range(0,45,9):
            step=commands[i:i+9]
            self.assertEqual([len(x) for x in step],[12,11,3,11,12,11,3,11,7])
            self.assertEqual([step[j][-1] for j in (0,4,8)],["300","150","300"])
        self.assertEqual(self.r.arm.approved,{})
        self.assertFalse((self.path/"pickup_trials.jsonl").exists())
        with self.assertRaises(ValueError):
            self.r.press(200)
        self.assertTrue(self.r.press())
        self.take(BLANK)
        self.assertEqual(self.r.arm.cycle.speed,300)

    def test_cal8_rejects_fast_game(self):
        self.r.detach()
        self.link=FakeCalibration("CAL4 8")
        self.r.connect(self.link)
        self.advance(2.7)
        for action in (self.r.home,self.r.new,lambda:self.r.command_cell(5)):
            with self.assertRaises(ValueError):
                action()
        self.assertFalse(self.r.press())
        self.assertFalse(self.actions())

    def test_fast_pause_keeps_speed_and_blocks_older_firmware(self):
        self.connect_cal9()
        self.ready(300)
        self.take(BLANK)
        self.finish()
        self.feed(self.r.match.expected)
        self.r.cancel()
        self.r.recover()
        self.take([2,0,0,0,1,0,0,0,0])
        self.assertEqual(self.r.arm.cycle.speed,300)
        self.finish()
        self.feed(self.r.match.expected)
        self.r.detach()
        self.link=FakeCalibration("CAL4 8")
        self.r.connect(self.link)
        self.advance(2.7)
        with self.assertRaises(ValueError):
            self.r.recover()
        self.assertFalse(self.actions())

    def test_window_no_startup_writes_and_stop(self):
        app=w.QApplication.instance() or w.QApplication([])
        dev=Device(1,"USB","fake")
        profile=self.path/"vision.json"
        save_profile(profile,"fake",[360,360],DEST,DEFAULTS,"test")
        with patch("pc.robot_ui.devices",return_value=[dev]),patch("pc.robot_ui.ports",return_value=["TEST"]), \
                patch("pc.robot_ui.SerialLink") as link,patch("pc.robot_ui.Camera") as factory:
            win=RobotDesk(profile)
            win.timer.stop()
            win.video.stop()
            win.ask=lambda _:True
            link.assert_not_called()
            factory.assert_not_called()
            win.robot=self.r
            win.render()
            self.assertFalse(hasattr(win,"speed"))
            self.connect_cal9()
            self.r.scanner=None
            cam=factory.return_value
            cam.device,cam.error=dev,""
            win.cam_btn.click()
            cam.latest=(1,self.now,scene(BLANK))
            with patch("pc.robot_ui.monotonic",lambda:self.now):
                win.poll()
            self.assertTrue(win.new.isEnabled())
            win.new.click()
            self.feed(BLANK)
            win.render()
            self.assertTrue(win.start.isEnabled())
            self.assertIn("3 倍",win.start.text())
            self.assertEqual(len(self.actions()),1)
            win.start.click()
            self.assertFalse(win.start.isEnabled())
            self.take(BLANK)
            self.assertEqual(self.r.arm.cycle.speed,300)
            win.render()
            self.assertFalse(win.new.isEnabled())
            win.stop.click()
            self.assertEqual(self.r.phase,"暂停")
            self.assertTrue(self.actions()[-1].startswith("STOP "))
            win.close()
            app.processEvents()
