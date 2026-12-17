"""Word-level turn boundaries using reproducible signals and no model files."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import live


RATE=live.RATE
DARK=(1,.50,.35,.20,.10)
BRIGHT=(.20,1,.40,.70,.60)


def voiced(pitch,shape=DARK,seconds=.30):
    t=np.arange(round(RATE*seconds))/RATE
    return (.10*sum(gain*np.sin(2*np.pi*pitch*k*t)
                    for k,gain in enumerate(shape,1))).astype('f')


def sequence(left,right,pause=.12):
    return np.concatenate([left,np.zeros(round(pause*RATE),'f'),right])


def cues(audio,words,lo=0,hi=1,offset=0,lang='ja'):
    segment=Obj(words=[Obj(start=a,end=b,word=w) for a,b,w in words])
    return list(live.phrases([segment],offset,lo+offset,hi+offset,audio,lang))


class Turns(unittest.TestCase):
    def setUp(self):
        self.left=voiced(122)
        self.right=voiced(176,BRIGHT)
        self.words=[(0,.30,'待って'),(.42,.72,'まだ')]
        self.merged=[[0,.72,'待ってまだ']]

    def test_moderate_pitch_and_timbre_change_after_short_pause(self):
        words=[(0,.30,'待って'),(.38,.68,'まだ')]
        for scale in (.08,1.):
            audio=sequence(self.left,scale*self.right,.08)
            for lang in ('ja','en'):
                self.assertEqual(cues(audio,words,offset=14,lang=lang),
                                 [[14,14.30,'待って'],[14.38,14.68,'まだ']])
        self.assertAlmostEqual(live.stable_pitch(self.left),122,delta=2)

    def test_contiguous_timestamps_can_include_a_pause(self):
        audio=sequence(self.left,self.right)
        for edge in (.30,.36,.42):
            words=[(0,edge,'待って'),(edge,.72,'まだ')]
            self.assertEqual(cues(audio,words),[[0,edge,'待って'],[edge,.72,'まだ']])

    def test_level_pitch_or_vowel_change_alone_keeps_one_turn(self):
        for right in (.03*self.left,voiced(200),voiced(122,BRIGHT),voiced(135,BRIGHT)):
            self.assertEqual(cues(sequence(self.left,right),self.words),self.merged)

    def test_no_split_for_a_timing_gap_over_speech_or_overlapping_words(self):
        continuous=np.concatenate([voiced(122,seconds=.42),voiced(242)])
        self.assertEqual(cues(continuous,self.words),self.merged)
        words=[(0,.37,'待って'),(.35,.72,'まだ')]
        self.assertEqual(cues(sequence(self.left,self.right),words),self.merged)
        self.assertEqual(cues(sequence(self.left,self.left+self.right),self.words),self.merged)
        mixed=voiced(154)+voiced(223)
        self.assertEqual(cues(sequence(self.left,mixed),self.words),self.merged)

    def test_unclear_pitch_brief_emphasis_and_missing_audio(self):
        noise=np.random.default_rng(17).normal(0,.05,len(self.left)).astype('f')
        burst=np.zeros_like(self.left)
        burst[:960]=voiced(242,seconds=.06)
        glide=np.concatenate([self.right[:2400],self.left[2400:]])
        for weak in (noise,noise*0,voiced(40,(1,)),burst,glide):
            self.assertEqual(cues(sequence(self.left,weak),self.words),self.merged)
        for missing in (None,self.left,sequence(self.left,self.right[:900])):
            self.assertEqual(cues(missing,self.words),self.merged)

    def test_short_initial_token_can_use_contiguous_audio(self):
        words=[(0,.30,'待って'),(.42,.50,'ま'),(.50,.72,'だ')]
        audio=sequence(self.left,self.right)
        self.assertEqual(cues(audio,words),[[0,.30,'待って'],[.42,.72,'まだ']])
        # The next slot owns the second token. Its voice cannot trigger
        # an earlier split, and each word must occur exactly once.
        self.assertEqual(cues(audio,words,hi=.50)+cues(audio,words,lo=.50),
                         [[0,.50,'待ってま'],[.50,.72,'だ']])

    def test_no_borrowing_across_a_second_pause_or_sentence_end(self):
        audio=sequence(self.left,self.right)
        for token,start in [('ま',.56),('ま。',.50)]:
            words=[(0,.30,'待って'),(.42,.50,token),(start,.72,'だ')]
            self.assertTrue(cues(audio,words)[0][2].startswith('待ってま'))

    def test_long_silence_splits_by_timing_without_inferring_a_speaker(self):
        audio=sequence(self.left,self.right,.70)
        self.assertFalse(live.voice_change(audio,0,0,.30,1.,1.30))
        self.assertEqual(cues(audio,[(0,.30,'待って'),(1.,1.30,'まだ')],hi=1.30),
                         [[0,.30,'待って'],[1.,1.30,'まだ']])

    def test_particle_cleanup_respects_a_clear_turn(self):
        rows=[[0,.30,'そうです'],[.42,.72,'ね']]
        self.assertEqual(live.clean_rows(rows,'ja',sequence(self.left,self.right),0),rows)
        self.assertEqual(live.clean_rows(rows,'ja',sequence(self.left,self.left),0),
                         [[0,.72,'そうですね']])
