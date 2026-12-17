"""Synthetic Japanese word alignment, without storing third-party samples."""
import sys, unittest
from pathlib import Path
from types import SimpleNamespace as Obj

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pkg'))
import live


class JapaneseTiming(unittest.TestCase):
    def voice(self, amplitude=.10):
        # A decoder stretches the leading word of the second turn across a
        # pause. True speech starts at 1.44 s, not at the word's 0.96 s.
        x=np.zeros(3*live.RATE,'f')
        x[round(1.44*live.RATE):round(2.22*live.RATE)]=amplitude
        return x

    def cues(self,x,lang='ja',offset=0):
        words=[Obj(start=a,end=b,word=w) for a,b,w in [
                (.00,.26,'それ'),(.26,.54,'じゃあ'),(.96,1.68,'十'),
                (1.68,1.92,'分'),(1.92,2.22,'です')]]
        return list(live.phrases([Obj(words=words)],offset,offset,offset+3,x,lang))

    def test_recover_real_pause_and_keep_both_turns(self):
        for offset in (0,14):
            self.assertEqual(self.cues(self.voice(),offset=offset),
                             [[offset,offset+.54,'それじゃあ'],[round(offset+1.38,3),round(offset+2.22,3),'十分です']])

    def test_continuous_background_noise_cannot_prove_a_pause(self):
        x=self.voice()
        x+=np.random.default_rng(21).normal(0,.012,size=len(x)).astype('f')
        self.assertEqual(self.cues(x),[[0,2.22,'それじゃあ十分です']])

    def test_soft_word_onset_preserved_before_loud_vowel(self):
        x=self.voice()
        x[round(.96*live.RATE):round(1.44*live.RATE)]=.002
        self.assertEqual(self.cues(x),[[0,2.22,'それじゃあ十分です']])

    def test_insufficient_evidence_preserves_word(self):
        for x in (None,self.voice()[:live.RATE],self.voice(0),self.voice(.0004)):
            self.assertEqual(self.cues(x),[[0,2.22,'それじゃあ十分です']])

    def test_other_languages_never_use_japanese_adjustment(self):
        self.assertEqual(self.cues(self.voice(),'en'),[[0,2.22,'それじゃあ十分です']])

    def test_short_word_and_normal_phrase_gap_remain_unchanged(self):
        x=self.voice()
        self.assertEqual(live.audible_start(x,0,.54,1.24,1.48),1.24)
        self.assertEqual(live.audible_start(x,0,.80,.96,1.68),.96)

    def test_word_straddling_slot_end_is_preserved_exactly_once(self):
        # The raw midpoint of 十 belongs to the first slot even though its
        # audible onset comes later. The second slot cannot recover it.
        x=np.zeros(19*live.RATE,'f')
        x[round(18.12*live.RATE):]=.12
        words=[Obj(start=a,end=b,word=w) for a,b,w in [
            (16.9,17.2,'それじゃあ'),(17.67,18.2,'十'),
            (18.2,18.4,'分'),(18.4,18.7,'です')]]
        rows=[]
        for lo,hi in [(0.,18.),(18.,19.)]:
            rows.extend(live.phrases([Obj(words=words)],0.,lo,hi,x,'ja'))
        self.assertEqual(''.join(r[2] for r in rows),'それじゃあ十分です')
