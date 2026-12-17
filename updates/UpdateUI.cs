using System;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Win32;

static class UpdateUI {
    const string Title="Kumo · 检查更新";
    const string ClosingEvent=@"Local\KumoUpdateClosing225";
    const string RunnerMutex=@"Local\KumoUpdateRunner225";
    static readonly string Exe=Path.Combine(Release.Install,"Kumo.exe");
    static readonly string Helper=Path.Combine(Release.Data,"KumoInstallUpdate.exe");
    static readonly string Log=Path.Combine(Release.Data,"update.log");
    static bool checking;

    static bool Standard {
        get{return String.Equals(Application.ExecutablePath,Exe,StringComparison.OrdinalIgnoreCase);}
    }

    static bool Running(){
        int session=Process.GetCurrentProcess().SessionId;
        foreach(var p in Process.GetProcessesByName("Kumo"))using(p){
            try{
                if(p.SessionId==session&&!p.HasExited&&String.Equals(p.MainModule.FileName,Exe,StringComparison.OrdinalIgnoreCase))return true;
            }catch(InvalidOperationException){}catch(System.ComponentModel.Win32Exception){}
        }
        return false;
    }

    public static bool Closing(){
        EventWaitHandle signal;
        if(!EventWaitHandle.TryOpenExisting(ClosingEvent,out signal))return false;
        using(signal)return signal.WaitOne(0);
    }

    static byte[] Pending(){
        if(!File.Exists(Release.Pending))return null;
        using(var f=File.OpenRead(Release.Pending))return Release.Read(f);
    }

    static void Record(string stage,Exception error=null){
        try{
            Directory.CreateDirectory(Release.Data);
            if(File.Exists(Log)&&new FileInfo(Log).Length>32768)File.Delete(Log);
            File.AppendAllText(Log,DateTime.Now.ToString("s")+" "+stage+
                (error==null?"":" · "+error.GetType().Name+" · "+error.Message)+Environment.NewLine);
        }catch(IOException){}catch(UnauthorizedAccessException){}
    }

    public static async void Check(bool quiet){
        if(checking||Closing()){if(!quiet)MessageBox.Show("正在检查或安装更新，请稍候。",Title);return;}
        checking=true;
        try{
            if(!Standard)throw new InvalidOperationException("应用内更新仅适用于安装版 Kumo。");
            Version local=Release.Installed(Release.Install);
            byte[] bytes=null;
            Release r=null;
            try{
                bytes=Pending();
                if(bytes!=null){
                    r=Release.Verify(bytes);
                    if(new Version(r.version)<=local){File.Delete(Release.Pending);r=null;}
                    else r.RequireNewer(local);
                }
            }catch(Exception e){Record("校验待安装包",e);r=null;}
            if(r==null){
                bytes=await Task.Run<byte[]>(Release.Fetch);
                r=Release.Verify(bytes);
            }
            if(File.Exists(Release.Auto))File.SetLastWriteTimeUtc(Release.Auto,DateTime.UtcNow);
            if(new Version(r.version)<=local){
                if(!quiet)MessageBox.Show("当前版本 Kumo "+Release.Short(local)+" 已是最新版。",Title);
                return;
            }
            r.RequireNewer(local);
            quiet=false;
            if(MessageBox.Show("Kumo "+Release.Short(local)+"  →  "+Release.Short(new Version(r.version))+
                "\n\n"+r.notes+"\n\n确认后立即关闭所有由 Kumo 管理的播放窗口并安装。",Title,
                MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)!=DialogResult.Yes)return;
            Release.Queue(bytes,local);
            File.Copy(Exe,Helper,true);
            using(var runner=Process.Start(new ProcessStartInfo(Helper,"--finish-update"){
                UseShellExecute=false,WorkingDirectory=Release.Data})){
                if(runner==null)throw new IOException("无法启动更新程序。");
            }
        }catch(Exception e){
            Record("检查或启动安装",e);
            if(!quiet)MessageBox.Show("无法启动更新。可再次点击“检查更新”重试。\n"+e.Message,Title,
                MessageBoxButtons.OK,MessageBoxIcon.Warning);
        }finally{checking=false;}
    }

