import ctypes, hashlib, os, shutil, subprocess, time
from ctypes import wintypes as w
from pathlib import Path

if os.environ.get('KUMO_WINE_TEST')!='240' or not hasattr(ctypes.WinDLL('ntdll'),'wine_get_version'):
    raise SystemExit('Requires build/wine240.sh and the disposable Kumo test prefix.')

user=ctypes.WinDLL('user32',use_last_error=True)
callback=ctypes.WINFUNCTYPE(w.BOOL,w.HWND,w.LPARAM)
def windows(parent=None):
    result=[]
    @callback
    def add(hwnd,_):
        if not user.IsWindowVisible(hwnd):return 1
        title=ctypes.create_unicode_buffer(300)
        cls=ctypes.create_unicode_buffer(300)
        if parent:
            user.SendMessageW(hwnd,13,300,ctypes.byref(title))
        else:
            user.GetWindowTextW(hwnd,title,300)
        user.GetClassNameW(hwnd,cls,300)
        pid=w.DWORD()
        user.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
        result.append((int(hwnd),pid.value,title.value,cls.value))
        return 1
    if parent:user.EnumChildWindows(parent,add,0)
    else:user.EnumWindows(add,0)
    return result

def wait_for(reader,seconds=25):
    until=time.monotonic()+seconds
    while time.monotonic()<until:
        value=reader()
        if value:return value
        time.sleep(.2)
    raise AssertionError(('timeout',windows()))

def window(title,pid=None):
    return next((h for h,p,t,c in windows() if title in t and (pid is None or p==pid)),0)

def button(h,text):
    return next((b for b,p,t,c in windows(h) if text==t and c.lower().find('button')>=0),0)

def click(h,text):
    b=wait_for(lambda:button(h,text))
    user.SendMessageW(b,0xf5,0,0)

def post_click(h,text):
    b=wait_for(lambda:button(h,text))
    assert user.PostMessageW(b,0xf5,0,0)

def close(h):
    user.PostMessageW(h,16,0,0)

def rect(h):
    r=w.RECT();user.GetWindowRect(h,ctypes.byref(r))
    return r.left,r.top,r.right,r.bottom

def model_combo(panel, prefix):
    return wait_for(lambda:next((h for h,p,t,c in windows(panel)
        if t.startswith(prefix) and 'combobox' in c.lower()),0))

def choose_model(control, index, count):
    assert user.SendMessageW(control,0x146,0,0)==count
    # CB_SETCURSEL + WM_COMMAND races the periodic settings refresh.
    # Use real key handling so selection and notification happen together.
    current=user.SendMessageW(control,0x147,0,0)
    assert 0<=current<count and 0<=index<count
    if current==index:return
    if index in (0,count-1):
        keys=[0x24 if index==0 else 0x23]
    else:
        keys=[0x28 if index>current else 0x26]*abs(current-index)
    for key in keys:
        user.SendMessageW(control,0x100,key,1)
        user.SendMessageW(control,0x101,key,1)
    wait_for(lambda:user.SendMessageW(control,0x147,0,0)==index,3)

def choose_setting(control,index):
    assert user.SendMessageW(control,0x146,0,0)==2
    arrow=0x28 if index else 0x26
    user.SendMessageW(control,0x100,arrow,1)
    user.SendMessageW(control,0x101,arrow,1)
    wait_for(lambda:user.SendMessageW(control,0x147,0,0)==index,3)
    print('setting via keyboard',index,settings.read_text().splitlines(),flush=True)

app=Path(os.environ['LOCALAPPDATA'])/'Programs'/'Kumo'
data=app.parent.parent/'KumoData'
if not (app.parent.parent / 'kumo-test-240.txt').is_file():
    raise SystemExit('Missing test marker in disposable profile')
patch=Path('build/latest240.json').read_bytes()
(data/'jp-text.txt').unlink(missing_ok=True)
pending=data/'pending.kumo'
settings=data/'translation23.txt'
settings.unlink(missing_ok=True)
data.mkdir(parents=True,exist_ok=True)
(data/'ui-language.txt').write_text('zh',encoding='ascii')
(data/'check-updates.txt').unlink(missing_ok=True)
pending.unlink(missing_ok=True)
files=('Kumo.exe','live.py','contextual.py','common.py','download.py','targets.json','asr.sha256','turbo.sha256','使用说明.txt')
for name in files:
    shutil.copy('build/previous2213/'+name,app/name)
