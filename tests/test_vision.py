"""Vision tests use a real screenshot, synthesized boards and a simulated camera."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from time import monotonic

import cv2 as cv
import numpy as np
from pc.vision import (CONFIG, DEFAULTS, DEST, analyze, BoardScanner, find_corners, load_profile,
                       save_profile, validate)
from pc.vision_ui import VisionDesk, SAMPLES, w, q, g
from pc.vision_camera import Camera, Device


def scene(values, offset=(0, 0), blue=(182, 138, 82)):
    image = np.full((360, 360, 3), blue, np.uint8)
    for i in (0, 120, 240, 359):
        cv.line(image, (0,i), (359,i), (14,10,8), 4)
        cv.line(image, (i,0), (i,359), (14,10,8), 4)
    for i, value in enumerate(values):
        if value:
            xy = (i%3*120+60+offset[0], i//3*120+60+offset[1])
            cv.circle(image, xy, 38, (37,37,37) if value==1 else (233,236,239), -1)
    return image


class Recognition(unittest.TestCase):
    def test_supplied_diamond(self):
        frame = cv.imdecode(np.fromfile(str(SAMPLES/"board_sample.png"),np.uint8),cv.IMREAD_COLOR)
        pts, params = load_profile(CONFIG.with_name("vision_sample.json"), "sample", frame.shape[1::-1])
        self.assertEqual(analyze(frame, pts, params).board, [0,0,0,2,1,0,0,0,0])

    def test_each_square_and_mixed_positions(self):
        boards = [[0]*9, [1,1,2,0,2,0,1,0,1], [2,1,1,2,1,2,2,1,2]]
        for i in range(9):
            for color in (1,2):
                values = [0]*9
                values[i] = color
                boards.append(values)
        pts = np.float32([[272,480],[39,209],[305,19],[525,226]])
        for values in boards:
            src = scene(values, (12,-10))
            frame = cv.warpPerspective(src,cv.getPerspectiveTransform(DEST,pts),(600,500))
            r = analyze(frame,pts)
            self.assertEqual(r.board,values,r.reason)

    def test_unknown_never_becomes_empty(self):
        image = scene([0]*9)
        for color in ((0,0,0),(255,255,255),(80,100,210)):
            frame = image.copy()
            frame[125:235,125:235] = color
            self.assertIsNone(analyze(frame,DEST).board)
        cv.circle(image,(180,180),38,(15,15,15),-1)
        cv.circle(image,(185,180),23,(245,245,245),-1)
        self.assertIn("冲突",analyze(image,DEST).reason)
        for bad in (None, np.zeros((360,360,3),np.uint8), image[:,:,0],
                    cv.GaussianBlur(image,(85,85),25)):
            self.assertIsNone(analyze(bad,DEST).board)

    def test_stability_and_loss_of_signal(self):
        scan = BoardScanner(DEST,(360,360))
        empty = scene([0]*9)
        new = scene([1]+[0]*8)
        # The duplicate clears the streak. 1, 2 and 3 must all be fresh.
        for i in [0,0,1,2]:
            self.assertIsNone(scan.update(empty,i).board)
        self.assertEqual(scan.update(empty,3).board,[0]*9)
        self.assertIsNone(scan.update(new,4).board)
        self.assertIsNone(scan.update(None,5).board)
        self.assertIsNone(scan.update(new,6).board)
        self.assertIsNone(scan.update(new,7).board)
        self.assertEqual(scan.update(new,8).board,[1]+[0]*8)
        self.assertIsNone(scan.update(new,9,monotonic()-2).board)
        self.assertIsNone(scan.update(new[:300],10).board)
        scan.reset()
        self.assertIsNone(scan.update(empty,11).board)

    def test_request_scan_discards_stale_frames(self):
        camera=Camera(Device(1,"USB","fake"))
        scan=BoardScanner(DEST,(360,360))
        self.assertIsNone(camera.scan(scan).board)
        frame=scene([2]+[0]*8)
        camera.latest=(0,monotonic()-1,frame)
        with patch.object(camera,"is_alive",return_value=True):
            self.assertIn("超时", camera.scan(scan,.035).reason)
            def advance(_):
                camera.latest=(camera.latest[0]+1,monotonic(),frame)
            with patch("pc.vision_camera.sleep",side_effect=advance):
                self.assertEqual(camera.scan(scan).board,[2]+[0]*8)
                self.assertEqual(camera.latest[0],3)

    def test_profile_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"vision.json"
            save_profile(path,"cam",[360,360],DEST,DEFAULTS,"test")
            for name,size in (("cam2",[360,360]),("cam",[720,720])):
                with self.assertRaises(ValueError):
                    load_profile(path,name,size)
            for invalid in (DEST[[0,2,1,3]], DEST[:3], DEST+1, DEST*0):
                with self.assertRaises(ValueError):
                    save_profile(path,"cam",[360,360],invalid,DEFAULTS,"test")
            with self.assertRaises(ValueError):
                validate(DEST,[360,360],dict(DEFAULTS,margin=100))
            pts,params=load_profile(path,"cam",[360,360])
            self.assertEqual(params,DEFAULTS)
            self.assertEqual(pts,list(map(tuple,DEST)))


DRIFT = SAMPLES/"20261226_175330_224800"
DRIFT_BOARD = [1,0,1,0,2,0,0,0,0]


class GridTracking(unittest.TestCase):
    def setUp(self):
        self.frame = cv.imdecode(np.fromfile(str(DRIFT/"raw.png"),np.uint8),cv.IMREAD_COLOR)
        self.size = self.frame.shape[1::-1]
        self.before, self.params = load_profile(DRIFT/"previous_vision.json",
                                               "HD 720P Webcam@30d940cecc0f9e88", self.size)

    def test_old_profile_recovers_only_with_auto(self):
        fixed = BoardScanner(self.before,self.size,self.params,auto=False)
        self.assertIsNone(fixed.inspect(self.frame).board)
        for seed in (None,self.before):
            scanner = BoardScanner(seed,self.size,self.params)
            for i in (1,2):
                self.assertIsNone(scanner.update(self.frame,i).board)
            self.assertEqual(scanner.update(self.frame,3).board,DRIFT_BOARD)
            self.assertTrue(scanner.relocated)
            self.assertEqual(scanner.points[:,1].argmax(),0)
            self.assertEqual(scanner.points[:,0].argmin(),1)
            self.assertEqual(scanner.points[:,1].argmin(),2)
            self.assertEqual(scanner.points[:,0].argmax(),3)

    def test_reacquire_on_shift_rotation_and_zoom(self):
        scanner = BoardScanner(self.before,self.size,self.params)
        for i,angle in enumerate((0,7,-6,0)):
            mat = cv.getRotationMatrix2D((660,390),angle,1 if i%2==0 else .96)
            mat[:,2] += (18,-12) if i%2 else (0,0)
            shifted = cv.warpAffine(self.frame,mat,self.size)
            for j in range(3):
                result = scanner.update(shifted,i*3+j)
                self.assertEqual(result.board,DRIFT_BOARD if j==2 else None)
        held = scanner.points.copy()
        covered = np.zeros_like(self.frame)
        for i in range(12,15):
            self.assertIsNone(scanner.update(covered,i).board)
        np.testing.assert_array_equal(scanner.points,held)

    def test_cold_start_rejects_ambiguous_or_non_grid_frames(self):
        for image in (None,scene([0]*9),np.full_like(self.frame,(173,135,65))):
            self.assertIsNone(find_corners(image))
        frame = cv.imdecode(np.fromfile(str(SAMPLES/"board_sample.png"),np.uint8),cv.IMREAD_COLOR)
        self.assertEqual(analyze(frame,find_corners(frame)).board,[0,0,0,2,1,0,0,0,0])


class WindowCheck(unittest.TestCase):
    def setUp(self):
        self.app=w.QApplication.instance() or w.QApplication([])
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg=Path(tmp.name)/"vision.json"
        self.device=Device(1,"USB","fake")
        with patch("pc.vision_ui.devices",return_value=[self.device]):
            self.desk=VisionDesk(self.cfg)
        self.desk.timer.stop()

    def tearDown(self):
        self.desk.close()
        self.app.processEvents()

    def test_click_mapping_undo_save_reload(self):
        path=self.cfg.with_name("board.png")
        frame=scene([1,2]+[0]*7)
        cv.imencode(".png",frame)[1].tofile(str(path))
        win=self.desk
        win.open_image(path)
        win.mark.click()
        win.raw.resize(600,400)
        def click(x,y):
            event=g.QMouseEvent(q.QEvent.MouseButtonPress,q.QPointF(x,y),
                                q.Qt.LeftButton,q.Qt.LeftButton,q.Qt.NoModifier)
            win.raw.mousePressEvent(event)
        click(3,4)
        self.assertEqual(win.pending,[])
        click(150,50)
        win.undo.click()
        self.assertEqual(win.pending,[])
        for xy in [(100,0),(499,0),(499,399),(100,399)]:
            click(*xy)
        self.assertEqual(win.result.board,[1,2]+[0]*7)
        win.sliders["dark_pct"].setValue(60)
        win.save_btn.click()
        self.assertFalse(self.cfg.exists())
        win.sliders["dark_pct"].setValue(71)
        win.load_btn.click()
        self.assertEqual(win.params()["dark_pct"],60)
        win.mark.click()
        self.assertIsNone(win.result.board)
        win.cancel.click()
        self.assertEqual(win.result.board,[1,2]+[0]*7)

    def test_replay_hint_and_physical_orientation(self):
        win=self.desk
        win.config = CONFIG
        win.demo.click()
        win.play_mode.click()
        self.assertFalse(win.game.action.isEnabled())
        m=win.game.match
        with patch("pc.game.random.choice",return_value=5):
            m.submit([0]*9)
        m.submit(m.expected)
        m.submit(win.result.board)
        self.assertEqual((m.moves,m.target),([5,4],1))
        raw=win.raw
        rect=raw.target()
        centers={}
        for cell in range(1,10):
            raw.highlight=cell
            centers[cell]=raw.target_polygon(rect).boundingRect().center()
        self.assertEqual(max(centers,key=lambda i:centers[i].y()),1)
        self.assertEqual(min(centers,key=lambda i:centers[i].y()),9)
        self.assertEqual(min(centers,key=lambda i:centers[i].x()),3)
        self.assertEqual(max(centers,key=lambda i:centers[i].x()),7)
        self.assertGreater(centers[4].y(),centers[5].y())
        self.assertGreater(centers[4].x(),centers[5].x())

    def test_play_with_camera(self):
        win=self.desk
        game=win.game
        game.log_dir=self.cfg.parent/"games"
        save_profile(self.cfg,"fake",[360,360],DEST,DEFAULTS,"test")
        win.play_mode.click()
        self.assertFalse(game.action.isEnabled())
        with patch("pc.vision_ui.Camera") as factory:
            reader=factory.return_value
            reader.error=""
            win.connect_btn.click()
        def feed(board, n=3, when=None):
            frame=scene(board) if board is not None else np.zeros((360,360,3),np.uint8)
            for i in range(n):
                reader.latest=(win.seq+1,when or monotonic(),frame)
                win.poll()
                win.poll()

        empty=[0]*9
        feed(empty)
        self.assertIsNone(game.match.target)
        with patch("pc.game.random.choice",return_value=5):
            game.action.click()
            self.assertFalse(game.action.isEnabled())
            feed(empty,1,game.since-.01)
            feed(empty,2)
            self.assertIsNone(game.match.target)
            feed(empty,1)
        self.assertEqual((win.square.highlight,win.raw.highlight),(5,5))
        self.assertTrue(game.action.isEnabled())
        game.action.click()
        feed([1]+[0]*8)
        self.assertTrue(game.error)
        self.assertEqual(game.match.target,5)
        game.action.click()
        feed(None,1)
        game.since-=3
        win.poll()
        self.assertIn("超时",game.error)
        self.assertEqual(game.match.target,5)
        game.action.click()
        win.play_mode.click()
        feed(game.match.expected)
        self.assertIsNone(game.since)
        self.assertIsNone(win.raw.highlight)
        win.play_mode.click()
        self.assertEqual(win.raw.highlight,5)
        game.action.click()
        feed(game.match.expected)
        self.assertEqual(game.match.phase,"white")
        game.action.click()
        feed([2,2,0,0,1,0,0,0,0])
        self.assertTrue(game.error)
        self.assertEqual(game.match.moves,[5])
        for _ in range(8):
            if game.match.phase=="done":
                break
            board=list(game.match.expected or game.match.board)
            if game.match.phase=="white":
                board[board.index(0)]=2
            game.action.click()
            feed(board)
            self.assertFalse(game.error)
        self.assertEqual(game.match.result,"黑胜")
        self.assertFalse(game.action.isEnabled())
        self.assertIn("黑胜",game.logfile.read_text(encoding="utf8"))
        game.new.click()
        self.assertEqual(game.match.phase,"start")
        game.action.click()
        reader.error="失联"
        win.poll()
        self.assertIsNone(game.since)
        self.assertFalse(game.action.isEnabled())

    def test_fake_stream_and_disconnect(self):
        win=self.desk
        save_profile(self.cfg,"fake",[360,360],DEST,DEFAULTS,"test")
        with patch("pc.vision_ui.Camera") as factory:
            reader=factory.return_value
            reader.error=""
            win.connect_btn.click()
            frame=scene([1]+[0]*8)
            for i in range(1,4):
                reader.latest=(i,monotonic(),frame)
                win.poll()
                win.poll()
                self.assertEqual(win.copy_btn.isEnabled(),i==3)
            win.sliders["dark_pct"].setValue(55)
            self.assertIsNone(win.result.board)
            reader.error="失联"
            win.poll()
            self.assertFalse(win.copy_btn.isEnabled())
            self.assertIsNone(win.frame)
            reader.stop.assert_called_once()

    def test_automatic_corners_and_manual_fallback(self):
        win = self.desk
        win.open_image(DRIFT/"raw.png")
        self.assertTrue(win.auto.isChecked())
        self.assertEqual(win.result.board,DRIFT_BOARD)
        self.assertEqual(len(win.points),4)
        self.assertFalse(win.profile_path().exists())
        win.auto.click()
        win.mark.click()
        self.assertIsNone(win.result.board)
        win.cancel.click()
        self.assertEqual(win.result.board,DRIFT_BOARD)
        win.save_btn.click()
        data = win.profile_path().read_bytes()
        win.auto.click()
        self.assertEqual(data,win.profile_path().read_bytes())
