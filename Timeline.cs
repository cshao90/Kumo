using System;
using System.IO;
using System.Web.Script.Serialization;
using System.Globalization;
using System.Text;

// These values also define the selection order in SubtitlePanel.
internal enum ReviewMode {Off,Focused,Semantic,Prefer}

internal sealed class TranslationOptions {
    public bool Faithful,Quality;
    public ReviewMode Review=ReviewMode.Focused;
    public static bool Chinese(string target){return target=="zh"||target=="zh-Hant";}
    public static bool SemanticSource(string source){return source=="ja"||source=="auto";}
    public bool WaitForReview(string target){return Chinese(target)&&Review!=ReviewMode.Off&&Quality;}
    public bool Contextual{get{return Review==ReviewMode.Semantic||Review==ReviewMode.Prefer;}}
    string ReviewKey{get{return Review==ReviewMode.Off?"off":Review==ReviewMode.Semantic?"semantic":Review==ReviewMode.Prefer?"prefer":"on";}}
    public string Arguments(string target,string source="auto"){
        if(!Chinese(target))return "natural off flow";
        // Keep the user's semantic preference when temporarily playing a
        // different language. Auto detection chooses per batch in the worker.
        string mode=Contextual&&!SemanticSource(source)?"on":ReviewKey;
        return (Faithful?"faithful ":"natural ")+mode+(WaitForReview(target)?" quality":" flow");
    }
    public static TranslationOptions Read(string path){
        var opt=new TranslationOptions();
        try{
            var fields=File.ReadAllLines(path);
            opt.Faithful=fields.Length>0&&fields[0]=="faithful";
            if(fields.Length>1){
                if(fields[1]=="off")opt.Review=ReviewMode.Off;
                else if(fields[1]=="semantic")opt.Review=ReviewMode.Semantic;
                else if(fields[1]=="prefer")opt.Review=ReviewMode.Prefer;
            }
            opt.Quality=fields.Length>2&&fields[2]=="quality";
        }catch(IOException){}catch(UnauthorizedAccessException){}
        return opt;
    }
    public void Save(string path){
        File.WriteAllLines(path,new[]{Faithful?"faithful":"natural",ReviewKey,Quality?"quality":"flow"},Encoding.ASCII);
    }
}

// This class contains no Win32 calls, so the clock and model protocol can be tested independently.
public class PerformanceData {
    public string gpu_note{get;set;}
    public string assist_note{get;set;}
    public int assist_done{get;set;}
    public string mode{get;set;}
    public int asr_done{get;set;}
    public int asr_total{get;set;}
    public int asr_workers{get;set;}
    public string AssistProgress(){
        string note=String.IsNullOrWhiteSpace(assist_note)?"":assist_note.Trim();
        string count="GPU 已协助 "+Math.Max(0,assist_done)+" 段";
        return note==""?count:count+"  ·  "+note;
    }
    public string RecognitionProgress(){
        if(asr_total<=0)return "识别进度待统计";
        int done=Math.Max(0,Math.Min(asr_done,asr_total));
        string workers=asr_workers==2?"双片段识别":asr_workers+" 段并行识别";
        return "识别进度  "+done+" / "+asr_total+" 段  ·  "+(100L*done/asr_total)+"%"+(asr_workers>1&&done<asr_total?"  ·  "+workers:"");
    }
    public static string Rate(double rate,double seconds){
        // An instant cache hit or bypassed translation has no measurable rate.
        if(!(seconds>=1&&rate>0&&rate<1000))return "—";
        return rate<.01?"<0.01×":rate.ToString("0.00",CultureInfo.InvariantCulture)+"×";
    }
    public double asr_rate{get;set;}
    public double mt_rate{get;set;}
    public double asr_seconds{get;set;}
    public double mt_seconds{get;set;}
    public double eta{get;set;}
}
public class Snapshot {
    public string message {get;set;}
    public string file {get;set;}
    public int progress {get;set;}
    public bool done {get;set;}
    public bool error {get;set;}
    public object[][] rows {get;set;}
    public double[][] ranges {get;set;}
    public double[][] reviewed_ranges {get;set;}
    public int review_total {get;set;}
    public int review_done {get;set;}
    public int review_fallback {get;set;}
    public double review_seconds {get;set;}
    public string review_note {get;set;}
    public string ReviewProgress(){
        return "审校 "+review_done+" / "+review_total+" 批  ·  回退 "+review_fallback+" 批  ·  "+
            review_seconds.ToString("0.0",CultureInfo.InvariantCulture)+" 秒"+
            (String.IsNullOrWhiteSpace(review_note)?"":"  ·  "+review_note.Trim());
    }
    public static Snapshot Parse(string s) {
        return new JavaScriptSerializer {MaxJsonLength=32000000}.Deserialize<Snapshot>(s);
    }
    public bool parallel {get;set;}
    public int ahead {get;set;}
    public double Ahead(double t,bool reviewed=false){
        var spans=reviewed?reviewed_ranges:ranges;
        double end=t;
        if(spans!=null)foreach(var r in spans){
            if(r==null||r.Length!=2)continue;
            if(r[0]>end)break;
            if(r[1]>end)end=r[1];
        }
        return end-t;
    }
    public double Replay(double t){
        if(rows==null||rows.Length==0)return -1;
        double pos=-1;
        foreach(var row in rows){
            double start=Convert.ToDouble(row[0],CultureInfo.InvariantCulture);
            if(start>t)break;
            pos=start;
        }
        return pos;
    }
    public bool Prepared(double t,int goal,double duration,bool reviewed=false){
        if(done||error)return true;
        double ahead=Ahead(t,reviewed);
        return ahead>0&&ahead+.01>=(duration>0?Math.Min(goal,Math.Max(0,duration-t)):goal);
    }
    public bool Buffered(double t,bool reviewed=false) {
        return !error&&(done||Ahead(t,reviewed)>0);
    }
    public string At(double t) {
        var row=CueAt(t);
        return row==null?"":(string)row[2];
    }
    internal object[] CueAt(double t){
        if(rows==null||rows.Length==0)return null;
        int l=0,r=rows.Length;
        while(l<r){
            int mid=(l+r)/2;
            if(Convert.ToDouble(rows[mid][0],CultureInfo.InvariantCulture)<=t)l=mid+1;
            else r=mid;
        }
        return l>0 && t<Convert.ToDouble(rows[l-1][1],CultureInfo.InvariantCulture)?rows[l-1]:null;
    }
}

