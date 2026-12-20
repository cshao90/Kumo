"""Regression tests for uncertain speech, sign-off tails and cached originals."""
import hashlib
import json
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import live


WATCH='ご視聴ありがとうございました。'
SUBSCRIBE='チャンネル登録お願いします。'
HEAD='待って！まだ話がある。'


def segment(text='明日また来ます。',start=1,end=3,prob=.8,logp=-1.,words=None):
    return Obj(text=text,start=start,end=end,words=words or [],
               no_speech_prob=prob,avg_logprob=logp)


class SpeechEvidence(unittest.TestCase):
    def test_only_long_uncertain_lines_need_a_second_check(self):
        safe=[segment(prob=.58),segment(logp=-.82),segment('はい！'),
              segment(end=1.32),Obj(text='音声の確率がない。',start=1,end=3)]
        audio=np.zeros(4*live.RATE,'f')
        with patch.object(live,'voiced_seconds',side_effect=AssertionError):
            self.assertEqual(list(live.speech_evidence(iter(safe),audio,0)),safe)
            weak=segment()
            self.assertEqual(list(live.speech_evidence([weak],None,0)),[weak])

    def test_word_times_exclude_neighbouring_speech_and_include_origin(self):
        weak=segment(start=0,end=4,words=[Obj(start=1,end=1.3),Obj(start=1.3,end=2)])
        audio=np.full(4*live.RATE,.1,'f')
        audio[live.RATE:2*live.RATE]=0
        # All non-silent samples are outside the aligned words.
        with patch('faster_whisper.vad.get_vad_model',side_effect=AssertionError):
            self.assertEqual(list(live.speech_evidence([weak],audio,14)),[])
        with patch.object(live,'voiced_seconds',return_value=.096) as check:
            self.assertEqual(list(live.speech_evidence([weak],audio,14)),[weak])
            check.assert_called_once_with(15,16,audio,14,live.SILERO_RETRY['threshold'])

    def test_three_voiced_frames_rescue_an_uncertain_unaligned_line(self):
        weak=segment()
        audio=np.ones(4*live.RATE,'f')
        for frames,expected in [(2,[]),(3,[weak])]:
            def score(samples):
                values=np.zeros(len(samples)//512,'f')
                values[-frames:]=.9
                return values
            with patch('faster_whisper.vad.get_vad_model',return_value=score):
                self.assertEqual(list(live.speech_evidence([weak],audio,6)),expected)


class SignOffTail(unittest.TestCase):
    def test_unconfirmed_tail_drops_only_the_formula(self):
        rows=[[7,9,HEAD+' '+WATCH],[9.4,10,'聞いてる？']]
        self.assertEqual(live._outro_tail(rows[0][2]),(HEAD,WATCH))
        for answer in ('',HEAD,SUBSCRIBE,HEAD+SUBSCRIBE):
            confirm=Mock(return_value=answer)
            self.assertEqual(live.filter_outros(rows,None,7,confirm),[[7,9,HEAD],rows[1]])
            confirm.assert_called_once_with(7,9)
        # No second decode is needed if the region itself has no speech.
        silent=np.zeros(3*live.RATE,'f')
        with patch.object(live,'voiced_seconds',return_value=0):
            confirm=Mock(side_effect=AssertionError)
            self.assertEqual(live.filter_outros(rows,silent,7,confirm),[[7,9,HEAD],rows[1]])

    def test_confirmation_can_repeat_the_whole_line_or_only_the_sign_off(self):
        rows=[[1,3,HEAD+WATCH]]
        for answer in (HEAD+WATCH,'ご視聴ありがとうございます。'):
            self.assertEqual(live.filter_outros(rows,None,0,Mock(return_value=answer)),rows)
        self.assertEqual(live.filter_outros(rows,None,0),rows)
        self.assertIsNone(live._outro_tail(WATCH+SUBSCRIBE))

    def test_quoted_and_embedded_formulas_are_dialogue(self):
        for text in ('彼は「待って！'+WATCH+'」','画面に何と書いてある？'+WATCH,
                     '次の字幕です。'+WATCH,'彼が「'+WATCH+'」と言った。',
                     HEAD+'見てくれて嬉しかったよ。',HEAD+'ありがとう。'):
            with self.subTest(text=text):
                rows=[[1,3,text]]
                self.assertIsNone(live._outro_tail(text))
                self.assertEqual(live.filter_outros(rows,None,0,Mock(side_effect=AssertionError)),rows)


class OriginalPlayback(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root=Path(directory.name)
        self.video=self.root/'movie.wav'
        self.status=self.root/'status.json'
        self.status.with_suffix('.pos').write_text('0 1 4 0 0')
        with wave.open(str(self.video),'wb') as output:
            output.setparams((1,2,live.RATE,0,'NONE','NONE'))
            output.writeframes(b'\0\4'*4*live.RATE)
        self.model=Mock()
        self.info=Obj(duration_after_vad=2,language='ja')
        self.load=self.enterContext(patch.object(live,'load_models',return_value=(self.model,None)))
        self.gaps=self.enterContext(patch.object(live,'speech_gaps',return_value=[]))
        stat=self.video.stat()
        tag=f'{self.video.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|0|ja|turbo|{live.JP_TIMING_REVISION}'
        self.key=hashlib.sha256(tag.encode()).hexdigest()[:16]
        self.subs=self.root/'Subtitles'
        self.job=self.subs/'.cache'/('speech-'+self.key)/'0.asr'
        self.job.parent.mkdir(parents=True)

    def play(self):
        live.play(self.video,0,self.status,'ja',self.root,'turbo','original','balanced','cpu')
        return json.loads(self.status.read_text('utf-8'))

    def test_weak_phantom_is_removed_before_gap_retry(self):
        reply=segment('はい',.12,.4,.05,-.2)
        self.model.transcribe.side_effect=[([segment()],self.info),([reply],self.info)]
        def uncovered(audio,offset,lo,hi,rows):
            self.assertEqual(rows,[])
            return [(live.RATE,3*live.RATE)]
        self.gaps.side_effect=uncovered
        with patch.object(live,'voiced_seconds',return_value=.064):
            self.assertEqual(self.play()['rows'],[[1.12,1.4,'はい']])
        self.gaps.assert_called_once()
        self.assertEqual(self.model.transcribe.call_count,2)
        self.assertFalse(self.model.transcribe.call_args.kwargs['vad_filter'])

    def test_old_recognitions_are_invalidated_even_if_they_look_complete(self):
        def read(rows,version):
            self.job.write_text(json.dumps([rows,'','','ja',[0,4],version]),'utf-8')
            return live.speech_record(self.job,4)
        for version in ('silero229','silero2212','turn234'):
            for safe in ([],[[1,3,HEAD]],[[1,1.2,'はい'],[1.3,1.5,'はい']]):
                self.assertIsNone(read(safe,version))
                self.assertEqual(read(safe,live.RECALL)[0],safe)
            for suspect in ([[1,3,HEAD+WATCH]],[[1,3,WATCH]],[[1,3,'来て、'*8]]):
                self.assertIsNone(read(suspect,version))
                self.assertEqual(read(suspect,live.RECALL)[0],suspect)

    def test_current_original_is_reused_without_loading_speech(self):
        path=self.subs/f'movie.{self.key}.{live.RECALL}.original.srt'
        rows=[[1,3,HEAD]]
        path.write_text(live.srt(rows,2),'utf-8')
        result=self.play()
        self.assertEqual(Path(result['file']),path)
        self.assertEqual(result['rows'],rows)
        self.load.assert_not_called()

    def test_suspect_export_and_speech_record_redecode_once_and_preserve_original(self):
        path=self.subs/f'movie.{self.key}.silero2212.original.srt'
        rows=[[1,3,HEAD+WATCH]]
        path.write_text(live.srt(rows,2),'utf-8')
        original=path.read_bytes()
        self.job.write_text(json.dumps([rows,'','','ja',[0,4],'silero2212']),'utf-8')
        self.model.transcribe.return_value=([segment(HEAD,prob=.1,logp=-.2)],self.info)
        result=self.play()
        self.assertEqual(result['rows'],[[1,3,HEAD]])
        self.assertNotEqual(Path(result['file']),path)
        self.assertEqual(path.read_bytes(),original)
        record=live.speech_record(self.job,4)
        self.assertEqual((record[0],record[-1]),(result['rows'],live.RECALL))
        self.assertEqual(self.play()['rows'],result['rows'])
        self.model.transcribe.assert_called_once()
