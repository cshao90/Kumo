using System;
using System.IO;
using System.Text;
using System.Windows.Forms;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Diagnostics;
using System.Linq;
using System.Reflection;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using System.Text.RegularExpressions;

[assembly:AssemblyTitle("Kumo")]
[assembly:AssemblyVersion("2.4.0.0")]
[assembly:AssemblyFileVersion("2.4.0.0")]
[assembly:AssemblyProduct("Kumo")]

// Make the native MPC-HC endpoint independent of Forms, the tray and the overlay.
// Only attach a managed window procedure after the system class has finished WM_NCCREATE.
sealed class PlayerEndpoint:NativeWindow,IDisposable {
    [DllImport("user32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
    static extern IntPtr CreateWindowExW(int ex,string cls,string title,uint style,int x,int y,int width,int height,
                                         IntPtr parent,IntPtr menu,IntPtr instance,IntPtr data);
    [DllImport("user32.dll")] static extern bool DestroyWindow(IntPtr hwnd);
    IntPtr native;
    public Host Owner;
    public PlayerEndpoint(){
        native=CreateWindowExW(0,"STATIC","Kumo IPC",0,0,0,0,0,new IntPtr(-3),IntPtr.Zero,IntPtr.Zero,IntPtr.Zero);
        if(native==IntPtr.Zero)throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
        try{AssignHandle(native);}
        catch{DestroyWindow(native);native=IntPtr.Zero;throw;}
    }
    protected override void WndProc(ref Message m){
        if(m.Msg!=0x4a||Owner==null){base.WndProc(ref m);return;}
        try{Owner.Receive(ref m);}
        catch(Exception e){m.Result=IntPtr.Zero;Startup.Record("播放器通信",e);}
    }
    public void Dispose(){
        Owner=null;
        if(native==IntPtr.Zero)return;
        if(Handle!=IntPtr.Zero)ReleaseHandle();
        DestroyWindow(native);native=IntPtr.Zero;
    }
}
static class Startup {
    public static string Stage="初始化";
    public static readonly string Log=Path.Combine(Release.Data,"startup.log");
    public static string Failure(){
        if(!Ui.English)return Stage+"失败。";
        switch(Stage){
            case "应用更新":case "准备更新":return "The update failed.";
            case "启动 MPC-HC":return "Could not start MPC-HC.";
            case "播放器通信":return "Could not connect to the player.";
            case "关闭字幕助手":return "Could not close the subtitle assistant.";
            default:return "Could not start Kumo.";
        }
    }
    public static void Record(string stage,Exception e){
        try{
            Directory.CreateDirectory(Release.Data);
            var w=e as System.ComponentModel.Win32Exception;
            var msg=DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss")+" | "+Application.ProductVersion+" | "+Environment.OSVersion+
                    " | "+stage+" | "+e.GetType().Name+" | "+Marshal.GetHRForException(e).ToString("X8")+
                    (w==null?"":" Win32="+w.NativeErrorCode)+"\r\n"+e.StackTrace+"\r\n";
            if(File.Exists(Log)&&new FileInfo(Log).Length>131072)File.WriteAllText(Log,msg,Encoding.UTF8);
            else File.AppendAllText(Log,msg,Encoding.UTF8);
        }catch{}
    }
}
sealed class Host:IDisposable {
    public static string Root{get;private set;}
    static readonly string Data=Release.Data, Assets=Release.Data;
    public static readonly string Runtime=AppDomain.CurrentDomain.BaseDirectory;
    static readonly string OutDir=Path.Combine(Data,"Subtitles"), Settings=Path.Combine(Data,"choice21.txt");
    static readonly string Engine=Path.Combine(Runtime,"engine","mpc-hc64.exe");
    static readonly string Run=Path.Combine(Data,"jobs",Guid.NewGuid().ToString("N"));
    [StructLayout(LayoutKind.Sequential)] struct Packet{public IntPtr cmd;public int bytes;public IntPtr data;}
    [DllImport("user32.dll")] static extern IntPtr SendMessageTimeout(IntPtr h,int msg,IntPtr wp,ref Packet lp,uint flags,uint ms,out IntPtr result);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h,out int pid);
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    readonly Timer timer=new Timer{Interval=80};
    NotifyIcon tray;
    ContextMenuStrip menu;
    readonly ToolStripMenuItem status=new ToolStripMenuItem("正在打开播放器");
    Caption caption;
    bool overlayWarned,initialized;
    DateTime overlayRetry;
    readonly IntPtr Handle;
    readonly MediaClock clock=new MediaClock();
    readonly ToolStripMenuItem enabled=new ToolStripMenuItem("启用 AI 多语字幕"){Checked=true,CheckOnClick=true};
    readonly ToolStripMenuItem wait=new ToolStripMenuItem("等字幕就绪再播"){CheckOnClick=true};
    readonly ToolStripMenuItem full=new ToolStripMenuItem("持续预译整片并保存 SRT"){Checked=true,CheckOnClick=true};
    readonly ToolStripMenuItem fast=new ToolStripMenuItem("高性能预读"){Checked=true,CheckOnClick=true};
    readonly ToolStripMenuItem replay=new ToolStripMenuItem("回看最近已译对白"){Enabled=false};
    int goal;
    readonly CaptionLatch currentCue=new CaptionLatch();
    static readonly string TranslationPref=Path.Combine(Data,"translation23.txt");
    readonly TranslationOptions options=TranslationOptions.Read(TranslationPref);
    public bool ChineseTarget{get{return TranslationOptions.Chinese(targetLang);}}
    public bool Faithful{get{return options.Faithful;}}
    public ReviewMode Review{get{return options.Review;}}
    public bool Quality{get{return options.Quality;}}
    bool WaitForReview{get{return options.WaitForReview(targetLang);}}
    public void SetTranslation(bool faithful,ReviewMode review,bool quality){
        if(!ChineseTarget||(faithful==Faithful&&review==Review&&quality==Quality))return;
        string before=options.Arguments(targetLang,lang);
        options.Faithful=faithful;options.Review=review;options.Quality=quality;
        try{options.Save(TranslationPref);}
        catch(IOException){Tip(Ui.T("无法保存翻译设置，本次播放仍会生效","Translation settings apply until you close Kumo. Could not save them."));}
        catch(UnauthorizedAccessException){Tip(Ui.T("没有权限保存翻译设置，本次播放仍会生效","Translation settings apply to this session. Access denied when saving."));}
        if(before!=options.Arguments(targetLang,lang))Reset();
    }
    public string ReviewInfo{
        get{
            if(!ChineseTarget)return Ui.T("翻译风格与审校仅用于简体中文和繁体中文。","Style and review apply only to Chinese subtitles.");
            if(Review==ReviewMode.Off)return Ui.T("审校已关闭，直接播放初译。","Review off. Showing the first translation.");
            if(clock.Buffer.TimedOut)return Ui.T("审校超过 60 秒无进展，已恢复播放，优先显示已有字幕。","Review timed out after 60 s. Playback resumed.");
            string hint="";
            if(options.Contextual){
                if(!TranslationOptions.SemanticSource(lang))hint=Ui.T("非日语沿用普通审校。","Standard review outside Japanese. ");
                else if(lang=="auto")hint=Review==ReviewMode.Prefer?Ui.T("仅日语用复译优先。","Retranslate for Japanese. "):Ui.T("仅日语用语义审校。","Context for Japanese. ");
            }
            if(working==""||(!snap.done&&snap.review_total==0&&String.IsNullOrWhiteSpace(snap.review_note)))
                return hint+(Quality?Ui.T("审完当前段再播，点击播放可跳过等待。","Press Play to skip review."):Ui.T("先播初译，后台审校不改动当前字幕。","Drafts appear first."));
            return hint+Display(snap.ReviewProgress());
        }
    }
    double BufferTime{get{return clock.SubtitleTime(delay);}}
    int lastEpoch=-1;
    DateTime startedAt;
    public int Goal{get{return goal;}set{if(goal!=value){goal=value;clock.Buffer.Seek();SavePrefs();}}}
    public bool Fast{get{return fast.Checked;}set{fast.Checked=value;}}
    public bool CanReplay{get{return clock.Loaded&&working!=""&&snap.Replay(clock.Time,delay)>=0;}}
    public void Replay(){
        double pos=snap.Replay(clock.Time,delay);
        if(pos<0||working==""||!clock.Loaded)return;
        if(!Send(0xA0002000,Math.Max(0,pos-.10).ToString("F3",System.Globalization.CultureInfo.InvariantCulture)))return;
        currentCue.Clear();clock.Buffer.Seek();
        if(clock.PlaybackMode!=0)Send(0xA0000004);
        if(panel!=null&&panel.Visible&&HasTray)panel.Hide();
    }
    public int ListeningCount{get{return snap.listen==null?0:snap.listen.Length;}}
    public void OpenListening(Form owner){
        string current=job;
        var copy=snap;
        if(current==""||!clock.Loaded||(!ListenDialog.HasPoints(copy)&&!ListenDialog.HasCues(copy))){
            string message=(EffectiveSource(mode,mt,lang,targetLang)=="ja"
                ?Ui.T("暂无字幕或标记。开始播放并等待第一段听写完成。","No subtitles or flags yet. Start playback and wait for the first transcript.")
                :Ui.T("对白语言选择「日语」可核对已生成的字幕。启用复听模式还能查看漏听线索。","Select Japanese as the source to compare transcripts. Cross-check and Adaptive can also flag potential gaps."));
            MessageBox.Show(owner,message,"Kumo",MessageBoxButtons.OK,MessageBoxIcon.Information);
            return;
        }
        var chosen=ListenDialog.Choose(owner,copy,clock.Time,OutDir);
        if(!chosen.HasValue||current!=job||!clock.Loaded||player.HasExited)return;
        // A checkpoint is on the original audio timeline, independent of the
        // display delay. Start slightly early to hear the onset.
        double pos=Math.Max(0,chosen.Value-.75);
        if(!Send(0xA0002000,pos.ToString("F3",System.Globalization.CultureInfo.InvariantCulture)))return;
        currentCue.Clear();clock.Buffer.Seek();
        if(clock.PlaybackMode!=0)Send(0xA0000004);
        if(panel!=null&&panel.Visible&&HasTray)panel.Hide();
    }
    static string FormatTime(double t){
        int sec=(int)Math.Max(0,t);
        return (sec/60).ToString()+":"+(sec%60).ToString("00");
    }
    PerformanceData performance;
    bool preferText=SpeechOptions.ReadTextChoice(Data);
    public bool PreferText{
        get{return preferText;}
        set{
            if(value==preferText)return;
            preferText=value;
            try{SpeechOptions.SaveTextChoice(Data,value);}
            catch(IOException){Tip(Ui.T("无法保存原文来源选项，本次仍生效。","Could not save the source preference. Using it for this session."));}
            catch(UnauthorizedAccessException){Tip(Ui.T("无法保存原文来源选项，本次仍生效。","Could not save the source preference. Using it for this session."));}
            Reset();
            RefreshReady();
            Say(ready?(TextAlone?"可读取日文字幕，听写需另下载模型":"模型已就绪"):MissingModel);
        }
    }
    bool ReadJapaneseText{get{return preferText&&mode=="duo";}}
    public string RecognitionInfo{
        get{
            if(working=="")return Whole?Ui.T("整片预读已开启，暂停时继续识别","Full video · Processing continues while paused."):Ui.T("限量预读，暂停时继续识别","Limited lookahead · Processing continues while paused.");
            if(ReadJapaneseText){
                switch(snap.jp_text){
                    case "checking":return Ui.T("正在检查日文字幕","Checking Japanese text tracks");
                    case "scanning":return Ui.T("正在读取内封日文字幕 · 已读 ","Reading Japanese captions · ")+Math.Max(0,snap.jp_read)+Ui.T(" MiB"," MiB read");
                    case "embedded":return Ui.T("日文原稿 · 视频内封字幕","Source · Embedded Japanese captions");
                    case "external":return Ui.T("日文原稿 · 同名外挂字幕","Source · Japanese SRT next to the video");
                    case "missing":return Ui.T("没有合适的日文稿，尚未安装语音模型","No usable captions or speech models");
                    case "audio":return Ui.T("未找到可用日文字幕，改用音轨识别","No usable Japanese captions. Using audio.");
                }
            }
            if(performance!=null&&performance.asr_total>0)return Display(performance.RecognitionProgress());
            return snap.done?Ui.T("识别进度  ·  字幕已就绪","Speech recognition complete"):Ui.T("识别进度待统计","Waiting for speech recognition");
        }
    }
    public string PerformanceInfo{get{return Display(RawPerformance);}}
    string RawPerformance{
        get{
            if(performance==null)return snap.done?"字幕已完成":"正在准备性能统计";
            if(snap.done&&performance.asr_seconds==0&&performance.mt_seconds==0)return "字幕已就绪";
            string speeds="识别 "+PerformanceData.Rate(performance.asr_rate,performance.asr_seconds);
            if(targetLang!="original")speeds+=" · 翻译 "+PerformanceData.Rate(performance.mt_rate,performance.mt_seconds);
            string estimate=snap.done?" · 字幕已完成":performance.eta>0?" · 预计剩余 "+FormatTime(performance.eta):" · 剩余时间估算中";
            return performance.mode+"\n"+speeds+estimate;
        }
    }
    public string BufferInfo{get{return Display(RawBuffer);}}
    string RawBuffer {
        get{
            if(working=="")return "字幕就绪后显示已生成句数和可连续播放时长";
            int rows=snap.rows==null?0:snap.rows.Length;
            string state=snap.done?"已完成":clock.Buffer.Waiting?"缓冲中":snap.parallel?"并行预读":Fast?"自动预读":"节能预读";
            bool reviewed=WaitForReview&&!clock.Buffer.Bypassing&&!snap.done;
            return state+(targetLang=="original"?"  ·  原文 ":"  ·  译文 ")+rows+" 句  ·  "+
                (reviewed?"审后可连续播放 ":"可连续播放 ")+FormatTime(snap.Ahead(BufferTime,reviewed));
        }
    }
    readonly ToolStripMenuItem offset=new ToolStripMenuItem("字幕时间");
    string mode="turbo",mt="hy",lang="auto",working="",job="",download=Path.Combine(Run,"download.json"),notice="";
    int iteration,delay,progress,readyTicks;
    bool ready,busy;
    public bool TextAlone{get;private set;}
    DateTime last=DateTime.MinValue;
    Process player;
    IntPtr target;
    Worker downloader,worker,gpuDownloader;
    readonly string gpuJob=Path.Combine(Run,"gpu-download.json");
    string gpuMode="auto",gpuStatus="",gpuInstallKind="";
    readonly HashSet<string> failedGpuKeys=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    SubtitlePanel panel;
    Snapshot snap=new Snapshot();
    System.Threading.Mutex modelLock;
    bool ownsLock;
    static readonly bool trace=Environment.GetEnvironmentVariable("KUMO_DIAGNOSTIC")=="1";
    static readonly string Pref=Path.Combine(Data,"prefs21.txt");
    readonly Dictionary<string,string> languages=new JavaScriptSerializer().Deserialize<Dictionary<string,string>>(File.ReadAllText(Path.Combine(Root,"targets.json")));
    readonly ToolStripMenuItem output=new ToolStripMenuItem();
    string targetLang="zh";
    string modelWarning="";
    public bool SpeechOnly{get{return targetLang=="original";}}
    static string LanguageName(string name){return Ui.English?StatusText.Language(name):name;}
    public string TargetName{get{return languages.ContainsKey(targetLang)?LanguageName(languages[targetLang]):targetLang.Substring(7);}}
    public string[] Languages{get{return languages.Values.Select(LanguageName).ToArray();}}
    readonly string[][] Sources="auto 自动识别|ja 日语|en 英语|ko 韩语|zh 中文|fr 法语|de 德语|es 西班牙语|it 意大利语|ru 俄语|pt 葡萄牙语|th 泰语|vi 越南语|ar 阿拉伯语|hi 印地语".Split('|').Select(x=>x.Split(' ')).ToArray();
    public string[] SourceNames{get{return Sources.Select(x=>LanguageName(x[1])).ToArray();}}
    public int SourceIndex{get{return Array.FindIndex(Sources,x=>x[0]==lang);}}
    static bool ValidName(string s){return Regex.IsMatch(s,@"^\p{L}[\p{L} -]{0,31}\z");}
    // Keep the seven-line format intact, including the device on the last
    // line. A separate marker distinguishes later opt-outs from old defaults.
    internal static string[] ReadPreferences(string path){
        var config=File.Exists(path)?File.ReadAllLines(path):new string[0];
        string migrated=path+".whole-v1";
        if(!File.Exists(migrated)){
            try{
                if(config.Length>=4&&config[3]=="0"){
                    config[3]="1";
                    File.WriteAllLines(path,config);
                }
                File.WriteAllText(migrated,"1");
            }catch(IOException){}catch(UnauthorizedAccessException){}
        }
        return config;
    }
    internal static readonly string[] DeviceModes={"auto","gpu-asr","cpu","gpu-both","gpu-mt","gpu-assist"};
    internal static bool ValidDevice(string mode){return Array.IndexOf(DeviceModes,mode)>=0;}
    internal static readonly string[] SpeechModels={"turbo","asr","anime","duo"};
    internal static readonly string[] Translators={"hy","sakura"};
    public string SpeechMode{get{return mode;}}
    public string TranslationMode{get{return mt;}}
    public JapanesePass Listening{get;private set;}
    public bool Adaptive{get{return Listening==JapanesePass.Adaptive;}}
    bool ExtraSpeech{get{return Listening!=JapanesePass.Standard;}}
    bool ReuseTrial{get{return ExtraSpeech&&SpeechOptions.TrialModels(Data,Adaptive);}}
    internal static string SettingsChoice(string speech,string translation,JapanesePass pass){
        string choice=ModelChoice(speech,translation);
        if(speech!="duo")return choice;
        return pass==JapanesePass.Adaptive?"haas|"+choice:pass==JapanesePass.CrossCheck?"cross|"+choice:choice;
    }
    internal static JapanesePass ParseSettings(string raw,out string speech,out string translation){
        string choice=raw.Trim();
        JapanesePass pass=JapanesePass.Standard;
        if(choice.StartsWith("haas|",StringComparison.Ordinal)){pass=JapanesePass.Adaptive;choice=choice.Substring(5);}
        else if(choice.StartsWith("cross|",StringComparison.Ordinal)){pass=JapanesePass.CrossCheck;choice=choice.Substring(6);}
        ParseChoice(choice,out speech,out translation);
        return speech=="duo"?pass:JapanesePass.Standard;
    }
    internal static string ModelChoice(string speech,string translation){
        return speech+(translation=="sakura"?"+sakura":"");
    }
    internal static void ParseChoice(string choice,out string speech,out string translation){
        // The original two values ("turbo" and "asr") always use Hy-MT.
        var pair=choice.Trim().Split('+');
        speech="turbo";translation="hy";
        if(!SpeechModels.Contains(pair[0])||pair.Length>2||(pair.Length==2&&pair[1]!="sakura"))return;
        speech=pair[0];
        if(pair.Length==2)translation="sakura";
    }
    internal static string ModelConflict(string speech,string translation,string source,string target){
        if(source!="auto"&&source!="ja"&&speech=="duo")
            return Ui.T("日语增强仅识别日语。请选择日语或自动识别，其他语言请用 Turbo 或 Small。","Japanese Enhanced supports Japanese only. Select Japanese or Auto. Use Turbo or Small for other languages.");
        if(source!="auto"&&source!="ja"&&speech=="anime")
            return Ui.T("Anime Whisper 仅识别日语。请选择日语或自动识别，其他语言请用 Turbo 或 Small。","Anime Whisper supports Japanese only. Select Japanese or Auto. Use Turbo or Small for other languages.");
        if(translation=="sakura"&&target!="original"&&
           ((source!="auto"&&source!="ja")||(target!="zh"&&target!="zh-Hant")))
            return Ui.T("SakuraLLM 仅支持日语译为简体或繁体中文。其他语言请用 Hy-MT3-7B。","SakuraLLM translates Japanese into Simplified or Traditional Chinese only. Use Hy-MT3-7B for other languages.");
        return "";
    }
    internal static string EffectiveSource(string speech,string translation,string source,string target){
        return source=="auto"&&(speech=="anime"||speech=="duo"||(translation=="sakura"&&target!="original"))?"ja":source;
    }
    internal static string AsrKey(string file,int track,string speech,string actualSource){
        return file+"|"+track+"|"+speech+"|"+actualSource;
    }
    bool AsrFailed{get{return failedGpuKeys.Count!=0&&clock.Loaded&&
        failedGpuKeys.Contains(AsrKey(clock.FileName,clock.Track,mode,EffectiveSource(mode,mt,lang,targetLang)));}}
    public string ModelHint{
        get{
            string auto=lang=="auto"&&EffectiveSource(mode,mt,lang,targetLang)=="ja"?Ui.T("当前按日语识别。","Japanese speech only. "):"";
            string detail=modelWarning!=""?Display(modelWarning):auto+(targetLang=="original"?
                Ui.T("原文模式只需下载语音识别模型。","Original subtitles only need a speech model."):Ui.T("已有模型立即启用，缺少时点下方下载。","Installed models work now. Download missing ones below."));
            if(mode=="anime"&&modelWarning==""&&targetLang!="original")
                detail=Ui.T("当前按日语识别。真人对白漏听时可试「日语增强」。","Japanese only. For live action, try Japanese Enhanced.");
            if(mode=="duo"&&modelWarning=="")
                detail=!ExtraSpeech?Ui.T("仅日语。复用 Turbo，另需 240 MB。SenseVoice 用 CPU 补听。","Japanese only. Reuses Turbo. SenseVoice adds 240 MB and runs on CPU."):
                    Adaptive?Ui.T("日语增强复听 + Haas，额外约 855 MB。","Cross-check + Haas. Adds 855 MB to Japanese Enhanced."):
                    Ui.T("复用日语增强，另下载约 166 MB。仅处理日语。","Japanese only. Adds 166 MB to Japanese Enhanced.");
            if(ReadJapaneseText&&modelWarning==""&&!Downloading){
                if(TextAlone)detail=Ui.T("可直接使用日文稿。听写需另下载语音模型。","Japanese text is ready. Download speech models for audio.");
                else if(!ready&&!SpeechOnly)detail=Ui.T("有日文稿时可只下载翻译模型。","For Japanese captions, get just the translator.");
            }
            return detail+(mt=="sakura"?Ui.T("\nSakuraLLM 仅限非商用（CC BY-NC-SA 4.0）","\nSakuraLLM is for noncommercial use only (CC BY-NC-SA 4.0)."):"");
        }
    }
    bool Compatible(string speech,string translation,string source,string target){
        string message=ModelConflict(speech,translation,source,target);
        if(message=="")return true;
        MessageBox.Show(message,Ui.T("模型语言限制","Unsupported language combination"));
        return false;
    }
    public void SetModels(string speech,string translation,JapanesePass pass=JapanesePass.Standard){
        if(speech!="duo")pass=JapanesePass.Standard;
        if(Downloading||GpuDownloading||(speech==mode&&translation==mt&&pass==Listening))return;
        if(!SpeechModels.Contains(speech)||!Translators.Contains(translation)||!Compatible(speech,translation,lang,targetLang))return;
        try{File.WriteAllText(Settings,SettingsChoice(speech,translation,pass),Encoding.ASCII);}
        catch(Exception e){Say("无法保存模型选择 · "+e.Message);return;}
        Reset();mode=speech;mt=translation;Listening=pass;modelWarning="";
        RefreshReady();
        Say(ready?"已切换模型":MissingModel);
    }
    public void SetSource(int index){
        if(index<0||index>=Sources.Length)return;
        string source=Sources[index][0];
        if(lang==source||!Compatible(mode,mt,source,targetLang))return;
        lang=source;modelWarning="";SavePrefs();Reset();
    }
    void SavePrefs(){try{File.WriteAllLines(Pref,new[]{Wait?"1":"0",lang,targetLang,Whole?"1":"0",Fast?"1":"0",goal.ToString(),gpuMode});}catch(IOException){}catch(UnauthorizedAccessException){}}
    internal static string TargetCode(Dictionary<string,string> map,string name){
        // Match either display language and use the canonical code. The
        // spoken language and the target never depend on the UI locale.
        if(String.Equals(name,"Original",StringComparison.OrdinalIgnoreCase)||name=="原文")return "original";
        return map.FirstOrDefault(p=>p.Value==name||String.Equals(p.Key,name,StringComparison.OrdinalIgnoreCase)
            ||String.Equals(StatusText.Language(p.Value),name,StringComparison.OrdinalIgnoreCase)).Key;
    }
    public void SetTarget(string name){
        name=name.Trim();
        string code=TargetCode(languages,name);
        if(code==null){
            if(!ValidName(name)){MessageBox.Show(Ui.T("请选择列表中的语言，或输入语言名称，例如 Icelandic（最多 32 个字母或汉字，可含空格与连字符）。","Choose a language or enter its name, such as Icelandic. Use up to 32 letters, spaces or hyphens."),Ui.T("字幕目标语言","Subtitle language"));return;}
            code="custom-"+name;
        }
        if(code!=targetLang){
            if(!Compatible(mode,mt,lang,code)){if(panel!=null)panel.SyncTarget();return;}
            targetLang=code;modelWarning="";SavePrefs();Reset();
            if(!Downloading)RefreshReady();
            Say(!ready&&!Downloading?MissingModel:"字幕目标语言 · "+targetLang);
            if(!ready&&!Downloading&&(panel==null||!panel.Visible))ShowPanel();
        }
        output.Text=Ui.T("目标语言   ","Subtitle language   ")+TargetName;
        if(panel!=null)panel.SyncTarget();
    }
    public bool Whole {get{return full.Checked;}set{full.Checked=value;}}
    public bool Wait {get{return wait.Checked;}set{wait.Checked=value;}}
    public bool CanClean{get{return !clock.Loaded&&worker==null&&!Downloading&&!GpuDownloading;}}
    public bool Downloading{get{return downloader!=null;}}
    public bool GpuDownloading{get{return gpuDownloader!=null;}}
    // Keep in sync with the Python loader. A leftover ready marker alone
    // must never disable the component repair button.
    internal static readonly string[] AsrRuntime={
        "cudart64_12.dll","cublas64_12.dll","cublaslt64_12.dll",
        "cudnn64_9.dll","cudnn_ops64_9.dll","cudnn_adv64_9.dll",
        "cudnn_cnn64_9.dll","cudnn_graph64_9.dll","cudnn_heuristic64_9.dll",
        "cudnn_engines_precompiled64_9.dll","cudnn_engines_runtime_compiled64_9.dll","nvrtc64_120_0.dll",
        "nvrtc-builtins64_128.dll"};
    internal static readonly string[] MtEngine={
        "llama-server.exe","llama-server-impl.dll","llama.dll",
        "ggml-cuda.dll","ggml.dll","ggml-base.dll"};
    internal static readonly string[] MtRuntime={
        "cudart64_12.dll","cublas64_12.dll","cublaslt64_12.dll"};
    internal static bool CheckGpuPackage(string root,string kind){
        string asr=Path.Combine(root,"cuda12.8-cudnn9.10");
        if(kind=="gpu")return File.Exists(Path.Combine(asr,"ready"))&&AsrRuntime.All(x=>File.Exists(Path.Combine(asr,x)));
        string mt=Path.Combine(root,"llama-b13335-cuda12.4");
        string marker=Path.Combine(mt,"ready");
        if(!File.Exists(marker)||!MtEngine.All(x=>File.Exists(Path.Combine(mt,"engine",x))))return false;
        try{
            string selection=File.ReadAllText(marker).Trim();
            if(selection=="shared")return CheckGpuPackage(root,"gpu");
            return selection=="bundled"&&MtRuntime.All(x=>File.Exists(Path.Combine(mt,"runtime",x)));
        }catch(IOException){return false;}catch(UnauthorizedAccessException){return false;}
    }
    DateTime nextGpuCheck=DateTime.MinValue;
    bool speechGpuPresent,translationGpuPresent;
    bool GpuReadyFor(string kind){
        if(DateTime.UtcNow>=nextGpuCheck){
            var root=Path.Combine(Assets,"gpu-runtime");
            speechGpuPresent=CheckGpuPackage(root,"gpu");
            translationGpuPresent=CheckGpuPackage(root,"gpu-translation");
            nextGpuCheck=DateTime.UtcNow.AddSeconds(2);
        }
        return kind=="gpu"?speechGpuPresent:translationGpuPresent;
    }
    internal static string NextGpuComponent(string mode,bool speechReady,bool translationReady=false){
        if(mode=="gpu-assist")return translationReady&&!speechReady?"gpu":"gpu-translation";
        if(mode=="gpu-asr"||((mode=="auto"||mode=="gpu-both")&&!speechReady))return "gpu";
        return "gpu-translation";
    }
    internal static string AfterAsrCrash(string mode){
        return mode=="auto"||mode=="gpu-both"||mode=="gpu-assist"?"gpu-mt":"cpu";
    }
    string GpuKind{get{return NextGpuComponent(gpuMode,GpuReadyFor("gpu"),GpuReadyFor("gpu-translation"));}}
    public bool GpuReady{get{return GpuReadyFor(GpuKind);}}
    public bool SpeechGpuComponent{get{return GpuKind=="gpu";}}
    public string GpuComponent{get{return GpuKind=="gpu"?Ui.T("GPU 识别组件","GPU speech"):Ui.T("GPU 翻译组件","GPU translation");}}
    public bool CanRetryGpu{get{return performance!=null&&performance.gpu_note!=null&&
        performance.gpu_note.EndsWith("已切换 CPU")&&GpuReadyFor("gpu-translation")&&
        (gpuMode=="auto"||gpuMode=="gpu-both"||gpuMode=="gpu-mt"||gpuMode=="gpu-assist");}}
    public string AssistInfo{
        get{
            if(gpuMode!="gpu-assist")return "";
            if(AsrFailed)return Ui.T("本次播放已停止 GPU 辅助识别","GPU assistance stopped for this video.");
            if(performance!=null&&(performance.assist_done>0||!String.IsNullOrWhiteSpace(performance.assist_note)))
                return Display(performance.AssistProgress());
            return Ui.T("GPU 优先翻译，空闲时协助 CPU 识别对白","The GPU translates first and helps with speech when idle.");
        }
    }
    public string GpuStatus{
        get{
            if(GpuDownloading)return Display(gpuStatus);
            if(gpuMode=="cpu")return Ui.T("使用 CPU 识别和翻译","Speech and translation run on the CPU.");
            string note=performance==null?"":Display(performance.gpu_note??"");
            if(AsrFailed)
                note=Ui.T("GPU 识别中断，已改用 CPU 识别","GPU recognition stopped. Using CPU speech.")+(note==""?"":"\n"+note);
            if(!GpuReady){
                string missing=Ui.T("请安装 ","Install ")+GpuComponent;
                if(GpuKind=="gpu"&&GpuReadyFor("gpu-translation"))missing=Ui.T("已安装 GPU 翻译组件，请安装 GPU 识别组件","GPU translation installed. Install GPU speech.");
                string detail=note!=""?note:Display(gpuStatus);
                if(detail==""&&!File.Exists(Path.Combine(Environment.SystemDirectory,"nvcuda.dll")))detail=Ui.T("未检测到 NVIDIA 驱动，当前使用 CPU","NVIDIA driver not detected. Using CPU.");
                return detail==""?missing:missing+"\n"+detail;
            }
            if(note!="")return note;
            if(gpuStatus!="")return Display(gpuStatus);
            if(gpuMode=="gpu-asr")return Ui.T("已选择 GPU 识别 + CPU 翻译，实际设备见性能栏","GPU speech and CPU translation selected. See live usage above.");
            if(gpuMode=="gpu-mt")return Ui.T("已选择 CPU 识别 + GPU 翻译，实际设备见性能栏","CPU speech and GPU translation selected. See live usage above.");
            return Ui.T("GPU 识别和翻译组件已安装，实际设备见性能栏","GPU components installed. See live usage above.");
        }
    }
    public string DeviceMode{
        get{return gpuMode;}
        set{
            if(gpuMode==value||!ValidDevice(value))return;
            gpuMode=value;failedGpuKeys.Clear();
            if(!GpuDownloading)gpuStatus="";
            SavePrefs();Reset();
        }
    }
    internal static string Quote(string s){
        // A drive root such as D:\ must not become the relative path D:.
        s=s.Replace("\"","");
        if(s.EndsWith("\\",StringComparison.Ordinal))s+=".";
        return "\""+s+"\"";
    }
    internal static string TranslationFile(string translation){
        return translation=="sakura"?"sakura.gguf":"Hy-MT3-7B-Q4_K_M.gguf";
    }
    internal static bool SpeechReady(string root,string speech){
        if(speech=="duo")
            return File.Exists(Path.Combine(root,"duo.ready"))&&File.Exists(Path.Combine(root,"turbo","model.bin"))
                &&File.Exists(Path.Combine(root,"sense","model.int8.onnx"))&&File.Exists(Path.Combine(root,"sense","tokens.txt"));
        return File.Exists(Path.Combine(root,speech+".ready"))&&File.Exists(Path.Combine(root,speech,"model.bin"));
    }
    internal static bool ModelsReady(string root,string speech,string translation,string target){
        return SpeechReady(root,speech)&&(target=="original"||File.Exists(Path.Combine(root,TranslationFile(translation))));
    }
    internal static bool TextReady(string root,bool selected,string speech,string translation,string target){
        return selected&&speech=="duo"&&(target=="original"||
            File.Exists(Path.Combine(root,TranslationFile(translation))));
    }
    void RefreshReady(){
        string folder=Path.Combine(Assets,"models");
        ready=ModelsReady(folder,mode,mt,targetLang);
        TextAlone=false;
        if(ExtraSpeech)ready=ready&&SpeechOptions.Ready(Data,Adaptive);
        TextAlone=!ready&&TextReady(folder,ReadJapaneseText,mode,mt,targetLang);
        if(TextAlone)ready=true;
    }
    string MissingModel{get{
        if(ReadJapaneseText&&!SpeechOnly&&!File.Exists(Path.Combine(Assets,"models",TranslationFile(mt))))
            return "有日文稿可点“仅下载翻译”，听写请点“下载或继续下载”";
        if(ExtraSpeech&&!SpeechOptions.Ready(Data,Adaptive))return "点下方“下载或继续下载”准备复听模型";
        return SpeechReady(Path.Combine(Assets,"models"),mode)?"语音模型已保留，请下载 "+(mt=="sakura"?"SakuraLLM":"Hy-MT3-7B")+" 启用翻译":"请下载或导入所选语音模型";
    }}
    string rawStatus="正在打开播放器";
    internal static string Display(string s){
        if(!Ui.English||String.IsNullOrEmpty(s))return s;
        switch(s){
            case "正在打开播放器":return "Opening player";
            case "模型就绪，请打开本地视频":return "Models ready. Open a local video.";
            case "请下载或导入所选语音模型":return "Download or import the selected speech model.";
            case "语音模型已保留，请下载 Hy-MT3-7B 启用翻译":return "Speech ready. Download Hy-MT3-7B to translate.";
            case "语音模型已保留，请下载 SakuraLLM 启用翻译":return "Speech ready. Download SakuraLLM to translate.";
            case "已切换模型":return "Model selection updated";
            case "所选模型不支持当前语言，已切换到通用模型":return "Unsupported language. Using a multilingual model.";
            case "正在检查模型文件":return "Checking model files";
            case "已停止，稍后可继续下载":return "Download paused. You can resume later.";
            case "正在重新尝试 GPU 翻译":return "Retrying GPU translation";
            case "下载已停止，可从原进度继续":return "Download paused. You can resume later.";
            case "另一个窗口正在下载组件":return "Another window is downloading the components.";
            case "正在准备 GPU 组件":return "Preparing GPU components";
            case "GPU 组件下载失败":return "GPU download failed";
            case "GPU 识别组件已就绪，翻译使用 CPU":return "GPU speech ready. Translation uses the CPU.";
            case "GPU 识别组件已就绪":return "GPU speech ready";
            case "GPU 翻译组件已就绪":return "GPU translation ready";
            case "GPU 识别和翻译组件已就绪":return "GPU speech and translation ready";
            case "GPU 组件下载失败，可以重试":return "GPU download failed. Try again.";
            case "模型已就绪":return "Models ready";
            case "下载失败，右键托盘图标查看错误或续传":return "Download failed. Right-click the tray icon for details.";
            case "AI 字幕已关闭":return "AI subtitles are off";
            case "请打开本地视频":return "Open a local video";
            case "正在打开音轨":return "Opening audio track";
            case "GPU 识别中断，正在用 CPU 继续识别":return "GPU speech interrupted. Continuing on CPU.";
            case "AI 进程意外退出，请检查内存和 VC++ 运行库":return "AI stopped. Check memory and the VC++ runtime.";
        }
        const string model="无法保存模型选择 · ",assistant="字幕助手 · ";
        if(s.StartsWith(model,StringComparison.Ordinal))return "Could not save model selection · "+s.Substring(model.Length);
        if(s.StartsWith(assistant,StringComparison.Ordinal))return "Subtitle assistant · "+StatusText.English(s.Substring(assistant.Length));
        return StatusText.English(s);
    }
    string StatusLabel(string raw){
        if(raw.StartsWith("字幕目标语言 · ",StringComparison.Ordinal))
            return Ui.T("字幕目标语言 · ","Subtitle language · ")+TargetName;
        return Display(raw);
    }
    void RefreshStatus(){
        status.Text=StatusLabel(rawStatus);
        string t="Kumo · "+status.Text;
        if(tray!=null)tray.Text=t.Substring(0,Math.Min(62,t.Length));
    }
    void Say(string s,int value=0){
        progress=value;
        if(String.IsNullOrEmpty(s)||s==rawStatus)return;
        rawStatus=s;RefreshStatus();
        if(s!=notice&&clock.Loaded&&s.Length<160)notice=s;
    }
    void Tip(string s){if(tray!=null)tray.ShowBalloonTip(3000,Ui.T("Kumo 本地字幕","Kumo subtitles"),s,ToolTipIcon.Info);}
    void Open(string path){Process.Start(new ProcessStartInfo(path){UseShellExecute=true});}
    void SetDelay(int n){
        if(n!=delay){currentCue.Clear();clock.Epoch++;}
        delay=n;offset.Text=Ui.T("字幕时间   ","Subtitle timing   ")+(n>0?"+":"")+n+" ms";
    }
    bool ShowPanel(){
        try{
            if(panel==null||panel.IsDisposed)panel=new SubtitlePanel(this,tray==null?SystemIcons.Application:tray.Icon);
            panel.UpdateDisplay(clock.FileName,status.Text,progress,ready,Downloading);
            panel.Show();if(panel.WindowState==FormWindowState.Minimized)panel.WindowState=FormWindowState.Normal;
            panel.Activate();return true;
        }catch(Exception ex){
            Startup.Record("字幕面板",ex);
            if(panel!=null){panel.Dispose();panel=null;}
            Tip(Ui.T("字幕面板未能打开，双击图标可重试。诊断已保存到 ","Could not open the panel. Double-click the tray icon to retry. See the log in ")+Path.GetFileName(Release.Data));
            return false;
        }
    }
    public bool HasTray{get{return tray!=null;}}
    void StartInterface(){
        try{
            menu=new ContextMenuStrip();
            tray=new NotifyIcon();InitMenu();
        }catch(Exception e){
            Startup.Record("任务栏图标",e);
            if(tray!=null)try{tray.Dispose();}catch{}
            tray=null;
        }
        if(!ready)Say(MissingModel);
        else Say("模型就绪，请打开本地视频");
        if(!ready||tray==null||modelWarning!="")ShowPanel();
        if(File.Exists(Release.Auto)&&File.GetLastWriteTimeUtc(Release.Auto)<DateTime.UtcNow.AddHours(-24))UpdateUI.Check(true);
    }
    void DisplayLine(string text){
        if(caption!=null&&caption.IsDisposed)caption=null;
        if(DateTime.UtcNow<overlayRetry||(caption==null&&String.IsNullOrEmpty(text)))return;
        try{
            if(caption==null)caption=new Caption();
            caption.Display(target,player.Id,text);
        }catch(Exception ex){
            Startup.Record("字幕显示层",ex);overlayRetry=DateTime.UtcNow.AddSeconds(2);
            if(caption!=null){try{caption.Dispose();}catch{}caption=null;}
            if(!overlayWarned){overlayWarned=true;Tip(Ui.T("字幕显示暂时中断，正在重试。","Subtitle display interrupted. Retrying."));}
        }
    }
    void ReleaseLock(){if(ownsLock){modelLock.ReleaseMutex();ownsLock=false;}}
    public void Install(string folder,bool textOnly=false){
        if(Downloading||GpuDownloading)return;
        if(textOnly&&(!ReadJapaneseText||SpeechOnly))return;
        try{
            try{ownsLock=modelLock.WaitOne(0);}catch(System.Threading.AbandonedMutexException){ownsLock=true;}
            if(!ownsLock){MessageBox.Show(Ui.T("另一个 Kumo 窗口正在准备模型。","Another Kumo window is setting up the models."),"Kumo");return;}
            Reset();ready=false;TextAlone=false;enabled.Checked=true;
            string selection=ModelChoice(mode,mt)+(textOnly?"+text":"");
            File.WriteAllText(Settings,SettingsChoice(mode,mt,Listening),Encoding.ASCII);File.Delete(download);
            downloader=new Worker("download.py",Quote(Assets)+" "+(targetLang=="original"?mode+"+original":selection)+" "+Quote(download)+(folder==null?"":" "+Quote(folder)),Listening,ReadJapaneseText,false,ReuseTrial);
            Say("正在检查模型文件");
        }catch(Exception e){
            ReleaseLock();RefreshReady();
            Say("模型准备失败 · "+e.Message);Tip(status.Text);
        }
    }
    public void StopDownload(){
        if(!Downloading)return;
        downloader.Dispose();downloader=null;ReleaseLock();RefreshReady();Say("已停止，稍后可继续下载");
    }
    public void RetryGpuTranslation(){
        if(Downloading||GpuDownloading||!CanRetryGpu)return;
        // A translation retry must not restart an ASR backend that crashed.
        gpuStatus="";Reset();Say("正在重新尝试 GPU 翻译");
    }
    public void InstallGpu(){
        if(GpuDownloading){
            gpuDownloader.Dispose();gpuDownloader=null;ReleaseLock();
            gpuStatus="下载已停止，可从原进度继续";
            return;
        }
        if(Downloading||gpuMode=="cpu")return;
        if(CanRetryGpu&&GpuReady){RetryGpuTranslation();return;}
        if(!File.Exists(Path.Combine(Environment.SystemDirectory,"nvcuda.dll"))){
            MessageBox.Show(Ui.T("未找到 NVIDIA CUDA 驱动。请安装适合显卡的 NVIDIA 驱动后重试。","No NVIDIA CUDA driver found. Install the driver for your graphics card and try again."),Ui.T("GPU 组件","GPU components"));
            return;
        }
        string detail=GpuKind=="gpu"?Ui.T("从 NVIDIA 下载识别所需的 CUDA 运行库，约 1.56 GB。","Download the CUDA runtime for speech recognition from NVIDIA (about 1.56 GB)."):
            Ui.T("下载 llama.cpp CUDA 翻译引擎，约 388 MB。已有的 CUDA 运行库会先检查复用，必要时另下载约 391 MB 的匹配运行库。","Download the llama.cpp CUDA translation engine (about 388 MB). A compatible CUDA runtime will be reused if available. Otherwise another 391 MB is required.");
        if(MessageBox.Show(detail+Ui.T("\n\n下载期间可以继续播放，组件就绪后可离线使用。","\n\nPlayback can continue during the download. The components work offline once installed."),GpuComponent,
            MessageBoxButtons.OKCancel,MessageBoxIcon.Information)!=DialogResult.OK)return;
        try{
            try{ownsLock=modelLock.WaitOne(0);}catch(System.Threading.AbandonedMutexException){ownsLock=true;}
            if(!ownsLock){gpuStatus="另一个窗口正在下载组件";return;}
            File.Delete(gpuJob);
            gpuInstallKind=GpuKind;
            gpuDownloader=new Worker("download.py",Quote(Assets)+" "+gpuInstallKind+" "+Quote(gpuJob));
            gpuStatus="正在准备 GPU 组件";
        }catch(Exception e){ReleaseLock();gpuStatus="GPU 组件下载失败";Startup.Record("GPU 组件下载",e);}
    }
    void PollGpu(){
        if(!GpuDownloading)return;
        Snapshot state=File.Exists(gpuJob)?Snapshot.Parse(File.ReadAllText(gpuJob,Encoding.UTF8)):null;
        if(state!=null)gpuStatus=state.message+(state.done||state.error?"":" · "+state.progress+"%");
        if(!gpuDownloader.Proc.HasExited)return;
        nextGpuCheck=DateTime.MinValue;
        bool done=gpuDownloader.Proc.ExitCode==0&&GpuReadyFor(gpuInstallKind);
        gpuDownloader.Dispose();gpuDownloader=null;ReleaseLock();
        if(done){
            gpuStatus=gpuInstallKind=="gpu"&&gpuMode=="gpu-asr"?"GPU 识别组件已就绪，翻译使用 CPU":(gpuInstallKind=="gpu"?"GPU 识别":"GPU 翻译")+"组件已就绪";
            failedGpuKeys.Clear();
            if(gpuMode=="gpu-both"||gpuMode=="auto"||gpuMode=="gpu-assist"){
                if(GpuReady)gpuStatus="GPU 识别和翻译组件已就绪";
                Reset();
            }else if(gpuMode!="cpu"&&GpuKind==gpuInstallKind)Reset();
        }else if(state==null||!state.error)gpuStatus="GPU 组件下载失败，可以重试";
        Tip(Display(gpuStatus));
    }
    readonly List<Action> menuLabels=new List<Action>();
    void LabelItem(ToolStripItem item,string zh,string en){
        menuLabels.Add(()=>item.Text=Ui.T(zh,en));
    }
    void AddAction(ToolStripItemCollection items,string zh,string en,EventHandler click){
        LabelItem(items.Add(zh,null,click),zh,en);
    }
    void RefreshMenu(){
        foreach(var apply in menuLabels)apply();
        output.Text=Ui.T("目标语言   ","Subtitle language   ")+TargetName;
        SetDelay(delay);
        RefreshStatus();
    }
    public void SetEnglish(bool english){
        if(Ui.English==english)return;
        bool saved=Ui.Choose(english);
        RefreshMenu();
        if(caption!=null&&!caption.IsDisposed)caption.Text=Ui.T("Kumo AI 字幕","Kumo AI subtitles");
        if(panel!=null&&!panel.IsDisposed){
            panel.ApplyLanguage();
            panel.UpdateDisplay(clock.FileName,status.Text,progress,ready,Downloading);
        }
        if(!saved)MessageBox.Show(Ui.T("未能保存界面语言，本次运行仍会生效。","Could not save the interface language. It will apply for this session."),"Kumo");
        else Tip(Ui.T("界面语言已更改。重新打开 Kumo 后，播放器菜单也会切换。","Kumo language changed. Reopen Kumo to switch the MPC-HC menus."));
    }
    void InitMenu(){
        tray.Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        tray.ContextMenuStrip=menu;
        status.Enabled=false;menu.Items.Add(status);
        AddAction(menu.Items,"字幕面板与模型下载…","Subtitle panel and models…",(s,e)=>ShowPanel());
        var locale=new ToolStripMenuItem("Language / 界面语言");
        var en=new ToolStripMenuItem("English");
        var zh=new ToolStripMenuItem("简体中文");
        en.Click+=(s,e)=>SetEnglish(true);
        zh.Click+=(s,e)=>SetEnglish(false);
        locale.DropDownItems.Add(en);locale.DropDownItems.Add(zh);
        menuLabels.Add(()=>{en.Checked=Ui.English;zh.Checked=!Ui.English;});
        menu.Items.Add(locale);
        menu.Items.Add(new ToolStripSeparator());menu.Items.Add(enabled);
        LabelItem(enabled,"启用 AI 多语字幕","Enable AI subtitles");
        LabelItem(wait,"等字幕就绪再播","Wait for subtitles before playback");
        LabelItem(full,"持续预译整片并保存 SRT","Process the entire video and save SRT");
        LabelItem(fast,"高性能预读","High-performance processing");
        LabelItem(replay,"回看最近已译对白","Replay last subtitled line");
        enabled.Click+=(s,e)=>{Reset();if(enabled.Checked&&!ready)ShowPanel();};
        menu.Items.Add(wait);menu.Items.Add(full);menu.Items.Add(fast);
        menu.Items.Add(replay);replay.Click+=(s,e)=>Replay();
        menu.Opening+=(s,e)=>replay.Enabled=CanReplay;
        var langs=new ToolStripMenuItem("对白语言");
        LabelItem(langs,"对白语言","Spoken language");
        foreach(var x in Sources){
            var item=new ToolStripMenuItem(x[1]);
            menuLabels.Add(()=>item.Text=LanguageName(x[1]));
            item.Click+=(s,e)=>SetSource(langs.DropDownItems.IndexOf(item));
            langs.DropDownOpening+=(s,e)=>item.Checked=x[0]==lang;
            langs.DropDownItems.Add(item);
        }
        menu.Items.Add(langs);
        foreach(var code in languages.Keys.Take(12)){
            var item=new ToolStripMenuItem();
            menuLabels.Add(()=>item.Text=LanguageName(languages[code]));
            item.Click+=(s,e)=>SetTarget(code);
            output.DropDownOpening+=(s,e)=>item.Checked=code==targetLang;
            output.DropDownItems.Add(item);
        }
        AddAction(output.DropDownItems,"全部语言与自定义…","All languages and custom…",(s,e)=>{if(ShowPanel())panel.FocusTarget();});
        menu.Items.Add(output);SetDelay(0);
        AddAction(offset.DropDownItems,"提前 100 ms","100 ms earlier",(s,e)=>SetDelay(delay-100));
        AddAction(offset.DropDownItems,"推迟 100 ms","100 ms later",(s,e)=>SetDelay(delay+100));
        AddAction(offset.DropDownItems,"恢复同步","Reset timing",(s,e)=>SetDelay(0));menu.Items.Add(offset);
        AddAction(menu.Items,"打开字幕文件夹","Open subtitle folder",(s,e)=>Open(OutDir));
        AddAction(menu.Items,"编辑人名和术语表…","Edit names and glossary…",(s,e)=>{
            string terms=Path.Combine(Data,"terms.txt");if(!File.Exists(terms))File.WriteAllText(terms,"",Encoding.UTF8);
            Process.Start("notepad.exe",Quote(terms));Tip(Ui.T("每行填写原名和译名，保存后点“重新加载字幕”。使用前 400 字。","Enter one name and its translation per line. Save, then choose Reload subtitles. Only the first 400 characters are used."));
        });
        AddAction(menu.Items,"重新加载字幕","Reload subtitles",(s,e)=>Reset());
        menu.Items.Add(new ToolStripSeparator());
        AddAction(menu.Items,"查看最近错误","View latest error",(s,e)=>{
            var logs=Directory.GetFiles(Run,"*.log").OrderByDescending(x=>File.GetLastWriteTimeUtc(x)).ToArray();
            if(logs.Length>0)Open(logs[0]);else if(File.Exists(Startup.Log))Open(Startup.Log);else Tip(Ui.T("本次运行还没有错误日志。","No error log for this session."));
        });
        AddAction(menu.Items,"检查更新…","Check for updates…",(s,e)=>UpdateUI.Check(false));
        var auto=new ToolStripMenuItem("启动时检查更新"){Checked=File.Exists(Release.Auto),CheckOnClick=true};
        auto.Click+=(s,e)=>{try{if(auto.Checked){File.WriteAllText(Release.Auto,"1");UpdateUI.Check(false);}else File.Delete(Release.Auto);}
            catch(Exception ex){auto.Checked=File.Exists(Release.Auto);MessageBox.Show(ex.Message,"Kumo");}};
        menu.Items.Add(auto);
        LabelItem(auto,"启动时检查更新","Check for updates at startup");
        AddAction(menu.Items,"使用说明","User guide",(s,e)=>Open(Path.Combine(Runtime,"使用说明.txt")));
        AddAction(menu.Items,"退出字幕助手","Exit subtitle assistant",(s,e)=>Application.ExitThread());
        tray.DoubleClick+=(s,e)=>ShowPanel();
        RefreshMenu();
        tray.Visible=true;
    }
    public Host(Process mpc,PlayerEndpoint endpoint){
        player=mpc;Handle=endpoint.Handle;
        Directory.CreateDirectory(Run);Directory.CreateDirectory(OutDir);
        var config=ReadPreferences(Pref);
        if(config.Length>=2){
            if(config.Length>=3&&(languages.ContainsKey(config[2])||(config[2].StartsWith("custom-")&&ValidName(config[2].Substring(7)))))targetLang=config[2];
            Wait=config[0]=="1";
            Whole=config.Length<4||config[3]!="0";
            Fast=config.Length<5||config[4]!="0";
            if(config.Length>5&&(config[5]=="30"||config[5]=="60"||config[5]=="120"))goal=int.Parse(config[5]);
            if(config.Length>6&&ValidDevice(config[6]))gpuMode=config[6];
            if(System.Text.RegularExpressions.Regex.IsMatch(config[1],"^(auto|[a-z]{2})$"))lang=config[1];
        }
        if(SourceIndex<0)Sources=Sources.Concat(new[]{new[]{lang,languages.ContainsKey(lang)?languages[lang]:lang}}).ToArray();
        wait.CheckedChanged+=(s,e)=>{clock.Buffer.Seek();SavePrefs();};
        full.CheckedChanged+=(s,e)=>SavePrefs();
        fast.CheckedChanged+=(s,e)=>{Reset();SavePrefs();};
        if(File.Exists(Settings)){
            Listening=ParseSettings(File.ReadAllText(Settings),out mode,out mt);
            if(ModelConflict(mode,mt,lang,targetLang)!=""){
                if((mode=="anime"||mode=="duo")&&lang!="auto"&&lang!="ja")mode="turbo";
                if(ModelConflict(mode,mt,lang,targetLang)!="")mt="hy";
                modelWarning="所选模型不支持当前语言，已切换到通用模型";
                if(mode!="duo")Listening=JapanesePass.Standard;
                try{File.WriteAllText(Settings,SettingsChoice(mode,mt,Listening),Encoding.ASCII);}
                catch(IOException){}catch(UnauthorizedAccessException){}
            }
            RefreshReady();
        }
        modelLock=new System.Threading.Mutex(false,@"Local\KumoModelInstall21");
        endpoint.Owner=this;
        timer.Tick+=(s,e)=>{
            if(busy)return;busy=true;
            try{Tick();}
            catch(Exception ex){Say("字幕助手 · "+ex.Message);}
            finally{busy=false;}
        };
        timer.Start();
    }
    internal void Receive(ref Message m){
        m.Result=IntPtr.Zero;
        if(m.LParam==IntPtr.Zero||player==null)return;
        int pid;GetWindowThreadProcessId(m.WParam,out pid);if(pid!=player.Id)return;
        Packet p=(Packet)Marshal.PtrToStructure(m.LParam,typeof(Packet));
        if(p.bytes<2||p.bytes>4194304||p.data==IntPtr.Zero||p.bytes%2!=0)return;
        string msg=Marshal.PtrToStringUni(p.data,p.bytes/2).TrimEnd('\0');
        uint cmd=(uint)p.cmd.ToInt64();
        try{
            if(cmd==0x50000000){target=m.WParam;clock.Refresh=true;}
            else if(cmd==0x5000000B){target=IntPtr.Zero;clock.Receive(0x50000001,"0");}
            else clock.Receive(cmd,msg);
            if(trace&&(cmd==0x50000000||cmd==0x50000001||cmd==0x50000002||cmd==0x50000008||cmd==0x50000003))
                File.AppendAllText(Path.Combine(Data,"playback.log"),DateTime.UtcNow.ToString("HH:mm:ss.fff")+" "+cmd.ToString("X")+" "+(cmd==0x50000003?"media":msg)+Environment.NewLine);
            m.Result=new IntPtr(1);
        }catch(ArgumentException){}catch(IOException){}
    }
    bool Send(uint cmd,string value=""){
        if(target==IntPtr.Zero||cmd==0)return false;
        var p=new Packet{cmd=new IntPtr((long)cmd),bytes=2*(value.Length+1),data=Marshal.StringToHGlobalUni(value)};
        IntPtr result;
        try{return SendMessageTimeout(target,74,Handle,ref p,2,160,out result)!=IntPtr.Zero;}
        finally{Marshal.FreeHGlobal(p.data);}
    }
    void SendBuffer(uint command){if(command!=0)clock.Buffer.Dispatch(command,c=>Send(c));}
    void ReleasePause(){SendBuffer(clock.Buffer.Release(clock.PlaybackMode));}
    void Reset(){
        ReleasePause();
        if(worker!=null){worker.Dispose();worker=null;}
        currentCue.Clear();
        performance=null;lastEpoch=-1;working="";job="";last=DateTime.MinValue;snap=new Snapshot();if(caption!=null)caption.Hide();overlayWarned=false;overlayRetry=DateTime.MinValue;readyTicks=0;
    }
    void SetPos(){
        string path=Path.ChangeExtension(job,".pos");
        File.WriteAllText(path,clock.WorkerPosition(Whole,delay,Wait,goal,WaitForReview),Encoding.ASCII);
    }
    void UpdateText(){
        DateTime stamp=File.GetLastWriteTimeUtc(job);
        if(stamp==last||!File.Exists(job))return;
        var state=Snapshot.Parse(File.ReadAllText(job,Encoding.UTF8));
        bool firstLine=(snap.rows==null||snap.rows.Length==0)&&state.rows!=null&&state.rows.Length>0;
        last=stamp;snap=state;Say(snap.message,snap.progress);
        if(firstLine&&snap.Replay(clock.Time,delay)>=0&&snap.At(MediaClock.Shift(clock.Time,delay))=="")
            Tip(Ui.T("首批字幕已生成。双击托盘图标可回看已译对白，或启用缓冲后播放。","First subtitles ready. Double-click the tray icon to replay a line or wait for subtitles before playback."));
        if(snap.error){Tip(Display(snap.message));ReleasePause();}
    }
    void Tick(){
        if(player.HasExited){Application.ExitThread();return;}
        // No active subtitle task is required to finish a pending resume.
        SendBuffer(clock.Buffer.RetryResume(clock.PlaybackMode));
        iteration++;
        if(iteration%6==1&&UpdateUI.Closing()){
            player.Refresh();
            player.CloseMainWindow();
            return;
        }
        if(iteration%25==0&&job!="")try{
            string path=Path.ChangeExtension(job,".perf");
            if(File.Exists(path))performance=new JavaScriptSerializer().Deserialize<PerformanceData>(File.ReadAllText(path));
        }catch(IOException){}catch(ArgumentException){}
        if(!initialized){initialized=true;StartInterface();}
        if(iteration%15==0){
            int owner;
            if(target==IntPtr.Zero||GetWindowThreadProcessId(target,out owner)==0||owner!=player.Id){
                player.Refresh();target=player.MainWindowHandle;clock.Refresh=true;
            }
        }
        if(target!=IntPtr.Zero){
            if(clock.Refresh||iteration%25==0){
                clock.Refresh=false;Send(0xA0003002);
                if(clock.NeedList)Send(0xA0003003);
                if(clock.Loaded)Send(0xA0003007);
            }
            if(clock.Loaded)Send(0xA0003004);
            if(notice!=""&&iteration%15==0){Send(0xA0005001,"AI · "+StatusLabel(notice));notice="";}
        }
        if(panel!=null&&panel.Visible&&iteration%3==0)panel.UpdateDisplay(clock.FileName,status.Text,progress,ready,Downloading);
        if(iteration%6==1)PollGpu();
        if(Downloading){
            if(File.Exists(download)){
                Snapshot s=Snapshot.Parse(File.ReadAllText(download,Encoding.UTF8));
                Say(s.message,s.progress);
            }
            if(downloader.Proc.HasExited){
                bool installed=downloader.Proc.ExitCode==0;
                downloader.Dispose();downloader=null;ReleaseLock();
                // An optional model transfer can fail while the installed
                // translator and a local text track remain fully usable.
                RefreshReady();
                if(installed&&ready)Say(TextAlone?"可读取日文字幕，听写需另下载模型":"模型已就绪",100);
                else if(installed)Say(MissingModel);
                else if(!rawStatus.Contains("失败"))Say("下载失败，右键托盘图标查看错误或续传");
                Tip(status.Text);
            }
            return;
        }
        if(!ready||!enabled.Checked||clock.FileName==""||!clock.Loaded){
            if(working!="")Reset();
            if(!enabled.Checked)Say("AI 字幕已关闭");
            else if(ready)Say(TextAlone?"可读取日文字幕，听写需另下载模型":"请打开本地视频");
            return;
        }
        string source=EffectiveSource(mode,mt,lang,targetLang);
        string translationArgs=options.Arguments(targetLang,source);
        string asrKey=AsrKey(clock.FileName,clock.Track,mode,source);
        string key=clock.FileName+"|"+clock.Track+"|"+mode+"|"+lang+"|"+targetLang+"|"+mt+"|"+translationArgs;
        if(working!=""&&working!=key)Reset();
        if(working==""){
            if(++readyTicks<3)return;
            job=Path.Combine(Run,Guid.NewGuid().ToString("N")+".json");
            SetPos();
            string device=failedGpuKeys.Contains(asrKey)?AfterAsrCrash(gpuMode):gpuMode;
            worker=new Worker("live.py",Quote(clock.FileName)+" "+clock.Track+" "+Quote(job)+" "+source+" "+Quote(Assets)+" "+mode+" "+Quote(targetLang)+" "+(Fast?"fast":"balanced")+" "+device+" "+mt+" "+translationArgs,Listening,ReadJapaneseText,TextAlone,ReuseTrial);
            startedAt=DateTime.UtcNow;working=key;Say("正在打开音轨");
        }
        if(worker!=null){
            if(iteration%3==0||lastEpoch!=clock.Epoch)SetPos();
            UpdateText();
            if(worker.Proc.HasExited){
                UpdateText();
                if(!snap.done&&!snap.error){
                    if(File.Exists(Path.ChangeExtension(job,".gpu"))&&failedGpuKeys.Add(asrKey)){
                        Reset();Say("GPU 识别中断，正在用 CPU 继续识别");return;
                    }
                    snap.error=true;Say("AI 进程意外退出，请检查内存和 VC++ 运行库");Tip(status.Text);ReleasePause();
                }
                worker.Dispose();worker=null;
            }
        }
        if(lastEpoch!=clock.Epoch){lastEpoch=clock.Epoch;clock.Buffer.Seek();}
        bool quality=WaitForReview;
        double at=BufferTime;
        bool available=snap.Buffered(at,quality);
        bool timedOut=clock.Buffer.TimedOut;
        uint action=clock.Buffer.Update(clock.PlaybackMode==0,snap,at,clock.Duration,Wait,goal,quality,Environment.TickCount);
        SendBuffer(action);
        if(!timedOut&&clock.Buffer.TimedOut)Send(0xA0005001,Ui.T("审校超时，已恢复播放","Review timed out. Playback resumed."));
        string line=currentCue.Read(snap,clock,delay,!quality||available||snap.error||clock.Buffer.Bypassing);
        DisplayLine(line);
        if(iteration%25==0&&!snap.error&&!snap.done&&line.Length==0){
            double elapsed=(DateTime.UtcNow-startedAt).TotalSeconds;
            if(clock.Buffer.Waiting){
                string amount=!Wait||goal==0?Ui.T("当前段","Current segment"):FormatTime(snap.Ahead(at,quality))+" / "+FormatTime(goal);
                Send(0xA0005001,(quality?Ui.T("等待审校 ","Waiting for review "):Ui.T("AI 缓冲 ","Buffering subtitles "))+amount+Ui.T(" · 点击播放可跳过"," · Press Play to skip"));
            }else if(!available&&elapsed>2&&iteration%100==0)
                Send(0xA0005001,Ui.T("AI 正在准备字幕 · 暂停时仍会继续","Preparing subtitles · Processing continues while paused"));
        }
    }
    public void Dispose(){
        SavePrefs();
        timer.Stop();timer.Dispose();Reset();StopDownload();
        if(GpuDownloading){gpuDownloader.Dispose();gpuDownloader=null;ReleaseLock();}
        modelLock.Dispose();
        if(tray!=null){tray.Visible=false;tray.Dispose();}
        if(menu!=null)menu.Dispose();
        if(panel!=null)panel.Dispose();
        if(caption!=null)caption.Dispose();
        try{foreach(var f in Directory.GetFiles(Run))File.Delete(f);Directory.Delete(Run);}catch(IOException){}
    }
    static Process Launch(string[] args,IntPtr handle){
        string files=string.Join(" ",args.Where(x=>File.Exists(x)).Select(x=>Quote(Path.GetFullPath(x))).ToArray());
        string ipc=handle==IntPtr.Zero?"":"/slave "+unchecked((int)handle.ToInt64())+" ";
        string settings=Path.ChangeExtension(Engine,".ini");
        try{PlayerLocale.Prepare(settings,Ui.English,handle!=IntPtr.Zero);}
        catch(Exception ex){Startup.Record("MPC-HC settings",ex);}
        return Process.Start(new ProcessStartInfo(Engine,"/new "+ipc+files){WorkingDirectory=Path.GetDirectoryName(Engine),UseShellExecute=false});
    }
    [STAThread] static void Main(string[] args){
        bool helper=args.Length==1&&args[0]=="--finish-update";
        bool started=false;
        try{
            SetProcessDPIAware();
            if(helper){Startup.Stage="应用更新";Application.EnableVisualStyles();UpdateUI.Finish();return;}
            if(UpdateUI.Closing())return;
            Startup.Stage="字幕组件";
            Root=Bundled.Materialize(Data);
            Startup.Stage="播放器通信";
            Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
            using(var endpoint=new PlayerEndpoint()){
                Startup.Stage="启动 MPC-HC";
                using(var mpc=Launch(args,endpoint.Handle)){
                    started=true;
                    Startup.Stage="启动字幕助手";
                    using(var host=new Host(mpc,endpoint)){
                        Startup.Stage="字幕消息循环";
                        Application.Run();
                        Startup.Stage="关闭字幕助手";
                        endpoint.Owner=null;
                    }
                }
            }
            SubtitleStorage.OnExit();
        }catch(Exception ex){
            Startup.Record(Startup.Stage,ex);
            if(!helper&&!started&&(Startup.Stage=="播放器通信"||Startup.Stage=="字幕组件")){
                try{using(var fallback=Launch(args,IntPtr.Zero)){started=true;}}
                catch(Exception e){Startup.Record("独立播放",e);}
            }
            string note=started&&Startup.Stage!="准备更新"&&Startup.Stage!="关闭字幕助手"?
                Ui.T("已启动播放器，字幕助手未能正常运行。","The player started, but the subtitle assistant could not run."):Startup.Failure();
            MessageBox.Show(note+"\n"+ex.Message+Ui.T("\n\n诊断记录\n","\n\nDiagnostic log\n")+Startup.Log,"Kumo "+Release.Short(Assembly.GetExecutingAssembly().GetName().Version),MessageBoxButtons.OK,MessageBoxIcon.Warning);
        }
    }
}