// Keep an already displayed line stable until its cue ends. In particular,
// don't latch an empty line while waiting for a frozen clock to get subtitles.
public sealed class CaptionLatch {
    double start,end;
    int epoch,offset;
    string text="";
    public void Clear(){text="";}
    public string Read(Snapshot snap,MediaClock clock,int delay,bool canDisplay){
        double t=clock.Time-delay/1000.0;
        var row=snap.CueAt(t);
        double next=row==null?-1:Convert.ToDouble(row[0],CultureInfo.InvariantCulture);
        if(text!=""&&epoch==clock.Epoch&&offset==delay&&start<=t&&t<end&&next<=start)return text;
        Clear();
        if(!canDisplay||row==null)return "";
        start=next;end=Convert.ToDouble(row[1],CultureInfo.InvariantCulture);
        offset=delay;epoch=clock.Epoch;
        return text=(string)row[2]??"";
    }
}

public class BufferControl {
    public bool Enabled;
    public bool Waiting {get;private set;}
    public bool TimedOut {get;private set;}
    public bool Bypassing {get{return skip;}}
    public bool AutoPaused {get{return Waiting&&paused;}}
    public bool Filling=true;
    bool paused,skip,retryResume;
    int progressAt,commandAt,batches,notifications;
    double coverage;
    public void Clear(){notifications++;Waiting=paused=skip=TimedOut=retryResume=false;Filling=true;}
    public void Seek(){skip=TimedOut=false;Filling=true;coverage=-1;}
    // A job reset must not discard a failed resume queued by a previous
    // reset. Only a confirmed pause initiated by this buffer may be released.
    public uint Release(int mode){
        bool resume=Waiting&&paused&&mode==1;
        Waiting=paused=false;
        Seek();
        return resume?0xA0000004u:0;
    }
    public uint RetryResume(int mode){
        if(!retryResume)return 0;
        retryResume=false;
        return mode==1?0xA0000004u:0;
    }
    public void Dispatch(uint command,Func<uint,bool> send){
        // SendMessageTimeout can pump a new playback or unload event before
        // returning failure. Never re-arm a stale resume in that case.
        int before=notifications;
        if(command==0||send(command)||notifications!=before)return;
        if(command==0xA0000004u)retryResume=true;
        else if(command==0xA0000005u)Clear();
    }
    public uint Update(bool playing,Snapshot snap,double t,double duration,bool wait,int goal,bool quality,int now){
        if(retryResume)return 0;
        Enabled=(wait||quality)&&!snap.error&&!snap.done;
        bool beyondEnd=duration>0&&t>=duration;
        bool available=beyondEnd||snap.Buffered(t,quality);
        if(!available)Filling=true;
        if(!wait||beyondEnd||snap.Prepared(t,goal,duration,quality))Filling=false;
        bool ready=available&&!Filling;
        // A 120 s goal may take >60 s. Several batches can settle before
        // a single complete slot is added to the reviewed window.
        double end=t+snap.Ahead(t,quality);
        if(!Waiting||end>coverage+.001||snap.review_done>batches){
            coverage=end;batches=snap.review_done;progressAt=now;
        }
        if(!Waiting)commandAt=now;
        if(Enabled&&quality&&Waiting&&paused&&!ready&&unchecked(now-progressAt)>=60000){
            Clear();TimedOut=skip=true;
            return 0xA0000004u;
        }
        if(Waiting&&!paused&&playing&&unchecked(now-commandAt)>2000)Clear();
        return Decide(playing,ready);
    }
    public void Playback(int mode) {
        notifications++;retryResume=false;
        if(mode==1&&Waiting)paused=true;
        if(mode==0&&Waiting&&paused){Clear();skip=true;}
        if(mode==2)Clear();
    }
    // Pause only a playing video. Never automatically resume a user-initiated pause.
    public uint Decide(bool playing,bool ready) {
        if(!Enabled||ready){
            bool resume=Waiting&&paused;
            if(Waiting&&!paused&&playing)return 0;
            Waiting=paused=skip=TimedOut=false;
            return resume?0xA0000004u:0;
        }
        if(playing&&!Waiting&&!skip){Waiting=true;return 0xA0000005u;}
        return 0;
    }
}

