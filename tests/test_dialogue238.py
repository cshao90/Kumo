"""Boundary, grammar and audio regressions. No private media or captions."""
from pathlib import Path
from types import SimpleNamespace as Obj
import sys
import unittest
from unittest.mock import Mock,patch
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import contextual as c
import live

class Conversation(unittest.TestCase):
    def test_join_only_syntactically_bound_short_tails(self):
        r=[[0,1.25,'間に合いません'],[1.38,1.81,'でした。'],[2,2.2,'だ'],[2.22,2.46,'れ？']]
        saved=[row[:] for row in r]
        self.assertEqual(c.sakura_clauses(r),[[0,1.81,'間に合いませんでした。'],[2,2.46,'だれ？']])
        self.assertEqual(r,saved)
        for a,b in [('間に合います','でした。'),('だ','れ'),('う','ん？'),('それは','何？')]:
            source=[[0,.2,a],[.21,.5,b]]
            self.assertEqual(c.sakura_clauses(source),source)
        self.assertEqual(c.sakura_clauses([[0,.2,'も'],[2.2,3.1,'しかすると雨だ']]),
                         [[2.2,3.1,'もしかすると雨だ']])

    def test_frequency_late_modifier_requires_corresponding_answer(self):
        pair=[[0,1,'週末は出かけるの？'],[1.15,1.6,'よく']]
        answer=[2,3.1,'毎週行くよ。']
        self.assertEqual(c.sakura_clauses(pair+[answer]),[[0,1.6,'週末はよく出かけるの？'],answer])
        for rows in (pair,pair+[[2,3,'そうなんだ。']],pair+[[2.8,3.1,'毎週。']],
                     [[0,1,'週末は？'],pair[1],answer]):
            self.assertEqual(c.sakura_clauses(rows),rows)

    def test_postposed_frequency_with_timestamp_jitter(self):
        for pause in (.15,.24,.36):
            question=[0,1.5,'そこでは働くの？']
            tail=[1.5+pause,2.05,'よく']
            answer=[2.25,3,'毎週だよ。']
            case=[question,tail,answer]
            self.assertEqual(c.sakura_clauses(case),[[0,2.05,'そこではよく働くの？'],answer])
            self.assertEqual(case,[question,tail,answer])
            for alt in ([question,tail,[2.2,3,'そうだよ。']],
                        [[0,1.5,'そこではよく働くの？'],tail,answer],
                        [question,[2,2.2,'よく'],answer],
                        [question,tail,[3,3.4,'毎週。']]):
                self.assertEqual(c.sakura_clauses(alt),alt)

    def test_repeated_action_requires_three_matching_sources(self):
        acts=[[13,15,'そろそろ出発しましょう。'],[15.5,16,'はい'],[17.72,18,'出']]
        overlap='発\nおい、\n早く'
        following=[[20,21,'おい、早く！','']]
        right=[[18,18.2,'発'],[20.1,20.4,'おい、'],[20.4,20.9,'早く']]
        timed=live.split_word_timing(acts,18,overlap,right)
        self.assertEqual(timed,[row[:2] for row in right])
        self.assertFalse(live.split_word_timing(acts,18,overlap,right[1:]))
        saved=[row[:] for row in acts]
        self.assertEqual(live.echoed_action(acts,18,overlap,timed,following),acts[:-1]+[[17.72,18,'出発']])
        self.assertEqual(acts,saved)
        for rows,edge,later,next_turn in (
            (acts,18,overlap,[]),
            (acts,18,overlap,[[18,18,'おい']]),
            (acts,18,overlap,[[18.1,18.4,'発']]),
            (acts,18,overlap,[[18.2,19,'おい、早く！']]),
            (acts,18,overlap,[[23,24,'おい、早く！']]),
            (acts,18,overlap,[[19,20,'次は私？']]),
            (acts,18,'発',following),
            (acts,18,'発\nおい、\n次は私？',following),
            (acts,18,'番\nおい、',following),
            (acts,18,'発車\nおい、',following),
            (acts,18.15,overlap,following),
            (acts[1:],18,overlap,following),
            ([[10,11,'出発しよう。']]+acts[1:],18,overlap,following),
            ([[13,15,'出発しません。']]+acts[1:],18,overlap,following),
            (acts[:-1]+[[17,18,'出']],18,overlap,following)):
            self.assertEqual(live.echoed_action(rows,edge,later,timed,next_turn),rows)
        for wrong in (None,[],timed[:1],[[18,19]]+timed[1:],[[18.4,18.5]]+timed[1:],
                      [[21.5,21.8],[22,22.1],[22.3,22.9]],
                      [[18,18.2],[19.4,19.6],[19.6,19.8]],
                      [[18,18.2],[20,20.3],[20.3,22]]):
            self.assertEqual(live.echoed_action(acts,18,overlap,wrong,following),acts)

    def test_boundary_action_requires_an_aligned_clause_after_a_pause(self):
        rows=[[15,16,'集合しよう。'],[17.7,18,'集']]
        times=[[18.16,18.38],[18.38,18.7],[21.2,21.9]]
        turn=[[21,22,'ねえ、こっちに来て！']]
        hint='合\nねえ、\nこっちに来て'
        self.assertEqual(live.echoed_action(rows,18,hint,times,turn)[-1],[17.7,18,'集合'])
        for wrong in ([[18.3,18.38]]+times[1:],times[:2]+[[19,19.8]],
                      times[:2]+[[21.55,21.9]],times[:2]+[[21.2,23.2]]):
            self.assertEqual(live.echoed_action(rows,18,hint,wrong,turn),rows)
        for text in ('合\nねえ\nこっちに来て','合\nあれ、\nこっちに来て','合\nねえ、\nあっちに行って'):
            self.assertEqual(live.echoed_action(rows,18,text,times,turn),rows)

    def test_frequency_reply_is_not_a_question(self):
        for response in ('よく？','毎週?','たまにですか。','時々かな？','よく。','よく...',
                         '毎週⁈','よく．','よく,','よく，','たまにですか.','たまにですか,'):
            first='そこは買い物するの？'
            rows=[[0,1,first],[1.24,1.6,'よく'],[2.0,3.,response]]
            self.assertEqual(c.sakura_clauses(rows),rows)
            pair=['そこはよく買い物するの？',response]
            self.assertEqual(c._sakura_frequency(pair),pair)
        for shift in (0,18,1200):
            rows=[[shift,shift+3,'次は出かけるの？'],
                  [shift+3.24,shift+3.6,'よく'],[shift+4,shift+5,'毎週。']]
            self.assertEqual(c.sakura_clauses(rows),[[shift,shift+3.6,'次はよく出かけるの？'],rows[2]])

    def test_local_reference_uses_original_turns_and_keeps_indices(self):
        p={'上文原句':['朝だ','どちらですか？','こっちは？'],'待译':{'1':'こっちは？'},
           '下文线索':'次の人。','风格':'natural'}
        body,n,indices=c.sakura_request(p,['1'])
        self.assertEqual(n,4)
        self.assertEqual(indices,{'1':2})
        self.assertTrue(body['messages'][-1]['content'].endswith('どちらですか？\nこっちは？\nこっちは？\n次の人。'))
        for variant in ({'风格':'faithful'},{'指定译名':'甲=乙'},{'前文':'別の話'}):
            message=c.sakura_request({**p,**variant},['1'])[0]['messages'][-1]['content']
            self.assertNotIn('どちらですか',message)

    def test_activity_and_frequency_are_grounded_in_adjacent_turns(self):
        turns=['そこは…練習するの、よく？','時々土曜日に。']
        natural=['よくそこで練習するの？','時々、土曜日に。']
        self.assertEqual(c._sakura_frequency(turns),natural)
        self.assertEqual(c._sakura_frequency(['そこではよく練習するの？',turns[1]]),natural)
        original=turns[:]
        p={'待译':{'1':turns[0],'2':turns[1]},'风格':'natural'}
        for change,target in (({},natural),({'风格':'faithful'},turns),({'指定译名':'練習=练习'},turns)):
            body,n,m=c.sakura_request({**p,**change},['1','2'])
            self.assertTrue(body['messages'][-1]['content'].endswith('\n'.join(target)))
            self.assertEqual((n,m),(2,{'1':0,'2':1}))
        self.assertEqual(turns,original)
        for case in ([turns[0]],[turns[0],'そうなんです。'],
                ['そこは練習するの？',turns[1]],['今日はよく練習するの？',turns[1]],
                ['あそこはよく見えるの？',turns[1]],['そこはよく働くの、よく？',turns[1]]):
            self.assertEqual(c._sakura_frequency(case),case)

    def test_katakana_contact_does_not_supply_gender(self):
        src='トムさんに頼んだ。'
        line='我拜托汤姆先生了。'
        self.assertEqual(c._sakura_spoken(src,line),'我拜托汤姆了。')
        self.assertEqual(c._sakura_spoken(src,line,'彼に話した。'),line)
        self.assertEqual(c._sakura_spoken('トム先生に頼んだ。',line),line)
        self.assertEqual(c._sakura_spoken('トムさんとマイさんに頼んだ。',line),line)
        self.assertEqual(c._sakura_spoken(src,'我去找老师了。'),'我去找老师了。')

    def test_elided_object_protects_explicit_objects_negation_and_terms(self):
        plain='そっと棚の上に置いてください。'
        line='请轻轻把工具放到架子上。'
        self.assertEqual(c._sakura_spoken(plain,line),'请轻轻放到架子上。')
        for src in ('工具を棚の上に置いてください。','棚の上に置いていない。','そこに置いてはいけない。',
                    '「そこに置いて」と言いました。','台の上に置きません。'):
            self.assertEqual(c._sakura_spoken(src,line),line)
        for text in ('别把工具放到架子上。','把它放到架子上。','把两本书放到架子上。','把32件放到架子上。',c.RAW+line):
            self.assertEqual(c._sakura_spoken(plain,text),text)
        t=c.Translator(Path('.'),2,mt='sakura')
        t.ask=Mock(return_value={'1':line})
        self.assertEqual(t.translate([plain],'ja',[],'','','棚=架子'),[line])

    def test_conflicting_neighbor_action_is_checked_alone(self):
        t=c.Translator(Path('.'),2,mt='sakura')
        t.ask=Mock(side_effect=[{'1':'去吃吧。','2':'也去吃点吧。'},{'2':'也去睡吧。'}])
        got=t.translate(['食べに行こう。','君も寝よう。'],'ja',[],'','')
        self.assertIn('睡',got[1])
        self.assertEqual(t.ask.call_count,2)
        body,n,idx=c.sakura_request(t.ask.call_args.args[1],['2'])
        self.assertEqual((n,idx),(1,{'2':0}))
        self.assertNotIn('食べ',body['messages'][1]['content'])

    def test_unrelated_retry_does_not_win(self):
        for candidate in ('也去读书吧。','睡觉前再吃点吧。','睡覚だ。','睡10个小时吧。'):
            with self.subTest(candidate=candidate):
                t=c.Translator(Path('.'),2,mt='sakura')
                t.ask=Mock(side_effect=[{'1':'也去吃点吧。'},{'1':candidate}])
                got=t.translate(['君も寝よう。'],'ja',[],'','食べに行こう。')
                self.assertEqual(t.ask.call_count,2)
                self.assertEqual(got,['也去吃点吧。'])

    def test_extra_action_check_honors_review_off(self):
        t=c.Translator(Path('.'),2,mt='sakura')
        t.action_check=False
        t.ask=Mock(return_value={'1':'也去吃点吧。'})
        t.translate(['君も寝よう。'],'ja',[],'','食べに行こう。')
        self.assertEqual(t.ask.call_count,1)

    def test_action_retry_needs_both_kinds_of_evidence(self):
        for src,dst,other,terms in [('君も寝よう。','好好休息吧。','食べよう。',''),
                                    ('寝る前に食べよう。','睡前吃点。','食べよう。',''),
                                    ('君も寝よう。','也去吃点吧。','帰ろう。',''),
                                    ('君も寝よう。','也去吃点吧。','食べよう。','君=你')]:
            t=c.Translator(Path('.'),2,mt='sakura')
            t.ask=Mock(return_value={'1':dst})
            t.translate([src],'ja',[],'',other,terms)
            self.assertEqual(t.ask.call_count,1)

    def test_nearest_cues_not_flattened(self):
        src={'待译':{'1':'甲','2':'乙'},'前文':'前々\n前','下文线索':'次\n次々\n末'}
        body,n,places=c.sakura_request(src,['1','2'])
        self.assertTrue(body['messages'][1]['content'].endswith('前\n甲\n乙\n次'))
        self.assertEqual(n,4)
        self.assertEqual(places,{'1':1,'2':2})
        self.assertEqual(c.sakura_result('A\nB\nC\nD',n,places),{'1':'B','2':'C'})

    def test_translation_preserves_lookahead_boundaries(self):
        t=c.Translator(Path('.'),2,mt='sakura')
        t.ask=Mock(return_value={'1':'甲','2':'乙'})
        self.assertEqual(t.translate(['甲','乙'],'ja',[],'','次\n別の発言'),['甲','乙'])
        self.assertEqual(t.ask.call_args.args[1]['下文线索'],'次\n別の発言')
        self.assertTrue(c.sakura_request(t.ask.call_args.args[1],['1','2'])[0]['messages'][1]['content'].endswith('甲\n乙\n次'))

    def test_grammatical_pause_and_original_ownership(self):
        r=[[0,.8,'多分…'],[1,2,'荷物は…'],[2.35,3.7,'まだ届いていないかもしれない。']]
        old=[x[:] for x in r]
        self.assertEqual(c.sakura_clauses(r),[[0,3.7,''.join(x[2] for x in r)]])
        self.assertEqual(old,r)
        for source in ([],[r[0]],r[:2],[[0,1,'荷物は？'],r[2]],
                       [[0,1.8,'荷物は…'],[2,2.6,'はい、届いた。']],
                       [[0,1.2,'荷物は…'],[1.4,2.8,'僕は知らない。']],
                       [[0,1,'荷物は…'],[1.81,3.4,'もう届いた。']],
                       [[0,1,'荷物は…'],[1.3,3.4,'届いたの？']],
                       [[0,.7,'多分…'],[1.2,1.8,'はい。']]):
            self.assertEqual(c.sakura_clauses(source),source)

    def test_possibility_does_not_count_as_predicate_polarity(self):
        for text in ('说不定到了。','說不定到了。','搞不好已经到了。','也许到了。'):
            self.assertTrue(c.missed_negative('届かなかったのかもしれません。',text))
        self.assertFalse(c.missed_negative('届くかもしれない。','也许会到。'))
        self.assertFalse(c.missed_negative('届かなかったのかもしれません。','說不定還沒到。'))
        self.assertFalse(c.missed_negative('危ないかもしれない。','也许有危险。'))
        self.assertEqual(c._negative_predicate('多分、間に合わなかったのかもしれません。'),'間に合わなかった。')
        self.assertFalse(c._negative_predicate('「来ないかもしれない」'))
        self.assertFalse(c._negative_predicate('行かないわけじゃないかもしれない。'))

    def test_unpunctuated_topic_needs_both_sides_of_dependency(self):
        r=[[0,1.4,'たぶん荷物は'],[1.59,3.1,'届いていないかもしれない']]
        self.assertEqual(c.sakura_clauses(r),[[0,3.1,'たぶん荷物は届いていないかもしれない']])
        for x in ([[0,1,'荷物は'],r[1]],[r[0],[1.5,3,'まだ届いてないよ']],
                  [r[0],[1.89,3,r[1][2]]],[[0,1.3,'たぶん君は'],r[1]]):
            self.assertEqual(c.sakura_clauses(x),x)

    def test_lost_negative_is_retried_without_hedge_then_restored(self):
        for lang,prefix in [('zh','也许'),('zh-Hant','也許')]:
            with self.subTest(target=lang):
                t=c.Translator(Path('.'),2,mt='sakura')
                t.ask=Mock(side_effect=[{'1':'说不定到了。'},{'1':'或许已经到了。'},{'1':'没到。'}])
                result=t.translate(['届かなかったのかもしれません。'],'ja',[],'','',target=lang)
                self.assertTrue(result[0].startswith(prefix))
                self.assertIn('届かなかった。',t.ask.call_args.args[1]['原句'].values())
                self.assertFalse(c.missed_negative('届かなかった。',result[0]))

    def test_bad_retry_never_overrides_polarity(self):
        t=c.Translator(Path('.'),2,mt='sakura')
        t.ask=Mock(return_value={'1':'说不定到了。'})
        original='届かなかったのかもしれません。'
        self.assertEqual(t.translate([original],'ja',[],'',''),[c.RAW+original])
        self.assertEqual(t.ask.call_count,3)

