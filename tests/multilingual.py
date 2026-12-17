import sys,time
from pathlib import Path
sys.path.insert(0,'pkg')
from contextual import Translator
t=Translator(Path('models'),2)
for code,lang,lines,after in [
('en','ja',['横断歩道を渡るときは、','右見て、左見て、また右を見る。'],''),
('ja','zh',['今晚我请客。','你不用付钱。'],''),
('ko','en',['I will call you tomorrow.'],''),
('fr','en',['She went to the bank.'],'She withdrew cash at the ATM.'),
('fr','en',['She went to the bank.'],'She sat down and watched ducks on the river.'),
('zh-Hant','en',['Open the window and let some fresh air in.'],''),
('zh','ja',['横断歩道を渡るときは、','右見て、左見て、また右を見る。'],''),
('original','ja',['ひらがなと漢字。'],'')]:
 r=t.translate(lines,lang,[],'',after,target=code)
 assert len(r)==len(lines) and all(r)
 print(lang,code,r,flush=True)