public class MediaClock {
    public double Time,Duration;
    public int Epoch,Track;
    public int PlaybackMode=2;
    public string FileName="";
    public bool Loaded,Refresh,NeedList;
    public readonly BufferControl Buffer=new BufferControl();
    static double Seconds(string v){
        double n;
        return double.TryParse(v.Replace(',','.'),NumberStyles.Float,CultureInfo.InvariantCulture,out n)?Math.Max(0,n):0;
    }
    public void Receive(uint cmd,string msg){
        int idx;
        string[] a=msg.Split('|');
        switch(cmd){
        case 0x50000001:
            Loaded=msg=="2"; Refresh=Loaded;
            if(!Loaded){Time=Duration=0;Track=0;FileName="";PlaybackMode=2;NeedList=false;Epoch++;Buffer.Clear();}
            break;
        case 0x50000002:
            if(int.TryParse(msg,out idx)){PlaybackMode=idx;Buffer.Playback(idx);}
            break;
        case 0x50000003:
            if(a.Length<5)return;
            Loaded=true;
            Duration=Seconds(a[a.Length-1]);
            string path=a[a.Length-2];
            if(File.Exists(path)&&Path.IsPathRooted(path)){FileName=path;NeedList=false;}
            else if(FileName=="")NeedList=true;
            break;
        case 0x50000005:case 0x5000000C:
            if(int.TryParse(a[a.Length-1],out idx))Track=Math.Max(0,idx);
            break;
        case 0x50000006:
            if(NeedList&&int.TryParse(a[a.Length-1],out idx)&&idx>=0&&idx<a.Length-1&&File.Exists(a[idx]))FileName=a[idx];
            NeedList=false;break;
        case 0x50000007:case 0x50000008:
            double sec=Seconds(msg);
            if(cmd==0x50000008||Math.Abs(sec-Time)>2)Epoch++;
            Time=sec;break;
        }
    }
    public double SubtitleTime(int delay){return Math.Max(0,Time-delay/1000.0);}
    public string Position(bool full,int delay=0) {
        return SubtitleTime(delay).ToString("F3",CultureInfo.InvariantCulture)+(full?" 1 ":" 0 ")+Duration.ToString("F3",CultureInfo.InvariantCulture)+" "+Epoch;
    }
    public string WorkerPosition(bool full,int delay,bool wait,int goal,bool quality){
        // A pause for first-pass buffering must not give background review
        // priority over reaching the requested playback window.
        int prefetch=wait&&!quality&&PlaybackMode==1&&Buffer.AutoPaused&&Buffer.Filling?goal:0;
        return Position(full,delay)+" "+PlaybackMode+" "+prefetch;
    }
}
