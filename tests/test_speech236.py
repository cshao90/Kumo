"""Regression tests for quiet replies, strong hiss and multichannel dialogue."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import av
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import live

R=live.RATE

def multichannel_test(layout):
    count=len(av.AudioLayout(layout).channels)
    sr=44100
    frames=np.zeros((sr*3,count),dtype='<i2')
    channel=2 if count>2 else 0
    frames[sr:sr*2,channel]=10000
    with tempfile.TemporaryDirectory() as root:
        path=Path(root)/'test.wav'
        with av.open(str(path),'w') as media:
            audio=media.add_stream('pcm_s16le',rate=sr)
            audio.layout=layout
            for i in range(0,len(frames),4096):
                frame=av.AudioFrame.from_ndarray(frames[i:i+4096].reshape(1,-1),format='s16',layout=layout)
                frame.rate=sr
                media.mux(audio.encode(frame))
            media.mux(audio.encode(None))
        with av.open(str(path)) as media:
            plan=live.dialogue_channels(media,0)
            assert plan is not None
            plain=live.read_slot(media,0,0,3)
            mix,off,lo,hi,channels=live.read_slot(media,0,0,3,focus=plan)
            assert (off,lo,hi)==plain[1:]==(0,0,3)
            np.testing.assert_equal(plain[0],mix)
            assert len(channels)==(2 if count==2 else 1)
            assert channels[0].shape==(3*R,)
            assert abs(channels[0][R+2000]-10000/32768)<1e-4
            assert np.max(abs(channels[0][:R-500]))<1e-5
            assert np.max(abs(channels[0][R*2+500:]))<1e-5

class Speech236(unittest.TestCase):
    def test_channel_timing(self):
        for layout in ('stereo','5.1'):
            with self.subTest(layout=layout):multichannel_test(layout)

    def test_interleaved_71_in_child(self):
        # A PyAV 16 planar 8-channel conversion can crash a native process.
        result=subprocess.run([sys.executable,'-B',__file__,'probe71'],
            capture_output=True,timeout=45)
        self.assertEqual(result.returncode,0,result.stderr[-800:])

    def test_weak_response_between_clicks_and_short_tail(self):
        signal=np.full(R+4500,.001,dtype='f')
        signal[1000::8000]=.12
        original=signal.copy()
        enhanced=live.level_dialogue(signal)
        np.testing.assert_equal(signal,original)
        self.assertEqual(enhanced.dtype,signal.dtype)
        for i in [1000,9000,17000]:
            self.assertEqual(enhanced[i],signal[i])
            self.assertAlmostEqual(enhanced[i+2000],.008)
        self.assertLessEqual(abs(enhanced).max(),.12+1e-6)

    def test_mixed_volume_no_signal_and_unrelated_noise(self):
        for x in (np.zeros(R,'f'),np.full(R,.07,'f'),np.full(R,.0001,'f')):
            self.assertIs(live.level_dialogue(x),x)
        x=np.zeros(R,'f')
        x[1000]=.06
        x[4000:6000]=.011
        np.testing.assert_equal(live.level_dialogue(x),x)

    def test_stationary_noise_must_not_create_voice(self):
        x=np.random.default_rng(1).standard_normal(164516).astype('f')*.055
        self.assertIs(live.reduce_steady_hiss(x),x)

    def test_hiss_keeps_detected_utterance_when_processing_removes_it(self):
        x=np.random.default_rng(7).normal(0,.095,3*R).astype('f')
        with patch.object(live,'anime_regions',side_effect=[[(2048,12288,0,20000)],[]]):
            self.assertIs(live.reduce_steady_hiss(x),x)
        with patch.object(live,'anime_regions',side_effect=[[(2048,12288,0,20000)],
             [(2048,12288,0,20000),(22488,31111,0,44000)]]):
            self.assertIs(live.reduce_steady_hiss(x),x)
        with (patch.object(live,'anime_regions',side_effect=[[(2048,5120,0,20000)],[]]),
              patch.object(live,'voiced_seconds',return_value=0.)):
            y=live.reduce_steady_hiss(x)
            self.assertEqual(y.shape,x.shape)
            self.assertEqual(y.dtype,x.dtype)
            self.assertLess(y.std(),x.std())

    def test_hiss_never_replaces_supported_short_turn(self):
        x=np.random.default_rng(7).normal(0,.095,3*R).astype('f')
        small=[(2048,5120,0,20000)]
        with (patch.object(live,'anime_regions',return_value=small),
              patch.object(live,'voiced_seconds',return_value=.16),
              patch.object(live,'dialogue_copy',side_effect=AssertionError)):
            self.assertIs(live.reduce_steady_hiss(x),x)
        with (patch.object(live,'anime_regions',return_value=small),
              patch.object(live,'voiced_seconds',return_value=0.)):
            self.assertIs(live.reduce_steady_hiss(x),x)

    def test_local_channel_focus_keeps_other_speaker_and_quick_replies(self):
        x=np.random.default_rng(42).normal(0,.12,3*R).astype('f')
        dry=x.copy()
        side=np.zeros_like(x)
        regions=[]
        for a in (4096,12288,25088):
            side[a:a+6144]=np.sin(np.arange(6144)*.08)*.09
            regions.append((a,a+6144,0,len(x)))
        with (patch.object(live,'anime_regions',side_effect=[regions,[regions[-1]]]),
              patch.object(live,'voiced_seconds',return_value=.32)):
            y=live.focus_dialogue(x,[side])
        np.testing.assert_equal(x,dry)
        for a,b,_,_ in regions[:2]:
            np.testing.assert_allclose(y[a:b],side[a:b])
        np.testing.assert_equal(y[23000:],x[23000:])

    def test_no_replacement_for_duplicate_or_empty_channel(self):
        x=np.random.default_rng(4).normal(0,.08,R).astype('f')
        with patch.object(live,'anime_regions',side_effect=AssertionError):
            self.assertIs(live.focus_dialogue(x,[x.copy(),np.zeros_like(x)]),x)

    def test_preserve_drawn_out_spoken_answers_only(self):
        for line in ('お〜い！','お～い','はーい','はあい','いーえ','こっちー','はぁい'):
            self.assertEqual(live.japanese_clean(line),line)
        for line in ('はぁ','うーん','（音楽）','…'):
            self.assertFalse(live.japanese_clean(line))

if __name__=='__main__':
    if 'probe71' in sys.argv:multichannel_test('7.1')
    else:unittest.main()
