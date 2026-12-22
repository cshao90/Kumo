using System;
using System.Collections.Generic;
using System.Drawing;
using System.Windows.Forms;
using System.IO;

sealed class SubtitlePanel:Form {
    readonly Panel header=new Panel{Dock=DockStyle.Top,Height=42,TabIndex=0};
    readonly Panel body=new Panel{Dock=DockStyle.Fill,AutoScroll=true,TabIndex=1};
    readonly ComboBox language=new ComboBox{Name="interfaceLanguage",DropDownStyle=ComboBoxStyle.DropDownList};
    readonly List<Action> localize=new List<Action>();
    readonly Label status=new Label(), title=new Label();
    readonly ProgressBar progress=new ProgressBar();
    readonly ComboBox speech=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList};
    readonly ComboBox translation=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList};
    readonly ComboBox style=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList};
    readonly ComboBox policy=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList};
    readonly ComboBox review=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList};
    readonly ToolTip tip=new ToolTip();
    readonly Label reviewInfo=new Label();
    readonly ComboBox source=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList};
    readonly Label modelHint=new Label{AutoEllipsis=true,UseMnemonic=false};
    readonly Button download=new Button(),import=new Button();
    readonly CheckBox wait=new CheckBox(),full=new CheckBox();
    readonly Host host;
    readonly Label performance=new Label(),recognition=new Label(),buffer=new Label();
    readonly CheckBox fast=new CheckBox();
    readonly Button replay=new Button();
    readonly Button listen=new Button();
    readonly CheckBox textTrack=new CheckBox{Name="preferJapaneseText"};
    readonly Button textOnly=new Button{Name="installTranslatorOnly"};
    readonly ComboBox device=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList};
    static readonly string[] Modes=Host.DeviceModes;
    readonly Button gpuInstall=new Button();
    readonly Label gpuStatus=new Label(),assist=new Label();
    readonly LinkLabel retryTranslation=new LinkLabel{Visible=false};
    readonly ComboBox goal=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList};
    bool syncing;
    readonly ComboBox target=new ComboBox();
    string appliedTarget;
    public void SyncTarget(){target.Text=appliedTarget=host.TargetName;SyncTranslation();}
    public void FocusTarget(){target.Focus();target.SelectAll();}
    internal SubtitlePanel(Host h,Icon icon){
        host=h;Icon=icon;
        Font=new Font("Microsoft YaHei UI",9f);
        ClientSize=new Size(510,736);
        FormBorderStyle=FormBorderStyle.FixedDialog;
        MaximizeBox=false;StartPosition=FormStartPosition.CenterScreen;DoubleBuffered=true;
        Controls.Add(body);Controls.Add(header);
        Disposed+=(s,e)=>tip.Dispose();

        // Keep the language switch reachable when the settings scroll on a small screen.
        title.SetBounds(20,14,272,24);title.AutoEllipsis=true;title.UseMnemonic=false;
        title.Font=new Font(Font,FontStyle.Bold);
        title.Anchor=AnchorStyles.Left|AnchorStyles.Right|AnchorStyles.Top;
        header.Controls.Add(title);
        var uiLabel=new Label{Text="Language",Left=300,Top=14,Width=71,Height=24,
            Anchor=AnchorStyles.Right|AnchorStyles.Top};
        header.Controls.Add(uiLabel);
        language.SetBounds(372,10,118,28);language.Anchor=AnchorStyles.Right|AnchorStyles.Top;
        language.Items.AddRange(new object[]{"简体中文 (UI)","English (UI)"});
        header.Controls.Add(language);
        language.SelectedIndexChanged+=(s,e)=>{
            if(!syncing&&language.SelectedIndex>=0)host.SetEnglish(language.SelectedIndex==1);
        };

        Place(status,20,3,470,24);
        progress.SetBounds(20,31,470,10);body.Controls.Add(progress);
        Caption("对白语言","Source",20,56,62);
        source.SetBounds(82,52,111,28);source.DropDownWidth=164;body.Controls.Add(source);
        Caption("目标语言","Target",202,56,63);
        target.MaxLength=32;target.MaxDropDownItems=12;target.IntegralHeight=true;
        target.SetBounds(265,52,150,28);target.DropDownWidth=216;body.Controls.Add(target);
        var apply=new Button();AddButton(apply,"应用","Apply",423,48,67);
        apply.Click+=(s,e)=>host.SetTarget(target.Text);
        target.KeyDown+=(s,e)=>{if(e.KeyCode==Keys.Enter){e.SuppressKeyPress=true;host.SetTarget(target.Text);}};
        Caption("目标语言可手动输入，点“应用”切换。选“原文”只识别对白。",
            "Type a target and click Apply. Choose Original to transcribe only.",20,86,470);

        var box=new GroupBox{Left=20,Top=115,Width=470,Height=129};
        Bind(box,"离线模型","Offline models");body.Controls.Add(box);
        var voiceLabel=new Label{Left=13,Top=24,Width=81,Height=23};
        Bind(voiceLabel,"语音识别","Speech");box.Controls.Add(voiceLabel);
        speech.SetBounds(96,20,360,27);speech.DropDownWidth=420;
        Choices(speech,new[]{"Whisper Large v3 Turbo（多语种）","Whisper Small（多语种）","Anime Whisper（仅日语）","日语增强 · Turbo + SenseVoice","日语增强 · 多模型复听","日语增强 · 自适应复听 + Haas"},
            new[]{"Whisper Large v3 Turbo (multilingual)","Whisper Small (multilingual)","Anime Whisper (Japanese only)","Japanese Enhanced · Turbo + SenseVoice","Japanese Enhanced · Cross-check","Japanese Enhanced · Adaptive + Haas"});
        box.Controls.Add(speech);
        var translationLabel=new Label{Left=13,Top=55,Width=81,Height=23};
        Bind(translationLabel,"字幕翻译","Translation");box.Controls.Add(translationLabel);
        translation.SetBounds(96,51,360,27);
        Choices(translation,new[]{"Hy-MT3-7B（多语种 · 5.15 GB）","SakuraLLM 7B（日语译中文 · 4.25 GB）"},
            new[]{"Hy-MT3-7B (multilingual, 5.15 GB)","SakuraLLM 7B (Japanese to Chinese, 4.25 GB)"});
        box.Controls.Add(translation);
        modelHint.SetBounds(13,82,443,43);box.Controls.Add(modelHint);
        source.SelectedIndexChanged+=(s,e)=>{if(!syncing){host.SetSource(source.SelectedIndex);SyncModels();}};
        speech.SelectedIndexChanged+=(s,e)=>ChangeModels();
        translation.SelectedIndexChanged+=(s,e)=>ChangeModels();

        Caption("翻译风格","Style",22,254,65);
        style.SetBounds(89,250,90,28);body.Controls.Add(style);
        Choices(style,new[]{"自然意译","忠实翻译"},new[]{"Natural","Faithful"});
        review.SetBounds(185,250,169,28);review.DropDownWidth=199;body.Controls.Add(review);
        Choices(review,new[]{"关闭审校","重点审校","语义审校（实验）","复译优先（实验）"},
            new[]{"Review off","Targeted review","Context review (beta)","Retranslate (beta)"});
        policy.SetBounds(360,250,130,28);body.Controls.Add(policy);
        Choices(policy,new[]{"流畅优先","质量优先"},new[]{"Playback first","Quality first"});
        style.SelectedIndexChanged+=(s,e)=>ChangeTranslation();
        review.SelectedIndexChanged+=(s,e)=>ChangeTranslation();
        policy.SelectedIndexChanged+=(s,e)=>ChangeTranslation();
        Place(reviewInfo,22,281,468,21);
        Place(recognition,22,309,468,20);
        Place(buffer,22,330,468,20);
        Place(performance,22,351,468,42);
        buffer.ForeColor=Color.FromArgb(12,102,94);

        Caption("字幕设备","Device",22,402,65);
        device.SetBounds(88,399,211,28);device.DropDownWidth=260;body.Controls.Add(device);
        Choices(device,new[]{"自动（GPU 识别优先）","GPU 识别 + CPU 翻译","仅 CPU","GPU 识别和翻译","CPU 识别 + GPU 翻译","CPU 主识别 + GPU 协助"},
            new[]{"Auto (GPU speech first)","GPU speech, CPU translation","CPU only","GPU for both","CPU speech, GPU translation","CPU with GPU assistance"});
        device.SelectedIndexChanged+=(s,e)=>{if(!syncing&&device.SelectedIndex>=0)host.DeviceMode=Modes[device.SelectedIndex];};
        gpuInstall.SetBounds(305,396,185,33);body.Controls.Add(gpuInstall);
        gpuInstall.Click+=(s,e)=>host.InstallGpu();
        Place(gpuStatus,22,432,468,41);
        Place(assist,22,474,468,21);
        assist.ForeColor=buffer.ForeColor;
        Place(retryTranslation,344,474,146,21);
        Bind(retryTranslation,"重试 GPU 翻译","Retry GPU translation");
        retryTranslation.LinkClicked+=(s,e)=>host.RetryGpuTranslation();

        full.SetBounds(22,497,468,25);body.Controls.Add(full);
        Bind(full,"持续识别并预译整片，完成后保存 SRT（暂停时继续）",
            "Process the whole video, even when paused, and save an SRT");
        fast.SetBounds(22,522,468,25);body.Controls.Add(fast);
        Bind(fast,"高性能预读（根据 CPU 和内存自动并行）",
            "Fast preloading (adjust parallel tasks to CPU and memory)");
        wait.SetBounds(22,551,146,25);body.Controls.Add(wait);
        Bind(wait,"缓冲后播放","Buffer before play");
        goal.SetBounds(172,550,123,27);body.Controls.Add(goal);
        Choices(goal,new[]{"当前段","30 秒","60 秒","120 秒"},new[]{"Current part","30 seconds","60 seconds","120 seconds"});
        goal.SelectedIndexChanged+=(s,e)=>{if(!syncing&&goal.SelectedIndex>=0)host.Goal=new[]{0,30,60,120}[goal.SelectedIndex];};
        AddButton(replay,"回看最近已译对白","Replay last subtitle",304,547,186);
        replay.Click+=(s,e)=>host.Replay();
        wait.CheckedChanged+=(s,e)=>{if(!syncing)host.Wait=wait.Checked;goal.Enabled=wait.Checked;};
        full.CheckedChanged+=(s,e)=>{if(!syncing)host.Whole=full.Checked;};
        fast.CheckedChanged+=(s,e)=>{if(!syncing)host.Fast=fast.Checked;};

        AddButton(listen,"听写核对","Check audio",20,583,165);
        listen.Click+=(s,e)=>host.OpenListening(this);
        var storage=new Button();AddButton(storage,"字幕存储…","Storage…",194,583,126);
        storage.Click+=(s,e)=>{try{SubtitleStorage.Show(host,this);}catch(Exception ex){MessageBox.Show(this,ex.Message,Ui.T("字幕存储","Subtitle storage"));}};
        var update=new Button();AddButton(update,"检查更新…","Check for updates…",329,583,161);
        update.Click+=(s,e)=>UpdateUI.Check(false);
        download.SetBounds(20,620,165,33);body.Controls.Add(download);
        download.Click+=(s,e)=>{if(host.Downloading)host.StopDownload();else host.Install(null);};
        AddButton(import,"导入模型…","Import models…",194,620,126);
        import.Click+=(s,e)=>{
            bool justTranslator=false;
            if(host.SpeechMode=="duo"&&host.PreferText&&!host.SpeechOnly){
                var choice=MessageBox.Show(this,Ui.T(
                    "只导入翻译模型吗？\n\n选择「是」可直接翻译现成日文稿。选择「否」会同时导入语音识别模型。",
                    "Import only the translator?\n\nChoose Yes for an existing Japanese text track, or No to include speech models."),
                    Ui.T("导入模型","Import models"),MessageBoxButtons.YesNoCancel,MessageBoxIcon.Question);
                if(choice==DialogResult.Cancel)return;
                justTranslator=choice==DialogResult.Yes;
            }
            string description=ImportDescription(host.SpeechMode,host.TranslationMode,host.SpeechOnly,Ui.English,host.Listening,justTranslator);
            using(var dlg=new FolderBrowserDialog{Description=description}){
                if(dlg.ShowDialog(this)==DialogResult.OK)host.Install(dlg.SelectedPath,justTranslator);
            }
        };
        Button hide=new Button();AddButton(hide,"返回播放器","Back to player",329,620,161);hide.Click+=(s,e)=>ReturnToPlayer();
        foreach(Control c in body.Controls)if(c.Top>=497)c.Top+=27;
        textTrack.SetBounds(22,497,305,25);body.Controls.Add(textTrack);
        Bind(textTrack,"优先使用现成日文字幕（仅日语增强）","Prefer Japanese text tracks");
        textOnly.SetBounds(329,496,161,27);body.Controls.Add(textOnly);
        Bind(textOnly,"仅下载翻译","Translator only");
        textOnly.Click+=(s,e)=>{if(!syncing)host.Install(null,true);};
        textTrack.CheckedChanged+=(s,e)=>{if(!syncing){host.PreferText=textTrack.Checked;SyncModels();}};
        FormClosing+=(s,e)=>{if(e.CloseReason==CloseReason.UserClosing){e.Cancel=true;ReturnToPlayer();}};
        ApplyLanguage();
        AutoScaleDimensions=new SizeF(96F,96F);AutoScaleMode=AutoScaleMode.Dpi;
    }

    internal static string ImportDescription(string speech,string translation,bool original,bool english,JapanesePass pass=JapanesePass.Standard,bool justTranslator=false){
        string file=original?"":Host.TranslationFile(translation);
        if(justTranslator&&!original&&speech=="duo"){
            if(translation=="sakura")file+=(english?" or ":" 或 ")+"sakura-7b-qwen2.5-v1.0-iq4xs.gguf";
            return english?"Select the folder containing "+file+".":"请选择包含 "+file+" 的文件夹。";
        }
        if(speech=="duo"&&pass!=JapanesePass.Standard){
            bool adaptive=pass==JapanesePass.Adaptive;
            if(english)return "Select the folder containing turbo, sense, reazon and turns"+(adaptive?", haas":"")+(original?"":" and "+file)+".";
            return "请选择包含 turbo、sense、reazon、turns"+(adaptive?"、haas":"")+" 子目录"+(original?"":"以及 "+file)+" 的文件夹。";
        }
        if(english){
            string folders=speech=="duo"?"the turbo and sense subfolders":"the "+speech+" subfolder";
            return "Select the folder containing "+folders+(original?"":" and "+file)+".";
        }
        string dirs=speech=="duo"?"turbo 和 sense 两个子目录":speech+" 子目录";
        return "请选择包含 "+dirs+(original?"":"以及 "+file)+" 的文件夹。";
    }
    void Bind(Control control,string zh,string en){
        localize.Add(()=>SetText(control,Ui.T(zh,en)));
    }
    void Choices(ComboBox control,string[] zh,string[] en){
        localize.Add(()=>ReplaceItems(control,Ui.English?en:zh));
    }
    static void ReplaceItems(ComboBox control,string[] items){
        int index=control.SelectedIndex;
        control.BeginUpdate();
        try{
            control.Items.Clear();
            control.Items.AddRange(items);
            if(index>=0&&index<items.Length)control.SelectedIndex=index;
        }finally{control.EndUpdate();}
    }

    public void ApplyLanguage(){
        // Before rebuilding the editable target list, distinguish an applied
        // language, a pending list selection and a typed, uncommitted name.
        string draft=target.Text;
        bool edited=appliedTarget!=null&&draft!=appliedTarget;
        int pending=(target.SelectedItem as string)==draft?target.SelectedIndex:-1;
        syncing=true;
        SuspendLayout();body.SuspendLayout();header.SuspendLayout();
        try{
            Text=Ui.T("Kumo 2.4.0  ·  本地多语字幕","Kumo 2.4.0  ·  Local subtitles");
            language.AccessibleName=Ui.T("界面语言","Interface language");
            language.SelectedIndex=Ui.English?1:0;
            foreach(var update in localize)update();
            source.AccessibleName=Ui.T("对白语言","Spoken language");
            target.AccessibleName=Ui.T("目标语言","Subtitle language");
            speech.AccessibleName=Ui.T("语音识别","Speech model");
            translation.AccessibleName=Ui.T("字幕翻译","Translation model");
            style.AccessibleName=Ui.T("翻译风格","Translation style");
            review.AccessibleName=Ui.T("字幕审校","Subtitle review");
            policy.AccessibleName=Ui.T("审校等待方式","Playback during review");
            device.AccessibleName=Ui.T("字幕设备","Processing device");
            goal.AccessibleName=Ui.T("缓冲时长","Buffer length");
            tip.SetToolTip(textTrack,Ui.T("仅日语增强。检查 .ja.srt、.jpn.srt 和内封日语文字。装好语音模型后找不到日文稿就改用音轨。","Japanese Enhanced only. Look for Japanese SRT or embedded text. Audio fallback requires speech models."));
            tip.SetToolTip(textOnly,Ui.T("仅安装所选翻译模型，不下载听写模型。使用已有日文字幕翻译。","Download the selected translator for Japanese text, without speech models."));
            tip.SetToolTip(review,Ui.T(
                "重点审校只检查可疑句。语义审校采取保守策略，结合前后文核对人物关系和语意。\n复译优先更倾向于采用结合上下文的复译，可能误改正确的初译。\n两种实验模式均使用当前翻译模型，可能更耗时。仅适用于日语译成简体或繁体中文，其他语言译成中文时沿用普通审校。",
                "Targeted review checks uncertain lines. Context review checks meaning and who is speaking.\nRetranslate favors a second translation and can change a correct line.\nBoth beta modes use the current model and may take longer. They apply to Japanese speech\nwith Chinese subtitles. Other sources use targeted review when translating into Chinese."));
            ReplaceItems(source,host.SourceNames);
            var languages=host.Languages;
            ReplaceItems(target,languages);
            appliedTarget=host.TargetName;
            if(!edited)target.Text=appliedTarget;
            else if(pending>=0&&pending<languages.Length)target.SelectedIndex=pending;
            else target.Text=draft;
            device.SelectedIndex=Array.IndexOf(Modes,host.DeviceMode);
            goal.SelectedIndex=Array.IndexOf(new[]{0,30,60,120},host.Goal);
        }finally{
            header.ResumeLayout();body.ResumeLayout();ResumeLayout();syncing=false;
        }
        SyncModels();SyncTranslation();
    }

    protected override void OnLoad(EventArgs e){
        base.OnLoad(e);
        // Account for the scaled controls and non-client area before adding
        // the scrollbars. The header remains fixed while the settings scroll.
        Rectangle area=Screen.FromControl(this).WorkingArea;
        int width=gpuInstall.Right+download.Left,height=download.Bottom+download.Left/2;
        int border=Width-ClientSize.Width;
        if(Height<=area.Height-8&&height<=body.ClientSize.Height&&Width<=area.Width)return;
        body.AutoScrollMinSize=new Size(width,height);
        Width=Math.Min(width+border+SystemInformation.VerticalScrollBarWidth,area.Width);
        Height=Math.Min(Height,area.Height-8);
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
    void Place(Label l,int x,int y,int w,int h){
        l.UseMnemonic=false;l.AutoEllipsis=true;l.SetBounds(x,y,w,h);body.Controls.Add(l);
    }
    void Caption(string zh,string en,int x,int y,int w){
        var label=new Label();Place(label,x,y,w,24);Bind(label,zh,en);
    }
    void AddButton(Button b,string zh,string en,int x,int y,int w){
        b.SetBounds(x,y,w,33);body.Controls.Add(b);Bind(b,zh,en);
    }
    static void SetText(Control control,string value){if(control.Text!=value)control.Text=value;}
    static void SetEnabled(Control control,bool value){if(control.Enabled!=value)control.Enabled=value;}
    static void SetChecked(CheckBox control,bool value){if(control.Checked!=value)control.Checked=value;}
    static void Select(ComboBox control,int index){if(!control.DroppedDown&&control.SelectedIndex!=index)control.SelectedIndex=index;}
    void ChangeModels(){
        if(syncing||speech.SelectedIndex<0||translation.SelectedIndex<0)return;
        int extra=speech.SelectedIndex-Host.SpeechModels.Length;
        JapanesePass pass=extra==1?JapanesePass.Adaptive:extra==0?JapanesePass.CrossCheck:JapanesePass.Standard;
        host.SetModels(extra>=0?"duo":Host.SpeechModels[speech.SelectedIndex],Host.Translators[translation.SelectedIndex],pass);
        SyncModels();
    }
    void SyncModels(){
        syncing=true;
        try{
            Select(source,host.SourceIndex);
            Select(speech,host.Adaptive?Host.SpeechModels.Length+1:host.Listening==JapanesePass.CrossCheck?Host.SpeechModels.Length:Array.IndexOf(Host.SpeechModels,host.SpeechMode));
            Select(translation,Array.IndexOf(Host.Translators,host.TranslationMode));
            SetChecked(textTrack,host.PreferText);
            bool textAvailable=!host.Downloading&&!host.GpuDownloading&&host.SpeechMode=="duo";
            SetEnabled(textTrack,textAvailable);
            SetEnabled(textOnly,textAvailable&&host.PreferText&&!host.SpeechOnly);
            SetText(modelHint,host.ModelHint);
        }finally{syncing=false;}
    }
    public void UpdateDisplay(string file,string text,int percent,bool ready,bool busy){
        SetText(title,file==""?Ui.T("打开本地视频后自动识别对白","Open a video to start subtitling"):Path.GetFileName(file));
        SetText(status,text);
        int points=host.ListeningCount;
        SetText(listen,Ui.T("听写核对","Check audio")+(points>0?" ("+points+")":"…"));
        int value=Math.Max(0,Math.Min(100,percent));
        if(progress.Value!=value)progress.Value=value;
        SetText(download,busy?Ui.T("停止并保留进度","Pause download"):
            host.TextAlone?Ui.T("下载语音模型","Get speech models"):
            ready?Ui.T("检查或修复模型","Check or repair models"):Ui.T("下载或继续下载","Download or resume"));
        bool modelOptions=!busy&&!host.GpuDownloading;
        SetEnabled(speech,modelOptions);SetEnabled(translation,modelOptions);SetEnabled(import,modelOptions);
        SyncModels();
        SetEnabled(download,!host.GpuDownloading);
        SetEnabled(device,!host.GpuDownloading);
        bool cpu=host.DeviceMode=="cpu",gpuReady=host.GpuReady;
        SetEnabled(gpuInstall,host.GpuDownloading||(!busy&&!cpu&&(!gpuReady||host.CanRetryGpu)));
        string component=host.GpuComponent;
        SetText(gpuInstall,host.GpuDownloading?Ui.T("停止下载 GPU 组件","Pause GPU download"):cpu?Ui.T("仅使用 CPU","CPU only"):
            gpuReady&&host.CanRetryGpu?Ui.T("重试 GPU 翻译","Retry GPU translation"):
            gpuReady?Ui.T(component+"已安装",component+" installed"):
            Ui.T("安装 "+component+"…","Install "+component+"…"));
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