class TimedDialogue(unittest.TestCase):
    def test_missing_token_text_preserves_phrase_and_bounds_across_gpu_ipc(self):
        words=[Obj(word='本',start=1,end=1.2),Obj(start=1.2,end=1.4),Obj(word='です',start=1.4,end=2.)]
        row=Obj(text='本当です',start=0,end=3,words=words,avg_logprob=-.88,no_speech_prob=.05,compression_ratio=1)
        samples=np.ones(3*live.RATE,'f')
        copied=live._assist_segment(row)
        copied['words']=[Obj(**w) for w in copied['words']]
        for part in (row,Obj(**copied)):
            self.assertFalse(live._lexical_words(part))
            self.assertEqual(list(live.speech_evidence([part],samples,14)),[part])
            self.assertEqual(list(live.phrases([part],14,14,17,lang='ja')),[[15.,16.,'本当です']])
            # Timing without token text cannot assign part of a sentence
            # to a tiny isolated interval during a batched recheck.
            window=[(0,live.RATE//2),(live.RATE,2*live.RATE)]
            self.assertEqual(list(live.retry_rows([part],window,samples,14,14,17,'ja')),[])

    def test_dense_rechecks_share_pcm_without_losing_island_boundaries(self):
        r=live.RATE
        gaps=[(r,2*r),(3*r,6*r),(7*r,11*r),(11*r,12*r),(15*r,18*r),
              (19*r,22*r),(28*r,29*r)]
        self.assertEqual(list(live.dialogue_windows(gaps)),[gaps[:5],gaps[5:6],gaps[6:]])
        self.assertEqual(list(live.dialogue_windows([])),[])
        self.assertEqual([x for batch in live.retry_windows(gaps) for x in batch],gaps)

    def test_one_short_recheck_preserves_alignment_and_worker_isolation(self):
        from faster_whisper import WhisperModel
        worker=Mock(spec=WhisperModel)
        retry=dict(language='ja',word_timestamps=True,vad_filter=False,hallucination_silence_threshold=1.)
        with patch('faster_whisper.BatchedInferencePipeline') as pipeline:
            for _ in range(2):
                live.decode_speech(worker,self.audio,**retry)
            self.assertEqual(pipeline.call_count,2)
            pipeline.assert_called_with(worker)
            kw=pipeline.return_value.transcribe.call_args.kwargs
            self.assertEqual(kw['batch_size'],1)
            self.assertTrue(kw['word_timestamps'])
            self.assertFalse(kw['without_timestamps'])
            self.assertNotIn('hallucination_silence_threshold',kw)
            self.assertIn('hallucination_silence_threshold',retry)
            worker.transcribe.assert_not_called()
            for overrides in (dict(language='en'),dict(language=None),dict(word_timestamps=False),
                              dict(vad_filter=True),dict(hallucination_silence_threshold=None)):
                opts=dict(retry,**overrides)
                live.decode_speech(worker,self.audio,**opts)
                self.assertEqual(worker.transcribe.call_args.kwargs,opts)
            proxy=Mock()
            live.decode_speech(proxy,self.audio,**retry)
            self.assertEqual(proxy.transcribe.call_args.kwargs,retry)
            self.assertEqual(pipeline.call_count,2)

    def test_bound_endings_stay_with_their_verb(self):
        self.assertFalse(live.japanese_break('来ません','でした',.02))
        self.assertTrue(live.japanese_break('来ません。','でした',.02))
        self.assertTrue(live.japanese_break('来ません','でした',.7))
        src=[[2,3,'来ません'],[3,3.3,'でした。']]
        self.assertEqual(live._bound_japanese(src),[[2,3.3,'来ませんでした。']])
        self.assertEqual(src[0][-1],'来ません')

    def test_silence_does_not_borrow_a_detached_prefix(self):
        frame=lambda a,b,t:Obj(start=a,end=b,word=t)
        prefix=frame(0,.23,'ひ')
        rest=frame(2.3,3.1,'ょっとしたら')
        one=Obj(words=[prefix,rest])
        self.assertEqual(list(live.phrases([one],3,3,7,lang='ja')),[[5.3,6.1,'ひょっとしたら']])
        plain=[[3,3.23,'ひ'],[5.3,6.1,'ょっとしたら']]
        separate=[Obj(words=[prefix]),Obj(words=[rest])]
        self.assertEqual(list(live.phrases(separate,3,3,7,lang='ja')),plain)
        self.assertEqual(list(live.phrases([one],3,3,7,lang='en')),plain)
        self.assertEqual(live._bound_japanese([[0,.3,'ど'],[1,1.5,'ちらに？']]),
                         [[1,1.5,'どちらに？']])
        for x in ([[0,.3,'ひ？'],[2,3,'ょっとしたら']],[[0,.3,'か'],[4,5,'もしれない']],
                  [[0,.3,'どこ'],[2,3,'見て？']],
                  [[0,.4,'はい'],[1,1.3,'そう']],[[0,.9,'ひ'],[2,3,'ょっとしたら']]):
            self.assertEqual(live._bound_japanese(x),x)

    def setUp(self):
        self.audio=np.zeros(4*live.RATE,'f')
        self.window=[(0,live.RATE//2),(live.RATE*2,live.RATE*3)]
        self.words=[Obj(start=a,end=b,word=text) for a,b,text in
                    ((.78,1.14,'次は'),(1.14,1.46,'何時'),(1.46,1.84,'に'),(1.84,2.26,'集合？'))]
        self.part=Obj(words=self.words,no_speech_prob=.08,avg_logprob=-.3,compression_ratio=1.)
        self.raw=list(live.retry_rows([self.part],self.window,self.audio,10,10,14,'ja'))
    def restore(self,existing=(),end=14):
        return live.intact_replies(self.raw,[self.part],self.window,existing,self.audio,10,10,end)
    def test_recover_unclaimed_words_of_a_supported_turn(self):
        self.assertEqual(self.raw,[[12.,12.26,'集合？']])
        with patch.object(live,'voice_change',return_value=False):
            self.assertEqual(self.restore([[10,10.6,'甲'],[12.4,13.2,'乙']]),
                             [[10.78,12.26,'次は何時に集合？']])
        self.assertEqual(self.raw,[[12.,12.26,'集合？']])
    def test_only_an_unaccompanied_run_of_identical_vowels_is_rejected(self):
        def row(value,n):
            return Obj(text=value,words=[Obj(word=value,start=n*.4,end=(n+1)*.4)])
        parts=[row('ん',n) for n in range(5)]
        cues=[[n*.4,(n+1)*.4,s.text] for n,s in enumerate(parts)]
        self.assertEqual(live.clean_japanese_retry(cues,parts,[],0),[])
        self.assertEqual(live.clean_japanese_retry(cues,parts,[[3,4,'分かった？']],0),cues)
        self.assertEqual(live.clean_japanese_retry(cues[:3],parts[:3],[],0),cues[:3])
        for tok in ('ん？','うん','はい','まだ'):
            parts[-1]=row(tok,4);cues[-1][2]=tok
            self.assertEqual(live.clean_japanese_retry(cues,parts,[],0),cues)

    def test_unclaimed_verb_suffix_is_not_a_standalone_reply(self):
        tok=lambda start,end,value:Obj(word=value,start=start,end=end)
        def run(text,words):
            seg=Obj(text=''.join(t.word for t in words),words=words)
            return live.clean_japanese_retry([[2.,2.4,text]],[seg],[],1.)
        self.assertEqual(run('る？',[tok(.4,1,'戻'),tok(1,1.4,'る？')]),[])
        self.assertEqual(run('る？',[tok(1,1.4,'る？')]),[[2.,2.4,'る？']])
        self.assertEqual(run('ん？',[tok(.1,.9,'う'),tok(1,1.4,'ん？')]),[[2.,2.4,'ん？']])
        self.assertEqual(run('て待て待て！',[tok(.7,1.,'待'),tok(1,1.4,'て待て待て！')]),
                         [[2.,2.4,'待て待て！']])

    def test_recheck_requires_the_same_following_words_and_ending(self):
        frames=lambda seq:[Obj(start=a,end=b,word=t,probability=.89) for a,b,t in seq]
        first=Obj(words=frames(((.10,.27,'急'),(.27,.57,'い'),(.57,1.22,'で！'))),
                  no_speech_prob=.01,avg_logprob=-.4)
        following=Obj(words=frames(((1.22,1.36,'もう'),(1.36,1.65,'時間'),(1.65,2.12,'だよ。'))),
                      no_speech_prob=.01,avg_logprob=-.4)
        heard=[first,following]
        gaps=[(0,int(.32*live.RATE)),(int(2.41*live.RATE),3*live.RATE)]
        clipped=list(live.retry_rows(heard,gaps,self.audio,10,10,14,'ja'))
        self.assertEqual(clipped,[[10.1,10.27,'急']])
        def recover(known):
            return live.intact_replies(clipped,heard,gaps,known,self.audio,10,10,14)
        original=[10.36,12.14,'もう時間だよ。']
        same=[original[:]]
        self.assertEqual(recover(same),clipped)
        self.assertEqual(same,[original])
        with patch.object(live,'voiced_seconds',return_value=.4):
            self.assertEqual(recover(same),[[10.1,11.22,'急いで！']])
            self.assertEqual(same,[[11.22,12.14,'もう時間だよ。']])
            for other in ([[10.36,12.14,'違う人の声。']],[[10.36,12.52,original[2]]],
                          [original,[10.7,10.8,'え？']]):
                self.assertEqual(recover(other),clipped)
            following.words[-1].probability=.03
            self.assertEqual(recover([original]),clipped)

    def test_clipped_outro_never_becomes_a_new_fragment(self):
        spans=[(.02,.09,'ご'),(.09,.53,'視'),(.53,.66,'聴'),(.66,.88,'ありがとうございました')]
        self.assertEqual(live._unclipped_signoff(spans,.0,.38),[])
        self.assertEqual(live._unclipped_signoff(spans,.51,1.0),[])
        self.assertEqual(live._unclipped_signoff(spans,0.,1.0),spans)
        question=[(.02,.1,'ご'),(.1,.28,'視'),(.28,.58,'聴率'),(.58,.82,'は？')]
        self.assertEqual(live._unclipped_signoff(question,0.,.4),question)
        head=[(-.6,-.1,'明日ね。')]
        self.assertEqual(live._unclipped_signoff(head+spans,-1,.4),head)
        self.assertEqual(live._unclipped_signoff(head+spans,0.,1.),head+spans)
        sounds=[Obj(word=t,start=a,end=b) for a,b,t in spans]
        self.assertEqual(list(live.phrases([Obj(words=sounds)],0,0,.38,lang='ja')),[])

    def test_unaligned_ending_still_requires_whole_formula_confirmation(self):
        head='ご視聴'
        tail='ありがとうございました'
        words=[Obj(start=.1,end=.6,word=head[0]),Obj(start=.6,end=1.6,word=head[1:]),
               Obj(start=2.6,end=2.6,word=tail)]
        seg=Obj(words=words)
        rows=list(live.phrases([seg],20,20,23,lang='ja'))
        self.assertEqual(rows,[[20.1,21.6,head+tail]])
        verify=Mock(return_value='またね')
        self.assertEqual(live.filter_outros(rows,None,20,verify),[])
        verify.assert_called_once_with(20.1,21.6)
        self.assertEqual(live.filter_outros(rows,None,20,lambda a,b:head+tail),rows)
        self.assertEqual(list(live.phrases([seg],20,20,22,lang='ja')),[])
        # A reference and a neighbouring real line must remain available.
        quoted=[(.1,.8,'「ご視聴'),(1.,1.,'ありがとうございます」と書いてある')]
        self.assertEqual(live._unclipped_signoff(quoted,0.,2.),quoted)
        actual=[(.1,.6,'あとでね。')]
        for a,b in [(2.7,2.7),(2.6,3.7)]:
            ts=actual+[(1.,2.,head),(a,b,tail)]
            v=live._unclipped_signoff(ts,0.,4.)
            self.assertEqual(v,actual+[(1.,2. if a==b else b,head+tail)])
            self.assertEqual(live.filter_outros([list(r) for r in v],None,0,lambda a,b:False),[list(r) for r in actual])

    def test_fleeting_opening_has_a_readable_duration(self):
        self.assertEqual(live._bound_japanese([[0,.02,'え、'],[.24,1.1,'そうなの？']]),
                         [[0,1.1,'え、そうなの？']])
        for source in ([[0,.24,'え、'],[.35,1.1,'そうなの？']],
                       [[0,.02,'え？'],[.24,1.1,'そうなの？']],
                       [[0,.02,'え、'],[.41,1.1,'そうなの？']]):
            self.assertEqual(live._bound_japanese(source),source)

    def test_never_reassign_another_speaker_or_span(self):
        self.assertEqual(self.restore([[11,11.3,'乙']]),self.raw)
        self.assertEqual(self.restore(end=12.2),self.raw)
        self.part.no_speech_prob=.63
        self.assertEqual(self.restore(),self.raw)
        self.part.no_speech_prob=.02
        self.part.avg_logprob=-1.05
        self.assertEqual(self.restore(),self.raw)
    def test_reject_disconnected_or_unanchored_additions(self):
        self.words[0].start=.03
        self.words[0].end=.36
        self.assertEqual(self.restore(),self.raw)
        self.words[0].end=1.01
        self.raw=[]
        self.assertEqual(self.restore(),[])
        self.raw=[[12,12.26,'別人']]
        self.assertEqual(self.restore(),self.raw)

class AnimePause(unittest.TestCase):
    def test_uncut_onset_is_only_for_the_recognizer(self):
        s=live.RATE
        x=np.arange(5*s,dtype='f')/(5*s)
        with patch.object(live,'anime_regions',return_value=[(3*s,4*s,s,5*s)]):
            [(clip,a,b)]=live.anime_windows(x,10,10,15)
        self.assertEqual((a,b),(13,14))
        np.testing.assert_array_equal(clip,x[3*s-round(.42*s):4*s+round(.30*s)])

    def test_do_not_include_voice_on_the_other_side_of_a_pause(self):
        s=live.RATE
        x=np.full(5*s,.5,'f')
        x[3*s:4*s]=.075
        with patch.object(live,'anime_regions',return_value=[(3*s,4*s,3*s,4*s)]):
            [(clip,a,b)]=live.anime_windows(x,10,10,15)
        self.assertEqual((a,b),(13,14))
        np.testing.assert_array_equal(clip,x[3*s:4*s])

class UnvoicedAlignment(unittest.TestCase):
    def setUp(self):
        self.signal=np.zeros(2*live.RATE,'f')
        parts=[('あ',0.,0.,.09),('り',0.,.1,.42),('が',.1,.1,.65),
               ('と',.1,.1,.68),('う',.1,.4,.85)]
        words=[Obj(word=t,start=a,end=b,probability=p) for t,a,b,p in parts]
        self.seg=Obj(text='ありがとう',words=words,avg_logprob=-.89,no_speech_prob=1e-8,compression_ratio=.7)

    def test_low_no_speech_probability_alone_is_not_enough(self):
        with patch.object(live,'voiced_seconds',return_value=0.) as check:
            self.assertTrue(live.collapsed_alignment(self.seg,12,self.signal,11))
            check.assert_called_once_with(12,12.4,self.signal,11,.28)
            self.assertFalse(list(live.retry_rows([self.seg],[(live.RATE,2*live.RATE)],
                              self.signal,11,11,13,'ja')))
            self.assertFalse(list(live.speech_evidence([self.seg],self.signal,12)))

    def test_quiet_real_phrase_kept_in_both_passes(self):
        with patch.object(live,'voiced_seconds',return_value=.096):
            self.assertFalse(live.collapsed_alignment(self.seg,12,self.signal,11))
            self.assertEqual(list(live.speech_evidence([self.seg],self.signal,12)),[self.seg])
            self.assertTrue(list(live.retry_rows([self.seg],[(0,live.RATE)],self.signal,11,11,12,'ja')))

    def test_never_filter_answers_clear_or_regular_alignments(self):
        def rejected():
            return live.collapsed_alignment(self.seg,0,self.signal,0)
        with patch.object(live,'voiced_seconds',return_value=0.) as vad:
            self.seg.avg_logprob=-.26
            self.assertFalse(rejected())
            self.seg.avg_logprob=-.87
            self.seg.words[0].probability=.76
            self.assertFalse(rejected())
            self.seg.words[0].probability=None
            self.assertFalse(rejected())
            self.seg.words[0].probability=.07
            self.seg.words[-1].end=1.15
            self.assertFalse(rejected())
            self.seg.words=self.seg.words[:3]
            self.assertFalse(rejected())
            self.seg.words=[Obj(word='はい',start=0,end=.16,probability=.04)]
            self.assertFalse(rejected())
            vad.assert_not_called()

class ConflictingFragments(unittest.TestCase):
    def test_an_inflection_does_not_confirm_a_guessed_action(self):
        w=Obj(start=.05,end=.71,word='走',probability=.003)
        s=Obj(start=.71,end=1.12,word='る？',probability=.99)
        p=Obj(words=[w,s],text='走る？',avg_logprob=-.77,no_speech_prob=.04)
        self.assertTrue(live.speculative_verb(p))
        self.assertEqual(list(live.retry_rows([p],[(0,2*live.RATE)],np.zeros(2*live.RATE),0,0,2,'ja')),[])
        # It is still valid in the primary pass, in other languages,
        # for a known action, for two lexical tokens or without confidence.
        self.assertEqual(list(live.speech_evidence([p],None,0)),[p])
        self.assertTrue(list(live.retry_rows([p],[(0,2*live.RATE)],np.zeros(2*live.RATE),0,0,2,'ko')))
        w.probability=.35
        self.assertFalse(live.speculative_verb(p))
        w.probability=.001
        s.word='ろうか？'
        self.assertFalse(live.speculative_verb(p))
        s.word='る？'
        del w.probability
        self.assertFalse(live.speculative_verb(p))

    def test_repeated_interjection_requires_a_real_second_alignment(self):
        def make(start,end,p,text='え？'):
            return Obj(start=start,end=end,words=[Obj(start=start,end=end,probability=p,word=text)],text=text)
        prior=make(0,.4,.59)
        echo=make(.9,.92,.04)
        self.assertEqual(live._japanese_segments([prior,echo]),[prior])
        for second in (make(.9,.92,.52),make(.95,1.3,.03),make(1.6,1.62,.07),make(.9,.92,.03,'あ？')):
            self.assertEqual(live._japanese_segments([prior,second]),[prior,second])
        self.assertEqual(live._japanese_segments([echo]),[echo])

    def test_join_only_the_same_uninterrupted_interrogative(self):
        for a,b in [('な','ぜ？'),('なん','で?'),('な','に？'),('な','んで？')]:
            self.assertEqual(live._bound_japanese([[.4,.7,a],[.7,1.1,b]]),[[.4,1.1,a+b]])
        for v in ([[1.,1.18,'な'],[1.24,1.46,'に？']],[[1.,1.18,'な'],[1.18,1.46,'に行く？']],
                  [[1.,1.18,'な。'],[1.18,1.46,'に？']]):
            self.assertEqual(live._bound_japanese(v),v)

    def test_long_intervening_dialogue_does_not_absorb_a_short_answer(self):
        n=live.RATE
        base=(n,3*n)
        reply=(7*n,7*n+n//2)
        self.assertEqual(list(live.dialogue_windows([base,reply])),[[base],[reply]])
        across=(5*n,6*n)
        self.assertEqual(list(live.dialogue_windows([base,across])),[[base,across]])
        edge=(7*n,7*n+n//4)
        self.assertEqual(list(live.dialogue_windows([base,edge])),[[base,edge]])

class ClippedWordCheck(unittest.TestCase):
    def setUp(self):
        self.signal=np.full(4*live.RATE,.75,'f')
        self.signal[live.RATE:live.RATE*3]=np.random.default_rng(4).normal(0,.009,live.RATE*2)
        self.rows=[[10,11,'先の話'],[12,12.16,'行くの？'],[13,14,'別の話']]
        self.evidence=np.zeros(63,'f')
        self.evidence[7:13]=.79
        self.evidence[29:40]=.76
        self.evidence[43:53]=.81
        self.decode=Mock()

    def check(self,alt='あとで行くの、また？',confidence=-.31,silence=.04):
        self.decode.return_value=[Obj(text=alt,avg_logprob=confidence,no_speech_prob=silence)]
        with patch('faster_whisper.vad.get_vad_model',return_value=lambda _:self.evidence):
            return live.anime_clipped_words(self.signal,10,self.rows,self.decode)

    def test_longer_reading_must_keep_the_original_core(self):
        rows=self.check()
        self.assertEqual([rows[0],rows[2]],[self.rows[0],self.rows[2]])
        self.assertEqual(rows[1],[11.174,12.774,'あとで行くの、また？'])
        clip=self.decode.call_args.args[0]
        self.assertLess(abs(clip).max(),.1)
        self.assertEqual(len(clip),2*live.RATE)
        self.assertEqual(self.rows[1][1],12.16)

    def test_short_answers_and_single_sided_voice_need_no_extra_decode(self):
        for word in ('うん','いいえ','はい','あ'):
            self.rows[1][2]=word
            self.assertIs(self.check(),self.rows)
        self.rows[1][2]='行くの？'
        self.evidence[40:]=0
        self.assertIs(self.check(),self.rows)
        self.evidence[43:53]=.88
        self.evidence[:28]=0
        self.assertIs(self.check(),self.rows)
        self.decode.assert_not_called()

    def test_no_new_assertion_speaker_or_number(self):
        for alt in ('あとで行くの、また。','今度行くの？また？','もう来るの、いつ？',
                    '私も行くの、また？','あとで行くの、二人？','先の話行くの、また？',
                    'あとで行くの、いや？','行くの？','ご視聴ありがとうございました'):
            self.assertIs(self.check(alt),self.rows)
        self.assertIs(self.check(confidence=-.88),self.rows)
        self.assertIs(self.check(silence=.66),self.rows)

    def test_do_not_extend_across_nearby_turn(self):
        self.rows[0][1]=11.8
        self.assertIs(self.check(),self.rows)
        self.decode.assert_not_called()

    def test_switches_on_either_side_veto_extension_before_decode(self):
        for evidence in ([True],[False,True]):
            with patch.object(live,'voice_change',side_effect=evidence) as heard:
                self.assertIs(self.check(),self.rows)
                self.assertEqual(heard.call_count,len(evidence))
                self.assertEqual(heard.call_args_list[0].args[1:],(10,11.174,12,12,12.16))
                if len(evidence)==2:
                    self.assertEqual(heard.call_args_list[1].args[1:],(10,12,12.16,12.16,12.774))
        self.decode.assert_not_called()

class AnchoredGap(unittest.TestCase):
    def setUp(self):
        self.original=np.random.default_rng(8).normal(0,.01,6*live.RATE).astype('f')
        self.rows=[[10,11,'時間はあるよ'],[12.8,15,'もう少し歩きましょう']]
        self.whole='時間はあるよ。はいはい、もう少し歩きましょう。'
        self.decode=Mock()

    def recover(self,holes=None,confidence=-.2):
        self.decode.return_value=[Obj(text=self.whole,avg_logprob=confidence,no_speech_prob=.05)]
        return live.anime_bound_reply(self.original,10,10,16,self.rows,
                                      [(11.4,12.2)] if holes is None else holes,self.decode)

    def test_extract_only_supported_short_acknowledgement(self):
        before=self.original.copy()
        rows=self.recover()
        self.decode.assert_called_once()
        np.testing.assert_array_equal(self.decode.call_args.args[0],before[:round(5.2*live.RATE)])
        self.assertEqual(rows,[self.rows[0],[11.4,12.2,'はいはい'],self.rows[1]])
        np.testing.assert_array_equal(before,self.original)
        self.assertEqual(len(self.rows),2)

    def test_ambiguous_boundaries_and_existing_cues_are_preserved(self):
        for holes in ([],[(11.3,11.8),(12,12.4)],[(11,11.2)],[(10.9,11.8)],[(12.3,13)]):
            self.assertIs(self.recover(holes),self.rows)
        self.rows=self.rows[1:]
        self.assertIs(self.recover(),self.rows)
        self.decode.assert_not_called()

    def test_one_anchor_requires_start_of_file_and_long_match(self):
        tail='まいにち散歩をしています'
        self.rows=[[1.4,3.5,tail]]
        self.decode.return_value=[Obj(text='ええ、'+tail,avg_logprob=-.32,no_speech_prob=.04)]
        def recover(hole):
            return live.anime_bound_reply(self.original,0,0,6,self.rows,[hole],self.decode)
        self.assertIs(recover((.6,1.3)),self.rows)
        self.assertEqual(recover((.15,1.32)),[[.15,1.32,'ええ'],*self.rows])
        self.assertEqual(live._bracket_reply('いや、まあそれは大切だ','','まぁそれは大切だ'),'')
        self.assertEqual(live._bracket_reply('いや、まあそれはとても大切だ','','まぁそれはとても大切だよ'),'いや')

    def test_never_restore_claims_questions_or_mismatched_neighbors(self):
        for change in ('君','ごめんなさい','四人','おやすみ','はい？','はいはいはい','いち',''):
            self.whole='時間はあるよ。'+change+'、もう少し歩きましょう。'
            self.assertIs(self.recover(),self.rows)
        self.whole='時間はないよ。うん、もう少し歩きましょう。'
        self.assertIs(self.recover(),self.rows)
        self.whole='時間はあるよ。うん、もう少し歩きましょう。'
        self.assertIs(self.recover(confidence=-.7),self.rows)

class IsolatedLink(unittest.TestCase):
    def setUp(self):
        self.rows=[[.3,1.8,'バスに乗りました。'],[4.3,5.4,'雨が降っていた。']]
        self.conf={tuple(r):-.14 for r in self.rows}
        self.voice=np.zeros(79,'f')
        self.voice[30:38]=.72

    def run_link(self,first,second,score=-.22):
        def segment(t):
            return [Obj(text=t,avg_logprob=score,no_speech_prob=.01)]
        read=Mock(side_effect=[segment(first),segment(second)])
        with patch.object(live,'background_present',return_value=True),patch('faster_whisper.vad.get_vad_model',return_value=Mock(return_value=self.voice)):
            rows=live.anime_link(np.full(6*live.RATE,.02,'f'),0,self.rows,self.conf,read)
        self.assertLessEqual(read.call_count,2)
        return rows,read.call_count

    def test_same_link_and_both_anchors_leave_other_speakers_alone(self):
        result,n=self.run_link('バスに乗りました。そして…','そして、雨が降っていた。')
        self.assertEqual(n,2)
        self.assertEqual(result,[self.rows[0],[2.68,3.176,'そして'],self.rows[1]])

    def test_zero_or_multiple_voice_regions_are_not_redecoded(self):
        self.voice[12:19]=.84
        self.assertEqual(self.run_link('','')[1],0)
        self.voice[:]=.27
        self.assertEqual(self.run_link('','')[1],0)
        self.voice[1:10]=.90
        self.assertEqual(self.run_link('','')[1],0)

    def test_no_completion_with_a_mismatched_flank_or_weak_signal(self):
        a='バスに乗りました。けれど…'
        b='けれど、雨が降っていた。'
        for x,y in [(a,b.replace('雨','雪')),(a,b.replace('けれど','そして')),
                    (a.replace('バス','電車'),b),(a.replace('けれど','来ない'),b.replace('けれど','来ない'))]:
            self.assertEqual(self.run_link(x,y)[0],self.rows)
        self.assertEqual(self.run_link(a,b,-.58)[0],self.rows)
        self.conf[tuple(self.rows[1])]=-.52
        self.assertEqual(self.run_link(a,b)[1],0)

class LoanwordCheck(unittest.TestCase):
    def setUp(self):
        self.rows=[[0.,1.9,'ええ、コンピュータです。'],[2.1,4.1,'カンピュータ、仕事で使います']]
        self.probs={tuple(r):v for r,v in zip(self.rows,(-.19,-.49))}
        self.raw=np.full(5*live.RATE,.1,dtype='f')
        self.text='ええ、コンピュータです。コンピュータ、仕事で使います'

    def rerun(self,text=None,prob=-.21,voiced=.5,rows=None):
        rows=self.rows if rows is None else rows
        decode=Mock(return_value=[Obj(text=text or self.text,avg_logprob=prob,no_speech_prob=.001)])
        with patch.object(live,'voiced_seconds',return_value=voiced):
            result=live.anime_echo(self.raw,0,rows,self.probs,decode)
        return result,decode

    def test_joint_read_may_only_correct_the_uncertain_spelling(self):
        result,decode=self.rerun()
        self.assertEqual(result,[self.rows[0],[2.1,4.1,'コンピュータ、仕事で使います']])
        self.assertEqual(decode.call_count,1)
        self.assertTrue(self.rows[1][2].startswith('カ'))

    def test_disagreement_or_different_neighbors_are_never_projected(self):
        for text in (self.text.replace('仕事','自宅'),self.text.replace('です。','です'),
                     self.text.replace('ええ','えっと'),self.text.replace('コン','カン',1)):
            self.assertEqual(self.rerun(text)[0],self.rows)
        self.assertEqual(self.rerun(prob=-.4)[0],self.rows)
        self.assertEqual(self.rerun(voiced=.1)[1].call_count,0)

    def test_no_decode_for_confident_alternatives_or_names(self):
        self.probs[tuple(self.rows[1])]=-.12
        self.assertEqual(self.rerun()[1].call_count,0)
        for suffix in ['さんに会いました','いや、違います','プロジェクト用です']:
            other=[2.1,4.1,'カンピュータ、'+suffix]
            self.probs[tuple(other)]=-.51
            self.assertEqual(self.rerun(rows=[self.rows[0],other])[1].call_count,0)

class QuietSpeech(unittest.TestCase):
    def test_anime_short_noise_is_not_redecoded_until_it_grows(self):
        t=live.covered_anime_sound
        checked=[(1.,1.3,True),(2.,2.5,False),(4.,6.9,True)]
        self.assertTrue(t(.99,1.32,checked,denoised=True))
        self.assertFalse(t(.94,1.71,checked,denoised=True))
        self.assertFalse(t(2.1,2.45,checked,denoised=True))
        self.assertTrue(t(2.1,2.45,checked,denoised=False))
        self.assertFalse(t(1.2,2.2,checked,denoised=False))
        self.assertFalse(t(5.,5.9,checked,denoised=False))
        self.assertFalse(t(4.,6.9,checked,denoised=True))

    def test_anime_mimic_is_conservative_about_dialogue(self):
        def noise(text,d=5,prob=-.75):
            return live.anime_mimic(text,[Obj(avg_logprob=prob)],d)
        self.assertTrue(noise('くちゃくちゃ…'))
        self.assertTrue(noise('むぐむぐ…むぐむぐ…'))
        self.assertFalse(noise('うんうん…うんうん…'))
        self.assertFalse(noise('ぐっぐっ…ぐっぐっ…？'))
        self.assertFalse(noise('くちゃくちゃ…',1.3))
        self.assertFalse(noise('くちゃくちゃ…',prob=-.2))
        for text in ('いいえいいえ','うんうん','まだまだ','早く早く！','はいはい。','そこそこ？'):
            self.assertFalse(noise(text),text)

    def test_warm_detector_cannot_pass_a_previous_turn_into_the_decoder(self):
        signal=np.random.default_rng(7).normal(0,.01,4*live.RATE).astype('f')
        signal[:2*live.RATE]=.8
        silent=np.zeros(63,'f')
        warm=np.zeros(95,'f')
        warm[9:25]=.99
        warm[45:60]=.87
        detect=Mock(side_effect=[silent,warm])
        with patch('faster_whisper.vad.get_vad_model',return_value=detect):
            got=list(live.anime_quiet_replies(signal,9,9,13,[[9,11,'甲乙丙']]))
        self.assertEqual(len(got),1)
        self.assertEqual(got[0][1:],(11.416,11.896))
        np.testing.assert_array_equal(got[0][0],live.quiet_reply_copy(signal[2*live.RATE:2*live.RATE+28*512+8800]))
        self.assertLess(float(np.max(np.abs(got[0][0]))),.4)
        self.assertEqual(detect.call_count,2)
        self.assertGreater(float(np.max(detect.call_args.args[0])),.7)
        warm[56:]=0
        with patch('faster_whisper.vad.get_vad_model',return_value=Mock(side_effect=[silent,warm])):
            self.assertFalse(list(live.anime_quiet_replies(signal,9,9,13,[[9,11,'甲乙丙']])))

    def test_neighboring_quiet_turns_do_not_decode_one_another(self):
        signal=np.random.default_rng(8).normal(0,.01,3*live.RATE).astype('f')
        scores=np.zeros(63,'f')
        scores[7:19]=.91
        scores[25:37]=.90
        with patch('faster_whisper.vad.get_vad_model',return_value=Mock(return_value=scores)):
            rows=list(live.anime_quiet_replies(signal,0,0,3,[[0,1,'甲乙丙']]))
        self.assertEqual(len(rows),2)
        np.testing.assert_array_equal(rows[0][0],signal[live.RATE:live.RATE+25*512])
        self.assertEqual(rows[1][0][0],signal[live.RATE+19*512])

    def test_vowel_noise_needs_low_confidence_and_no_words(self):
        for src in ('あ、あ、あ、あ','ううっ','グッ！'):
            self.assertTrue(live.uncertain_sound(Obj(text=src,avg_logprob=-.92)))
            self.assertFalse(live.uncertain_sound(Obj(text=src,avg_logprob=-.12)))
        for src in ('あっ','おい','はい','うん','ううん','ああ、そう','いいえ','ええ','うちに帰る'):
            self.assertFalse(live.uncertain_sound(Obj(text=src,avg_logprob=-1.01)))

    def test_isolated_recheck_only_in_gap(self):
        R=live.RATE
        signal=np.random.default_rng(33).normal(0,.008,4*R).astype('f')
        saved=signal.copy()
        signal[:R]=.5
        signal[3*R:]=-.5
        scores=np.zeros(63,dtype='f')
        scores[12:26]=.85
        speech=[[10,11,'甲乙丙'],[13,14,'丁戊己']]
        with patch('faster_whisper.vad.get_vad_model',return_value=Mock(return_value=scores)):
            recovered=list(live.anime_quiet_replies(signal,10,10,14,speech))
            self.assertEqual(len(recovered),1)
            clip,a,b=recovered[0]
            self.assertGreaterEqual(a,11)
            self.assertLessEqual(b,13)
            np.testing.assert_array_equal(clip,live.quiet_reply_copy(saved[R:R+26*512+8800]))
            self.assertLess(np.abs(clip).max(),.4)
            self.assertEqual(list(live.anime_quiet_replies(signal,10,10,14,[])),[])
            scores[20:]=0
            self.assertEqual(list(live.anime_quiet_replies(signal,10,10,14,speech)),[])
        np.testing.assert_equal(signal[R:3*R],saved[R:3*R])
        self.assertFalse(live.quiet_reply_copy(np.zeros(R,'f')).any())

    def test_no_retry_spill_into_music_or_credits(self):
        samples=np.ones(3*live.RATE,'f')
        with patch('faster_whisper.vad.get_vad_model') as detector:
            for rows in ([[0,.1,'ん']],[[0,2.5,'甲乙丙']],[[0,1,'甲乙丙']]):
                self.assertEqual(list(live.anime_quiet_replies(samples,0,0,3,rows)),[])
            detector.assert_not_called()


class IncompleteSpeech(unittest.TestCase):
    @staticmethod
    def part(tokens,scores):
        return Obj(text=''.join(tokens),avg_logprob=-.63,no_speech_prob=.05,
            words=[Obj(start=round(2.+i*.15,3),end=round(2.+(i+1)*.15,3),word=t,probability=p)
                   for i,(t,p) in enumerate(zip(tokens,scores))])

    def setUp(self):
        self.raw=self.part('あいうえかきく',[.03,.1,.2,.8,.3,.26,.35])
        self.weak=list(live._weak_kana([self.raw],0,0,6))
        self.head='届いたら'
        self.retry=self.part(self.head+'かきく',[.7,.95,.8,.9,.3,.1,.3])
        self.clues=list(live._partial_clause(self.weak,[self.retry],0))
        self.rows=[[2.,3.05,self.raw.text]]
        self.sv=object.__new__(live.SenseVoiceSmall)
        self.clip=np.ones(live.RATE*7,'f')
        self.tags=['<|ja|>','<|Speech|>']

    def test_need_weak_original_and_aligned_recovered_head(self):
        self.assertEqual(self.weak,[(2.,3.05,self.raw.text)])
        self.assertEqual(self.clues,[(*self.weak[0],self.head,2.6)])
        self.assertFalse(list(live._weak_kana([self.raw],0,0,2.9)))
        self.assertFalse(list(live._partial_clause(self.weak,[self.retry],.4)))
        self.retry.words[-1].probability=.97
        self.assertFalse(list(live._partial_clause(self.weak,[self.retry],0)))
        self.raw.text='あいうえかきく？'
        self.assertFalse(list(live._weak_kana([self.raw],0,0,5)))
        self.raw.text='なくしていない'
        self.assertFalse(list(live._weak_kana([self.raw],0,0,5)))

    def test_truncation_cannot_reverse_an_obligation(self):
        part=self.part(['行','か','ない','と','い','け','ない'],[.8,.9,.74,.91,.2,.3,.05])
        self.assertFalse(list(live._partial_clause(self.weak,[part],0)))

    def test_both_unprompted_readings_need_the_same_head_and_time(self):
        def words(start):
            return [(start+.13*i,w,.94) for i,w in enumerate(self.head)]
        def attempt(other,shift=.0,voices=.43,stop=lambda:None):
            self.sv.decode=Mock(side_effect=[(words(1.10+shift),self.tags),other])
            with patch.object(live,'voiced_seconds',return_value=voices):
                return self.sv._shared_clause(self.clip,0,1.,6.,self.rows,self.clues,stop)
        complete=words(2.1),self.tags
        self.assertEqual(attempt(complete),[[2.,3.05,self.head+'…']])
        for bad in [(words(2.1)[:-1],self.tags),(words(2.1),['<|BGM|>']),([],self.tags),
                    ([(t,v,.3) for t,v,p in words(2.1)],self.tags)]:
            self.assertEqual(attempt(bad),self.rows)
        self.assertEqual(attempt(complete,.18),self.rows)
        self.assertEqual(attempt(complete,voices=.12),self.rows)
        with self.assertRaises(live.Jumped):attempt(complete,stop=Mock(side_effect=[None,live.Jumped()]))


class ShortResponseEvidence(unittest.TestCase):
    def setUp(self):
        self.sv=object.__new__(live.SenseVoiceSmall)
        self.vad=patch.object(live,'voiced_seconds',return_value=.8)
        self.voiced=self.vad.start()
        self.addCleanup(self.vad.stop)
        self.audio=np.zeros(6*live.RATE,'f')
        self.check=Mock()
        self.dialogue=[[0.,1.25,'行きましょう'],[2.55,4.0,'着きましたか？']]
        self.reply=[(1.82,'は',.87),(1.94,'い',.81)]
    def run_reads(self,rows,reads,original=None):
        self.sv._short_reading=Mock(side_effect=reads)
        return self.sv._recheck(self.audio,0,rows,rows if original is None else original,self.check)

    def test_voiced_agreement_but_no_neighbor_words(self):
        prev,nxt=self.dialogue
        valid=self.run_reads(self.dialogue,[self.reply]*3)
        self.assertEqual(valid,[prev,[1.62,2.16,'はい'],nxt])
        self.assertEqual(self.check.call_count,3)
        self.assertEqual(len(self.dialogue),2)
        self.voiced.return_value=.04
        self.assertEqual(self.run_reads(self.dialogue,[]),self.dialogue)
        self.sv._short_reading.assert_not_called()

    def test_do_not_insert_conflicting_or_incomplete_replies(self):
        weak=[(1.82,'は',.49),(1.94,'い',.88)]
        for other in ([],self.reply[:1],weak,[(2.18,'は',.92),(2.26,'い',.90)],
                      [(1.82,'い',.87),(1.94,'や',.81)],[(1.26,'ぞ',.9)]+self.reply):
            self.assertEqual(self.run_reads(self.dialogue,[self.reply,other,self.reply]),self.dialogue)
        self.dialogue[0][2]='行きましょうね'
        lead=[(1.26,'ね',.91)]+self.reply
        self.assertEqual(self.run_reads(self.dialogue,[self.reply,lead,self.reply])[1],[1.62,2.16,'はい'])
        self.assertEqual(self.run_reads(self.dialogue,[self.reply]*3,[]),self.dialogue)
        self.sv._short_reading.assert_not_called()

    def test_repeated_question_requires_the_exact_second_onset(self):
        q='見つけましたか？'
        rows=[[0.,1.2,q],[2.3,2.82,'あれ'],[3.2,4.75,q]]
        ans=[(3.35,'い',.79),(3.47,'や',.82)]
        nextword=[(3.6+.10*i,c,.91) for i,c in enumerate(q[:-1])]
        v=self.run_reads(rows,[ans+nextword]*3)
        self.assertEqual(v,rows[:2]+[[3.2,3.6,'いや'],[3.6,4.75,q]])
        for wrong in [ans+nextword[1:],ans,[(3.35,'や',.92)]+nextword,
                      ans+[(t,c,.61) for t,c,p in nextword]]:
            self.assertEqual(self.run_reads(rows,[ans+nextword,wrong,ans+nextword]),rows)
        rows[0][2]='別の質問？'
        self.assertEqual(self.run_reads(rows,[]),rows)

    def test_vowel_needs_three_actual_timed_readings(self):
        primary=[[0,.5,'どうぞ']]
        rows=primary+[[2.,3.,'もう少しそ']]
        reading=[(2.10+.12*i,c,.85) for i,c in enumerate('もう少しそう')]
        self.assertEqual(self.run_reads(rows,[reading]*3,primary)[1],[2.,3.,'もう少しそう'])
        for other in (reading[:-1],reading[:-1]+[(2.7,'と',.99)],reading[:-1]+[(2.7,'う',.29)]):
            self.assertEqual(self.run_reads(rows,[reading,other,reading],primary),rows)
        self.assertEqual(self.run_reads(rows,[]),rows)
        self.sv._short_reading.assert_not_called()

    def test_localized_spans_cannot_expand_into_context_or_foreign_audio(self):
        tokens=[(.05,'a',.9),(.59,'b',.9),(1.28,'c',.9)]
        for tags in (['<|ja|>','<|BGM|>'],['<|ko|>','<|Speech|>'],['<|ja|>','<|Speech|>']):
            self.sv.decode=Mock(return_value=(tokens,tags))
            hits=self.sv._short_reading(self.audio,31,32,32.7,.32,.7,True)
            self.assertEqual(hits,[(32.27,'b',.9)] if tags==['<|ja|>','<|Speech|>'] else [])
    def test_seek_interrupts_before_the_next_extra_pass(self):
        self.check.side_effect=[None,live.Jumped()]
        with self.assertRaises(live.Jumped):self.run_reads(self.dialogue,[self.reply]*3)
        self.assertEqual(self.sv._short_reading.call_count,1)

class JapaneseEnhanced(unittest.TestCase):
    def test_advance_an_already_recognized_conjunction_without_repeating_it(self):
        head=[2.,2.38,'でも',.96]
        tail=[2.92,3.54,'明日なら',.92]
        start=[.6,1.8,'今日は無理']
        end=[2.57,4.9,'でも明日なら行けます']
        old=[start,end]
        wave=np.zeros(5*live.RATE,'f')
        def attempt(a=head,b=tail):
            return live.ctc_recover(old,[a,b],wave,0)
        with patch.object(live,'voice_change',return_value=False),patch.object(live,'voiced_seconds',return_value=.096):
            self.assertEqual(attempt(),[start,[2.,4.9,end[2]]])
            self.assertEqual(end[0],2.57)
            self.assertEqual(attempt([2.,2.38,'でも',.90]),old)
            self.assertEqual(attempt(head,[2.92,3.54,'明日なら',.82]),old)
            self.assertEqual(attempt(head,[2.92,3.54,'晴れなら',.96]),old)
            start[1]=2.15
            self.assertEqual(attempt(),old)
            start[1]=1.8
        with patch.object(live,'voice_change',return_value=True),patch.object(live,'voiced_seconds',return_value=.16):
            self.assertEqual(attempt(),old)
        with patch.object(live,'voice_change',return_value=False),patch.object(live,'voiced_seconds',return_value=.032):
            self.assertEqual(attempt(),old)

    def test_model_manifest_reuses_turbo_and_checks_both_files(self):
        import download as dl
        plain=list(dl.files('turbo'))
        for mt in ('hy','sakura'):
            mixed=list(dl.files('duo',mt))
            self.assertEqual(plain[:-1],mixed[:-3])
            self.assertEqual(mixed[-1],dl.translation_file(mt))
            self.assertEqual({k for k,url,h in mixed[-3:-1]},{'sense/model.int8.onnx','sense/tokens.txt'})
            for name,url,digest in mixed[-3:-1]:
                self.assertRegex(url,'/resolve/[a-f0-9]{40}/')
                self.assertRegex(digest,'^[a-f0-9]{64}$')
                self.assertGreater(dl.SIZES[name],0)
        with self.assertRaisesRegex(ValueError,'日语'):
            live.play(None,0,None,'ko',None,'duo','original')

    def test_install_original_reuses_turbo_and_preserves_translator(self):
        import download as dl
        import tempfile,hashlib,json
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);folder=root/'models';source=root/'source'
            marker=folder/'turbo.ready'
            (folder/'turbo').mkdir(parents=True)
            marker.write_text('{"sakura.gguf":[1,2,"old"]}')
            (folder/'turbo'/'model.bin').write_bytes(b'ok')
            (source/'sense').mkdir(parents=True)
            for name in ('model.int8.onnx','tokens.txt'):(source/'sense'/name).write_bytes(b'ok')
            files=[(n,'',hashlib.sha256(b'ok').hexdigest()) for n in
                   ('turbo/model.bin','sense/model.int8.onnx','sense/tokens.txt',dl.MT_FILE)]
            with patch.object(dl,'files',return_value=files),patch.dict(dl.SIZES,{n:2 for n,_,_ in files}),patch.object(dl,'fetch',side_effect=AssertionError):
                dl.install(root,'duo+original',root/'job.json',local=source)
                dl.check(folder,'duo',True)
                self.assertFalse((folder/dl.MT_FILE).exists())
                self.assertEqual(set(json.loads(marker.read_text())),{'turbo/model.bin','sakura.gguf'})
                (folder/'sense'/'tokens.txt').write_bytes(b'invalid')
                with self.assertRaisesRegex(ValueError,'模型损坏'):dl.check(folder,'duo',True)

    def test_feature_stride_and_no_mutation(self):
        raw=np.linspace(-.1,.1,16000,dtype='f')
        saved=raw.copy()
        frames=live._sense_features(raw)
        self.assertEqual(frames.shape,(17,560))
        self.assertTrue(np.isfinite(frames).all())
        self.assertEqual(frames.dtype,np.float32)
        np.testing.assert_equal(raw,saved)
        np.testing.assert_equal(frames[0,:80],frames[0,240:320])

    def test_decode_retains_separated_identical_peaks(self):
        helper=object.__new__(live.SenseVoiceSmall)
        helper.tokens=['','<|ja|>','<|Speech|>','<|woitn|>','と']
        helper.model=Mock()
        helper.mean=np.zeros(560,'f')
        helper.norm=np.ones(560,'f')
        tokens=np.array([1,0,2,3,4,4,0,4,4],np.int64)
        helper.model.run.return_value=[(np.eye(5,dtype='f')[tokens]*14)[None,:,:]]
        words,tags=helper.decode(np.zeros(16000,'f'))
        self.assertEqual(tags,helper.tokens[1:4])
        self.assertEqual([x[:2] for x in words],[(0.,'と'),(.18,'と')])
        self.assertTrue(all(x[-1]>=.99 for x in words))

    def test_reject_breath_music_and_wrong_language(self):
        helper=object.__new__(live.SenseVoiceSmall)
        probe=np.zeros(16000,'f')
        for lang,event in (('ja','Breath'),('ja','BGM'),('nospeech','Speech'),('en','Speech')):
            helper.decode=Mock(return_value=([(0.,'晴',.99),(.25,'れ',.98)],['<|'+lang+'|>','<|'+event+'|>']))
            with patch.object(live,'voiced_seconds',return_value=.24):
                self.assertEqual(helper.recover(probe,0,0,1,[]),[])

    def test_clip_ownership_weak_subject_and_high_confidence_signoff(self):
        tokens=[(0.,'僕',.52),(.42,'明',.91),(.53,'日',.96)]
        self.assertEqual(live._ctc_spans(tokens,20,20,22),[[20.30,20.78,'明日',.935,20.42,20.53]])
        self.assertEqual(live._ctc_spans(tokens,20,20.5,22),[])
        self.assertEqual(live._ctc_spans(tokens,20,20,20.5),[])
        tokens=[(0.,'彼',.54),(.06,'は',.97),(.24,'来',.94),(.42,'る',.97)]
        self.assertEqual(live._ctc_spans(tokens,0,0,2),[])
        tokens=[(i*.12,t,.99) for i,t in enumerate('ご視聴ありがとうございました')]
        self.assertEqual(live._ctc_spans(tokens,0,0,2),[])

    def test_expansion_preserves_answers_negatives_and_numbers(self):
        for src,dst in [('はい','はいくらですか'),('いいえ','いいえんぴつ'),('3人','約4人です'),
                        ('行かない','そこに行きますよ'),('僕なら','私なら分かる')]:
            self.assertFalse(live._ctc_expansion([[.0,.5,src]],dst,.99))
        self.assertTrue(live._ctc_expansion([[.1,.25,'ぞ'],[.3,.46,'ん？']],'走ろうよ',.91))

    def test_corroboration_needs_voice_and_never_overwrites_existing_line(self):
        base=[[2.,3.,'雨ですね。']]
        proposed=[[.1,.7,'明日は',.85],[2.,2.7,'帰ろうよ',.99],[3.05,3.5,'雨です',.93]]
        with patch.object(live,'voiced_seconds',return_value=0):
            self.assertEqual(live.ctc_recover(base,proposed,None,0),base)
        with patch.object(live,'voiced_seconds',return_value=.25):
            self.assertEqual(live.ctc_recover(base,proposed,None,0),[[.1,.7,'明日は'],*base])

    def test_duo_uses_turbo_memory_limits_and_original_path(self):
        with patch('faster_whisper.WhisperModel') as whisper:
            live.load_speech(Path('root'),'duo',8)
            self.assertEqual(whisper.call_args.args[0],str(Path('root')/'turbo'))
        for mib in (2200,2900,4300,7900):
            free=mib*1024**2
            self.assertEqual(live.speech_workers(True,False,8,5,True,free,'duo'),
                             live.speech_workers(True,False,8,5,True,free,'turbo'))

    def test_expanded_negation_needs_matching_evidence_in_one_utterance(self):
        read='使えるわけねえだろ'
        self.assertTrue(live._ctc_expansion([[.1,1.9,'使えるわけね、だろ']],read,.95))
        self.assertTrue(live._ctc_expansion([[.1,1.9,'使えるわけね、だろう明日']],read+'明日',.95))
        self.assertTrue(live._ctc_expansion([[.1,1.9,'使えるわけね、だろ']],read+'う',.95))
        self.assertFalse(live._ctc_expansion([[.1,1.9,'使えるわけね、だろう今日']],read+'明日',.95))
        self.assertFalse(live._ctc_expansion([[.1,1.9,'使えるわけね、だろう？']],read,.95))
        self.assertFalse(live._ctc_expansion([[.1,1.9,'使えるわけね、だろ']],read,.79))
        self.assertFalse(live._ctc_expansion([[.1,1.9,'使えるわけね？だろ']],read,.98))
        self.assertFalse(live._ctc_expansion([[.1,1.4,'使えるわけね'],[1.5,1.9,'だろ']],read,.99))
        self.assertFalse(live._ctc_expansion([[.1,1.9,'話せるわけね、だろ']],read,.98))

    def test_bounded_context_only_after_long_pause_and_two_speech_cores(self):
        rate=live.RATE
        wave=np.zeros(20*rate,'f')
        def region(s,t):return dict(start=int(s*rate),end=int(t*rate))
        with patch('faster_whisper.vad.get_speech_timestamps') as vad:
            vad.return_value=[region(0,1),region(6,8),region(10,11)]
            self.assertEqual(live.post_pause_dialogue(wave,40,42,58),(round(5.52*rate),round(11.72*rate)))
            for cases in ([],[region(5,8)],[region(2,4),region(5,9)],[region(5,5.5),region(7,8)]):
                vad.return_value=cases
                self.assertIsNone(live.post_pause_dialogue(wave,40,42,58))

    def test_bounded_scene_uses_single_decoder_and_keeps_local_origin(self):
        import tempfile,json,wave
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            video=base/'sample.wav';job=base/'result.json'
            job.with_suffix('.pos').write_text('0 1 10 0 1')
            with wave.open(str(video),'wb') as f:
                f.setparams((1,2,live.RATE,0,'NONE','NONE'))
                f.writeframes(b'\x00\x04'*10*live.RATE)
            info=Obj(duration_after_vad=3,language='ja',language_probability=.99)
            model=Mock()
            model.transcribe.return_value=([Obj(text='出発。',words=[],start=.25,end=2.,
                   no_speech_prob=.001,avg_logprob=-.1,compression_ratio=1.)],info)
            with patch.object(live,'load_models',return_value=(model,None)), \
                 patch.object(live,'speech_gaps',return_value=[]), \
                 patch.object(live,'post_pause_dialogue',return_value=(4*live.RATE,9*live.RATE)):
                live.play(video,0,job,'ja',base,'turbo','original',device='cpu')
            self.assertEqual(json.loads(job.read_text())['rows'],[[4.25,6.,'出発。']])
            call=model.transcribe.call_args
            self.assertFalse(call.kwargs['vad_filter'])
            self.assertEqual(call.kwargs['batch_size'],1)
            self.assertEqual(len(call.args[0]),5*live.RATE)

    def test_detect_impossible_speed_before_splitting_generated_loops(self):
        def segment(text,duration=2,compression=8):
            return Obj(text=text,start=1,end=1+duration,compression_ratio=compression)
        self.assertTrue(live._decoder_loop(segment('まだ、'*28)))
        for s in (segment('待って！'*3),segment('42'*35),segment('もう一回。'*15,18.),
                  segment('待って。'*17,compression=1.2)):
            self.assertFalse(live._decoder_loop(s))

    def test_no_new_claims_over_complete_dialogue(self):
        for src,other in [('出発します','もう出発します'),('君は','君は来ない'),
                          ('森には','森には彼がいる'),('いつまで？','いつまで休むの')]:
            self.assertFalse(live._ctc_expansion([[1,2,src]],other,.92))
        self.assertTrue(live._ctc_expansion([[1,2,'駅まで']],'駅まで歩く',.95))

    def test_recovery_never_borrows_a_nearby_turn_or_crosses_voices(self):
        base=[[0,1,'赤い靴'],[1.4,2.,'青い靴']]
        with patch.object(live,'voiced_seconds',return_value=.02) as check:
            self.assertEqual(live.ctc_recover(base,[[1.04,1.34,'白も',.94]],None,0),base)
            self.assertEqual(check.call_args.args[:2],(1.,1.4))
        a=[[0,.3,'ぞ'],[.31,.5,'ん？']]
        with patch.object(live,'voice_change',return_value=True),patch.object(live,'voiced_seconds',return_value=.28):
            self.assertEqual(live.ctc_recover(a,[[0,.55,'こっちだよ',.94]],np.ones(16000,'f'),0),a)

    def test_gap_must_contain_all_lexical_peaks_after_trimming(self):
        def attempt(x,y):
            rows=live._ctc_spans([(x,'白',.95),(y,'も',.95)],0,0,2)
            self.assertEqual(len(rows),1)
            with patch.object(live,'voiced_seconds',return_value=.096):
                return live.ctc_recover(base,rows,None,0)
        base=[[0,1,'赤い靴'],[1.23,2.,'青い靴']]
        self.assertEqual(attempt(.84,1.26),base)
        self.assertEqual(attempt(.99,1.10),base)
        base[1][0]=1.4
        self.assertEqual(attempt(1.07,1.21),[base[0],[1.,1.4,'白も'],base[1]])

    def test_unknown_voice_does_not_reinstate_a_split_signoff(self):
        rows=[[.1,.5,'ご視聴',.9],[.52,1.4,'ありがとうございました',.87]]
        with patch.object(live,'voiced_seconds',return_value=.82):
            self.assertEqual(live.ctc_recover([],rows,None,0),[])

    def test_local_noise_train_is_removed_between_independent_answers(self):
        def segment(k,text='う',period=.26,p=-.74):
            return Obj(text=text,avg_logprob=p,start=k*period,end=(k+1)*period)
        left,right=segment(0,'うん'),segment(7,'はい')
        run=[segment(i) for i in range(1,7)]
        self.assertEqual(live._japanese_segments([left,*run,right]),[left,right])
        for utterances in (run[:3], [segment(i,'う？') for i in range(6)],
                           [segment(i,period=.66) for i in range(7)],[segment(i,p=-.3) for i in range(7)],
                           run[:2]+[segment(4,'うん')]+run[3:]):
            self.assertEqual(live._japanese_segments(utterances),utterances)

    def test_gpu_helper_round_trip_keeps_word_confidence(self):
        import json
        part=Obj(start=0,end=2,text='駅です',no_speech_prob=.01,avg_logprob=-.21,compression_ratio=1.,
                 words=[Obj(start=.1,end=.35,word='駅',probability=np.float32(.94)),
                        Obj(start=.35,end=.81,word='で',probability=float('nan')),
                        Obj(start=.81,end=1.2,word='す')])
        packet=json.dumps(dict(segments=[live._assist_segment(part)],
                          info=dict(duration_after_vad=2.,language='ja')),allow_nan=False)
        helper=live.GpuHelper(Path('.'),'duo')
        helper._exchange=Mock(return_value=json.loads(packet))
        parts,info=helper.transcribe(np.zeros(2*live.RATE,'f'),language='ja')
        self.assertEqual(info.language,'ja')
        self.assertAlmostEqual(parts[0].words[0].probability,.94,places=5)
        self.assertFalse(any(hasattr(w,'probability') for w in parts[0].words[1:]))

    def test_repeated_short_replies_and_weak_monotone_are_distinct(self):
        def chain(text):
            return [Obj(start=k*.46,end=(k+1)*.46,text=text,avg_logprob=-.54) for k in range(7)]
        self.assertFalse(live._japanese_segments(chain('あ')))
        for answer in ('ええ','ん？','うん','ね','はい'):
            entries=chain(answer)
            self.assertEqual(live._japanese_segments(entries),entries)

    def test_overlong_low_confidence_token_outside_full_input_only(self):
        w=Obj(start=0.,end=.68,word='おつかれさまでした。',probability=.2)
        item=Obj(words=[w],no_speech_prob=0.,avg_logprob=-.61)
        self.assertTrue(live._implausible_retry_token(item,.4))
        self.assertFalse(live._implausible_retry_token(item,.7))
        self.assertFalse(list(live.retry_rows([item],[(0,6400)],np.zeros(6400,'f'),0,0,.4,'ja')))
        w.probability=.93
        self.assertFalse(live._implausible_retry_token(item,.4))
        w.probability=.2;w.word='いいえ'
        self.assertFalse(live._implausible_retry_token(item,.22))

class ExtraSpeech(unittest.TestCase):
    def test_voice_activation_extends_only_the_missed_island(self):
        samples=np.zeros(12*live.RATE,'f')
        rows=[[45.,46.,'雨なのに'],[47.4,48.,'もう行く？']]
        initial=[(live.RATE,round(1.30*live.RATE)),(4*live.RATE,5*live.RATE)]
        trial=[(None,46.22,47.22),(None,47.0,47.7),(None,49.3,49.9),(None,51.,51.18)]
        with patch.object(live,'anime_quiet_replies',return_value=trial):
            extra=live.japanese_gaps(samples,45.,45.,57.,rows,initial)
        self.assertEqual(extra,[(live.RATE,round(2.40*live.RATE)),initial[1]])
        self.assertEqual(len(list(live.dialogue_windows(extra))),1)
        self.assertEqual(initial[0][1],round(1.30*live.RATE))

    def test_terminal_music_does_not_add_a_voice_candidate(self):
        signal=np.zeros(8*live.RATE,'f')
        with patch('faster_whisper.vad.get_vad_model') as detector:
            self.assertEqual(live.japanese_gaps(signal,0,0,8,[],[]),[])
            detector.assert_not_called()

    def test_low_confidence_repeated_syllables_are_distinct_from_speech(self):
        weak=[Obj(avg_logprob=-.81)]
        self.assertTrue(live.anime_mimic('ぐにゃぐにゃ…',weak,4.))
        for phrase in ('ぐにゃぐにゃ？','ぐにゃぐにゃになった','うんうん','どうしたの？'):
            self.assertFalse(live.anime_mimic(phrase,weak,4.))