original=(app/'Kumo.exe').read_bytes()
assert original!=(Path('pkg')/'Kumo.exe').read_bytes()
(data/'terms.txt').write_text('QA',encoding='utf-8')
(data/'choice21.txt').write_text('asr')
(data/'prefs21.txt').write_text('0\nauto\nzh\n1\n1\n30\nauto\n')
def launch(*args):
    return subprocess.Popen([str(app/'Kumo.exe'),*map(str,args)],cwd=app)
def begin_update(proc):
    h=wait_for(lambda:window('本地多语字幕',proc.pid))
    assert button(h,'安装 GPU 识别组件…')
    post_click(h,'检查更新…')
    prompt=wait_for(lambda:window('Kumo · 检查更新',proc.pid))
    user.SetForegroundWindow(prompt)
    # A standard Yes/No message box uses IDYES=6 across UI languages.
    assert user.PostMessageW(prompt,0x111,6,0)
def no_players():
    return not any(cls=='MediaPlayerClassicW' for _,_,_,cls in windows())

def wait_for_shutdown(process):
    # The running updater allows 45 seconds for the old application
    # to exit. Let that deadline elapse before diagnosing a hang.
    try:
        assert process.wait(65)==0
    except subprocess.TimeoutExpired:
        print('Windows remaining at timeout',windows(),flush=True)
        raise

def bootstrap(version, expected):
    upgrade=Path('build',f'Kumo-{version}-Upgrade.exe').resolve()
    process=subprocess.Popen([str(upgrade)])
    prompt=wait_for(lambda:window('Kumo · 检查更新',process.pid))
    assert user.PostMessageW(prompt,0x111,6,0)
    done=wait_for(lambda:window('Kumo · 更新完成',process.pid))
    assert any(t=='更新完成 · Kumo '+expected for h,p,t,c in windows(done))
    close(done)
    assert process.wait(15)==0

def check_files():
    for name in files:
        assert (app/name).read_bytes()==(Path('pkg')/name).read_bytes(),name

# For each standalone upgrade, start with a fresh test fixture.
def restore_2213():
    for name in files:
        shutil.copy('build/previous2213/'+name,app/name)

for name in files:
    baseline=Path('build/before22')/name
    if baseline.is_file():
        shutil.copy(baseline,app/name)
    else:
        (app/name).unlink(missing_ok=True)
bootstrap('2.4.0','2.4.0')
check_files()
print('PASS standalone 2.1 to 2.4.0 upgrade, 9 files',flush=True)

for source in (() if os.environ.get('KUMO_QUICK_QA') else ('2.2.13','2.3.0','2.3.1','2.3.2','2.3.3','2.3.4','2.3.5','2.3.6','2.3.7','2.3.8')):
    restore_2213()
    if source!='2.2.13':
        bootstrap(source,'2.3' if source=='2.3.0' else source)
    bootstrap('2.4.0','2.4.0')
    check_files()
    print(f'PASS standalone {source} to 2.4.0 upgrade, 9 files',flush=True)

# 2.3.8 to 2.4.0 with English selected, no network requests.
restore_2213()
bootstrap('2.3.8','2.3.8')
(data/'ui-language.txt').write_text('en',encoding='ascii')
process=subprocess.Popen([str(Path('build','Kumo-2.4.0-Upgrade.exe').resolve())])
prompt=wait_for(lambda:window('Kumo · Check for updates',process.pid))
text=' '.join(t for h,p,t,c in windows(prompt))
assert 'Adaptive + Haas' in text and '多模型复听' not in text,text
assert user.PostMessageW(prompt,0x111,6,0)
done=wait_for(lambda:window('Kumo · Update complete',process.pid))
assert any(t=='Update complete · Kumo 2.4.0' for h,p,t,c in windows(done))
assert button(done,'Open player') and button(done,'Close')
close(done)
assert process.wait(15)==0
check_files()
print('PASS English 2.3.8 upgrade confirmation, signed notes selection, all 9 files, completion and buttons',flush=True)
(data/'ui-language.txt').write_text('zh',encoding='ascii')

