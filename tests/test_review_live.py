"""Exercise live.play with deterministic local ASR and a single translation engine."""
import hashlib
import json
import sys
import tempfile
import threading
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch

import av
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pkg'))
import live


class ReviewPlayback(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.movie = self.root / 'movie.wav'
        self.movie.touch()
        self.status = self.root / 'job.json'
        self.clock = self.status.with_suffix('.pos')
        self.count = 1
        self.lines = 1
        self.events = []
        self.states = []
        self.hook = None
        self.engine = Mock()
        self.engine.translate.side_effect = self.translate
        self.engine.proofread.side_effect = self.proofread
        self.model = Mock()
        self.model.model.num_workers = 1
        self.model.transcribe.side_effect = self.infer

        def media(*a, **kw):
            return nullcontext(Obj(duration=self.count*18*av.time_base, streams=Obj(audio=[1])))

        def decode(container, track, n, duration):
            return np.full(256, (n+2)/32, 'f'), n*18, n*18, n*18+18

        write = live.write_state

        def observe(path, msg, **fields):
            write(path, msg, **fields)
            if 'ranges' in fields:
                self.states.append(json.loads(path.read_text('utf-8')))

        self.enterContext(patch.object(av, 'open', side_effect=media))
        self.enterContext(patch.object(live, 'low_memory', return_value=False))
        self.enterContext(patch.object(live.Performance, 'allowed', return_value=list(range(16))))
        self.enterContext(patch.object(live.Performance, 'bind'))
        self.enterContext(patch.object(live, 'speech_gaps', return_value=[]))
        self.enterContext(patch.object(live, 'read_slot', side_effect=decode))
        self.enterContext(patch.object(live, 'write_state', side_effect=observe))
        self.load = self.enterContext(patch.object(live, 'load_speech', return_value=self.model))
        self.check = self.enterContext(patch.object(live, 'check'))
        self.mt = self.enterContext(patch.object(live, 'Translator', return_value=self.engine))

    def position(self, t, epoch=0, paused=False):
        live.atomic(self.clock, f'{t} 1 {self.count*18} {epoch} {int(paused)}')

    def play(self, *, t=0, paused=False, policy='flow', style='natural', review='on', target='zh', source='en'):
        self.position(t, paused=paused)
        live.play(self.movie, 0, self.status, source, self.root, 'turbo', target,
                  'fast', 'cpu', 'hy', style, review, policy)
        final = self.states[-1]
        self.assertTrue(final['done'])
        self.assertEqual(final['ranges'], [[0, self.count*18]])
        self.assertEqual(final['reviewed_ranges'], final['ranges'])
        if final['rows']:
            self.assertEqual(live.saved_rows(Path(final['file'])), final['rows'])
        return final

    def infer(self, audio, language, **kw):
        n = round(float(audio[0])*32)-2
        return ([Obj(start=.25+i, end=.75+i, words=[], text=f'{n}.{i}') for i in range(self.lines)],
                Obj(language=language, duration_after_vad=1))

    def translate(self, lines, *args):
        self.events.append(('draft', lines[0]))
        return ['初译'+s for s in lines]

    def proofread(self, rows, lang, previous, following, terms, target, interrupt):
        self.events.append(('review', rows[0][2]))
        if self.hook:
            result = self.hook(rows, interrupt)
            if result is not None:
                return result
        return ['复审'+r[2] for r in rows], 'reviewed'

    def test_sakura_joint_reading_keeps_source_cues_and_edited_export(self):
        raw=[[.1,.8,'もしかしたら…'],[1.,1.8,'荷物は…'],[2.,3.5,'届いていないかもしれない。']]
        self.model.transcribe.side_effect=lambda *a,**kw:(
            [Obj(start=x,end=y,words=[],text=t) for x,y,t in raw],
            Obj(language='ja',duration_after_vad=3.4))
        self.engine.translate.side_effect=lambda lines,*a:['第'+str(i+1)+'行' for i in range(len(lines))]
        self.position(.25)
        def render(style):
            live.play(self.movie,0,self.status,'ja',self.root,'turbo','zh','fast','cpu',
                      'sakura',style,'off','flow')
            self.assertTrue(self.states[-1]['done'])
            return self.states[-1]['rows']
        self.assertEqual(render('natural'),[[.1,3.5,'第1行']])
        self.assertEqual(self.engine.translate.call_args.args[0],[''.join(x[2] for x in raw)])
        self.assertFalse(self.engine.action_check)
        subs=self.root/'Subtitles'
        exported=next(subs.glob('*.original.srt'))
        self.assertEqual(live.saved_rows(exported),raw)
        job=next((subs/'.cache').glob('speech-*/0.asr'))
        self.assertEqual(live.speech_record(job)[0],raw)
        exported.write_text(live.srt([[.1,2.,'手工校正']],2),'utf-8')
        before=exported.read_bytes()
        self.assertEqual([r[:2] for r in render('faithful')],[r[:2] for r in raw])
        self.assertEqual(exported.read_bytes(),before)
        self.assertEqual(self.model.transcribe.call_count,1)

    def test_joint_reading_cannot_replace_missing_original(self):
        raw=[[.1,.8,'もしかしたら…'],[1.,1.8,'荷物は…'],[2.,3.5,'届いていないかもしれない。']]
        self.model.transcribe.side_effect=lambda *a,**kw:(
            [Obj(start=x,end=y,words=[],text=t) for x,y,t in raw],
            Obj(language='ja',duration_after_vad=3.4))
        self.position(.25)
        def render():
            live.play(self.movie,0,self.status,'ja',self.root,'turbo','zh','fast','cpu',
                      'sakura','natural','off','flow')
            self.assertTrue(self.states[-1]['done'])
        render()
        subs=self.root/'Subtitles'
        jp=next(subs.glob('*.original.srt'))
        zh=next(subs.glob('*.zh.srt'))
        self.assertEqual(live.saved_rows(jp),raw)
        original=zh.read_bytes()
        jp.unlink()
        zh.unlink()
        next((subs/'.cache').glob('speech-*/0.asr')).unlink()
        render()
        self.assertEqual(zh.read_bytes(),original)
        self.assertFalse(jp.exists())
        self.assertEqual(self.model.transcribe.call_count,1)

    def test_time_hints_from_cache_require_finite_ordered_pairs(self):
        job=self.root/'0.asr'
        data=[[[17.73,18,'出']],'','発\nわあ','ja',[0,18],live.RECALL]
        def read(extra):
            job.write_text(json.dumps(data+extra),'utf-8')
            return live.speech_record(job,36)
        self.assertEqual(read([]),data)
        pairs=[[18,18.3],[20.1,20.4]]
        self.assertEqual(read([pairs]),data+[pairs])
        for bad in (None,[],{},pairs[:1],[[18,float('nan')],pairs[1]],
                    [[True,18.3],pairs[1]],[[18,18.2],[20,38]]):
            self.assertEqual(read([bad]),data)

    def test_only_timed_overlap_can_complete_a_repeated_action(self):
        self.count=2
        self.position(0,paused=True)
        stat=self.movie.stat()
        tag=f'{self.movie.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|0|ja|turbo|{live.JP_TIMING_REVISION}'
        sub=self.root/'Subtitles'
        cache=sub/'.cache'/('speech-'+hashlib.sha256(tag.encode()).hexdigest()[:16])
        cache.mkdir(parents=True)
        first=[[13,15,'そろそろ出発しましょう。'],[15.5,16,'はい'],[17.72,18,'出']]
        second=[[20,21,'おい、早く！']]
        hint='発\nおい、\n早く'
        spans=live.split_word_timing(first,18,hint,
                [[18,18.2,'発'],[20.1,20.4,'おい、'],[20.4,20.9,'早く']])
        def record(slot,data):
            (cache/(str(slot)+'.asr')).write_text(json.dumps(data),'utf-8')
        record(0,[first,'',hint,'ja',[0,18],live.RECALL,spans])
        record(1,[second,'','','ja',[18,36],live.RECALL])
        def render():
            self.engine.translate.reset_mock()
            live.play(self.movie,0,self.status,'ja',self.root,'turbo','zh','fast','cpu',
                      'sakura','natural','off','flow')
            self.assertTrue(self.states[-1]['done'])
            self.assertEqual(live.saved_rows(next(sub.glob('*.original.srt'))),first+second)
            self.model.transcribe.assert_not_called()
            return [x for call in self.engine.translate.call_args_list for x in call.args[0]]
        self.assertEqual(render(),[first[0][2],first[1][2],'出発',second[0][2]])
        for path in sub.glob('*.zh.srt'):path.unlink()
        for path in (sub/'.cache').glob('*/*.json'):path.unlink()
        record(0,[first,'',hint,'ja',[0,18],live.RECALL])
        self.assertEqual(render(),[r[2] for r in first+second])

    def run_late_question(self,gap=.25,review='on',policy='flow',move=''):
        self.count=2
        self.position(0,paused=True)
        self.enterContext(patch.object(live,'allocation',return_value=(2,2,False)))
        question='入れないの？'
        reply='受付は閉まったよ。'
        seen=[]
        def infer(audio,**kw):
            if not seen:
                row=Obj(start=16,end=17.75,words=[],text=question)
            else:
                self.assertTrue(any(r[2]=='不让我进去吗？' for z in self.states for r in z['rows']))
                row=Obj(start=gap,end=gap+1.25,words=[],text=reply)
            seen.append(row)
            start=[Obj(start=12,end=13,words=[],text=question)] if len(seen)==1 and move=='early' else []
            if len(seen)==1 and move=='many':
                start=[Obj(start=.25+2*i,end=.75+2*i,words=[],text='番号'+str(i)) for i in range(8)]
            return start+[row],Obj(language='ja',duration_after_vad=2)
        def draft(lines,lang,prior,before,after,*args):
            if lines==[reply]:return ['接待处关门了。']
            if move=='many' and lines[0]!=question:
                return ['不让我进去吗？' if text==question else text for text in lines]
            self.assertEqual(lines,[question]*(2 if move=='early' and not after else 1))
            if after:
                self.assertEqual(after,reply)
                if move=='timeout':raise TimeoutError()
                if move=='jump':
                    if self.engine.translate.call_count==3:self.position(19,1,paused=True)
                    else:return ['不让我进去吗？']
                if move=='active':self.position(17,0,paused=False)
                return ['不让你进去吗？']*len(lines)
            return ['不让我进去吗？']*len(lines)
        self.model.transcribe.side_effect=infer
        self.engine.translate.side_effect=draft
        self.hook=lambda rows,interrupt:([r[3] for r in rows],'reviewed')
        live.play(self.movie,0,self.status,'ja',self.root,'turbo','zh','fast','cpu',
                  'sakura','natural',review,policy)
        out=self.states[-1]
        self.assertTrue(out['done'])
        self.assertEqual(out['rows'],live.saved_rows(Path(out['file'])))
        self.assertEqual(len(seen),2)
        self.assertEqual(out['review_done'],out['review_total'])
        return out

    def test_late_question_never_blocks_draft_and_resolves_only_disputed_role(self):
        out=self.run_late_question()
        self.assertEqual(out['rows'][0],[16,17.75,'不让进去吗？'])
        self.assertEqual(self.engine.translate.call_count,3)
        self.assertEqual(out['review_fallback'],0)
        self.assertIn('改动 1 句',out['review_note'])

    def test_late_question_ignores_silent_boundary(self):
        out=self.run_late_question(gap=5.)
        self.assertEqual(out['rows'][0][2],'不让我进去吗？')
        self.assertEqual(self.engine.translate.call_count,2)

    def test_late_question_ignores_disabled_review(self):
        out=self.run_late_question(review='off')
        self.assertEqual(out['rows'][0][2],'不让我进去吗？')
        self.assertEqual(self.engine.translate.call_count,2)
        self.engine.proofread.assert_not_called()

    def test_late_question_never_delays_quality_playback(self):
        out=self.run_late_question(policy='quality')
        self.assertEqual(out['rows'][0][2],'不让我进去吗？')
        self.assertEqual(self.engine.translate.call_count,2)

    def test_late_question_drops_obsolete_second_reading_on_seek(self):
        out=self.run_late_question(move='jump')
        self.assertEqual(out['rows'][0][2],'不让我进去吗？')
        self.assertEqual(self.engine.translate.call_count,4)
        self.assertEqual(out['review_fallback'],0)

    def test_late_question_does_not_rewrite_currently_displayed_caption(self):
        out=self.run_late_question(move='active')
        self.assertEqual(out['rows'][0][2],'不让我进去吗？')
        self.assertEqual(self.engine.translate.call_count,3)

    def test_late_question_failure_still_runs_targeted_review(self):
        out=self.run_late_question(move='timeout')
        self.assertEqual(self.engine.proofread.call_count,2)
        self.assertEqual(out['review_fallback'],0)
        self.assertEqual(out['rows'][0][2],'不让我进去吗？')

    def test_late_context_cannot_rewrite_an_earlier_question(self):
        out=self.run_late_question(move='early')
        self.assertEqual([r[2] for r in out['rows'][:2]],['不让我进去吗？','不让进去吗？'])

    def test_last_question_can_be_reviewed_when_draft_crosses_review_batches(self):
        out=self.run_late_question(move='many')
        self.assertEqual(out['rows'][8][2],'不让进去吗？')
        self.assertEqual(out['review_total'],3)
        self.assertEqual(out['review_fallback'],0)
        self.assertEqual(self.engine.translate.call_args.args[0],['入れないの？'])

    def test_late_read_yields_when_buffer_drops_and_restores_initial_cancel(self):
        self.count=5
        self.position(0,paused=True)
        self.enterContext(patch.object(live,'allocation',return_value=(2,2,False)))
        self.enterContext(patch.object(live,'japanese_gaps',return_value=[]))
        def speech(audio,**kw):
            n=round(float(audio[0])*32)-2
            row=(16,17.75,'入れないの？') if not n else (.25,1.5,'番号'+str(n))
            return [Obj(start=row[0],end=row[1],words=[],text=row[2])],Obj(language='ja',duration_after_vad=2)
        track=[]
        def draft(lines,lang,prior,before,after,*args):
            cancel=self.mt.call_args.args[2]
            if after and not track:
                self.position(7)
                track.append(('yield',cancel()))
                if track[-1][1]:raise live.Jumped()
            if lines==['番号2']:track.append(('continue',cancel()))
            return ['不让我进去吗？' if not lines[0].startswith('番号') else lines[0]]
        self.model.transcribe.side_effect=speech
        self.engine.translate.side_effect=draft
        live.play(self.movie,0,self.status,'ja',self.root,'turbo','zh','balanced','cpu',
                  'sakura','natural','on','flow')
        self.assertEqual(track,[('yield',True),('continue',False)])
        self.assertTrue(self.states[-1]['done'])

    def test_question_respects_identified_speaker_and_changed_predicate(self):
        check=live.settle_question
        self.assertEqual(check('使っていい？','我可以用嗎？','你可以用嗎？'),'可以用嗎？')
        self.assertEqual(check('使っていい？','好。我可以用吗？稍等。','嗯。你可以用吗？等等。'),
                         '好。可以用吗？稍等。')
        self.assertEqual(check('使っていい？','好。我可以用吗？稍等。','嗯。你可以用吗？让我试试。'),
                         '好。可以用吗？稍等。')
        for src,initial,other in (
            ('使っていい？','我可以用嗎？','你可以拿嗎？'),
            ('僕も使っていい？','我可以用吗？','你可以用吗？'),
            ('「行ける？」','我可以去吗？','你可以去吗？'),
            ('どうする？','你可以陪我吗？','我可以陪你吗？'),
            ('使っていい？','不行？我可以用吗？','不行？你可以用吗？'),
            ('使っていい？','明天，我可以用吗？','今天，你可以用吗？'),
            ('使っていい？','换班了。我可以用吗？','锁门了。你可以用吗？'),
            ('使っていい？','换班了。我可以用吗？','你可以用吗？'),
            ('使っていい？','我可以用吗？','嗯。你可以用吗？'),
            ('使っていい？','不行。我可以用吗？','可以。你可以用吗？'),
            ('使っていい？','我可以用吗？','你可以用吗？我也能？'),
            ('使っていい？','我可以用吗？','“你可以用吗？”'),
            ('仕事は？','我的工作呢？','你的工作呢？'),
            ('もう寝るの','我可以睡吗？','你可以睡吗？'),
            ('触っていい？','我可以摸吗？','我可以摸吗？')):
            self.assertEqual(check(src,initial,other),initial)

    def test_backseek_does_not_hide_ready_suffix_or_bridge_a_gap(self):
        self.count=2
        self.lines=14
        self.enterContext(patch.object(live,'allocation',return_value=(4,4,False)))
        positions=[]
        def move(lines,*args):
            if lines[0]=='1.0' and not positions:
                self.position(3.4,1)
                positions.append('jump')
                return ['stale']*len(lines)
            if lines[0]=='0.4':
                self.position(8.4,1)
                state=self.states[-1]
                self.assertEqual(state['ranges'],[[2.75,4.25],[7.75,18]])
                self.assertEqual([r[2] for r in state['rows'] if r[0]<=8.4<r[1]],['初译0.8'])
                positions.append('visible')
            return self.translate(lines,*args)
        self.engine.translate.side_effect=move
        state=self.play(t=8.4,source='ja',review='off')
        self.assertEqual(positions,['jump','visible'])
        self.assertEqual(len(state['rows']),28)

    def test_seek_resumes_first_pair_without_regrouping_or_replaying_stale_text(self):
        self.count=2
        self.lines=5
        self.position(0)
        self.enterContext(patch.object(live,'allocation',return_value=(2,2,False)))
        requests=[]
        def move(lines,*args):
            requests.append(lines[:])
            if len(requests)==2:
                self.assertEqual(len(self.states[-1]['rows']),2)
                self.position(19.4,1,paused=True)
                return ['obsolete']*len(lines)
            return self.translate(lines,*args)
        self.engine.translate.side_effect=move
        live.play(self.movie,0,self.status,'ja',self.root,'turbo','zh','fast','cpu',
                  'sakura','natural','off','flow')
        self.assertEqual(requests[:3],[['0.0','0.1'],['0.2','0.3','0.4'],['1.1']])
        self.assertEqual([r for r in requests if r[0].startswith('0.')],
                         [['0.0','0.1'],['0.2','0.3','0.4'],['0.2','0.3','0.4']])
        self.assertTrue(self.states[-1]['done'])
        self.assertEqual(len(self.states[-1]['rows']),10)
        self.assertNotIn('obsolete',str(self.states))

    def test_backfill_refreshes_pair_if_preceding_context_has_appeared(self):
        self.count=2
        self.lines=5
        self.position(18,paused=True)
        def speech(audio,language,**kw):
            lines,info=self.infer(audio,language)
            for i,r in enumerate(lines):
                r.start+=3.25*i
                r.end+=3.25*i
            return lines,info
        calls=[]
        def move(lines,lang,prior,*args):
            if lines[0]=='1.0':calls.append((len(lines),bool(prior)))
            if lines[0]=='1.2' and len(calls)==1:self.position(0,1,paused=True)
            return [('after' if prior else 'before')+s for s in lines]
        self.model.transcribe.side_effect=speech
        self.engine.translate.side_effect=move
        live.play(self.movie,0,self.status,'ja',self.root,'turbo','zh','balanced','cpu',
                  'sakura','natural','off','flow')
        self.assertEqual(calls,[(2,False),(2,True)])
        self.assertEqual(self.states[-1]['rows'][5][2],'after1.0')

    def test_first_draft_follows_clock_when_cold_start_passes_two_lines(self):
        self.lines=6
        def delayed(audio,language,**kw):
            self.position(2.4)
            return self.infer(audio,language,**kw)
        self.model.transcribe.side_effect=delayed
        result=self.play(t=0,review='off')
        self.assertEqual(self.engine.translate.call_args_list[0].args[0],['0.2'])
        self.assertEqual([s[2] for s in result['rows']],[f'初译0.{n}' for n in range(6)])

    def test_flow_interrupts_below_30_and_resumes_at_60(self):
        self.count = 8
        probes = []

        def throttle(rows, interrupt):
            probes.append(sum(kind=='draft' for kind,_ in self.events))
            if len(probes)==1:
                self.position(45)  # 72 - 45 = 27 seconds
                probes.append(interrupt())
                return ['旧结果'], 'reviewed'
            if len(probes)==3:
                self.position(60)  # 108 - 60 = 48 seconds, stay in review
                probes.append(interrupt())
        self.hook = throttle
        state = self.play()
        self.assertEqual(probes[:5], [4, True, 6, False, 6])
        self.assertEqual((state['review_total'], state['review_done'], state['review_fallback']), (8,8,0))
        self.assertEqual([r[2] for r in state['rows']], [f'复审{i}.0' for i in range(8)])

    def test_first_lines_before_review_and_complete_batches_checkpointed(self):
        self.lines = 17
        self.root.joinpath('terms.txt').write_text('术语', encoding='utf-8')
        def stop(rows, interrupt):
            if rows[0][2]=='0.8':
                raise SystemExit('job interrupted')
        self.hook = stop
        with self.assertRaises(SystemExit):
            self.play(policy='quality', style='faithful', target='zh-Hant')
        self.assertEqual(self.engine.style, 'faithful')
        self.assertEqual(self.events[:3], [('draft','0.0'), ('draft','0.2'), ('review','0.0')])
        first = next(s for s in self.states if s['rows'])
        self.assertEqual(len(first['rows']), 2)
        self.assertEqual(first['reviewed_ranges'], [])
        self.assertFalse(list(self.root.rglob('*.srt')))
        self.assertEqual(self.states[-1]['review_done'], 1)
        for path in self.root.rglob('*.asr'):
            path.unlink()
        self.hook = None
        self.check.reset_mock()
        self.engine.proofread.reset_mock()
        finished = self.play(style='faithful', target='zh-Hant')
        self.load.assert_called_once()
        self.assertEqual(self.mt.call_count, 2)
        self.check.assert_called_once_with(self.root/'models', 'turbo', translation_only=True)
        self.assertEqual(self.engine.translate.call_count, 2)
        batches = self.engine.proofread.call_args_list
        self.assertEqual([len(c.args[0]) for c in batches], [8,1])
        self.assertEqual([len(c.args[2]) for c in batches], [5,5])
        self.assertEqual([len(c.args[3]) for c in batches], [1,0])
        self.assertEqual(batches[0].args[4:6], ('术语','zh-Hant'))
        self.assertEqual((finished['review_total'], finished['review_done']), (3,3))
        self.assertEqual([r[2] for r in finished['rows']], [f'复审0.{i}' for i in range(17)])
        replay = self.play(policy='quality', style='faithful', target='zh-Hant')
        self.assertEqual(replay['review_done'], 3)
        self.assertIn('改动 17 句',finished['review_note'])
        self.assertIn('改动 17 句',replay['review_note'])
        self.assertEqual(self.mt.call_count, 2)

    def test_seek_during_audit_discards_stale_answer_and_prioritizes_landing(self):
        self.count = 6
        def jump(rows, interrupt):
            self.hook = None
            self.position(72, epoch=1)
            if not interrupt():return ['旧译'], 'reviewed'
            raise live.Jumped()
        self.hook = jump
        state = self.play(policy='quality')
        self.assertEqual(self.events[:4], [('draft','0.0'), ('review','0.0'), ('draft','4.0'), ('review','4.0')])
        self.assertEqual(self.events.count(('review','0.0')), 2)
        self.assertEqual(state['review_fallback'], 0)
        self.assertEqual(state['rows'][0][2], '复审0.0')

    def test_quality_completes_seek_preview_before_prefetching_other_slots(self):
        self.count, self.lines = 3, 16
        state = self.play(t=12.1, policy='quality')
        self.assertEqual(self.events[0], ('draft','0.12'))
        first_review = next(i for i,e in enumerate(self.events) if e[0]=='review')
        self.assertEqual(self.events[first_review], ('review','0.8'))
        self.assertLess(first_review,self.events.index(('draft','1.0')))
        self.assertEqual(len(state['rows']), 48)
        self.assertEqual(state['review_done'], 6)

    def test_paused_flow_and_bad_answers_keep_playable_draft(self):
        self.count = 4
        def fail(rows, interrupt):
            n = rows[0][2]
            rows[0][3]='越界修改'
            if n=='0.0':raise RuntimeError('engine not available')
            if n=='1.0':return [], 'reviewed'
            if n=='2.0':return ['不能使用'], 'unsupported'
            return ['不能使用'], 'fallback'
        self.hook = fail
        state = self.play(paused=True)
        self.assertEqual(self.events[:2], [('draft','0.0'), ('review','0.0')])
        self.assertEqual(state['review_fallback'],4)
        self.assertEqual([r[2] for r in state['rows']], [f'初译{i}.0' for i in range(4)])
        self.assertEqual(self.play()['review_fallback'],4)
        self.assertEqual(self.engine.proofread.call_count,4)

    def test_style_and_review_cache_keys_are_separate_from_speech(self):
        natural = self.play()
        faithful = self.play(style='faithful')
        draft = self.play(review='off', policy='quality')
        self.assertEqual(len({natural['file'],faithful['file'],draft['file']}),3)
        self.assertEqual(draft['rows'][0][2], '初译0.0')
        self.assertEqual(self.engine.proofread.call_count,2)
        self.assertEqual(self.model.transcribe.call_count,1)
        for state in self.states:
            if state['review_note']=='无需审校':
                self.assertEqual(state['reviewed_ranges'],state['ranges'])

    def test_existing_next_asr_replaces_overlapping_context_and_limits_turns(self):
        self.count,self.lines=2,8
        self.play(target='original')
        paths={p.stem:p for p in self.root.rglob('*.asr')}
        left=json.loads(paths['0'].read_text('utf-8'))
        left[2]='1.0 1.1'
        paths['0'].write_text(json.dumps(left))
        self.play(review='off')
        calls=self.engine.translate.call_args_list
        self.assertEqual(calls[0].args[4].splitlines(),['0.2','0.3','0.4','0.5','0.6'])
        self.assertEqual(calls[1].args[4].splitlines(),['1.0','1.1','1.2','1.3','1.4'])
        self.assertEqual(self.model.transcribe.call_count,2)

    def test_streaming_overlap_uses_speech_gap_even_when_slot_cut_is_close(self):
        self.count=2
        self.enterContext(patch.object(live,'allocation',return_value=(2,2,False)))
        def decode(audio,language,**kw):
            turns=([(15.5,16.5,'左'),(21,22,'右')] if self.model.transcribe.call_count==1
                    else [(3.,4.,'右')])
            return [Obj(start=a,end=b,text=t,words=[]) for a,b,t in turns],Obj(language='ja',duration_after_vad=2)
        self.model.transcribe.side_effect=decode
        state=self.play(source='ja',paused=True)
        self.assertEqual([r[:2] for r in state['rows']],[[15.5,16.5],[21,22]])
        self.assertEqual(self.engine.translate.call_args_list[0].args[4],'')
        self.assertEqual(self.engine.proofread.call_args_list[0].args[3],[])
        self.assertEqual(live.speech_record(next(self.root.rglob('0.asr')))[2],'')

    def test_overlap_stops_at_real_pause_on_either_side_and_preserves_close_turns(self):
        left=[[9,10,'甲'],[14.1,15,'乙']]
        right=[[24,25,'丙'],[29.1,30,'丁']]
        active=[[19,20,'中']]
        self.assertEqual(live.overlap_context(left,right,active,18,21,'ja'),('乙','丙'))
        self.assertEqual(live.overlap_context(left,right,[[19.1,19.9,'中']],18,21,'ja'),('',''))
        self.assertEqual(live.overlap_context(left,right,active,18,21,'en'),('甲 乙','丙 丁'))

    def test_recovered_boundary_reply_can_restore_nearby_context(self):
        primary=[[12,13,'甲']]
        later=[[19,19.7,'丙']]
        self.assertEqual(live.overlap_context([],later,primary,0,18,'ja'),('',''))
        recovered=primary+[[16.6,17.8,'乙']]
        self.assertEqual(live.overlap_context([],later,recovered,0,18,'ja'),('','丙'))

    def test_legacy_overlap_is_usable_while_next_asr_is_blocked(self):
        self.count=2
        self.play(target='original')
        paths={p.stem:p for p in self.root.rglob('*.asr')}
        paths['1'].unlink()
        left=json.loads(paths['0'].read_text('utf-8'))
        left[2]='legacy context'
        paths['0'].write_text(json.dumps(left))
        translated=threading.Event()
        def before_asr(lines,*args):
            translated.set()
            return self.translate(lines,*args)
        def wait_for_draft(*args,**kwargs):
            self.assertTrue(translated.wait(3),'first line blocked on next ASR slot')
            return self.infer(*args,**kwargs)
        self.engine.translate.side_effect=before_asr
        self.model.transcribe.side_effect=wait_for_draft
        self.play(review='off')
        self.assertEqual(self.engine.translate.call_args_list[0].args[4],'legacy context')

    def japanese_slots(self):
        self.count=3
        self.play(source='ja',target='original')
        paths={int(p.stem):p for p in self.root.rglob('*.asr')}
        groups=[[[16,17,'左'],[17.1,17.9,'左']],
                [[18.1+4*i,19+4*i,f'中{i}'] for i in range(5)],
                [[36.1,37,'右'],[37.1,38,'右']]]
        for n,rows in enumerate(groups):
            record=[rows,'前の重なり','後の重なり','ja',[18*n,18*(n+1)],live.RECALL]
            paths[n].write_text(json.dumps(record),'utf-8')
        return paths

    def test_quality_seek_uses_both_asr_neighbors_without_inventing_chinese(self):
        self.japanese_slots()
        (self.root/'terms.txt').write_text('左=左邊','utf-8')
        output=self.play(t=18,source='ja',target='zh-Hant',policy='quality')
        draft=self.engine.translate.call_args_list[0].args
        rows,lang,left,right,terms,target,_=self.engine.proofread.call_args_list[0].args
        self.assertEqual((lang,terms,target),('ja','左=左邊','zh-Hant'))
        self.assertEqual(left,[[16,17,'左',''],[17.1,17.9,'左','']])
        self.assertEqual(right,[[36.1,37,'右',''],[37.1,38,'右','']])
        self.assertEqual(draft[2],left)
        self.assertEqual(draft[4].splitlines(),['中2','中3','中4','右','右'])
        self.assertEqual([r[2] for r in rows],[f'中{i}' for i in range(5)])
        # Once the draft exists the same turns have real Chinese text.
        self.assertEqual(self.engine.proofread.call_args_list[1].args[2][-1][3],'复审中4')
        self.assertEqual(len(output['rows']),9)
        self.assertEqual(self.model.transcribe.call_count,3)

    def test_known_other_language_and_long_silence_block_overlap(self):
        paths=self.japanese_slots()
        left=json.loads(paths[0].read_text())
        left[3]='en'
        paths[0].write_text(json.dumps(left))
        right=json.loads(paths[2].read_text())
        right[0]=[[46,47,'別の場面']]
        paths[2].write_text(json.dumps(right))
        self.play(t=18,source='ja',policy='quality')
        self.assertEqual(self.engine.translate.call_args_list[0].args[2:4],([],''))
        self.assertEqual(self.engine.translate.call_args_list[1].args[4],'')
        self.assertEqual(self.engine.proofread.call_args_list[0].args[2:4],([],[]))

    def test_draft_splits_two_turns_after_more_than_four_seconds_in_one_slot(self):
        paths=self.japanese_slots()
        middle=json.loads(paths[1].read_text('utf-8'))
        middle[0]=[[18.1,19,'昨日の続きだよ。'],[34.1,35,'駅に着いた？']]
        paths[1].write_text(json.dumps(middle),'utf-8')
        state=self.play(t=18,source='ja',review='off')
        first,second=(c.args for c in self.engine.translate.call_args_list[:2])
        # Both lines were ready for the same draft. Only the first can use
        # the preceding conversation and only the second can see the next one.
        self.assertEqual(first[0],['昨日の続きだよ。'])
        self.assertEqual([r[2] for r in first[2]],['左','左'])
        self.assertEqual(first[3:5],('',''))
        self.assertEqual(second[:5],(['駅に着いた？'],'ja',[],'','右\n右'))
        self.assertEqual([r[:2] for r in state['rows'] if 18<=r[0]<36],[[18.1,19],[34.1,35]])
        self.assertEqual(self.model.transcribe.call_count,3)

    def test_review_uses_overlap_while_both_neighbors_are_unavailable(self):
        paths=self.japanese_slots()
        for n in (0,2):paths[n].unlink()
        reviewed=threading.Event()
        def wait_for_review(*args,**kwargs):
            self.assertTrue(reviewed.wait(3),'review blocked on adjacent ASR')
            return self.infer(*args,**kwargs)
        self.model.transcribe.side_effect=wait_for_review
        self.hook=lambda rows,interrupt:reviewed.set()
        state=self.play(t=18,source='ja',paused=True)
        self.assertEqual(self.engine.proofread.call_args_list[0].args[2:4],
                         ([[18,18,'前の重なり','']],[[36,36,'後の重なり','']]))
        self.assertNotIn('重なり',str(state['rows']))
        self.assertEqual(len(state['rows']),7)

    def test_seek_keeps_untranslated_prefix_for_both_drafts_and_reviews_full_slot(self):
        self.lines=16
        state=self.play(t=12.1,policy='quality',source='ja')
        first,rest=(c.args for c in self.engine.translate.call_args_list[:2])
        self.assertEqual(first[0],['0.12'])
        self.assertEqual([r[2:] for r in first[2]],[[f'0.{i}',''] for i in range(7,12)])
        self.assertEqual([r[2:] for r in rest[2]],[[f'0.{i}',''] for i in range(8,12)]+[['0.12','初译0.12']])
        batch=self.engine.proofread.call_args_list[0].args
        self.assertEqual([r[2] for r in batch[2]],[f'0.{i}' for i in range(3,8)])
        self.assertEqual([r[2] for r in batch[0]],[f'0.{i}' for i in range(8,16)])
        self.assertEqual([r[:2] for r in state['rows']],[[i+.25,i+.75] for i in range(16)])

    def test_all_translations_use_audio_generation_and_distinct_review_revisions(self):
        stat=self.movie.stat()
        self.model.transcribe.side_effect=lambda audio,language,**kw:self.infer(audio,language or 'ja',**kw)
        for source,target,revision in [('ja','zh','hy3-2212|proof4'),('auto','zh-Hant','hy3-2212|proof4'),
                                       ('en','zh','hy3-229|proof1'),('ja','fr','hy3-229')]:
            generation='|'+live.JP_TIMING_REVISION if source in ('ja','auto') else ''
            tag=f'{self.movie.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|0|{source}|turbo{generation}|{live.RECALL}|{revision}'
            if target!='fr':tag+='|natural|off'
            tag+='|' if target=='zh' else '||'+target
            key=hashlib.sha256(tag.encode()).hexdigest()[:16]
            output=self.play(source=source,target=target,review='off')
            self.assertEqual(Path(output['file']).name,f'movie.{key}.{target}.srt')
        self.engine.proofread.assert_not_called()
        self.assertEqual(self.model.transcribe.call_count,3)

    def test_bypasses_silence_original_chinese_and_non_chinese_targets(self):
        for source,target in [('en','original'),('en','fr'),('zh','zh-Hant'),('zh','zh')]:
            self.assertEqual(self.play(source=source,target=target)['review_total'],0)
        self.lines = 0
        self.assertEqual(self.play(source='ko',policy='quality')['rows'],[])
        self.engine.proofread.assert_not_called()

    def test_audit_reserves_gpu_without_inflating_translation_speed(self):
        perf=live.Performance(self.clock,self.status.with_suffix('.perf'),True)
        perf.translation_full_gpu=True
        perf.child=Mock(pid=789)
        perf.child.poll.return_value=None
        self.assertTrue(perf.can_assist())
        with self.assertRaises(live.Jumped),perf.review_stage():
            self.assertFalse(perf.can_assist())
            raise live.Jumped()
        self.assertTrue(perf.can_assist())
        self.assertEqual((perf.times['translation'],perf.seconds['translation']),(0,0))

    def test_disconnected_review_cache_waits_until_hole_has_a_draft(self):
        queue=live.ReviewQueue(True,'quality')
        ready={0:dict(rows=[],lang=None,limits=[0,18]),
               2:dict(rows=[[37,38,'hello','你好']],lang='en',limits=[36,54])}
        queue.register(2,ready[2])
        self.assertIsNone(queue.choose((1,True,54,1),True,0,3,34,ready,54,False))
        ready[1]=dict(rows=[],lang=None,limits=[18,36])
        self.assertEqual(queue.choose((1,True,54,1),True,0,3,34,ready,54,True),(2,0,54))

    def test_repeated_cancel_without_seek_degrades_instead_of_spinning(self):
        self.engine.proofread.side_effect=live.Jumped()
        state=self.play(policy='quality')
        self.assertEqual(state['review_fallback'],1)
        self.assertEqual(state['rows'][0][2],'初译0.0')
        self.assertEqual(self.engine.proofread.call_count,2)

    def test_limited_balanced_can_fill_longest_manual_buffer(self):
        self.count=10
        self.clock.write_text('17.9 0 180 0 1')
        def switch_on_idle(seconds):
            self.assertIn('等待播放',self.states[-1]['message'])
            self.assertGreaterEqual(self.states[-1]['reviewed_ranges'][0][1]-17.9,120)
            self.position(17.9,paused=True)
        with patch.object(live.time,'sleep',side_effect=switch_on_idle) as idle:
            live.play(self.movie,0,self.status,'en',self.root,'turbo','zh','balanced','cpu','hy',
                      'natural','on','quality')
        idle.assert_called_once()
        self.assertTrue(self.states[-1]['done'])

    def test_auto_pause_reserves_entire_first_pass_goal(self):
        self.count=10
        self.clock.write_text('0 1 180 0 1 120')
        live.play(self.movie,0,self.status,'en',self.root,'turbo','zh','balanced','cpu','hy',
                  'natural','on','flow')
        first=next(i for i,e in enumerate(self.events) if e[0]=='review')
        self.assertIn(('draft','6.0'),self.events[:first])
        self.assertTrue(self.states[-1]['done'])
        self.assertEqual(live.playback(self.clock,None)[2],120)
        self.clock.write_text('0 1 180 0 1')
        self.assertEqual(live.playback(self.clock,None)[1:],(True,0))

    def test_display_question_particles_and_names(self):
        show=live.chinese_display
        self.assertEqual(show('準備できた？','准备好啦吗？','ja','zh'),'准备好了吗？')
        self.assertEqual(show('もう着いたの？','到啦嗎？','ja','zh-Hant'),'到了嗎？')
        self.assertEqual(show('もう終わりですか？','这么快就要结束啦吗？','ja','zh'),'这么快就要结束了吗？')
        self.assertEqual(show('夕方だよね？','是傍晚的吧吗？','ja','zh'),'是傍晚的吧？')
        self.assertEqual(show('ここはバーですか？','是之前的酒吧吗？','ja','zh'),'是之前的酒吧吗？')
        self.assertEqual(show('ララだった？','是啦啦吗？','ja','zh'),'是啦啦吗？')
        self.assertEqual(show('もう着いた？','到啦吗？','ja','zh','请保留'),'到啦吗？')

    def test_display_retrospective_questions(self):
        show=live.chinese_display
        self.assertEqual(show('見ちゃいけなかったの？','本来就不该看的吧？','ja','zh'),'是不是不该看？')
        self.assertEqual(show('最初から見ちゃいけなかったの？','本来就不该看的吧？','ja','zh'),'本来就不该看的吧？')
        self.assertEqual(show('触っちゃいけなかった？','本来就不该你碰的吧？','ja','zh'),'本来就不该你碰的吧？')

    def test_display_report_needs_question_and_quote(self):
        show=live.chinese_display
        previous='先生は何て言ってた？'
        src='自分で調べてって。'
        text='自己查吧。'
        self.assertEqual(show(src,text,'ja','zh','',previous),'说：“自己查吧。”')
        self.assertEqual(show(src,text,'ja','zh','', '何を調べるの？'),text)
        self.assertEqual(show(src,text,'ja','zh'),text)
        self.assertEqual(show('自分で調べて。',text,'ja','zh','',previous),text)
        self.assertEqual(show(src,'他说自己查吧。','ja','zh','',previous),'他说自己查吧。')

    def test_display_uses_only_roles_supported_by_the_source(self):
        def show(src,text,terms='',lang='ja',target='zh'):
            return live.chinese_display(src,text,lang,target,terms)
        self.assertEqual(show('後輩におごってもらった。','学弟请客。'),'后辈请客。')
        self.assertEqual(show('後輩の資料です','这是学妹的资料。'),'这是后辈的资料。')
        self.assertEqual(show('先輩です','學長。',target='zh-Hant'),'前輩。')
        self.assertEqual(show('大学の男の後輩','学弟。'),'学弟。')
        self.assertEqual(show('後輩の話','学妹的事','後輩=学妹'),'学妹的事')
        self.assertEqual(show('部長が呼んでる','社长叫你。'),'部长叫你。')
        self.assertEqual(show('社長と部長','社长和部长'),'社长和部长')
        self.assertEqual(show('割り勘にしよう','各付各的吧。'),'平摊吧。')
        self.assertEqual(show('別々に払おう','各付各的吧。'),'各付各的吧。')
        self.assertEqual(show('後輩','学弟。',lang='zh'),'学弟。')
        self.assertEqual(show('後輩',live.RAW+'学弟'),live.RAW+'学弟')

    def semantic(self, rows, lang, previous, following, terms, target, interrupt):
        self.events.append(('semantic', rows[0][2]))
        if self.hook:
            result = self.hook(rows, interrupt)
            if result is not None:
                return result
        return ['语义'+r[2] for r in rows], 'reviewed'

    def test_prefer_is_also_a_distinct_review_and_cache(self):
        self.engine.semantic_review.side_effect=self.semantic
        self.engine.prefer_review.return_value=(['优先复译'],'reviewed')
        self.engine.semantic_stats={'independent':1}
        a=self.play(source='ja',review='semantic')
        b=self.play(source='ja',review='prefer',policy='quality')
        self.assertNotEqual(a['file'],b['file'])
        self.assertEqual(b['rows'][0][2],'优先复译')
        self.assertEqual(self.play(source='ja',review='prefer')['rows'],b['rows'])
        self.assertEqual(self.play(source='en',review='prefer')['rows'][0][2],'复审0.0')
        self.engine.prefer_review.assert_called_once()
        self.engine.semantic_review.assert_called_once()

    def test_semantic_preserves_other_exports_and_shares_transcript(self):
        self.engine.semantic_review.side_effect = self.semantic
        self.engine.semantic_stats = {'independent': 1}
        initial = self.play(source='ja', review='off')
        focused = self.play(source='ja')
        old = {Path(x['file']):Path(x['file']).read_bytes() for x in (initial, focused)}
        transcript=next(self.root.rglob('*.original.srt'))
        transcript.write_bytes(transcript.read_bytes().replace(b'0.0',b'edited',1))
        old[transcript]=transcript.read_bytes()
        checked = self.play(source='ja', review='semantic')
        self.assertEqual(len(old), 3)
        self.assertNotIn(Path(checked['file']), old)
        self.assertEqual([x['rows'][0][2] for x in (initial, focused, checked)],
                         ['初译0.0', '复审0.0', '语义0.0'])
        self.assertEqual(checked['rows'][0][:2], initial['rows'][0][:2])
        for path, data in old.items():
            self.assertEqual(path.read_bytes(), data)
        loads = self.mt.call_count
        again = self.play(source='ja', review='semantic', policy='quality')
        self.assertEqual(again['file'], checked['file'])
        self.assertEqual(again['rows'], checked['rows'])
        self.assertEqual((again['review_done'], again['review_fallback']), (1,0))
        self.assertIn('独立复译 1 句',again['review_note'])
        self.assertIn('独立复译 1 句',checked['review_note'])
        self.assertEqual(self.mt.call_count, loads)
        self.model.transcribe.assert_called_once()
        self.engine.semantic_review.assert_called_once()
        self.engine.proofread.assert_called_once()

    def test_semantic_auto_routes_each_slot_and_isolates_context(self):
        self.count = 3
        self.engine.semantic_review.side_effect = self.semantic
        def detect(audio, language, **kw):
            n = round(float(audio[0])*32)-2
            segments, info = self.infer(audio, ('en','ja','zh')[n])
            info.language_probability = .99
            # Place the English and Chinese utterances next to the Japanese
            # ones so silence alone cannot explain context isolation.
            if n == 0:
                segments[0].start, segments[0].end = 17.0, 17.75
            if n == 1:
                segments.append(Obj(start=17., end=17.75, words=[], text='続きです。'))
            return segments, info
        self.model.transcribe.side_effect = detect
        self.play(source='auto', target='original')
        state = self.play(source='auto', review='semantic', target='zh-Hant', policy='quality')
        self.engine.semantic_review.assert_called_once()
        self.engine.proofread.assert_called_once()
        self.assertEqual(self.engine.proofread.call_args.args[1], 'en')
        rows, lang, previous, following, terms, target, _ = self.engine.semantic_review.call_args.args
        self.assertEqual((lang, previous, following, target), ('ja',[],[],'zh-Hant'))
        self.assertEqual([r[2] for r in rows], ['1.0','続きです。'])
        self.assertEqual((state['review_total'], state['review_done']), (2,2))
        self.assertEqual(self.model.transcribe.call_count, 3)

    def test_semantic_only_for_japanese_to_chinese(self):
        self.engine.semantic_review.side_effect = self.semantic
        other = self.play(source='en', review='semantic')
        self.assertEqual(other['rows'][0][2], '复审0.0')
        self.assertEqual(other['file'], self.play(source='en', review='on')['file'])
        for source,target in [('ja','original'), ('ja','fr'), ('zh','zh-Hant')]:
            self.assertEqual(self.play(source=source,target=target,review='semantic')['review_total'],0)
        self.engine.proofread.assert_called_once()
        self.engine.semantic_review.assert_not_called()

    def test_semantic_seek_while_busy_drops_late_answer(self):
        self.count = 6
        self.engine.semantic_review.side_effect = self.semantic
        probes = []
        def jump(rows, interrupt):
            self.hook = None
            self.position(72, epoch=1)
            probes.append(interrupt())
            # A response may already be in flight when the player jumps.
            return ['过期译文'], 'reviewed'
        self.hook = jump
        state = self.play(source='ja', review='semantic', policy='quality')
        self.assertEqual(probes, [True])
        self.assertEqual(self.events[:4], [('draft','0.0'), ('semantic','0.0'),
                                          ('draft','4.0'), ('semantic','4.0')])
        self.assertFalse(any(row[2]=='过期译文' for s in self.states for row in s['rows']))
        self.assertEqual((state['review_done'], state['review_fallback']), (6,0))
        self.assertEqual(state['rows'][0][2], '语义0.0')

    def test_semantic_flow_preempts_review_as_drafts_run_low(self):
        self.count = 8
        self.engine.semantic_review.side_effect = self.semantic
        probes = []
        def starve(rows, interrupt):
            probes.append(sum(event=='draft' for event,_ in self.events))
            if len(probes)==1:
                self.position(45)
                probes.append(interrupt())
                raise live.Jumped()
        self.hook = starve
        state = self.play(source='ja', review='semantic')
        self.assertEqual(probes[:3], [4, True, 6])
        self.assertEqual((state['review_done'], state['review_fallback']), (8,0))
        self.assertEqual([r[2] for r in state['rows']], [f'语义{i}.0' for i in range(8)])

    def test_semantic_failure_keeps_playable_drafts_and_replays_without_retry(self):
        self.count = 5
        self.engine.semantic_review.side_effect = self.semantic
        def fail(rows, interrupt):
            n = rows[0][2]
            rows[0][3] = '未通过审校'
            if n == '0.0':raise TimeoutError()
            if n == '1.0':return [], 'reviewed'
            if n == '2.0':return [live.RAW+'原句'], 'reviewed'
            if n == '3.0':return ['修改'], 'fallback'
            return ['继续审校'], 'reviewed'
        self.hook = fail
        state = self.play(source='ja', paused=True, review='semantic')
        self.assertEqual(self.events[:2], [('draft','0.0'), ('semantic','0.0')])
        self.assertEqual((state['review_done'], state['review_fallback']), (5,4))
        self.assertEqual([r[2] for r in state['rows']], [f'初译{i}.0' for i in range(4)]+['继续审校'])
        self.assertEqual(self.play(source='ja', review='semantic')['review_fallback'], 4)
        self.assertEqual(self.engine.semantic_review.call_count, 5)
        self.engine.proofread.assert_not_called()

    def test_semantic_restart_uses_completed_batches_and_original_context(self):
        self.lines = 9
        self.engine.semantic_review.side_effect = self.semantic
        (self.root/'terms.txt').write_text('棚=架子', encoding='utf-8')
        def stop(rows, interrupt):
            if rows[0][2]=='0.4':
                raise SystemExit('interrupted')
        self.hook = stop
        with self.assertRaises(SystemExit):
            self.play(source='ja',target='zh-Hant',review='semantic',policy='quality')
        self.assertFalse(list(self.root.rglob('*.srt')))
        self.assertEqual(self.states[-1]['review_done'], 1)
        self.hook = None
        draft_count = self.engine.translate.call_count
        self.engine.semantic_review.reset_mock()
        state = self.play(source='ja',target='zh-Hant',review='semantic')
        batches = self.engine.semantic_review.call_args_list
        self.assertEqual([len(c.args[0]) for c in batches], [4,1])
        self.assertEqual([r[2] for r in batches[0].args[2]], [f'0.{i}' for i in range(4)])
        self.assertEqual([r[2] for r in batches[0].args[3]], ['0.8'])
        self.assertEqual(batches[0].args[4:6], ('棚=架子','zh-Hant'))
        self.assertEqual((state['review_total'], state['review_done']), (3,3))
        self.assertEqual([r[2] for r in state['rows']], [f'语义0.{i}' for i in range(9)])
        self.assertEqual(self.engine.translate.call_count, draft_count)
        self.model.transcribe.assert_called_once()
