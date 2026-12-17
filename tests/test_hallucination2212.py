import unittest,sys
from pathlib import Path
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import contextual as mt

class TranslationHallucinations(unittest.TestCase):
    def translate(self,mt_name,src,answers,lang='ja',target='zh'):
        t=object.__new__(mt.Translator)
        t.mt=mt_name
        t.ask=Mock(side_effect=[answer.copy() for answer in answers])
        return t.translate(src,lang,[],'','',target=target)

    def test_outro_and_loop_repair_and_fallback(self):
        wrong=[
            ('ja','zh','雨がやんだね。','雨停了。感谢观看！','雨停了。'),
            ('ja','zh-Hant','今日はここまで。','感謝大家的收看，我們下期見！','今天就到這裡。'),
            ('ja','zh','明日会おう。','别忘了关注我的频道。','明天见。'),
            ('ja','zh','本を読んで。','来吧，来吧！来吧、来吧，来吧。','读书吧。'),
            ('ja','zh','少し休もう。','来吧、来吧、来吧！','休息一下吧。'),
            ('ja','zh','子どもの面倒を見てくれてありがとう。','谢谢观看。','谢谢你照顾孩子。'),
            ('ja','zh','チャンネル登録ありがとうございます。','感谢观看。','谢谢订阅频道。'),
            ('ja','zh','早く食べよう。','请点赞、评论、转发。','快吃吧。'),
            ('en','zh','Turn on the lamp.','感谢收看。','把灯打开。'),
            ('zh','ja','稍后出发。','チャンネル登録と高評価をお願いします。','あとで出発する。')]
        for lang,target,src,bad,good in wrong:
            for name in (('hy','sakura') if lang=='ja' else ('hy',)):
                with self.subTest(name=name,src=src):
                    self.assertEqual(self.translate(name,[src],[{'1':bad}]*3,lang,target),[mt.RAW+src])
                    self.assertEqual(self.translate(name,[src],[{'1':bad},{'1':good}],lang,target),[good])

    def test_ordinary_and_actual_signoffs(self):
        for word in ('关注','点赞','訂閱','分享','見て！','谢谢你','这本杂志需要订阅。'):
            self.assertFalse(mt.is_outro(word))
        for src,dst in [
                ('最後までごらんくださり、ありがとうございます。','感谢大家观看。'),
                ('ご視聴ありがとうございました。','感谢观看。'),
                ('チャンネル登録と高評価をお願いします。','请订阅频道并点赞。'),
                ('「ご視聴ありがとうございました」と書いてある。','上面写着“感谢观看”。'),
                ('みんなに分けてね。','记得和大家分享。'),
                ('来い、来い、来い、来い！','来吧、来吧、来吧、来吧！'),
                ('30分です。','半小时。')]:
            self.assertEqual(self.translate('hy',[src],[{'1':dst}]*2),[dst])
        for text in ['9999999999','1，1，1，1','等一下，等一下！','对，对，对！']:
            self.assertEqual(mt.shorten_loop(text),text)
        self.assertEqual(mt.shorten_loop('啊？来吧、来吧！来吧，来吧。走。'),'啊？来吧、来吧。走。')

    def test_repaired_earlier_cue_creates_echo(self):
        for name in ('hy','sakura'):
            self.assertEqual(self.translate(name,['明日は出発します。','一緒に出かけます。'],
                  [{'1':'かな','2':'明天出发。'},{'1':'明天出发。'},{'2':'一起出发。'}]),['明天出发。','一起出发。'])
            self.assertEqual(self.translate(name,['さあ、来て。','ほら、来て。'],
                  [{'1':'来吧。','2':'来吧。'}]),['来吧。']*2)

    def test_label_swap(self):
        for name in ('hy','sakura'):
            src=['１番です。','2番です。']
            bad={'1':'第2号。','2':'第1号。'}
            self.assertEqual(self.translate(name,src,[bad]*2+[{'1':'第1号。'},{'2':'第2号。'}]),['第1号。','第2号。'])
            self.assertEqual(self.translate(name,src,[bad]*4),[mt.RAW+s for s in src])
            self.assertFalse(mt.label_conflict('1時間','60分钟'))

    def test_ambiguous_watch_and_context(self):
        for lang,src in [('ja','娘を見てくれてありがとう。'),('en','Thanks for watching my kids.')]:
            self.assertTrue(mt.unsupported_outro('zh',lang,src,'感谢观看'))
        self.assertFalse(mt.unsupported_outro('zh','ja','いいねとフォローをお願いします。','请点赞、关注。'))
        for line in ('ご視聴ありがとうございました。また次回お会いしましょう！','感谢各位观众的收看。','谢谢大家观看本期节目。'):
            self.assertTrue(mt.is_outro(line))
        for src,ans in [(['急いで！','早く！'],'快点！'),(['ありがとう。','どうもありがとう。'],'谢谢你。')]:
            self.assertEqual(self.translate('hy',src,[{'1':ans,'2':ans}]),[ans,ans])

    def test_no_unstated_gender_or_action(self):
        self.assertEqual(mt.neutral_details('田中さんが来た。','田中先生来了。','田中さんが来た。','zh'),'田中来了。')
        self.assertEqual(mt.neutral_details('田中さんが来た。','田中先生来了。','彼は田中さんです。','zh'),'田中先生来了。')
        self.assertEqual(mt.neutral_details('遅れるって。','她说会晚点到。','山田さん、来ないの？','zh'),'说会晚点到。')
        self.assertEqual(mt.neutral_details('遅れるって。','她说会晚点到。','彼女はまだ？','zh'),'她说会晚点到。')
        self.assertNotIn('告诉',mt.neutral_details('わざわざありがとう。','谢谢你特地告诉我。','','zh'))
        self.assertNotIn('过来',mt.neutral_details('わざわざありがとう。','谢谢你特意过来。','','zh'))
        self.assertTrue(mt.unsupported_outro('zh','ja','助かりました。','感谢各位看到最后。'))
        self.assertIn('告诉',mt.neutral_details('教えてくれてありがとう。','谢谢你特地告诉我。','','zh'))

    def test_context_disambiguation_requires_evidence(self):
        line='あがっちゃったよ。'
        for ctx in ('舞台に出た。','テンションが上がった。','言葉を忘れた。'):
            self.assertEqual(mt.neutral_details(line,'激动起来了。',ctx,'zh'),'激动起来了。')
        self.assertEqual(mt.neutral_details(line,'激动起来了。','スピーチで頭が真っ白。','zh'),'紧张起来了。')
        ctx='二つ用意した。こっち？逆。そっちか。'
        self.assertEqual(mt.neutral_details('そっちか。','是这颗啊。',ctx,'zh'),'是那个啊。')
        self.assertEqual(mt.neutral_details('こっち？','这颗？','赤いリンゴだよ。','zh'),'这颗？')
        self.assertEqual(mt.neutral_details('逆。','反过来。','本の向きが逆。','zh'),'反过来。')

    def test_reported_speech_correction(self):
        src=['来ないって言ったんじゃないよ。','遅れるって言ったの。']
        out=['我又没说你不来啊。','我说我会晚到的啊。']
        for name in ('hy','sakura'):
            self.assertEqual(self.translate(name,src,[{'1':out[0],'2':out[1]}]),['我又没说不来啊。',out[1]])
        for left,right in [('あなたが来ないって言ったんじゃない。',src[1]),
                           (src[0],'私が遅れるって言ったの。'),(src[0],'今日は休みだ。')]:
            z=out.copy()
            mt.reconcile_corrections([left,right],z)
            self.assertEqual(z,out)
        z=['我没说我不来。','我说我会晚到。']
        mt.reconcile_corrections(src,z)
        self.assertEqual(z[0],'我没说我不来。')
        z=['我沒說他不去。','我說的是我會晚去。']
        mt.reconcile_corrections(['行かないと言ったわけじゃない。','遅れると言ったんだ。'],z)
        self.assertEqual(z[0],'我沒說不去。')

    def test_permission_to_speak_or_enter(self):
        turn='ええ、どうぞ。'
        self.assertEqual(mt.neutral_details(turn,'好的，请进。','質問してもいいですか。','zh'),'好的，请说。')
        self.assertEqual(mt.neutral_details(turn,'好，請進。','相談してもいいでしょうか。','zh-Hant'),'好，請說。')
        for ctx in ('入ってもいいですか。','部屋で相談してもいいでしょうか。','ちょっといいですか。',''):
            self.assertEqual(mt.neutral_details(turn,'请进。',ctx,'zh'),'请进。')
