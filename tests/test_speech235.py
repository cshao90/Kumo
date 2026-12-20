"""Regression tests for local gain, masked speech, timing and old cache hits."""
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

R=live.RATE

class SpeechSignal(unittest.TestCase):
    def test_quiet_response_next_to_loud_speaker_without_clipping_or_playback_changes(self):
        audio=np.zeros(2*R,'f')
        audio[:R//2]=.85
        audio[R//2:R]=.002
        audio[R:R+R//2]=.0001
        orig=audio.copy()
        result=live.level_dialogue(audio)
        np.testing.assert_array_equal(orig,audio)
        np.testing.assert_array_equal(orig[:R//2],result[:R//2])
        self.assertEqual(result.dtype,audio.dtype)
        self.assertAlmostEqual(result[3*R//4],.016)
        self.assertLess(abs(result[R//2]-.002),1e-6)
        np.testing.assert_array_equal(orig[R:],result[R:])

    def test_background_in_one_part_of_a_long_gap_and_controls(self):
        audio=np.zeros(R*18,'f')
        self.assertFalse(live.background_present(audio))
        self.assertFalse(live.background_present(np.full(R,.1,'f')))
        audio[R:2*R]=np.random.default_rng(19).normal(0,.005,R)
        self.assertTrue(live.background_present(audio))
        self.assertFalse(live.background_present(audio[:R]))
        with patch.object(live,'dialogue_copy',side_effect=AssertionError):
            self.assertEqual(list(live.anime_retries(audio,0,0,18,[[0,18,'active']])),[])
            self.assertEqual(list(live.anime_retries(audio[:R],0,0,1,[])),[])

    def test_music_reduction_keeps_length_timing_and_input_unchanged(self):
        x=np.arange(R+91)/R
        tone=(np.sin(x*2*np.pi*300)*.3).astype('f')
        tone[8203]+=.5
        old=tone.copy()
        result=live.dialogue_copy(tone)
        self.assertEqual(result.dtype,tone.dtype)
        self.assertEqual(len(result),len(tone))
        np.testing.assert_array_equal(old,tone)
        self.assertTrue(np.isfinite(result).all())
        self.assertEqual(np.argmax(abs(result)),8203)
        self.assertLess(np.std(result),np.std(tone)*.40)

    def test_secondary_clip_cannot_borrow_known_speaker_or_next_answer(self):
        audio=np.arange(4*R,dtype='f')
        candidates=[(None,10.4,11.4),(None,12.05,12.35),(None,12.45,12.91),(None,13.2,13.5)]
        sample=lambda n:round((n-10)*R)
        regions=[(sample(a),sample(b),sample(candidates[i-1][2]) if i else 0,
                  sample(candidates[i+1][1]) if i+1<len(candidates) else len(audio))
                 for i,(_,a,b) in enumerate(candidates)]
        with (patch.object(live,'dialogue_copy',return_value=audio),
              patch.object(live,'anime_regions',return_value=regions),
              patch.object(live,'voiced_seconds',side_effect=[.224,.224,.064])):
            hits=list(live.anime_retries(audio,10,10,14,[[11,12,'先说话']]))
        self.assertEqual([(a,b) for clip,a,b in hits],[(12.05,12.35),(12.45,12.91)])
        self.assertEqual(hits[0][0][0],2*R)
        self.assertLess(hits[0][0][-1],2.45*R)
        self.assertGreaterEqual(hits[1][0][0],2.35*R)

    def test_recheck_split_outros_without_losing_the_original_turn(self):
        prefix=[.2,.7,'ご視聴']
        thanks=[.855,1.52,'ありがとうございました']
        self.assertEqual(live.merge_anime_retries([], [prefix,thanks]),[])
        self.assertEqual(live.merge_anime_retries([thanks],[prefix]),[thanks])
        self.assertEqual(live.merge_anime_retries([],[[.2,.5,'それではまた']]),[])

    def test_260ms_gap_does_not_depend_on_background_elsewhere(self):
        x=np.random.default_rng(8).normal(0,.01,3*R).astype('f')
        with (patch.object(live,'anime_regions',return_value=[(16320,19920,0,len(x))]),
              patch.object(live,'voiced_seconds',return_value=.192)):
            for end in (2.5,3):
                clips=list(live.anime_retries(x,0,0,3,[[0,1,'先'],[1.26,end,'後']]))
                self.assertEqual([(a,b) for _,a,b in clips],[(1.02,1.245)])

    def test_clipped_reply_has_one_owner_and_full_audio_for_recovery(self):
        cut=17.95
        def detect(x,opts):
            edges=np.flatnonzero(np.diff(np.r_[False, abs(x)>.3, False]))
            return [dict(start=a,end=b) for a,b in edges.reshape(-1,2)]
        with (patch('faster_whisper.vad.get_speech_timestamps',side_effect=detect),
              patch.object(live,'dialogue_copy',side_effect=lambda x:x),
              patch.object(live,'voiced_seconds',return_value=.32)):
            for duration in (.256,.6,.7,1.8):
                x=np.random.default_rng(1).normal(0,.003,36*R).astype('f')
                first=round((cut-duration/2)*R)
                x[first:first+round(duration*R)]=.8
                left=(x[:25*R],0,0,cut)
                right=(x[14*R:],14,cut,36)
                for fn in (live.anime_windows,live.anime_retries):
                    args=([],) if fn==live.anime_retries else ()
                    self.assertEqual(list(fn(*left,*args)),[])
                    (clip,a,b),=list(fn(*right,*args))
                    self.assertEqual((a,b),(cut,round(cut+duration/2,3)))
                    self.assertEqual(np.count_nonzero(clip>.3),round(duration*R))

    def test_short_human_response_instead_of_markers_and_breath(self):
        for text in ('こっち！','じゃあ','いえいえ','すっごい','ここ','ろく','いい'):
            self.assertEqual(live.japanese_clean(text),text)
        for text in ('音楽','音楽を聴く','（笑）聞いた？'):
            self.assertEqual(live.japanese_clean(text),text)
        for text in ('(音楽)','はぁ、はぁ','…','(笑)','♪','（拍手）','【音楽】','（ＢＧＭ）','♪音楽♪'):
            self.assertEqual(live.japanese_clean(text),'')

    def test_narrow_gap_needs_discrete_voice_instead_of_alignment_spill(self):
        audio=np.ones(2*R,'f')
        rows=[[0,1,'どうする？'],[1.22,2,'行きます。']]
        with patch('faster_whisper.vad.get_speech_timestamps') as vad:
            vad.return_value=[dict(start=32*512,end=36*512)]
            self.assertEqual(live.speech_gaps(audio,0,0,2,rows),[(R,round(1.22*R))])
            vad.return_value=[dict(start=24*512,end=36*512)]
            self.assertEqual(live.speech_gaps(audio,0,0,2,rows),[])

    def test_padding_cannot_create_a_second_subtitle_from_the_next_word(self):
        row=[9.01,9.29,'それ']
        with patch.object(live,'voiced_seconds',return_value=0) as evidence:
            self.assertTrue(live.retry_fragment(row,[[9.33,9.77,'それじゃあ']],None,0))
            self.assertFalse(live.retry_fragment(row,[[9.33,9.77,'それ']],None,0))
            self.assertFalse(live.retry_fragment(row,[[9.33,9.77,'はい']],None,0))
            evidence.return_value=.16
            self.assertFalse(live.retry_fragment(row,[[9.33,9.77,'それじゃあ']],None,0))

class AnimePipeline(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.status=self.root/'job.json'
        self.video=self.root/'movie.wav'
        self.clock=self.status.with_suffix('.pos')
        self.clock.write_text('0 1 4 0 0')
        with wave.open(str(self.video),'wb') as output:
            output.setparams((1,2,R,0,'NONE','NONE'))
            output.writeframes(np.random.default_rng(12).normal(0,500,4*R).astype('<i2').tobytes())
        self.model=Mock()
        self.engine=Mock()
        self.engine.translate.side_effect=lambda lines,*args:['译'+x for x in lines]
        self.enterContext(patch.object(live,'load_models',return_value=(self.model,self.engine)))
        self.enterContext(patch.object(live,'allocation',return_value=(1,1,False)))
        self.main=self.enterContext(patch.object(live,'anime_windows',return_value=[]))
        self.retry=self.enterContext(patch.object(live,'anime_retries',return_value=[(np.ones(R,'f'),1,2)]))

    def response(self,text,prob=.01,logp=-.3):
        return [Obj(text=text,words=[],start=0,end=8,no_speech_prob=prob,avg_logprob=logp)],Obj(language='ja',duration_after_vad=1)

    def play(self,target='original'):
        live.play(self.video,0,self.status,'ja',self.root,'anime',target,'balanced','cpu',review='off')
        return json.loads(self.status.read_text())

    def test_annotation_recovered_and_sent_to_translation_once(self):
        self.main.return_value=[(np.ones(R,'f'),1,2)]
        self.model.transcribe.side_effect=[self.response('(音楽)'),self.response('こっち！')]
        rows=self.play('zh')['rows']
        self.assertEqual(rows,[[1,2,'译こっち！']])
        self.assertEqual(self.retry.call_args.args[-1],[])
        self.assertEqual(self.play('zh')['rows'],rows)
        self.assertEqual(self.model.transcribe.call_count,2)
        self.engine.translate.assert_called_once()
        for call in self.model.transcribe.call_args_list:
            self.assertTrue(call.kwargs['without_timestamps'])
            self.assertFalse(call.kwargs['word_timestamps'])
            self.assertNotIn('initial_prompt',call.kwargs)

    def test_recovery_refuses_promos_loops_and_weak_guesses(self):
        for i,response in enumerate([self.response('ご視聴ありがとうございました。'),
                self.response('来て、'*8),self.response('もしかして',prob=.85),self.response('はい',logp=-1.1)]):
            self.model.transcribe.return_value=response
            self.video.rename(self.root/f'test{i}.wav')
            self.video=self.root/f'test{i}.wav'
            self.assertEqual(self.play()['rows'],[])
        self.assertEqual(self.model.transcribe.call_count,4)

    def test_old_empty_speech_and_finished_srt_do_not_block_new_recognition(self):
        self.model.transcribe.return_value=self.response('待って')
        st=self.video.stat()
        tag=f'{self.video.resolve()}|{st.st_size}|{st.st_mtime_ns}|0|ja|anime'
        def key(value):return hashlib.sha256(value.encode()).hexdigest()[:16]
        speech=key(tag)
        previous=key(tag+'|hy3-2212|proof4|natural|off|')
        subs=self.root/'Subtitles'
        job=subs/'.cache'/('speech-'+speech)/'0.asr'
        job.parent.mkdir(parents=True)
        job.write_text(json.dumps([[],'','',None,[0,4],'turn234']))
        older=subs/f'movie.{previous}.zh.srt'
        older.write_text(live.srt([[2,3,'手改旧字幕']],2))
        original=older.read_bytes()
        state=self.play('zh')
        self.assertEqual(state['rows'],[[1,2,'译待って']])
        self.assertNotEqual(Path(state['file']),older)
        self.assertEqual(older.read_bytes(),original)
        # The anime recognizer has a new source namespace. The stale
        # transcript must be ignored, even if its former SRT was edited.
        self.assertIsNone(live.speech_record(job))
        current=subs/'.cache'/('speech-'+key(tag+'|'+live.ANIME_REVISION))/'0.asr'
        self.assertEqual(live.speech_record(current)[5],live.RECALL)
        self.assertEqual(self.play()['rows'],[[1,2,'待って']])
        self.model.transcribe.assert_called_once()

if __name__=='__main__':unittest.main()
