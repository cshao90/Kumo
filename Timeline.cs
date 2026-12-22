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
    public double[][] listen {get;set;}
    public string listen_key {get;set;}
    public double subtitle_duration {get;set;}
    public string jp_text {get;set;}
    public int jp_read {get;set;}
    public string[] jp_lines {get;set;}
    public bool HasJapaneseTrack{get{return jp_text=="external"||jp_text=="embedded";}}
    public string JapaneseLine(int row){
        if(!HasJapaneseTrack||jp_lines==null||rows==null||jp_lines.Length!=rows.Length||
           row<0||row>=jp_lines.Length)return null;
        string value=jp_lines[row];
        return String.IsNullOrWhiteSpace(value)||value.Length>360?null:value;
    }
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
    public double Replay(double t,int delay=0){
        int i=LastStarted(MediaClock.Shift(t,delay));
        return i<0?-1:Math.Max(0,MediaClock.Shift(Start(rows[i]),-delay));
    }
    // MPC and the demuxer can report slightly different ends. A partial
    // seek can finish the final slot without processing the whole movie.
    internal double EffectiveDuration(double duration){
        if(subtitle_duration>0&&!Double.IsInfinity(subtitle_duration))
            return duration>0?Math.Min(duration,subtitle_duration):subtitle_duration;
        return duration;
    }
    public bool Prepared(double t,int goal,double duration,bool reviewed=false){
        if(done||error)return true;
        duration=EffectiveDuration(duration);
        if(duration>0&&t>=duration)return true;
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
    static double Start(object[] row){return Convert.ToDouble(row[0],CultureInfo.InvariantCulture);}
    static double End(object[] row){return Convert.ToDouble(row[1],CultureInfo.InvariantCulture);}
    int LastStarted(double t){
        int l=0,r=rows==null?0:rows.Length;
        while(l<r){
            int mid=(l+r)/2;
            if(Start(rows[mid])<=t)l=mid+1;
            else r=mid;
        }
        return l-1;
    }
    object[][] indexedRows;
    double[] maxEnds;
    void IndexEnds(){
        if(indexedRows==rows)return;
        maxEnds=new double[rows.Length];
        for(int j=0;j<rows.Length;j++)maxEnds[j]=Math.Max(j==0?0:maxEnds[j-1],End(rows[j]));
        indexedRows=rows;
    }
    object[] EarlierAt(int index,double t){
        if(index<1)return null;
        if(t<End(rows[index-1]))return rows[index-1];
        IndexEnds();
        for(int j=index-2;j>=0&&maxEnds[j]>t;j--)if(t<End(rows[j]))return rows[j];
        return null;
    }
    public string TextForFlag(double[] point){
        if(point==null||point.Length!=3||!(point[0]<point[1]))return "";
        if(point[2]==8){
            for(int i=LastStarted(point[0]+.002);i>=0&&Start(rows[i])>point[0]-.002;i--){
                if(Matches(rows[i],point))return rows[i][2] as string??"";
            }
        }
        return At((point[0]+point[1])*.5);
    }
    // The selected Japanese text track can also contain simultaneous lines.
    // Ordinary edited audio-mode SRT files retain latest-cue behaviour.
    static bool Matches(object[] item,double[] hit) {
        return Math.Abs(hit[0]-Start(item))<.002&&Math.Abs(hit[1]-End(item))<.002;
    }
    object[] WithReply(int i,double t) {
        var item=rows[i];
        bool timed=jp_text=="embedded"||jp_text=="external";
        if(i==0||(!timed&&(listen==null||listen.Length==0)))return item;
        // Several short replies can follow one another under a single
        // long line. The immediately previous reply may already be over.
        var prior=EarlierAt(i,t);
        if(prior==null)return item;
        // Only show two lines during the intersection. A response may
        // extend beyond the main turn or even start slightly before it.
        double at=Start(item),until=Math.Min(End(prior),End(item));
        if(t>=until||at>=until)return item;
        if(timed){
            var a=prior[2] as string;
            var b=item[2] as string;
            if(String.IsNullOrWhiteSpace(a)||String.IsNullOrWhiteSpace(b)||a.Trim()==b.Trim())return item;
            return new object[]{at,until,a.Trim()+"\n"+b.Trim()};
        }
        bool priorIsReply=false,currentIsReply=false;
        foreach(var hit in listen){
            if(hit==null||hit.Length!=3||hit[2]!=8d)continue;
            if(Matches(prior,hit))priorIsReply=true;
            if(Matches(item,hit))currentIsReply=true;
        }
        // Ambiguous or unmarked overlap retains normal SRT semantics.
        if(priorIsReply==currentIsReply)return item;
        string lead=(priorIsReply?item:prior)[2] as string;
        string reply=(priorIsReply?prior:item)[2] as string;
        if(String.IsNullOrWhiteSpace(lead)||String.IsNullOrWhiteSpace(reply))return item;
        string pair=lead.Trim()==reply.Trim()?lead.Trim():"— "+lead.Trim()+"\n— "+reply.Trim();
        return new object[]{at,until,pair};
    }
    internal object[] CueAt(double t,double entered=Double.PositiveInfinity){
        int i=LastStarted(t);
        if(i<0)return null;
        var latest=rows[i];
        if(t<End(latest))return WithReply(i,t);
        // An edited SRT may have a brief reply inside a longer line.
        // Only scan backwards when an earlier cue can still be active.
        if(i>0){
            var earlier=EarlierAt(i,t);
            if(earlier!=null)return earlier;
            IndexEnds();
            if(maxEnds[i-1]>End(latest))return null;
        }
        if(jp_text=="embedded"||jp_text=="external")return null;
        // A marked interjection has a bounded audio interval of its own.
        // The generic reading grace period must not extend it into a new turn.
        if(listen!=null&&t<Start(latest)+.55)
            foreach(var hit in listen)
                if(hit!=null&&hit.Length==3&&hit[2]==8d&&Matches(latest,hit))return null;
        // Only the overlay can bridge a short cue missed between clock ticks.
        // Never resurrect a cue which had already ended at the last seek.
        return entered<End(latest)&&t<Math.Round(Start(latest)+.55,3)?latest:null;
    }
}

