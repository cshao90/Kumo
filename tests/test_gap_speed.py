import json,sys,tempfile,unittest,wave
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock,patch

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import live


def intervals(*pairs):
    return [(round(a*live.RATE),round(b*live.RATE)) for a,b in pairs]


def segment(*words,probability=.05):
    return Obj(words=[Obj(start=a,end=b,word=text) for a,b,text in words],
               no_speech_prob=probability,avg_logprob=-.2,compression_ratio=1)


class GapRecovery(unittest.TestCase):
    def test_windows_are_bounded_and_do_not_drop_gaps(self):
        gaps=intervals((0,.2),(4,4.2),(8,8.2),(12,12.2),(13,16),(16.5,17),(22,23))
        windows=list(live.retry_windows(gaps))
        self.assertEqual(windows,[gaps[:3],gaps[3:4],gaps[4:5],gaps[5:6],gaps[6:]])
        self.assertEqual(list(live.retry_windows([])),[])

    def test_original_offset_and_confidence_per_gap(self):
        gaps=intervals((1,1.2),(2,3))
        audio=np.zeros(3*live.RATE,'f')
        pieces=[segment((0,.18,'はい'),(.25,.91,'既存'),(.96,1.52,'うん'),probability=.5)]
        # A marginal segment can support the longer gap but not a 200 ms reply.
        self.assertEqual(list(live.retry_rows(pieces,gaps,audio,15,15,18,'ja')),[[17,17.52,'うん']])
        pieces[0].no_speech_prob=.05
        self.assertEqual(list(live.retry_rows(pieces,gaps,audio,15,15,18,'ja')),
                         [[16,16.18,'はい'],[17,17.52,'うん']])

    def test_no_segment_spanning_an_existing_turn(self):
        cross=segment()
        cross.start=0;cross.end=1.6;cross.text='両方の人'
        reply=segment()
        reply.start=1.45;reply.end=1.7;reply.text='はい'
        gaps=intervals((0,1),(1.4,1.9))
        self.assertEqual(list(live.retry_rows([cross,reply],gaps,np.zeros(32000,'f'),0,0,2,'ja')),
                         [[1.45,1.7,'はい']])

    def test_one_retry_for_three_short_gaps_with_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            video=base/'clip.wav';job=base/'job.json'
            job.with_suffix('.pos').write_text('0 1 4 0 1')
            with wave.open(str(video),'wb') as f:
                f.setparams((1,2,live.RATE,0,'NONE','NONE'))
                f.writeframes(b'\x00\x04'*4*live.RATE)
            info=Obj(duration_after_vad=3,language='ja',language_probability=.99)
            main=segment((.8,1.4,'元の台詞。'),(1.9,2.4,'次の台詞。'))
            retry=segment((0,.17,'はい'),(.3,.9,'重複'),(1,1.2,'いいえ'),
                          (1.4,1.9,'重複'),(2,2.18,'ご視聴ありがとうございました'))
            model=Mock()
            model.transcribe.side_effect=[([main],info),([retry],info)]
            translator=Mock()
            translator.translate.side_effect=lambda lines,*args:lines
            gaps=intervals((.5,.7),(1.5,1.7),(2.5,2.7))
            with patch.object(live,'load_models',return_value=(model,translator)), \
                 patch.object(live,'speech_gaps',return_value=gaps):
                live.play(video,0,job,'auto',base,'asr','original')
            self.assertEqual(model.transcribe.call_count,2)
            call=model.transcribe.call_args
            self.assertEqual(len(call.args[0]),round(2.2*live.RATE))
            self.assertEqual(call.kwargs['language'],'ja')
            self.assertFalse(call.kwargs['vad_filter'])
            self.assertEqual(json.loads(job.read_text())['rows'],
                             [[.5,.67,'はい'],[.8,1.4,'元の台詞。'],[1.5,1.7,'いいえ'],[1.9,2.4,'次の台詞。']])
