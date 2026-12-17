"""Japanese semantic review and adversarial model responses. No downloads."""
from pathlib import Path
from unittest.mock import Mock, patch
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import contextual as c


class SemanticReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t=c.Translator(Path('models'),2)
    @classmethod
    def tearDownClass(cls):
        cls.t.close()

    def review(self,src,old,proposal,*votes,before='',after='',gap=.2,mt='hy',terms='',target='zh',stop=lambda:False,prefer=False):
        self.t.mt=mt
        left=[[-2-gap,-gap,before,'绝不发送左侧初译']] if before else []
        right=[[2+gap,4+gap,after,'绝不发送右侧初译']] if after else []
        def reply(body,ids,mode,cancel):
            if cancel():raise c.Jumped()
            result=next(answers)
            if isinstance(result,BaseException):raise result
            return result if isinstance(result,dict) else {'1':result}
        answers=iter((proposal,*votes))
        self.t._editor_call=Mock(side_effect=reply)
        row=[0,2,src,old]
        values,self.status=(self.t.prefer_review if prefer else self.t.semantic_review)([row],'ja',left,right,terms,target,stop)
        self.assertEqual(row,[0,2,src,old])
        self.assertEqual(len(values),1)
        return values[0]

    def test_second_translation_does_not_read_drafts_or_labels(self):
        for mt in ('sakura','hy'):
            old='是弟弟帮我做的。'
            self.assertEqual(self.review('弟がやってくれたの。',old,old,before='誰がやった？',
                        after='いい弟だね。',mt=mt),old)
            prompt=self.t._editor_call.call_args.args[0]['messages']
            self.assertIn('誰がやった？',str(prompt))
            self.assertIn('いい弟だね。',str(prompt))
            self.assertIn('弟がやってくれたの。',str(prompt))
            self.assertNotIn(old,str(prompt))
            self.assertNotIn('绝不发送',str(prompt))
            self.assertEqual(prompt[0]['role'],'system' if mt=='sakura' else 'user')
            self.assertEqual(self.t.semantic_stats['requests'],1)
        self.review('僕は用事がある。','我有事。','我有事。',before='内緒です。',after='了解。',gap=8)
        args=str(self.t._editor_call.call_args)
        self.assertNotIn('内緒',args)
        self.assertNotIn('了解',args)

    def test_sakura_material_disagreement_requires_two_orders(self):
        src='そちらで待つって言ってた。'
        a,b='他在那儿等着。','他说在那儿等着。'
        self.assertEqual(self.review(src,a,b,'2','1',mt='sakura'),b)
        self.assertEqual(self.t.semantic_stats['confirmed'],1)
        first,second=self.t._editor_call.call_args_list[1:]
        self.assertIn('甲「'+a+'」 乙「'+b+'」',str(first.args[0]))
        self.assertIn('甲「'+b+'」 乙「'+a+'」',str(second.args[0]))
        for x,y in (('1','1'),('2','0'),('0','2'),('2','2')):
            self.assertEqual(self.review(src,a,b,x,y,mt='sakura'),a)
            self.assertEqual(self.t.semantic_stats['accepted'],0)
        self.assertEqual(self.review(src,a,b,'2','9',mt='sakura'),a)
        self.assertEqual(self.status,'fallback')

    def test_symmetric_roles_under_forced_favorable_votes(self):
        for src,good,bad in [
            ('兄に自転車を直してもらった。','我请哥哥修了自行车。','哥哥请我修了自行车。'),
            ('母に弁当を作ってもらった。','我拜托妈妈做了便当。','妈妈拜托我做了便当。'),
            ('母に昼ご飯を作ってもらったあと、妹から洗濯を頼まれた。','妈妈给我做了午饭，随后妹妹托我洗衣服。','我给妈妈做了午饭，随后妹妹托我洗衣服。'),
            ('兄に荷物を運んでもらい、妻からは買い物を頼まれた。','哥哥帮我搬东西，妻子托我买菜。','我帮哥哥搬东西，妻子托我买菜。'),
            ('父に頼まれて、僕が払った。','我给爸爸付了钱。','爸爸给我付了钱。'),
            ('兄に写真を見てもらった。','我给哥哥看了照片。','哥哥给我看了照片。'),
            ('先生に作文を読んでもらった。','我给老师看了作文。','老师给我看了作文。'),
            ('妹に曲を聴いてもらった。','我给妹妹听了歌。','妹妹给我听了歌。'),
            ('「早く帰って」って母に言われた。','妈妈跟我说“早点回家”。','我跟妈妈说“早点回家”。')]:
            self.assertEqual(self.review(src,good,bad,'2','1',mt='sakura'),good,src)
            self.assertEqual(self.t.semantic_stats['accepted'],0)

    def test_independent_support_and_modality(self):
        for src,old,better in [
            ('駅まで送ってくれって、母に頼まれた。','我拜托妈妈送到车站。','妈妈拜托我送到车站。'),
            ('先生が本を運んでくれたんだ。','我帮老师搬了书。','老师帮我搬了书。'),
            ('この箱は動かさなくてもいい。','不许挪这个箱子。','不用挪这个箱子。'),
            ('あの箱を動かさないでください。','不用挪那个箱子。','请别挪那个箱子。')]:
            self.assertEqual(self.review(src,old,better),better)
            self.assertEqual(self.t.semantic_stats['supported']+self.t.semantic_stats['local'],1)
            self.assertEqual(self.review(src,better,old,'2','1',mt='sakura'),better)
        self.assertEqual(self.review('母が手伝ってくれた。','我幫媽媽做飯。','妈妈帮我做饭。',target='zh-Hant'),'媽媽幫我做飯。')

    def test_no_hallucination_even_if_both_votes_are_positive(self):
        for src,old,bad in [
            ('誰にも話さないでください。','不用告诉别人。','别告诉别人，快跑。'),
            ('急がなくてもいいから、電話を切って。','不要着急，挂电话吧。','不用着急，打电话吧。'),
            ('兄に頼まれて翔太を待った。','我请哥哥等翔太。','哥哥请我等大勇。'),
            ('この車、兄が買った。','这车是哥哥买的。','哥哥说这车是卖的。'),
            ('妹がやるって。','妹妹来做。','妹妹说要去医院做。'),
            ('いつ届くって？','他说什么时候到？','她说什么时候到？'),
            ('会議は9時からだって。','会议9点开始。','说会议8点开始。'),
            ('誰がやったの？','谁干的？','感谢观看。'),
            ('こちらに来て。','来这边。','来吧、来吧、来吧、来吧、来吧。'),
            ('この本を読んだ？','看过这本书吗？','我说看过这本书了吗？因此要还。')]:
            self.assertEqual(self.review(src,old,bad,'2','1',mt='sakura'),old,src)

    def test_glossary_raw_and_uneventful_turns(self):
        for src,old,term in [('田中さんはどう？','田中怎么样？','田中=田中'),
                             ('田中さんはどう？','田中怎么样？','possibly malformed'),
                             ('元気ですか？',c.RAW+'元気ですか？',''),('うん。','嗯。',''),
                             ('おやすみなさい。','晚安。','')]:
            self.assertEqual(self.review(src,old,'错误',terms=term),old)
            self.t._editor_call.assert_not_called()
        self.assertEqual(self.review('明日は休みだ。','明天休息。','明天休息。',terms='新宿=新宿'), '明天休息。')
        self.assertNotIn('新宿',str(self.t._editor_call.call_args))

    def test_timeout_and_broken_output_do_not_commit(self):
        src,old='明日、行けるって。','明天能去。'
        for answer in [TimeoutError(),{}, {'1':'答复','2':'越界'}, {'1':False},'']:
            self.assertEqual(self.review(src,old,answer),old)
            self.assertEqual(self.status,'fallback')
        with patch.object(c.time,'monotonic',side_effect=[0.,1.,54.,56.]):
            self.assertEqual(self.review(src,old,'说明天能去。','2','1',mt='sakura'),old)
            self.assertEqual(self.status,'fallback')

    def test_cancel_even_after_server_reply(self):
        def cancel():
            return bool(self.t._editor_call.call_count>=2)
        with self.assertRaises(c.Jumped):
            self.review('そちらで待つって言ってた。','他在那儿等着。','他说在那儿等着。','2','1',stop=cancel,mt='sakura')

    def test_hy_requires_positive_evidence_not_a_preferred_slot(self):
        old='他在那儿等着。'
        self.assertEqual(self.review('そちらで待つって言ってた。',old,'他说在那儿等着。','2','1'),old)
        self.assertEqual(self.t.semantic_stats['requests'],1)
        self.assertEqual(self.t.semantic_stats['compared'],0)

    def test_directional_repairs_preserve_anchored_phrases(self):
        for src,old,candidate,want in [
            ('雨が降ってきたから、妹に貸してもらったの。','刚才下雨了，我就把伞借给我妹了。','下雨了，所以跟妹妹借了伞啦。','刚才下雨了，我就向我妹借了伞。'),
            ('兄に車を借りたよ。','我把车借给哥哥了。','我从哥哥那儿借了车。','我向哥哥借了车。'),
            ('姉に本を貸したよ。','我跟姐姐借了书。','我把书借给姐姐了。','我把书借给姐姐了。'),
            ('田中さんが、佐藤さんから折り返し電話がほしいって。','田中说他会给佐藤回电话。','田中说，想让佐藤回电。','田中说，希望佐藤回电话。'),
            ('青木さんが車を直してくれた。','我帮青木修了车。','青木替我修了车。','青木替我修了车。')]:
            self.assertEqual(self.review(src,old,candidate),want,src)
            self.assertEqual(self.review(src,want,old),want,src)

    def test_obligation_and_scope_require_two_independent_signals(self):
        for src,old,candidate,want in [
            ('そろそろ帰らなきゃ。','我不用回去了。','我得回去了。','我得回去了。'),
            ('今日はちょっと、娘を迎えに行かないと。','今天正好不用去接女儿。','今天得去接一下女儿。','今天得去接女儿。'),
            ('全員が出なきゃいけないわけじゃないよ。','咱们科的人都不用参加。','不是所有人都必须来啊。','咱们科的人不一定都要参加。')]:
            self.assertEqual(self.review(src,old,candidate),want)
            self.assertEqual(self.review(src,want,old),want)

    def test_span_must_not_copy_new_facts_or_drop_conditions(self):
        self.assertEqual(self.review('行かないと。','不用去。','必须去。',after='言ってたよね？'),'不用去。')
        for src,old,candidate in [
            ('行く必要なんてないと。','不用去。','必须去。'),
            ('母が昼ご飯をおごってくれた。','妈妈请我吃了午饭。','我请妈妈吃了午饭。'),
            ('父が私を呼んでくれた。','爸爸叫我过来。','我叫爸爸过来。'),
            ('母が私に料理してくれて助かったと言った。','我帮妈妈做饭，她说帮大忙了。','妈妈帮我做饭，她说帮大忙了。'),
            ('兄に自転車を貸してもらった。','我向哥哥借了自行车。','我把自行车借给哥哥了。'),
            ('姉に絵本を借りた。','我把绘本借给姐姐了。','我向姐姐借了相机。'),
            ('帰らないと危ないよ。','我不用回去了。','我得回去了。'),
            ('今日行かないと？','今天不用去？','今天得去。'),
            ('妹が兄に車を貸した。','妹妹把车借给哥哥了。','我向哥哥借了车。'),
            ('山田さんが佐藤さんから連絡がほしいって。','山田说他会跟佐藤联系。','山田说，希望铃木联系。')]:
            self.assertEqual(self.review(src,old,candidate),old,src)

    def test_independent_roles_across_paraphrases(self):
        for src,old,candidate in [
            ('うん、荷造りは兄に手伝ってもらったよ。','嗯，打包的时候我帮了我哥。','嗯，打包是让哥哥帮忙的啦。'),
            ('私が代わりに図書館に返してこようか？','要不你替我去趟图书馆，把书还了吧？','要我替你去图书馆还这本书吗？'),
            ('うん、六時には家を出ないと。','嗯，六点之前不用出门。','嗯，得六点前出门才行啊。')]:
            self.assertEqual(self.review(src,old,candidate),candidate)
            self.assertEqual(self.review(src,candidate,old),candidate)
            self.assertEqual(self.t.semantic_stats['requests'],1)

    def test_paraphrases_cannot_change_specifics(self):
        for src,old,candidate in [
            ('荷造りは兄に手伝ってもらったよ。','打包的时候我帮了我哥。','打包是让姐姐帮忙的。'),
            ('兄が手伝ってくれたって言ったの？','打包的时候我帮了我哥？','打包是让哥哥帮忙的？'),
            ('私が代わりに図書館に返してこようか？','你替我去图书馆还书吧？','我替你去图书馆买书吗？'),
            ('六時には家を出ないと。','六点之前不用出门。','得七点前出门才行。'),
            ('急がないと遅れるよ。','你不用着急。','你得着急才行。')]:
            self.assertEqual(self.review(src,old,candidate),old,src)

    def test_prefer_extra_coverage_is_opt_in(self):
        src='ううん、弟に頼んで、友達を二人呼んでもらったんだ。'
        old,proposal='没，我弟托我叫了两个朋友来帮忙。','没啊，我让弟弟帮忙叫了两个朋友来。'
        self.assertEqual(self.review(src,old,proposal),old)
        body=self.t._editor_call.call_args.args[0]
        self.assertEqual(self.review(src,old,proposal,prefer=True),proposal)
        self.assertEqual(body,self.t._editor_call.call_args.args[0])
        self.assertEqual(self.t.semantic_stats['requests'],1)
        self.assertEqual(self.t.semantic_stats['accepted'],1)

    def test_prefer_still_protects_names_dates_and_unsupported_text(self):
        for src,old,attempt in [
            ('来週の月曜までに返してくれればいいよ。','最晚下周一还给我就行。','下周周一之前还给我就行啦。'),
            ('兄がやってくれた。','哥哥帮我做的。','姐姐帮我做的。'),
            ('姉が車で送ってくれるって。','我姐说她开车送我去。','姐姐会开车送我呢。'),
            ('兄に頼んで動画を見てもらった。','我拜托哥哥看了视频。','感谢观看。'),
            ('母が昼ご飯をおごってくれた。','妈妈请我吃了午饭。','我请妈妈吃了午饭。'),
            ('田中さんが手伝ってくれた。','田中帮了我。','是我帮了张三。')]:
            self.assertEqual(self.review(src,old,attempt,prefer=True),old)

    def test_compact_prompt_distinguishes_scene_breaks(self):
        rows=[[0,1,'明日も来る？','明天还来吗？'],[1,2,'用事があるよ。','有事。'],[16,17,'切符を買った。','买票了。']]
        self.t._editor_call=Mock(return_value={str(i+1):r[3] for i,r in enumerate(rows)})
        self.t.semantic_review(rows,'ja',[],[],'','zh',lambda:False)
        prompt=str(self.t._editor_call.call_args.args[0]['messages'])
        for row in rows:self.assertEqual(prompt.count(row[2]),1)
        self.assertIn('3 新场景',prompt)

    def test_row_map_and_limits(self):
        rows=[[0,1,'うん。','嗯。'],[1,2,'今日は忙しいよ。','今天很忙。'],
              [2,3,'おやすみなさい。','晚安。'],[3,4,'今は無理だ。','现在不行。']]
        self.t._editor_call=Mock(return_value={'2':'今天很忙。','4':'现在不行。'})
        self.assertEqual(self.t.semantic_review(rows,'ja',[],[],'','zh',lambda:False),
                         ([r[3] for r in rows],'reviewed'))
        self.assertEqual(self.t._editor_call.call_args.args[1],['2','4'])
        self.assertEqual(self.t.semantic_review(rows*2,'ja',[],[],'','zh',lambda:False)[1],'unsupported')

if __name__=='__main__':unittest.main()
