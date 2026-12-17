from pathlib import Path
import sys,time
sys.path.insert(0,'pkg')
from contextual import Translator,grammar
t=Translator(Path('models'),2)
def run(lines,lg,after):
    start=time.monotonic()
    output=t.translate(lines,lg,[],'',after)
    print(lines,after,' => ',output,round(time.monotonic()-start,2),flush=True)
    return output
if __name__=='__main__':
    print(grammar(['1']))
    run(['掃除時間になりました。','教室、廊下の窓を開け、','新しい空気を入れましょう。','横断歩道を渡るときは、','右見て、左見て、また右を見る。'],'ja','')
    for fn in ['She took her money out of the ATM.', 'She watched the ducks swim across the river.']:
        run(['She went to the bank.'],'en',fn)
    for fn in ["The waiter is bringing the bill. Don't take out your wallet.","I made the mistake. Don't blame the rest of the team."]:
        run(["It's on me."],'en',fn)
    run(["어제는 정말 미안했어요.", "내일 다시 전화할게요."],'ko','')
