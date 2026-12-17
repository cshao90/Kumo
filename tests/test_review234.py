"""Simulate independent Japanese retranslation. No model download."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import contextual as c

class Review234(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t=c.Translator(Path('models'),2)
    @classmethod
    def tearDownClass(cls):
        cls.t.close()

    def review(self,src,old,proposal,previous=()):
        self.t._editor_call=Mock(return_value={'1':proposal})
        out,state=self.t.prefer_review([[0,2,src,old]],'ja',list(previous),[],'','zh',lambda:False)
        self.assertEqual(state,'reviewed')
        return out[0]

    def test_one_corrected_detail_cannot_license_a_second_change(self):
        for src,draft,bad in [
            ('もう帰らなきゃ。','我必须回家了。','我不想回家了。'),
            ('右に曲がって君を迎えに行く。','我向左转去接你。','你向右转来接我。'),
            ('帰る前にドアを開けて。','回家之后打开门。','回家之前关上门。'),
            ('雨が降るかもしれない。','肯定会下雨。','也许不会下雨。'),
            ('私が車を運転する。','你来开车。','我不开车。'),
            ('右手を上げて。','举起左手。','别举起右手。'),
            ('田中から本を借りた。','我把书借给了田中。','我没向田中借书。'),
            ('田中から本を借りた。','我把书借给了田中。','我向田中借了漫画书。'),
            ('駅まで送ってくれた。','他送我去了车站。','他送我去了车站，还帮我买了票。'),
            ('ここで待ってもいいです。','你不能在这里等我。','我可以在这里等你。'),
            ('右に曲がると駅が見える。','向左转就能看到车站。','向右转就能看到车站和公园。'),
            ('私が車を運転する。','你来开车。','我开车送你。'),
            ('田中君が明日行く。','明天田中和我去。','明天田中和你去。')]:
            with self.subTest(src=src,bad=bad):self.assertEqual(self.review(src,draft,bad),draft)

    def test_directions_both_ways(self):
        for src,bad,good in [
            ('家まで送ってくれた。','我送他回家了。','他送我回家。'),
            ('教えてもらった。','我已经告诉他了。','他告诉了我。'),
            ('ここで待ってもいいです。','你不能在这里等我。','你可以在这里等我。'),
            ('右手を上げて。','举起左手。','举起右手。'),
            ('私が車を運転する。','你来开车。','我来开车。'),
            ('田中から本を借りた。','我把书借给了田中。','我向田中借了书。')]:
            with self.subTest(src=src):
                self.assertEqual(self.review(src,good,bad),good)
                self.assertEqual(self.review(src,bad,good),good)

    def test_reporting_question_can_skip_a_backchannel_only(self):
        q='田中さんは何て言ってた？'
        for middle,gap,anchor in [('えっと。',0,q),('もう帰った？',0,''),('はい。',6,''),('夕飯を食べた。',0,'')]:
            rows=[[-4-gap,-3-gap,q,'假译名'],[-2,-1,middle,'假译文'],[0,2,'僕が払うって。','说是他来付。']]
            turn=c._Dialogue(rows,2)
            self.assertEqual(turn.anchor,anchor)
            if anchor:
                self.assertTrue(turn.speaker)
                self.review(*rows[-1][2:],rows[-1][3],rows[:-1])
                prompt=str(self.t._editor_call.call_args.args[0]['messages'])
                self.assertIn(q,prompt)
                self.assertNotIn('假译',prompt)
            elif gap:self.assertNotIn(q,turn.left)
    def test_double_negative_with_particles(self):
        for src in ('行けないこともないよ。','行けないことはないんです。','行けなくはありません。','行けないわけじゃないよね。'):
            self.assertFalse(c.missed_negative(src,'倒也能去。'))
            self.assertEqual(self.review(src,'上午的话我倒也能去。','上午的话我也没法去。'),'上午的话我倒也能去。')
        self.assertTrue(c.missed_negative('午前中は行けないよ。','上午我能去。'))

    def test_named_transfers_and_time_bounds(self):
        for src,bad,good in [
            ('早くても夜になるよ。','最晚也要到晚上。','最早也要到晚上。'),
            ('松本さんに頼んだよ。','松本拜托我了。','我拜托松本了。'),
            ('山口さんに聞かれた。','我问了山口。','山口问了我。')]:
            with self.subTest(src=src):
                self.assertEqual(self.review(src,good,bad),good)
                self.assertEqual(self.review(src,bad,good),good)

    def test_contextual_paraphrases_resolve_predicates(self):
        for src,bad,good in [
            ('今日は先生が花をくれたよ。','今天我给老师送了花。','今天老师给了我花。'),
            ('早くても三十分はかかる。','最多需要三十分钟。','至少需要三十分钟。'),
            ('申請する前に、私に見せてください。','申请之前，你先看。','申请之前，先让我看。'),
            ('その声を聞くと笑わずにはいられない。','听到那声音，我忍住了没有笑。','听到那声音，我忍不住笑。'),
            ('一日おきに薬を二錠飲む。','每隔两天吃两片药。','每隔一天吃两片药。')]:
            with self.subTest(src=src):
                self.assertEqual(self.review(src,bad,good),good)
                self.assertEqual(self.review(src,good,bad),good)

    def test_independent_paraphrase_must_keep_objects_and_counts(self):
        for src,old,bad in [
            ('今日は先生が花をくれたよ。','今天我给老师送了花。','今天老师给了我票。'),
            ('早くても三十分はかかる。','最多需要三十分钟。','至少需要四十分钟。'),
            ('申請する前に、私に見せてください。','申请之前，你先看。','申请之前，先让我看，然后报警。'),
            ('一日おきに薬を二錠飲む。','每隔两天吃两片药。','每隔一天吃三片药。'),
            ('一日おきに薬を二錠飲む。','每隔两天吃两片药。','每隔一天不吃两片药。')]:
            with self.subTest(src=src,bad=bad):self.assertEqual(self.review(src,old,bad),old)

    def test_generated_credits_require_evidence(self):
        for phrase in ('我回来了，字幕由小林提供。','本片字幕由小林制作。','字幕組出品','未經授權禁止轉載'):
            self.assertTrue(c.unsupported_outro('zh','ja','ただいま。',phrase))
            self.assertFalse(c.unsupported_outro('zh','ja','字幕の担当は小林です。無断転載禁止。',phrase))
        self.assertFalse(c.unsupported_outro('zh','ja','今帰った。','我回来了。'))

if __name__=='__main__':unittest.main()