    public static void Finish(){
        Version version=null;
        using(var guard=new Mutex(false,RunnerMutex)){
            bool owned=false;
            try{
                try{owned=guard.WaitOne(0);}catch(AbandonedMutexException){owned=true;}
                if(!owned)return;
                byte[] bytes=Pending();
                if(bytes==null)throw new IOException("找不到已经确认的更新包。");
                Version local=Release.Installed(Release.Install);
                Release.Verify(bytes).RequireNewer(local);
                using(var signal=new EventWaitHandle(false,EventResetMode.ManualReset,ClosingEvent)){
                    signal.Set();
                    Record("等待播放窗口退出");
                    DateTime deadline=DateTime.UtcNow.AddSeconds(45);
                    while(Running()){
                        if(DateTime.UtcNow>=deadline)throw new TimeoutException("仍有 Kumo 播放窗口未关闭。关闭占用窗口的对话框后可以重试。");
                        Thread.Sleep(150);
                    }
                    version=Install(bytes);
                }
            }catch(Exception e){
                Record("安装失败",e);
                MessageBox.Show("更新未完成。可重新打开 Kumo 并点击“检查更新”重试。\n"+
                    e.Message+"\n\n诊断记录\n"+Log,Title,MessageBoxButtons.OK,MessageBoxIcon.Warning);
            }finally{if(owned)guard.ReleaseMutex();}
        }
        if(version!=null)Complete(version);
    }

    public static void Bootstrap(byte[] bytes){
        Release r=Release.Verify(bytes);
        Version local=Release.Installed(Release.Install);
        r.RequireNewer(local);
        if(MessageBox.Show("将 Kumo "+Release.Short(local)+" 升级至 "+Release.Short(new Version(r.version))+"？\n\n"+
            r.notes+"\n\n请先关闭 Kumo。",Title,MessageBoxButtons.YesNo,MessageBoxIcon.Question)!=DialogResult.Yes)return;
        while(Running())if(MessageBox.Show("请关闭所有 Kumo 窗口，再点重试。",Title,MessageBoxButtons.RetryCancel)!=DialogResult.Retry)return;
        Complete(Install(bytes));
    }

    static Version Install(byte[] bytes){
        var expected=new Version(Release.Verify(bytes).version);
        Release.Apply(bytes,Release.Install);
        Version installed=Release.Installed(Release.Install);
        if(installed!=expected)throw new IOException("无法确认已安装的版本。");
        try{
            var pending=Pending();
            if(pending!=null&&new Version(Release.Verify(pending).version)<=installed)File.Delete(Release.Pending);
        }catch(Exception e){Record("清理待安装包",e);}
        try{
            string version=Release.Short(installed);
            using(var k=Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\KumoDesktop",true)){
                if(k!=null){k.SetValue("DisplayVersion",version);k.SetValue("DisplayName","Kumo "+version+" (MPC-HC + AI 字幕)");}
            }
        }catch(Exception e){Record("更新安装记录",e);}
        Record("更新完成 "+Release.Short(installed));
        return installed;
    }

    static void Complete(Version version){
        using(var dialog=new Form{Text="Kumo · 更新完成",Width=405,Height=152,ShowInTaskbar=true,
            StartPosition=FormStartPosition.CenterScreen,FormBorderStyle=FormBorderStyle.FixedDialog,
            MaximizeBox=false,MinimizeBox=false}){
            var label=new Label{Text="更新完成 · Kumo "+Release.Short(version),Left=18,Top=18,AutoSize=true};
            var open=new Button{Text="打开播放器",Left=154,Top=56,Width=112,Height=29,DialogResult=DialogResult.OK};
            var close=new Button{Text="关闭",Left=275,Top=56,Width=92,Height=29,DialogResult=DialogResult.Cancel};
            dialog.Controls.AddRange(new Control[]{label,open,close});
            dialog.AcceptButton=open;dialog.CancelButton=close;
            if(dialog.ShowDialog()==DialogResult.OK)
                using(Process.Start(new ProcessStartInfo(Exe){UseShellExecute=false,WorkingDirectory=Release.Install})){}
        }
    }
}
