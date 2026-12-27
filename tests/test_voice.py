"""No actual microphone, network, hardware or speech output in this suite."""
from threading import Event
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PyQt5 import QtWidgets as w

from pc import microphone as mic, sensevoice, speech
from pc.robot_ui import RobotDesk


LOUD=np.full(mic.BLOCK,2000,dtype='<i2').tobytes()
QUIET=bytes(len(LOUD))


class AudioInput(unittest.TestCase):
    def test_pause_between_clauses_then_auto_finish(self):
        frames=[QUIET]*3+[LOUD]*6+[QUIET]*15+[LOUD]*7+[QUIET]*40
        trace=[]
        with patch.object(mic,"chunks",return_value=iter_gen(frames)):
            audio=mic.capture(Event(),Event(),lambda t,v:trace.append((t,v)))
        self.assertEqual(audio.count(LOUD),13)
        self.assertLess(len(trace),len(frames))
        self.assertEqual(trace[0][1],0)
        self.assertGreater(trace[3][1],50)
        self.assertGreaterEqual(trace[-1][0],4.8)

    def test_manual_stop_keeps_final_syllable(self):
        finish=Event()
        def progress(t,v):
            if t>=.4:
                finish.set()
        with patch.object(mic,"chunks",return_value=iter_gen([LOUD]*60)):
            self.assertEqual(mic.capture(finish,Event(),progress),LOUD*5)

    def test_silent_short_and_overlong_not_sent(self):
        for blocks in ([QUIET]*120,[LOUD],[LOUD]*330):
            with patch.object(mic,"chunks",return_value=iter_gen(blocks)),self.assertRaises(RuntimeError):
                mic.capture(Event(),Event(),lambda *_:None)

    def test_cancel_and_error_no_transcription(self):
        cancel=Event()
        cancel.set()
        with patch.object(sensevoice,"warmup") as start,patch.object(sensevoice,"transcribe") as asr:
            self.assertFalse(speech.listen(Event(),cancel,Mock(),Mock()))
            start.assert_not_called()
            with patch.object(mic,"capture",side_effect=RuntimeError("设备错误")),self.assertRaises(RuntimeError):
                speech.listen(Event(),Event(),Mock(),Mock())
            asr.assert_not_called()

    def test_normalize_only_unambiguous_board_phrase(self):
        self.assertEqual(sensevoice.normalize("下载5号格。"),"下在5号格。")
        for text in ("下载5号文件","下载5号格？","不要下载5号格。","下载5号格和3号格"):
            self.assertEqual(sensevoice.normalize(text),text)
        with self.assertRaises(RuntimeError):
            sensevoice.normalize("。。。")

    def test_no_decoding_on_silence(self):
        # The production UI rejects silence before ever calling the runtime.
        with patch.object(sensevoice,"warmup"),patch.object(sensevoice,"transcribe") as asr:
            with patch.object(mic,"chunks",return_value=iter_gen([QUIET]*110)),self.assertRaises(RuntimeError):
                speech.listen(Event(),Event(),Mock(),Mock())
            asr.assert_not_called()


def iter_gen(frames):
    yield from frames


class VoicePanel(unittest.TestCase):
    def setUp(self):
        self.app=w.QApplication.instance() or w.QApplication([])
        with patch("pc.robot_ui.devices",return_value=[]),patch("pc.robot_ui.ports",return_value=[]):
            self.win=RobotDesk()
        self.win.timer.stop()
        self.win.video.stop()
        self.panel=self.win.agent
        self.panel.poller.stop()
        self.addCleanup(self.win.close)
        self.addCleanup(self.app.processEvents)
        for item in (patch.object(self.panel,"isVisible",return_value=True),
                     patch("pc.agent_ui.background")):
            self.worker=item.start()
            self.addCleanup(item.stop)

    def start(self):
        panel=self.panel
        panel.listen_btn.click()
        kind,token,func,finish,cancel,level,decoding=self.worker.call_args[0][1:]
        self.assertEqual((kind,func),("asr",speech.listen))
        level(1.2,67)
        panel.poll()
        self.assertEqual(panel.meter.value(),67)
        self.assertFalse(panel.meter.isHidden())
        self.assertEqual(panel.listen_btn.text(),"结束录音")
        return token,finish,cancel,decoding

    def test_button_one_submission(self):
        p=self.panel
        token,finish,cancel,decoding=self.start()
        p.listen_btn.click()
        self.assertTrue(finish.is_set())
        self.assertFalse(cancel.is_set())
        decoding()
        p.poll()
        self.assertTrue(p.meter.isHidden())
        self.assertFalse(p.listen_btn.isEnabled())
        p.events.put(("asr",token,"下在五号格。",None))
        p.poll()
        self.assertEqual(self.worker.call_count,2)
        self.assertEqual(self.worker.call_args[0][1],"turn")
        self.assertEqual(self.worker.call_args[0][4],"下在五号格。")
        self.assertIsNone(p.pending)

    def test_cancel_discards_late_result(self):
        p=self.panel
        token,finish,cancel,decoding=self.start()
        p.cancel_btn.click()
        self.assertTrue(cancel.is_set())
        decoding()
        p.events.put(("asr",token,"下在五号格。",None))
        p.poll()
        self.assertEqual(self.worker.call_count,1)
        self.assertFalse(p.busy)
        self.assertFalse(p.recording)
        self.assertTrue(p.listen_btn.isEnabled())

    def test_changed_game_or_failed_model(self):
        p=self.panel
        token,finish,cancel,decoding=self.start()
        self.win.robot.configure(level="普通")
        p.events.put(("asr",token,"开新局",None))
        p.poll()
        self.assertTrue(cancel.is_set())
        self.assertEqual(self.worker.call_count,1)
        token,finish,cancel,decoding=self.start()
        p.events.put(("asr",token,None,"本地识别错误"))
        p.poll()
        self.assertTrue(p.send_btn.isEnabled())
        self.assertFalse(p.busy)
        self.assertIn("本地识别错误",p.chat.toPlainText())
