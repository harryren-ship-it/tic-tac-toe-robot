"""Device-free microphone diagnostic checks."""
import io
import unittest
from unittest.mock import patch
import wave

import numpy as np
from pc import speech_check as check


class MicCheck(unittest.TestCase):
    def test_meter_wave_and_silence(self):
        x=np.zeros(check.RATE*8,dtype='<i2')
        self.assertEqual(check.levels(x.tobytes())["speech"],-100)
        x[check.RATE:check.RATE*5]=16384
        stats=check.levels(x.tobytes())
        self.assertEqual(stats,dict(speech=-6,quiet=-100,peak=-6,clipped=0))
        x[check.RATE:]=32767
        self.assertGreater(check.levels(x.tobytes())["clipped"],80)
        with wave.open(io.BytesIO(check.to_wave(x.tobytes()))) as f:
            self.assertEqual((f.getframerate(),f.getnchannels(),f.getnframes()),(16000,1,len(x)))

    def test_does_not_record_on_launch(self):
        app=check.w.QApplication.instance() or check.w.QApplication([])
        with patch.object(check,"record") as capture,patch.object(check,"compare") as asr:
            gui=check.Check()
            app.processEvents()
            self.assertTrue(gui.start.isEnabled())
            self.assertFalse(gui.play.isEnabled())
            gui.close()
            capture.assert_not_called()
            asr.assert_not_called()

    @patch("pc.speech_check._run")
    def test_compare_same_wave_no_auto_submit(self,run):
        run.return_value='{"text":"片段","score":0.21}\n{"text":"全句","score":0.61}'
        first,second=check.compare(b"test audio")
        self.assertEqual((first["text"],second["text"]),("片段","全句"))
        self.assertEqual(run.call_count,1)
        self.assertIn("SetInputToWaveStream",run.call_args[0][0])
        self.assertNotIn("SetInputToDefaultAudioDevice",run.call_args[0][0])
