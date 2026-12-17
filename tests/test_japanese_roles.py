"""Streaming Japanese review. No model downloads."""
import sys, unittest
from pathlib import Path
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import contextual as mt

class Roles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t=mt.Translator(Path('models'),2)

    @classmethod
    def tearDownClass(cls):cls.t.close()

    def run_cue(self,src,text,proposal='=',prev='',after='',gap=.1,terms='',target='zh',mtname='hy'):
        self.t.mt=mtname
        self.t._editor_call=Mock(side_effect=proposal if isinstance(proposal,Exception) else None,return_value={'1':proposal})
        before=[[-gap-1,-gap,prev,'Never copy the previous guess']] if prev else []
        following=[[1+gap,2+gap,after,'']] if after else []
        rows=[[0,1,src,text]]
        result,self.status=self.t.proofread(rows,'ja',before,following,terms,target,lambda:False)
        self.assertEqual(rows[0][-1],text)
        return result[0]

    def test_unchanged_dialogue_uses_no_model(self):
        for model in ('hy','sakura'):
            self.assertEqual(self.run_cue('まだです。','还没。',mtname=model),'还没。')
            self.t._editor_call.assert_not_called()

    def test_translated_subject_goes_back_to_original(self):
        for src,line,want in [('僕が払うよ。','你来付钱。','我来付钱。'),
                               ('あなたが先に行く。','我先去。','你先去。'),
                               ('私は明日行く。','你明天去。','我明天去。')]:
            self.assertEqual(self.run_cue(src,line),want)
            self.t._editor_call.assert_not_called()

    def test_multiple_participants_and_subclauses_are_not_swapped(self):
        for src,line in [('私は後でいいから、君が先に食べて。','你先吃吧，晚点也行。'),
            ('君が送った写真を見たよ。','我已经看过照片了。'),
            ('私が帰るまで待ちなさい。','你先等着。'),('私が行きましょうか？','你要我去吗？'),
            ('君が来る前に知らせるよ。','我会提前通知的。'),
            ('私が行くかどうか決めて。','你来做决定。')]:
            self.assertEqual(self.run_cue(src,line,'我要你去吗？'),line)
            self.t._editor_call.assert_not_called()

    def test_recipient_is_not_actor(self):
        for proposal in ['我把信交给你。','他把信交给你。','给你看信。']:
            self.assertEqual(self.run_cue('私に手紙を渡して。','让我把信交给你。',proposal),'让我把信交给你。')
        self.assertEqual(self.run_cue('私に手紙を渡して。','让我把信交给你。','把信交给我。'),'把信交给我。')
        self.assertEqual(self.run_cue('私に送らせてください。','请让我送你。'),'请让我送你。')
        self.t._editor_call.assert_not_called()

    def test_relayed_request_direct_quote_does_not_assign_gender(self):
        self.assertEqual(self.run_cue('私にも貸してって。','叫我也借给她。',prev='お父さんは何て言った？'),'叫我也借给她。')
        self.assertEqual(self.run_cue('私にも見せてって。','叫我也给看看。',prev='お父さんは何て言った？'),'说：“也给我看看吧。”')
        self.assertEqual(self.run_cue('私にも渡してって。','叫我也交过去。',prev='森田さんは何て言った？',target='zh-Hant'),'說：“也交給我吧。”')
        self.assertEqual(self.run_cue('私に渡してって。','森田要我把200元交给他。',prev='森田さんは何て言った？'),'森田要我把200元交给他。')

    def test_quoted_speaker_and_addressee_are_distinct(self):
        for prev in ['花子ちゃんに何て言った？','佐藤くんに何て言った？','高橋さんに何て言った？']:
            line='我说我会去。'
            self.assertEqual(self.run_cue('私が行くって。',line,prev=prev),line)
            self.t._editor_call.assert_not_called()
        self.assertEqual(self.run_cue('私が明日行くって。','我说明天我会去。','中村说：“我明天去。”',prev='森田さんは何て言った？'),'我说明天我会去。')

    def test_asr_only_context_previous_draft_does_not_leak(self):
        self.assertEqual(self.run_cue('お子さんが休んだそうです。','听说你孩子请假了。',prev='山田さんはどこ？'),'听说孩子请假了。')
        self.assertEqual(self.run_cue('お子さんが休んだそうです。','听说你孩子请假了。',prev='山田さんはどこ？',gap=12),'听说你孩子请假了。')
        self.assertEqual(self.run_cue('お子さんが来るそうですよ。','听说你孩子要来。',prev='山田さん、ご予定はありますか？'),'听说你孩子要来。')

    def test_quote_command_may_not_reverse_prohibition(self):
        self.assertEqual(self.run_cue('俺から話すなって。','让我自己讲。'),'让我别讲。')
        for src,yes,no in [('行かないで。','你去。','你别去。'),('ここに入るな！','进来吧。','别进来！'),
                           ('話さないで。','说吧。','别说。'),('帰るなよ。','回去吧。','别回去。')]:
            self.assertEqual(self.run_cue(src,yes,no),no)
            self.t._editor_call.assert_called_once()

    def test_prohibition_added_scene_double_negative(self):
        for proposal in ['不必取消预订。','不要不取消预订。','别取消预订，记得带护照。','不要取消预订啊要带护照。','不要去东京。','感谢观看。','别把预订改成明天。']:
            self.assertEqual(self.run_cue('予約をキャンセルしないで。','取消预订。',proposal),'取消预订。')
        self.assertEqual(self.run_cue('誰にも話さないで。','告诉别人。','别告诉别人。'),'别告诉别人。')

    def test_real_obligation_and_other_false_positives(self):
        for src,line in [('行かなくちゃいけない。','必须去。'),('行かなければいけない。','今天必须去。'),('行かねばならない。','得去。'),('遅くなってごめん。','抱歉迟到了。'),
                        ('よくなってきたよ。','好些了。'),('今日は寒くなって。','今天降温了。'),('春になって暖かくなって。','春天暖和了。'),
                        ('忘れないで。','记得哦。'),('心配しないで。','放心吧。'),('遅れないでください。','请准时。')]:
            self.assertEqual(self.run_cue(src,line,'别'+line),line)
            self.t._editor_call.assert_not_called()

    def test_question_punctuation_costs_no_call(self):
        self.assertEqual(self.run_cue('帰る？','回家。'),'回家？')
        self.t._editor_call.assert_not_called()
        self.assertEqual(self.run_cue('これ、僕のじゃない？','这不是我的吧？'),'这不是我的吗？')

    def test_user_lexicon_and_raw_preserved(self):
        self.assertEqual(self.run_cue('僕が払うよ。','你来付钱。',terms='  僕 = 你  '),'你来付钱。')
        self.assertEqual(self.run_cue('行くな。',mt.RAW+'行くな。'),mt.RAW+'行くな。')
        self.assertEqual(self.status,'fallback')

    def test_focus_uses_only_suspect_ids_and_neighbors(self):
        rows=[[0,1,'もうできたよ。','已经做好了。'],[1,2,'入るな！','进去吧。'],[2,3,'危ないよ。','很危险。']]
        self.t._editor_call=Mock(return_value={'2':'别进去。'})
        result,status=self.t.proofread(rows,'ja',[],[],'','zh',lambda:False)
        self.assertEqual((result,status),(['已经做好了。','别进去。','很危险。'],'reviewed'))
        body,ids,_,_=self.t._editor_call.call_args.args
        self.assertEqual(ids,['2'])
        self.assertIn('危ないよ',str(body))
        self.assertIn('もうできたよ',str(body))
        self.assertNotIn('已经做好了',str(body))

    def test_separate_beneficiary_and_helper(self):
        for jp,zh in [
                ('父に買った時計を、兄に直してもらった。','我给爸爸买的表是哥哥修好的。'),
                ('田中さんに買ったプレゼントを、佐藤さんに包んでもらった。','我给田中买的礼物是佐藤包好的。'),
                ('母に送る写真を友達に撮ってもらった。','我给妈妈寄的照片是朋友拍的。')]:
            self.assertEqual(self.run_cue(jp,zh),zh)
            self.t._editor_call.assert_not_called()

    def test_nested_causative_must_not_split_kin_name(self):
        for jp,zh,bad in [
                ('お母さんに勉強させられた。','我让妈妈逼着学习了。','妈让我妈逼着学习了。'),
                ('部長に残業させられた。','我让部长逼着加班了。','部长让我逼着加班了。'),
                ('兄に宿題をさせられた。','我让哥哥逼着写作业了。','哥让我哥逼着写作业了。')]:
            self.assertEqual(self.run_cue(jp,zh,bad),zh)
            self.t._editor_call.assert_not_called()
            self.assertFalse(mt._focused_valid(mt._Dialogue([(0,1,jp,zh)],0),zh,bad,''))
        self.assertEqual(self.run_cue('お母さんに勉強させられた。','我让妈妈学习了。'),'妈妈让我学习了。')

    def test_two_predicates_ignore_reversed_retranslation(self):
        jp='田中さんに先に帰ってもらって、部長に残業させられた。'
        zh='我让田中先走，却被部长逼着加班。'
        bad='田中让我先走，却被部长逼着加班。'
        self.assertEqual(self.run_cue(jp,zh,bad),zh)
        self.t._editor_call.assert_not_called()
        self.assertFalse(mt._focused_valid(mt._Dialogue([(0,1,jp,zh)],0),zh,bad,''))

    def test_cannot_ignore_preserves_obligation(self):
        for jp,zh,bad in [
                ('見て見ぬふりをするわけにはいかない。','这事我得管。','这事我不能管。'),
                ('無視するわけにもいかない。','我们必须管。','我们不能管。')]:
            self.assertEqual(self.run_cue(jp,zh,bad),zh)
            self.t._editor_call.assert_not_called()
            self.assertFalse(mt._focused_valid(mt._Dialogue([(0,1,jp,zh)],0),zh,bad,''))

    def test_requested_travel_has_one_recipient(self):
        self.assertEqual(self.run_cue('山田さんに、書類を取りに行ってくれって頼まれた。','我拜托山田去拿文件。'),'山田拜托我去拿文件。')
        self.assertEqual(self.run_cue('花子に頼んで、鍵を届けてもらった。','花子请我送了钥匙。'),'我请花子送了钥匙。')
        self.assertEqual(self.run_cue('花子に頼んで、鍵を届けてもらった。','我请花子送了钥匙。'),'我请花子送了钥匙。')
        self.t._editor_call.assert_not_called()

    def test_negation_targets_the_report(self):
        for jp,zh in [('参加するとは言ってない。','他说他不会参加。'),
                      ('明日までに払わなくてもいい。','明天前不能付钱。'),
                      ('まだ故障だとは判断していない。','已经确定没有故障。')]:
            self.assertEqual(self.run_cue(jp,zh),zh)
            self.t._editor_call.assert_called_once()
        for jp,zh in [('参加しないとは言ってない。','没说不参加。'),
                      ('明日までに払わなくてもいい。','不用明天前就付钱。')]:
            self.assertEqual(self.run_cue(jp,zh),zh)
            self.t._editor_call.assert_not_called()

    def test_agency_cues_do_not_invent_a_replacement(self):
        for jp,zh in [('先生に廊下で立たされた。','我让老师站在走廊里。'),
                ('私からまだ連絡していない。','他还没跟我联系。'),
                ('会議で発表させてもらった。','我让别人去会上发言了。')]:
            self.assertEqual(self.run_cue(jp,zh),zh)
            self.t._editor_call.assert_called_once()

    def test_timeout_and_seek(self):
        self.t.cuda_active=True
        try:
            self.assertEqual(self.run_cue('行くな！','去。',TimeoutError()),'去。')
            self.assertEqual(self.status,'fallback')
            self.assertTrue(self.t.cuda_active)
            with self.assertRaises(mt.Jumped):self.run_cue('行くな！','去。',mt.Jumped())
        finally:self.t.cuda_active=False

if __name__=='__main__':unittest.main()
