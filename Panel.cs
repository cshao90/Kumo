using System;
using System.Drawing;
using System.Windows.Forms;
using System.IO;
using System.Diagnostics;

sealed class SubtitlePanel:Form {
    readonly Label status=new Label(), title=new Label();
    readonly ProgressBar progress=new ProgressBar();
    readonly ComboBox speech=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList};
    readonly ComboBox translation=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList};
    readonly ComboBox style=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList};
    readonly ComboBox policy=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList};
    readonly ComboBox review=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList};
    readonly ToolTip reviewTip=new ToolTip();
    readonly Label reviewInfo=new Label{AutoEllipsis=true};
    readonly ComboBox source=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList};
    readonly Label modelHint=new Label();
    readonly Button download=new Button(),import=new Button();
    readonly CheckBox wait=new CheckBox(),full=new CheckBox();
    readonly Host host;
    readonly Label performance=new Label(),recognition=new Label{AutoEllipsis=true};
    readonly Label buffer=new Label{AutoEllipsis=true};
    readonly CheckBox fast=new CheckBox();
    readonly Button replay=new Button();
    readonly ComboBox device=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList};
    static readonly string[] Modes=Host.DeviceModes;
    readonly Button gpuInstall=new Button();
    readonly Label gpuStatus=new Label{AutoEllipsis=true};
    readonly Label assist=new Label{AutoEllipsis=true};
    readonly LinkLabel retryTranslation=new LinkLabel{Visible=false};
    readonly ComboBox goal=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList};
    bool syncing;
    readonly ComboBox target=new ComboBox();
    public void SyncTarget(){target.Text=host.TargetName;SyncTranslation();}
    public void FocusTarget(){target.Focus();target.SelectAll();}
    internal SubtitlePanel(Host h,Icon icon){
        host=h;Icon=icon;Text="Kumo  ·  本地多语字幕";
        Font=new Font("Microsoft YaHei UI",9f);
        ClientSize=new Size(474,709);
        FormBorderStyle=FormBorderStyle.FixedDialog;
        MaximizeBox=false;StartPosition=FormStartPosition.CenterScreen;DoubleBuffered=true;
        MakeLabel(title,"打开本地视频后自动识别对白",20,16,435,24);
        title.AutoEllipsis=true;title.Font=new Font(Font,FontStyle.Bold);
        MakeLabel(status,"请选择模型",20,45,435,24);
        progress.SetBounds(21,73,430,10);Controls.Add(progress);
        MakeLabel(new Label(),"对白语言",20,98,62,24);
        source.SetBounds(82,94,96,28);source.Items.AddRange(host.SourceNames);Controls.Add(source);
        MakeLabel(new Label(),"目标语言",187,98,62,24);
        target.MaxLength=32;target.MaxDropDownItems=12;target.IntegralHeight=true;
        target.SetBounds(249,94,134,28);target.DropDownWidth=202;target.Items.AddRange(host.Languages);Controls.Add(target);
        var apply=new Button();AddButton(apply,"应用",390,90,62);
        apply.Click+=(s,e)=>host.SetTarget(target.Text);
        target.KeyDown+=(s,e)=>{if(e.KeyCode==Keys.Enter){e.SuppressKeyPress=true;host.SetTarget(target.Text);}};
        MakeLabel(new Label(),"目标语言可手动输入，点“应用”切换。选“原文”只识别对白。",20,128,434,24);
        var box=new GroupBox{Text="离线模型",Left=20,Top=157,Width=432,Height=129};
        Controls.Add(box);
        box.Controls.Add(new Label{Left=13,Top=24,Width=65,Height=23,Text="语音识别"});
        speech.SetBounds(80,20,338,27);
        speech.Items.AddRange(new object[]{"Whisper Large v3 Turbo（多语种 · 1.62 GB）","Whisper Small（多语种 · 0.49 GB）","Anime Whisper（仅日语 · 0.77 GB）"});
        box.Controls.Add(speech);
        box.Controls.Add(new Label{Left=13,Top=55,Width=65,Height=23,Text="字幕翻译"});
        translation.SetBounds(80,51,338,27);
        translation.Items.AddRange(new object[]{"Hy-MT3-7B（多语种 · 5.15 GB）","SakuraLLM 7B（日语译中文 · 4.25 GB）"});
        box.Controls.Add(translation);
        modelHint.SetBounds(13,82,406,43);box.Controls.Add(modelHint);
        SyncModels();
        source.SelectedIndexChanged+=(s,e)=>{if(!syncing){host.SetSource(source.SelectedIndex);SyncModels();}};
        speech.SelectedIndexChanged+=(s,e)=>ChangeModels();
        translation.SelectedIndexChanged+=(s,e)=>ChangeModels();
        MakeLabel(new Label(),"翻译风格",22,296,65,23);
        style.SetBounds(89,292,89,28);style.Items.AddRange(new object[]{"自然意译","忠实翻译"});Controls.Add(style);
        review.SetBounds(184,292,145,28);review.AccessibleName="字幕审校";
        review.Items.AddRange(new object[]{"关闭审校","重点审校","语义审校（实验）","复译优先（实验）"});Controls.Add(review);
        reviewTip.SetToolTip(review,"重点审校只检查可疑句。语义审校采取保守策略，结合前后文核对人物关系和语意。\n复译优先更倾向于采用结合上下文的复译，可能误改正确的初译。\n两种实验模式均使用当前翻译模型，可能更耗时。仅适用于日语译成简体或繁体中文，其他语言译成中文时沿用普通审校。");
        Disposed+=(s,e)=>reviewTip.Dispose();
        policy.SetBounds(335,292,116,28);policy.Items.AddRange(new object[]{"流畅优先","质量优先"});Controls.Add(policy);
        style.SelectedIndexChanged+=(s,e)=>ChangeTranslation();
        review.SelectedIndexChanged+=(s,e)=>ChangeTranslation();
        policy.SelectedIndexChanged+=(s,e)=>ChangeTranslation();
        MakeLabel(reviewInfo,"",22,323,429,21);
        SyncTarget();
        MakeLabel(recognition,"",22,351,429,20);
        MakeLabel(buffer,"",22,372,429,20);
        MakeLabel(performance,"",22,393,430,42);
        buffer.ForeColor=Color.FromArgb(12,102,94);
        full.SetBounds(22,539,430,25);full.Text="持续识别并预译整片，完成后保存 SRT（暂停时继续）";
        fast.SetBounds(22,564,430,25);fast.Text="高性能预读（根据 CPU 和内存自动并行）";
        wait.SetBounds(22,593,130,25);wait.Text="缓冲后播放";
        goal.Items.AddRange(new object[]{"当前段","30 秒","60 秒","120 秒"});
        goal.SetBounds(155,592,118,27);Controls.Add(goal);
        goal.SelectedIndexChanged+=(s,e)=>{if(!syncing&&goal.SelectedIndex>=0)host.Goal=new[]{0,30,60,120}[goal.SelectedIndex];};
        AddButton(replay,"回看最近已译对白",283,589,169);
        replay.Click+=(s,e)=>host.Replay();
        wait.CheckedChanged+=(s,e)=>{if(!syncing)host.Wait=wait.Checked;goal.Enabled=wait.Checked;};
        full.CheckedChanged+=(s,e)=>{if(!syncing)host.Whole=full.Checked;};
        fast.CheckedChanged+=(s,e)=>{if(!syncing)host.Fast=fast.Checked;};
        Controls.Add(wait);Controls.Add(full);Controls.Add(fast);
        MakeLabel(new Label(),"Kumo 2.3.4",20,633,125,23);
        var storage=new Button();AddButton(storage,"字幕存储…",188,625,135);
        storage.Click+=(s,e)=>{try{SubtitleStorage.Show(host,this);}catch(Exception ex){MessageBox.Show(this,ex.Message,"字幕存储");}};
        var update=new Button();AddButton(update,"检查更新…",335,625,117);
        update.Click+=(s,e)=>UpdateUI.Check(false);
        AddButton(download,"下载并启用",20,662,159);
        download.Click+=(s,e)=>{if(host.Downloading)host.StopDownload();else host.Install(null);};
        AddButton(import,"导入模型…",188,662,120);
        import.Click+=(s,e)=>{
            using(var dlg=new FolderBrowserDialog{Description="选择含 "+(host.SpeechOnly?"":Host.TranslationFile(host.TranslationMode)+" 及 ")+host.SpeechMode+" 语音模型目录的文件夹"}){
                if(dlg.ShowDialog(this)==DialogResult.OK)host.Install(dlg.SelectedPath);
            }
        };
        Button hide=new Button();AddButton(hide,"返回播放器",317,662,135);hide.Click+=(s,e)=>ReturnToPlayer();
        FormClosing+=(s,e)=>{if(e.CloseReason==CloseReason.UserClosing){e.Cancel=true;ReturnToPlayer();}};
        MakeLabel(new Label(),"字幕设备",22,444,65,23);
        device.Items.AddRange(new object[]{"自动（GPU 识别优先）","GPU 识别 + CPU 翻译","仅 CPU","GPU 识别和翻译","CPU 识别 + GPU 翻译","CPU 主识别 + GPU 协助"});
        device.SetBounds(88,441,196,28);device.DropDownWidth=220;Controls.Add(device);
        device.SelectedIndex=Array.IndexOf(Modes,host.DeviceMode);
        device.SelectedIndexChanged+=(s,e)=>{if(!syncing&&device.SelectedIndex>=0)host.DeviceMode=Modes[device.SelectedIndex];};
        AddButton(gpuInstall,"安装 GPU 翻译组件…",290,438,161);
        gpuInstall.Click+=(s,e)=>host.InstallGpu();
        MakeLabel(gpuStatus,host.GpuStatus,22,474,429,41);
        MakeLabel(assist,host.AssistInfo,22,516,429,21);
        assist.ForeColor=buffer.ForeColor;
        MakeLabel(retryTranslation,"重试 GPU 翻译",348,516,103,21);
        retryTranslation.LinkClicked+=(s,e)=>host.RetryGpuTranslation();
        AutoScaleDimensions=new SizeF(96F,96F);AutoScaleMode=AutoScaleMode.Dpi;
    }
    protected override void OnLoad(EventArgs e){
        base.OnLoad(e);
        // Use the actual scaled control extents. Windows can cap the initial
        // window height before OnLoad on a small, high-DPI display.
        Rectangle area=Screen.FromControl(this).WorkingArea;
        int visibleHeight=area.Height-8;
        if(Height<=visibleHeight&&download.Bottom<=ClientSize.Height&&Width<=area.Width)return;
        AutoScroll=true;
        AutoScrollMinSize=new Size(download.Left+gpuInstall.Right,download.Bottom+12);
        Width=Math.Min(Width+SystemInformation.VerticalScrollBarWidth,area.Width);
        Height=Math.Min(Height,visibleHeight);
        Location=new Point(area.Left+(area.Width-Width)/2,area.Top+(area.Height-Height)/2);
    }
    void ChangeTranslation(){
        if(syncing||style.SelectedIndex<0||review.SelectedIndex<0||policy.SelectedIndex<0)return;
        host.SetTranslation(style.SelectedIndex==1,(ReviewMode)review.SelectedIndex,policy.SelectedIndex==1);
        SyncTranslation();
    }
    void SyncTranslation(){
        syncing=true;
        try{
            bool active=host.ChineseTarget;
            Select(style,host.Faithful?1:0);SetEnabled(style,active);
            Select(review,active?(int)host.Review:0);SetEnabled(review,active);
            Select(policy,host.Quality?1:0);SetEnabled(policy,active&&host.Review!=ReviewMode.Off);
            SetText(reviewInfo,host.ReviewInfo);
        }finally{syncing=false;}
    }
    void ReturnToPlayer(){if(host.HasTray)Hide();else WindowState=FormWindowState.Minimized;}
    void MakeLabel(Label l,string s,int x,int y,int w,int h){l.Text=s;l.SetBounds(x,y,w,h);Controls.Add(l);}
    void AddButton(Button b,string s,int x,int y,int w){b.Text=s;b.SetBounds(x,y,w,33);Controls.Add(b);}
    static void SetText(Control control,string value){if(control.Text!=value)control.Text=value;}
    static void SetEnabled(Control control,bool value){if(control.Enabled!=value)control.Enabled=value;}
    static void SetChecked(CheckBox control,bool value){if(control.Checked!=value)control.Checked=value;}
    static void Select(ComboBox control,int index){if(!control.DroppedDown&&control.SelectedIndex!=index)control.SelectedIndex=index;}
    void ChangeModels(){
        if(syncing||speech.SelectedIndex<0||translation.SelectedIndex<0)return;
        host.SetModels(Host.SpeechModels[speech.SelectedIndex],Host.Translators[translation.SelectedIndex]);
        SyncModels();
    }
    void SyncModels(){
        syncing=true;
        try{
            Select(source,host.SourceIndex);
            Select(speech,Array.IndexOf(Host.SpeechModels,host.SpeechMode));
            Select(translation,Array.IndexOf(Host.Translators,host.TranslationMode));
            SetText(modelHint,host.ModelHint);
        }finally{syncing=false;}
    }
    public void UpdateDisplay(string file,string text,int percent,bool ready,bool busy){
        SetText(title,file==""?"打开本地视频后自动识别对白":Path.GetFileName(file));
        SetText(status,text);
        int value=Math.Max(0,Math.Min(100,percent));
        if(progress.Value!=value)progress.Value=value;
        SetText(download,busy?"停止并保留进度":ready?"检查或修复模型":"下载或继续下载");
        bool modelOptions=!busy&&!host.GpuDownloading;
        SetEnabled(speech,modelOptions);SetEnabled(translation,modelOptions);SetEnabled(import,modelOptions);
        SyncModels();
        SetEnabled(download,!host.GpuDownloading);
        SetEnabled(device,!host.GpuDownloading);
        bool cpu=host.DeviceMode=="cpu",gpuReady=host.GpuReady;
        SetEnabled(gpuInstall,host.GpuDownloading||(!busy&&!cpu&&(!gpuReady||host.CanRetryGpu)));
        SetText(gpuInstall,host.GpuDownloading?"停止下载 GPU 组件":cpu?"仅使用 CPU":
            gpuReady&&host.CanRetryGpu?"重试 GPU 翻译":gpuReady?host.GpuComponent+"已安装":"安装 "+host.GpuComponent+"…");
        SetText(gpuStatus,host.GpuStatus);
        // Keep the optional ASR installer available even after MT fallback.
        bool retry=!busy&&!host.GpuDownloading&&!gpuReady&&host.CanRetryGpu;
        if(retryTranslation.Visible!=retry){
            retryTranslation.Visible=retry;
            assist.Width=(retry?retryTranslation.Left:gpuStatus.Right)-assist.Left;
        }
        SetText(assist,host.AssistInfo);
        SetText(recognition,host.RecognitionInfo);
        SyncTranslation();
        syncing=true;
        try{
            SetText(performance,host.PerformanceInfo);
            Select(device,Array.IndexOf(Modes,host.DeviceMode));
            SetText(buffer,host.BufferInfo);SetEnabled(replay,host.CanReplay);
            SetChecked(wait,host.Wait);SetChecked(full,host.Whole);SetChecked(fast,host.Fast);
            SetEnabled(goal,wait.Checked);
            Select(goal,Array.IndexOf(new[]{0,30,60,120},host.Goal));
        }finally{syncing=false;}
    }
}