# Exercise both the old checkbox and the four-option review selector.
for source in (('2.3.8',) if os.environ.get('KUMO_QUICK_QA') else ('2.3.2','2.3.3','2.3.4','2.3.5','2.3.6','2.3.7','2.3.8')):
    restore_2213()
    bootstrap(source,source)
    original=(app/'Kumo.exe').read_bytes()
    assert original!=(Path('pkg')/'Kumo.exe').read_bytes()
    settings.write_text('faithful\noff\nquality\n',encoding='ascii')
    saved_settings=settings.read_bytes()
    target=app/'targets.json'
    first=launch()
    panel=wait_for(lambda:window('本地多语字幕',first.pid))
    if source=='2.3.2':
        assert button(panel,'重点审校')
    else:
        old_review=model_combo(panel,'关闭审校')
        assert user.SendMessageW(old_review,0x147,0,0)==0
    assert any(t==f'Kumo {source}' for _,_,t,_ in windows(panel))
    assert model_combo(panel,'忠实翻译')
    assert not user.IsWindowEnabled(model_combo(panel,'质量优先'))
    wait_for(lambda:not no_players())
    time.sleep(.75)
    other=subprocess.Popen(['notepad.exe'])
    note=wait_for(lambda:next((h for h,p,t,c in windows() if p==other.pid and 'Notepad' in c),0))
    try:
        user.SetForegroundWindow(note)
        wait_for(lambda:user.GetForegroundWindow()==note)
        for _ in range(12):
            assert user.GetForegroundWindow()==note,(user.GetForegroundWindow(),windows())
            assert user.IsWindowVisible(panel)
            time.sleep(.12)
    finally:
        close(note)
        other.wait(10)
    print('PASS settings remains visible without reclaiming focus',flush=True)
    target.replace(app/'targets.hold')
    target.mkdir()
    pending.write_bytes(patch)
    begin_update(first)
    wait_for_shutdown(first)
    failed=wait_for(lambda:next((h for h,p,t,c in windows()
        if t=='Kumo · 检查更新' and any('更新未完成' in a[2] for a in windows(h))),0))
    assert pending.read_bytes()==patch and (app/'Kumo.exe').read_bytes()==original
    assert no_players()
    close(failed)
    target.rmdir()
    (app/'targets.hold').replace(target)

    a=launch()
    wait_for(lambda:window('本地多语字幕',a.pid))
    b=launch()
    wait_for(lambda:window('本地多语字幕',b.pid),60)
    wait_for(lambda:sum(cls=='MediaPlayerClassicW' for _,_,_,cls in windows())>=2)
    print('two players',windows(),flush=True)
    begin_update(a)
    wait_for_shutdown(a)
    wait_for_shutdown(b)
    done=wait_for(lambda:window('Kumo · 更新完成'))
    print('old updater actual version',[(t,c) for h,p,t,c in windows(done)],flush=True)
    # The 2.3.x updater renders version.Build == 0 with two components.
    assert any(t=='更新完成 · Kumo 2.4' for h,p,t,c in windows(done))
    assert no_players()
    assert not pending.exists()
    check_files()
    assert (data/'terms.txt').read_text()=='QA'
    assert (data/'prefs21.txt').read_text().splitlines()[-1]=='auto'
    assert settings.read_bytes()==saved_settings
    close(done)
    wait_for(lambda:not window('Kumo · 更新完成'))
    print(f'PASS {source} to 2.4.0 rollback/retry, two players, all 9 files, preferences preserved',flush=True)

    upgraded=launch()
    try:
        panel=wait_for(lambda:window('本地多语字幕',upgraded.pid))
        wait_for(lambda:not no_players())
        review=model_combo(panel,'关闭审校')
        assert user.SendMessageW(review,0x147,0,0)==0
        assert window('Kumo 2.4.0  ·  本地多语字幕',upgraded.pid)==panel
        assert model_combo(panel,'忠实翻译')
        policy=model_combo(panel,'质量优先')
        assert not user.IsWindowEnabled(policy)
        choose_model(review,1,4)
        wait_for(lambda:user.IsWindowEnabled(policy))
        assert settings.read_text().splitlines()==['faithful','on','quality']
        print('PASS upgraded panel retains disabled review, faithful style and quality policy',flush=True)
    finally:
        for h,p,t,c in windows():
            if c=='MediaPlayerClassicW':close(h)
        upgraded.wait(15)
    settings.unlink()