// Keep an already displayed line stable until its cue ends. In particular,
// don't latch an empty line while waiting for a frozen clock to get subtitles.
public sealed class CaptionLatch {
    double start,end;
    double entered,lastTime=Double.PositiveInfinity;
    int epoch,offset;
    string text="";
    public void Clear(){text="";lastTime=Double.PositiveInfinity;}
    public string Read(Snapshot snap,MediaClock clock,int delay,bool canDisplay){
        double t=MediaClock.Shift(clock.Time,delay);
        if(epoch!=clock.Epoch||offset!=delay||t<lastTime){
            entered=t;epoch=clock.Epoch;offset=delay;text="";
        }
        lastTime=t;
        var row=snap.CueAt(t,entered);
        double next=row==null?-1:Convert.ToDouble(row[0],CultureInfo.InvariantCulture);
        double stop=row==null?-1:Convert.ToDouble(row[1],CultureInfo.InvariantCulture);
        // A reply can arrive after the first line, with the same start.
        // Permit this addition while keeping ordinary rewording stable.
        if(canDisplay&&row!=null&&next==start&&text.IndexOf('\n')<0&&
           (snap.HasJapaneseTrack||snap.listen!=null)&&((row[2] as string)??"").IndexOf('\n')>=0)
            text="";
        if(text!=""&&start<=t&&((t<end&&next<=start)||(next==start&&stop==end)))return text;
        text="";
        if(!canDisplay||row==null)return "";
        start=next;end=stop;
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
        duration=snap.EffectiveDuration(duration);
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
    // MPC reports milliseconds. Keep exact cue edges after adjusting the
    // offset (e.g. 1.400 - 0.100 must not fall just before 1.300).
    internal static double Shift(double time,int delay){return delay==0?time:Math.Round(time-delay/1000.0,3);}
    public double SubtitleTime(int delay){return Math.Max(0,Shift(Time,delay));}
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
