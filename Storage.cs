using System;
using System.Diagnostics;
using System.IO;
using System.Text.RegularExpressions;
using System.Windows.Forms;

static class SubtitleStorage {
    static readonly string Folder=Path.Combine(Release.Data,"Subtitles");
    static readonly string Auto=Path.Combine(Release.Data,"clean-cache-30d.txt");
    static readonly Regex Key=new Regex(@"^(speech-)?[a-f0-9]{16}\z");
    static readonly Regex Chunk=new Regex(@"^\d+\.(json|asr)(\.\d+\.tmp)?\z");
    static bool Link(string path){return (File.GetAttributes(path)&FileAttributes.ReparsePoint)!=0;}
    public static long Scan(string folder,DateTime? cutoff){
        string root=Path.Combine(folder,".cache");
        if(!Directory.Exists(root)||Link(folder)||Link(root))return 0;
        long sum=0;
        foreach(string path in Directory.EnumerateDirectories(root)){
            if(!Key.IsMatch(Path.GetFileName(path))||Link(path))continue;
            if(cutoff.HasValue&&Directory.GetLastWriteTimeUtc(path)>=cutoff.Value)continue;
            foreach(string file in Directory.EnumerateFiles(path)){
                bool recognized=Chunk.IsMatch(Path.GetFileName(file));
                // An optional timeline sidecar lives with this subtitle cache.
                recognized|=Path.GetFileName(file)=="review.meta"&&!Path.GetFileName(path).StartsWith("speech-");
                if(!recognized||Link(file))continue;
                var info=new FileInfo(file);
                if(!info.Exists)continue;
                long len=info.Length;
                if(cutoff.HasValue){
                    if(info.LastWriteTimeUtc>=cutoff.Value)continue;
                    File.Delete(file);
                }
                sum+=len;
            }
            if(cutoff.HasValue)try{Directory.Delete(path,false);}catch(IOException){}
        }
        return sum;
    }
    static bool Alone(){
        string name;
        using(var self=Process.GetCurrentProcess())name=self.ProcessName;
        var all=Process.GetProcessesByName(name);
        foreach(var p in all)p.Dispose();
        return all.Length<=1;
    }
    public static void OnExit(){
        try{
            if(File.Exists(Auto)&&File.GetLastWriteTimeUtc(Auto)<DateTime.UtcNow.AddDays(-1)&&Alone()){
                Scan(Folder,DateTime.UtcNow.AddDays(-30));
                File.SetLastWriteTimeUtc(Auto,DateTime.UtcNow);
            }
        }catch(Exception e){Startup.Record(Ui.T("缓存清理","Cache cleanup"),e);}
    }
    static string Amount(long n){return n<1048576?(n/1024.0).ToString("0.0")+" KB":(n/1048576.0).ToString("0.0")+" MB";}
    public static void Show(Host host,Form owner){
        using(var form=new Form{Text=Ui.T("Kumo · 字幕存储","Kumo · Subtitle storage"),Font=owner.Font,ClientSize=new System.Drawing.Size(428,Ui.English?239:213),
            StartPosition=FormStartPosition.CenterParent,FormBorderStyle=FormBorderStyle.FixedDialog,MinimizeBox=false,MaximizeBox=false}){
            var size=new Label{Left=18,Top=16,Width=396,Height=28};
            var auto=new CheckBox{Left=18,Top=54,Width=396,Height=26,Text=Ui.T("退出时自动清理 30 天未使用的临时缓存","On exit, clear cache unused for 30 days"),Checked=File.Exists(Auto)};
            var note=new Label{Left=18,Top=88,Width=393,Height=Ui.English?92:66,Text=Ui.T("清理保留 SRT、模型与设置。未完成的片段可能需要重新识别。请先关闭正在处理的视频及其他 Kumo 窗口，再手动清理。","SRT files, models and settings are kept. Unfinished parts may need to be transcribed again. Close the video and other Kumo windows before clearing the cache.")};
            int bottom=Ui.English?189:163;
            var clean=new Button{Left=18,Top=bottom,Width=128,Height=32,Text=Ui.T("清理临时缓存","Clear cache")};
            var open=new Button{Left=155,Top=bottom,Width=140,Height=32,Text=Ui.T("打开字幕文件夹","Open folder")};
            var ok=new Button{Left=305,Top=bottom,Width=102,Height=32,Text=Ui.T("关闭","Close"),DialogResult=DialogResult.OK};
            form.Controls.AddRange(new Control[]{size,auto,note,clean,open,ok});
            form.AutoScaleDimensions=new System.Drawing.SizeF(96F,96F);
            form.AutoScaleMode=AutoScaleMode.Dpi;
            Action refresh=()=>{
                long bytes=0;int count=0;
                foreach(var file in new DirectoryInfo(Folder).EnumerateFiles("*.srt")){
                    if(!Link(file.FullName)){bytes+=file.Length;count++;}
                }
                size.Text=String.Format(Ui.T("临时缓存 {0}   ·   {1} 份 SRT 共 {2}","Cache {0}   ·   SRT ({1}) {2}"),
                    Amount(Scan(Folder,null)),count,Amount(bytes));
            };
            auto.Click+=(s,e)=>{
                try{
                    if(auto.Checked){File.WriteAllText(Auto,"30");File.SetLastWriteTimeUtc(Auto,DateTime.UtcNow.AddDays(-2));}
                    else File.Delete(Auto);
                }catch(Exception err){auto.Checked=File.Exists(Auto);MessageBox.Show(form,err.Message);}
            };
            open.Click+=(s,e)=>Process.Start(new ProcessStartInfo(Folder){UseShellExecute=true});
            clean.Click+=(s,e)=>{
                if(!host.CanClean||!Alone()){MessageBox.Show(form,Ui.T("请先关闭当前视频及其他 Kumo 窗口，再清理。","Close the current video and other Kumo windows before clearing the cache."));return;}
                if(MessageBox.Show(form,Ui.T("清理临时缓存？未完成的识别进度会丢失。已保存的 SRT 和模型会保留。","Clear the cache? Unfinished transcription progress will be lost. Saved SRT files and models will be kept."),"Kumo",MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)!=DialogResult.Yes)return;
                if(!host.CanClean||!Alone())return;
                try{Scan(Folder,DateTime.UtcNow);refresh();}catch(Exception err){MessageBox.Show(form,err.Message);}
            };
            refresh();form.ShowDialog(owner);
        }
    }
}