video=(Path.cwd()/'build'/'clock.avi').resolve()
stat=video.stat()
# Use the installed application's Japanese/Auto transcript generation.
# An older SRT is intentionally invisible to a newer recognizer.
import ast
constants={item.targets[0].id:item.value.value
           for item in ast.parse((app/'live.py').read_text('utf-8-sig')).body
           if isinstance(item,ast.Assign) and isinstance(item.targets[0],ast.Name)
           and isinstance(item.value,ast.Constant)}
revision=constants['JP_TIMING_REVISION']
recall=constants['RECALL']
tag=f'{video}|{stat.st_size}|{stat.st_mtime_ns}|0|auto|turbo|{revision}|{recall}|hy3-2212|proof4|natural|on|QA'
key=hashlib.sha256(tag.encode()).hexdigest()[:16]
folder=data/'Subtitles'
folder.mkdir(exist_ok=True)
(folder/f'{video.stem}.{key}.zh.srt').write_text('1\n00:00:00,000 --> 00:00:44,900\n字幕切换测试\n\n',encoding='utf-8')
for name in ('turbo.ready','qwen.gguf','turbo/model.bin'):
    path=data/'models'/name;path.parent.mkdir(exist_ok=True,parents=True);path.touch()
(data/'choice21.txt').write_text('turbo')
hy=data/'models'/'Hy-MT3-7B-Q4_K_M.gguf'
if hy.exists():
    if hy.stat().st_size:raise RuntimeError('Expected an empty test model in the disposable prefix')
    hy.unlink()
prefs=data/'prefs21.txt'
prefs.write_text(prefs.read_text().replace('30\nauto','30\ngpu-asr'))
(data/'prefs21.txt.whole-v1').unlink(missing_ok=True)
prefs.write_text(prefs.read_text().replace('zh\n1\n1','zh\n0\n1'))
assert prefs.read_text().splitlines()[3]=='0'
migration=launch()
mh=wait_for(lambda:window('本地多语字幕',migration.pid))
wait_for(lambda:any('Hy-MT3-7B' in entry[2] for entry in windows(mh)))
wait_for(lambda:not no_players())
combo=wait_for(lambda:next((h for h,p,t,c in windows(mh) if t=='GPU 识别 + CPU 翻译' and 'combobox' in c.lower()),0))
assert user.SendMessageW(combo,0x147,0,0)==1
assert button(mh,'安装 GPU 识别组件…')
assert prefs.read_text().splitlines()[-1]=='gpu-asr'
assert prefs.read_text().splitlines()[3]=='1'
print('PASS whole-file preference migrated',flush=True)
print('PASS restored GPU recognition + CPU translation mode and install button',flush=True)
for h,p,t,c in windows():
    if c=='MediaPlayerClassicW':close(h)
migration.wait(15)
assert (data/'models'/'qwen.gguf').exists()
print('PASS existing Whisper retained, missing Hy prompts for download',flush=True)
hy.touch()
ini=app/'engine'/'mpc-hc64.ini'
kernel=ctypes.WinDLL('kernel32')
assert kernel.WritePrivateProfileStringW('Settings','D3DFullScreen','1',str(ini))
def playback_window():
    for h,p,t,c in windows():
        if c=='#32770' and t=='MPC-HC':
            labels=[a[2] for a in windows(h) if a[2]]
            if any('renderer' in label.lower() or '渲染' in label for label in labels):
                print('dismiss Wine renderer notice',labels,flush=True)
                close(h)
        if c=='MediaPlayerClassicW' and 'clock.avi' in t:
            return h
    return 0

