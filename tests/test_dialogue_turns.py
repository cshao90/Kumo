"""Counterexamples from the second pass, using alternative wording and scenes."""
import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import contextual as c

class Direction(unittest.TestCase):
    def check(self,src,draft,want=None,before=''):
        rows=[[-2,-.1,before,''],[0,1,src,draft]]
        turn=c._Dialogue(rows,1)
        got=c._context_patch(turn,draft)
        self.assertEqual(got,want or draft,src)
        if got!=draft:self.assertFalse(turn.issues(got),src)

    def test_favors(self):
        self.check('手伝ってくれる？','我能帮你吗？','能帮我吗？')
        self.check('運んでくれますか？','我能帮你搬东西吗？','能帮我搬东西吗？')
        self.check('次の当番、代わってもらえる？','下次我可以代替你值班吗？','下次能替我值班吗？')
        self.check('この資料、調べていただけますか？','我可以帮您查这份资料吗？','能帮我查这份资料吗？')

    def test_offers(self):
        self.check('手伝おうか？','你能帮我吗？','要我帮你吗？')
        self.check('荷物、持ちましょうか？','能帮我拿一下行李吗？','要我帮你拿一下行李吗？')

    def test_resist_reversal(self):
        for src,line in [('手伝わせてくれる？','我可以帮你一下吗？'),
                ('荷物を運ばせてもらえる？','我能帮你搬行李吗？'),
                ('ちょっと手伝ってもらいましょうか？','能帮我一下吗？'),
                ('道を案内してもらおうか？','你能帮我带路吗？'),
                ('弟を手伝ってくれる？','我可以帮你弟弟吗？'),
                ('一緒に調べましょうか？','你能帮我查一下吗？'),
                ('次は誰が手伝ってくれる？','我可以帮你吗？'),
                ('来てくれると嬉しい。','我可以帮你吗？'),
                ('手伝ってくれる？','能帮我吗？'),
                ('手伝おうか？','要我帮你一下吗？')]:
            self.check(src,line)

    def test_appointment_uses_question(self):
        src='金曜しか空いてないです。'
        draft='我只有周五有空。'
        self.check(src,draft,'只能约到周五。','健診の予約はできた？')
        self.check(src,draft,before='来週の都合は？')
        self.check(src,draft,before='映画のチケット買うけど、いつ空いてる？')
        self.check(src,draft,before='予約の前にいつ会える？')
        self.check(src,draft,before='君はいつなら予約できる？')
        self.check('私は金曜しか空いてないです。',draft,before='健診の予約はできた？')

    def test_hedge_not_a_cheer(self):
        self.check('さあ、昨日はもう開いていたよ。','昨天就开着了。','不清楚，昨天就开着了。','いつ開いたの？')
        self.check('さあ、答えは二人だった！','正确答案是两个人！',before='正解は何人？')
        self.check('さあ、開けてみよう。','来，打开看看吧。',before='誰が開けた？')
        self.check('さあ、既に閉まっていた。','不知道，已经关了。',before='誰が閉めた？')

    def test_racing_sense_needs_original_support(self):
        self.check('追い越したのは僕。','是我追过她。','是我超过她。')
        self.check('昔私を追ってた男が車を追い越した。','以前追过我的男人超过了那辆车。')
        self.check('付き合う前に追いかけた。','交往之前我追过她。')

    def test_multi_clause_roles_must_not_swap(self):
        for jp,zh in [('私が店長に貸した傘を店長が返した。','店长还给我之前借出去的伞。'),
                      ('私が母に教えた料理を妹が習った。','妹妹学会了我教妈妈的那道菜。'),
                      ('君が借りたのは私の車だよ。','我借给你的是我的车。'),
                      ('借りたのは私だが、君に貸したのも私だ。','借的是我，但也是我借给你的。'),
                      ('私が田中さんに返すのは田中さんから借りた車です。','要还给田中的是田中借给我的车。'),
                      ('田中さんに先に帰ってもらって、部長に残業させられた。','我让田中先走，却被部长逼着加班。'),
                      ('田中さんが、佐藤さんは田中さんが犯人だと言ったと聞いて怒った。','田中听说佐藤说田中是犯人，很生气。')]:
            self.check(jp,zh)

    def test_indirect_subject_and_receiver(self):
        self.check('昨日、私が美咲に贈った。','昨天是美咲送给我的。','昨天是我送给美咲的。')
        self.check('店長に皿洗いをさせられた。','我让店长洗盘子。','店长让我洗盘子。')
        self.check('先生に英語を教わった。','我教过老师英语。','我跟老师学过英语。')
        self.check('田中さんが、課長は休みだって言ってた。','科长说田中休假。','田中说科长休假。')

    def test_who_does_the_favor(self):
        self.check('荷物を運ぼうか？','你能帮我搬行李吗？','要我帮你搬行李吗？')
        self.check('手伝ってくれない？','我能帮你一下吗？','能帮我一下吗？')
        self.check('手伝ってもらえない？','我能不能帮你一下？','能帮我一下吗？')

    def test_polarity_and_intention(self):
        self.check('私が買うつもりだったが、','最后是我去买的。')
        self.check('今日は何も言ってないのは僕だけ。','只有我一个人说了。','只有我一个人没说。')
        self.check('帰れるわけがないだろ。','有什么不能回去的？','怎么可能回去？')
        self.check('戻るまでは使わないでね。','等我回来再用吧。')

    def test_must_is_not_must_not(self):
        for src,zh in [('決めないわけにはいかない。','必须决定。'),('報告しないわけにはいかない。','必须报告。'),
                    ('私が一度でも出た？','我参加过哪怕一次吗？'),
                    ('早めに申し込んだほうがよくない？','早点报名比较好吧？'),
                    ('無理なわけないでしょ？','有什么不能做到的？'),
                    ('欠席していないのは私だけ。','只有我出席了。'),
                    ('僕のお母さんによろしく。','你替我向我妈妈问好。')]:
            self.check(src,zh)

    def test_case_marker(self):
        self.check('来る前に兄に鞄を持ってもらった。','来之前我帮哥哥拿了包。','来之前哥哥帮我拿了包。')
        self.check('友達に頼まれて、僕が送った。','我让朋友寄的。','朋友让我寄的。')
        self.check('僕が山田君に貸したんだ。','我找山田借的。','我借给山田的。')
        self.check('私が佐藤さんから借りた。','我借给佐藤了。','我向佐藤借了。')
        self.check('私は姉に靴を買ってあげた。','我给姐姐买了鞋。')

    def test_resist_embedded_agent(self):
        for jp,zh in [('田中さんが、佐藤さんは田中さんの案に反対だと言っていたと話した。','田中说，佐藤说田中的方案不行。'),
                      ('私が田中さんに送ったのは田中さんからのメールだ。','发给田中的是田中发给我的邮件。'),
                      ('私が父に送ったのは、父のくれた時計だ。','寄给爸爸的是爸爸送给我的表。')]:self.check(jp,zh)

if __name__=='__main__':unittest.main()