player=launch(video)
try:
    media=wait_for(playback_window,100)
    assert kernel.GetPrivateProfileIntW('Settings','D3DFullScreen',0,str(ini))==0
    user.SetForegroundWindow(media)
    caption=wait_for(lambda:window('Kumo AI 字幕',player.pid),30)
    first_rect=rect(media)
    l,t,r,b=first_rect
    user.SetCursorPos((l+r)//2,(t+b)//2)
    for _ in range(2):
        user.mouse_event(2,0,0,0,0);time.sleep(.05);user.mouse_event(4,0,0,0,0);time.sleep(.10)
    wait_for(lambda:rect(media)!=first_rect,12)
    wait_for(lambda:window('Kumo AI 字幕',player.pid))
    def check_focus():
        caption=wait_for(lambda:window('Kumo AI 字幕',player.pid))
        print('styles',rect(media),hex(user.GetWindowLongW(media,-20)&0xffffffff),hex(user.GetWindowLongW(caption,-20)&0xffffffff),flush=True)
        other=subprocess.Popen(['notepad.exe'])
        try:
            note=wait_for(lambda:next((h for h,p,t,c in windows() if 'Notepad' in c),0))
            user.SetForegroundWindow(note)
            wait_for(lambda:user.GetForegroundWindow()==note)
            assert user.GetWindow(caption,4)==media
            wait_for(lambda:user.GetWindowLongW(media,-20)&8 or not user.GetWindowLongW(caption,-20)&8,2)
            for _ in range(12):
                assert user.GetForegroundWindow()==note,(user.GetForegroundWindow(),windows())
                assert window('Kumo AI 字幕',player.pid)==caption
                if not user.GetWindowLongW(media,-20)&8:
                    z=[h for h,p,t,c in windows()]
                    assert z.index(note)<z.index(caption)<z.index(media),z
                    assert not user.GetWindowLongW(caption,-20)&8,('layer mismatch',user.GetWindowLongW(caption,-20),user.GetWindowLongW(media,-20))
                time.sleep(.12)
            user.SetForegroundWindow(media)
            wait_for(lambda:window('Kumo AI 字幕',player.pid))
        finally:
            close(note)
            other.wait(10)
    check_focus()
    user.SetForegroundWindow(media)
    for _ in range(2):
        user.mouse_event(2,0,0,0,0);time.sleep(.05);user.mouse_event(4,0,0,0,0);time.sleep(.10)
    wait_for(lambda:rect(media)==first_rect,12)
    time.sleep(.4)
    check_focus()
    print('PASS subtitle visibility after fullscreen and focus loss/return',flush=True)
finally:
    for h,p,t,c in windows():
        if c=='MediaPlayerClassicW':close(h)
    player.wait(25)

(data/'choice21.txt').write_text('asr')
prefs.write_text(prefs.read_text().replace('gpu-asr','auto'))
fresh=launch()
panel=wait_for(lambda:window('本地多语字幕',fresh.pid))
wait_for(lambda:not no_players())
time.sleep(.75)
assert button(panel,'安装 GPU 识别组件…')
assert any(t=='自动（GPU 识别优先）' for h,p,t,c in windows(panel))
print('PASS auto recognition first',flush=True)
combo=wait_for(lambda:next((h for h,p,t,c in windows(panel) if t=='自动（GPU 识别优先）' and 'combobox' in c.lower()),0))
choose_model(combo,5,6)
wait_for(lambda:prefs.read_text().splitlines()[-1]=='gpu-assist',6)
wait_for(lambda:button(panel,'安装 GPU 翻译组件…'),6)
assert any('GPU 优先翻译' in t for h,p,t,c in windows(panel))
style=model_combo(panel,'自然意译')
policy=model_combo(panel,'流畅优先')
review=model_combo(panel,'重点审校')
assert user.SendMessageW(review,0x147,0,0)==1 and user.IsWindowEnabled(policy)
assert rect(style)[2]<=rect(review)[0] and rect(review)[2]<=rect(policy)[0]
choose_model(review,0,4)
wait_for(lambda:settings.exists() and settings.read_text().splitlines()==['natural','off','flow'])
assert not user.IsWindowEnabled(policy)
choose_model(review,1,4)
wait_for(lambda:user.IsWindowEnabled(policy))
choose_setting(style,1)
choose_setting(policy,1)
wait_for(lambda:settings.read_text().splitlines()==['faithful','on','quality'])
choose_model(review,3,4)
wait_for(lambda:settings.read_text().splitlines()==['faithful','prefer','quality'])
choose_model(review,2,4)
wait_for(lambda:settings.read_text().splitlines()==['faithful','semantic','quality'])
assert user.IsWindowEnabled(policy)
print('PASS default flow, all four review modes, quality and faithful',flush=True)
print('PASS six modes, selection, preference, explanation and MT installer',flush=True)
choice=data/'choice21.txt'
speech=model_combo(panel,'Whisper Small')
translation=model_combo(panel,'Hy-MT3-7B')
assert rect(speech)[3] <= rect(translation)[1]
choose_model(speech,3,6)
wait_for(lambda:choice.read_text().strip()=='duo',6)
for index,value in [(4,'cross|duo'),(5,'haas|duo'),(3,'duo')]:
    choose_model(speech,index,6)
    wait_for(lambda:choice.read_text().strip()==value,6)
    wait_for(lambda:user.IsWindowEnabled(button(panel,'优先使用现成日文字幕（仅日语增强）')),4)
    assert button(panel,'仅下载翻译') and not user.IsWindowEnabled(button(panel,'仅下载翻译'))
text_path=data/'jp-text.txt'
for value in ('1','0'):
    click(panel,'优先使用现成日文字幕（仅日语增强）')
    wait_for(lambda:text_path.is_file() and text_path.read_text().strip()==value,6)
    wait_for(lambda:bool(user.IsWindowEnabled(button(panel,'仅下载翻译')))==(value=='1'),6)
    if value=='1':
        post_click(panel,'导入模型…')
        prompt=wait_for(lambda:window('导入模型',fresh.pid))
        assert any('只导入翻译模型' in t for _,_,t,_ in windows(prompt))
        assert user.PostMessageW(prompt,0x111,2,0)  # IDCANCEL
        wait_for(lambda:not user.IsWindow(prompt))
        assert text_path.read_text().strip()=='1'
print('PASS all six speech profiles and text-only download gating',flush=True)
assert any('SenseVoice' in t and 'CPU' in t for h,p,t,c in windows(panel))
choose_model(speech,2,6)
wait_for(lambda:choice.read_text().strip()=='anime',6)
choose_model(translation,1,2)
wait_for(lambda:choice.read_text().strip()=='anime+sakura',6)
assert any('当前按日语识别' in t and '日语增强' in t for h,p,t,c in windows(panel))
assert any('CC BY-NC-SA 4.0' in t and '非商用' in t for h,p,t,c in windows(panel))
assert prefs.read_text().splitlines()[1]=='auto'
assert prefs.read_text().splitlines()[-1]=='gpu-assist'
print('PASS Anime Whisper and Sakura selection with explicit Japanese override and preserved source/device preferences',flush=True)
other=subprocess.Popen(['notepad.exe'])
note=wait_for(lambda:next((h for h,p,t,c in windows() if p==other.pid and 'Notepad' in c),0))
try:
    for cycle in range(3):
        user.SetForegroundWindow(panel)
        wait_for(lambda:user.GetForegroundWindow()==panel)
        user.SetForegroundWindow(note)
        wait_for(lambda:user.GetForegroundWindow()==note)
        for sample in range(12):
            active=user.GetForegroundWindow()
            assert active==note and user.IsWindowVisible(panel),(
                cycle,sample,active,note,panel,user.IsWindowVisible(panel),windows())
            time.sleep(.10)
    print('PASS 2.4.0 panel stability across three cycles',flush=True)
finally:
    close(note)
    for h,p,t,c in windows():
        if c=='MediaPlayerClassicW':close(h)
    fresh.wait(12)

restored=launch()
try:
    panel=wait_for(lambda:window('本地多语字幕',restored.pid))
    wait_for(lambda:not no_players())
    style=model_combo(panel,'忠实翻译')
    policy=model_combo(panel,'质量优先')
    assert user.IsWindowEnabled(policy)
    review=model_combo(panel,'语义审校')
    assert user.SendMessageW(review,0x147,0,0)==2
    print('PASS style, semantic review and quality restored after restart',flush=True)
    choose_model(review,1,4)
    choose_setting(style,0)
    choose_setting(policy,0)
    wait_for(lambda:settings.read_text().splitlines()==['natural','on','flow'])
    speech=model_combo(panel,'Anime Whisper')
    translation=model_combo(panel,'SakuraLLM')
    assert user.SendMessageW(speech,0x147,0,0)==2
    assert user.SendMessageW(translation,0x147,0,0)==1
    choose_model(translation,0,2)
    choose_model(speech,3,6)
    wait_for(lambda:choice.read_text().strip()=='duo',6)
    choose_model(speech,1,6)
    wait_for(lambda:choice.read_text().strip()=='asr',6)
    assert not any('当前按日语识别' in t for h,p,t,c in windows(panel))
    print('PASS model pair survives restart and can switch back to multilingual recognition',flush=True)
finally:
    for h,p,t,c in windows():
        if c=='MediaPlayerClassicW':close(h)
    restored.wait(12)

def test_interface_language():
    # Self-contained fixture for both the upgrade suite and a fresh test install.
    assert no_players()
    locale=data/'ui-language.txt'
    inputs={data/'prefs21.txt':'0\nja\nzh\n1\n1\n30\ngpu-assist\n',
            data/'choice21.txt':'anime+sakura',
            data/'translation23.txt':'faithful\nsemantic\nquality\n'}
    before={path:path.read_bytes() if path.exists() else None for path in [*inputs,locale]}
    def check_preferences(code):
        assert locale.read_text().strip()==code
        for path,expected in inputs.items():
            actual=path.read_text(encoding='utf-8-sig').splitlines()
            assert actual==expected.splitlines(),(path,actual)
    def check_player(player,code):
        raw=(app/'engine'/'mpc-hc64.ini').read_bytes()
        encoding='utf-16' if raw.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8-sig'
        language=[t for t in raw.decode(encoding).splitlines() if t.startswith('InterfaceLanguage=')]
        assert language==['InterfaceLanguage='+('0' if code=='en' else '2052')],language
        # When Wine exposes a native menu, verify the actual File menu too.
        menu=user.GetMenu(player)
        name=ctypes.create_unicode_buffer(128)
        if menu and user.GetMenuStringW(menu,0,name,len(name),0x400):
            assert ('file' if code=='en' else '文件') in name.value.lower(),name.value
        print('MPC-HC',code,language,name.value or '(no native menu text)',flush=True)
        # ID_FILE_OPENMEDIA in MPC-HC 2.8.6 displays its own localized dialog.
        pid=next(p for h,p,t,c in windows() if h==player)
        assert user.PostMessageW(player,0x111,800,0)
        opened=wait_for(lambda:next(((h,t) for h,p,t,c in windows() if p==pid and c=='#32770'),None))
        try:
            print('MPC-HC dialog',code,opened[1],flush=True)
            assert ('Open' if code=='en' else '打开') in opened[1],opened
        finally:
            close(opened[0])
        wait_for(lambda:not user.IsWindow(opened[0]))
    def check_panel(panel,code):
        english=code=='en'
        wait_for(lambda:button(panel,'Storage…' if english else '字幕存储…'))
        names=[t for h,p,t,c in windows(panel)]
        expected=(['English (UI)','Japanese','Simplified Chinese','Apply','Check for updates…',
                   'Back to player','Import models…','Faithful','Context review (beta)',
                   'Quality first','CPU with GPU assistance','Prefer Japanese text tracks','Translator only'] if english else
                  ['简体中文 (UI)','日语','简体中文','应用','检查更新…','忠实翻译',
                   '语义审校（实验）','质量优先','CPU 主识别 + GPU 协助','优先使用现成日文字幕（仅日语增强）','仅下载翻译'])
        for text in expected:
            assert text in names,(text,names)
        for prefix,index in [('Anime Whisper',2),('SakuraLLM',1)]:
            assert user.SendMessageW(model_combo(panel,prefix),0x147,0,0)==index
        if english:
            chinese=[t for t in names if any('\u4e00'<=ch<='\u9fff' for ch in t)]
            assert not chinese,chinese
        check_preferences(code)
    try:
        for path,text in inputs.items():path.write_text(text,encoding='ascii')
        locale.write_text('zh',encoding='ascii')
        for code,next_code in [('zh','en'),('en','zh'),('zh',None)]:
            proc=launch()
            try:
                panel=wait_for(lambda:window('Local subtitles' if code=='en' else '本地多语字幕',proc.pid))
                player=wait_for(lambda:next((h for h,p,t,c in windows() if c=='MediaPlayerClassicW'),0))
                check_player(player,code)
                check_panel(panel,code)
                if next_code:
                    combo=model_combo(panel,'English (UI)' if code=='en' else '简体中文 (UI)')
                    choose_model(combo,int(next_code=='en'),2)
                    assert wait_for(lambda:window('Local subtitles' if next_code=='en' else '本地多语字幕',proc.pid))==panel
                    check_panel(panel,next_code)
                if next_code=='en':
                    post_click(panel,'Storage…')
                    dialog=wait_for(lambda:window('Kumo · Subtitle storage',proc.pid))
                    try:
                        for label in ['Clear cache','Open folder','Close']:
                            assert button(dialog,label),(label,windows(dialog))
                    finally:
                        close(dialog)
                    wait_for(lambda:not user.IsWindow(dialog))
            finally:
                for h,p,t,c in windows():
                    if c=='MediaPlayerClassicW':close(h)
                proc.wait(20)
            check_preferences(next_code or code)
        print('PASS Chinese/English live keyboard switch, Storage, MPC-HC restart and subtitle preferences',flush=True)
    finally:
        for path,original in before.items():
            if original is None:path.unlink(missing_ok=True)
            else:path.write_bytes(original)

test_interface_language()

# Exercise an SRT with the installed interpreter and no speech models.
import tempfile, json
with tempfile.TemporaryDirectory() as live_fixture:
    trial=Path(live_fixture)
    video=trial/'clock.avi'
    if not video.exists(): shutil.copyfile('build/clock.avi',video)
    track=video.with_suffix('.ja.srt')
    track.write_text("1\n00:00:00,100 --> 00:00:18,900\n明日の朝は何時に出ますか？\n\n2\n00:00:19,100 --> 00:00:35,000\n九時の電車で行きます。\n\n3\n00:00:35,100 --> 00:00:44,800\nじゃあ、駅で会いましょう。\n\n",encoding='utf-8')
    def prefs(ui="en",target="zh",text=False):
        (data/'choice21.txt').write_text('haas|duo+sakura',encoding='ascii')
        (data/'jp-text.txt').write_text('1' if text else '0',encoding='ascii')
        (data/'prefs21.txt').write_text('0\nja\n'+target+'\n1\n1\n30\nauto\n',encoding='ascii')
        (data/'ui-language.txt').write_text(ui,encoding='ascii')
        settings.write_text('natural\non\nflow\n',encoding='ascii')
    def finish(proc):
        for h,p,t,c in windows():
            if c=='MediaPlayerClassicW':close(h)
        proc.wait(20)
    prefs('zh','original',False)
    proc=launch(video)
    try:
        h=wait_for(lambda:window('Kumo 2.4.0',proc.pid))
        media=wait_for(playback_window,60)
        assert not user.IsWindowEnabled(button(h,'仅下载翻译'))
        click(h,'优先使用现成日文字幕（仅日语增强）')
        def read_job():
            for file in (data/'jobs').glob('*/*.json'):
                try:state=json.loads(file.read_text(encoding='utf8'))
                except Exception:continue
                if state.get("error"):
                    raise ValueError(state.get("message"))
                if state.get('done') and state.get('jp_text')=='external':
                    return state
        state=wait_for(read_job,30)
        assert state['rows']==[[.1,18.9,'明日の朝は何時に出ますか？'],[19.1,35,'九時の電車で行きます。'],[35.1,44.8,'じゃあ、駅で会いましょう。']],state
        assert state['jp_lines']==[row[2] for row in state['rows']]
        assert state['ranges'][0][1]>40
        assert Path(state['file']).is_file()
        assert not (data/'models'/'haas.ready').exists()
        print('PASS real Windows embedded interpreter and upgraded worker, 3 Japanese lines with exact timings, original SRT export without speech models',flush=True)
        wait_for(lambda:window('Kumo AI 字幕',proc.pid),20)
        user.SetForegroundWindow(h)
        post_click(h,'听写核对…')
        listen=wait_for(lambda:window('Kumo · 听写核对',proc.pid))
        wait_for(lambda:button(listen,'回听'))
        wait_for(lambda:any(row[2]==t for row in state['rows'] for _,_,t,_ in windows(listen)))
        labels=[t for _,_,t,c in windows(listen)]
        assert '回听' in labels and '返回' in labels,labels
        assert any(row[2] in labels for row in state['rows']),labels
        post_click(listen,'回听')
        wait_for(lambda:not user.IsWindow(listen))
        print('PASS real Check audio dialog, selection, matched Japanese line and replay',flush=True)
    finally:finish(proc)
