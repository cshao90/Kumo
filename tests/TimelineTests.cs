using System;
using System.Globalization;
using System.IO;
class Test {
    static int n;
    static void Check(bool ok,string what){if(!ok)throw new Exception(what);n++;}
    static MediaClock Playing(){
        var clock=new MediaClock();
        clock.Receive(0x50000001,"2");
        clock.Receive(0x50000003,"Video|||"+Path.GetFullPath("Timeline.cs")+"|45.000");
        clock.Receive(0x50000002,"0");
        return clock;
    }
    static void BackgroundPlayback(){
        // After a cached worker exits there are no more job updates. MPC
        // position replies alone must advance the cue through real gaps.
        var clock=Playing();
        var saved=Snapshot.Parse("{\"done\":true,\"ranges\":[[0,45]],\"rows\":["+
            "[0.24,1.2,\"第一句\"],[1.84,2.4,\"第二句\"],[2.4,3.2,\"第三句\"],[4.8,5.6,\"第四句\"]]}");
        clock.Buffer.Enabled=true;
        for(int ms=0;ms<=6400;ms+=80){
            string position=(ms/1000.0).ToString("F3",CultureInfo.InvariantCulture);
            clock.Receive(0x50000007,position);
            string expected=ms<240?"":ms<1200?"第一句":ms<1840?"":ms<2400?"第二句":
                ms<3200?"第三句":ms<4800?"":ms<5600?"第四句":"";
            Check(saved.At(clock.Time)==expected,"cached caption at "+position);
            Check(clock.Buffer.Decide(clock.PlaybackMode==0,saved.Prepared(clock.Time,30,clock.Duration))==0,
                  "completed subtitle gap is not a buffering pause");
        }
        Check(clock.Epoch==0&&clock.PlaybackMode==0&&clock.Time==6.4,"uninterrupted background progress");
    }
    static void PausedTranslation(){
        var clock=Playing();
        clock.Receive(0x50000007,"1.600");
        clock.Receive(0x50000002,"1");
        clock.Buffer.Enabled=true;
        var pending=Snapshot.Parse("{\"done\":false,\"rows\":[[0,1,\"上句\"]],\"ranges\":[[0,1.5]]}");
        Check(!pending.Buffered(clock.Time)&&pending.At(clock.Time)=="","pending translation clears previous cue");
        Check(clock.Buffer.Decide(clock.PlaybackMode==0,pending.Buffered(clock.Time))==0,"manual pause stays manual");
        // A new snapshot can supply the line before any new clock message.
        var updated=Snapshot.Parse("{\"done\":false,\"rows\":[[0,1,\"上句\"],[1.5,2,\"补译\"],[2.5,3,\"下句\"]],\"ranges\":[[0,5]]}");
        Check(updated.Buffered(clock.Time)&&updated.At(clock.Time)=="补译","new translation at frozen clock");
        Check(clock.Buffer.Decide(clock.PlaybackMode==0,updated.Buffered(clock.Time))==0,"ready does not resume manual pause");
        Check(clock.Time==1.6&&clock.PlaybackMode==1&&clock.Epoch==0,"translation never moves playback");
        clock.Receive(0x50000002,"0");
        clock.Receive(0x50000007,"2.000");
        Check(updated.At(clock.Time)==""&&updated.Buffered(clock.Time),"prepared silence after resume");
        clock.Receive(0x50000007,"2.500");
        Check(updated.At(clock.Time)=="下句","next cue after resume");
    }
    static void SeekAcrossPartialRanges(){
        var clock=Playing();
        var partial=Snapshot.Parse("{\"done\":false,\"rows\":[[0,1,\"甲\"],[20,21,\"乙\"]],\"ranges\":[[0,2],[20,22]]}");
        clock.Receive(0x50000007,"0.400");
        Check(partial.At(clock.Time)=="甲","first cue before seek");
        clock.Receive(0x50000008,"10.000");
        Check(clock.Epoch==1&&!partial.Buffered(clock.Time)&&partial.At(clock.Time)=="","seek into unprocessed range");
        clock.Receive(0x50000008,"20.250");
        Check(clock.Epoch==2&&partial.At(clock.Time)=="乙","seek to prefetched cue");
        clock.Receive(0x50000008,"21.000");
        Check(clock.Epoch==3&&partial.Buffered(clock.Time)&&partial.At(clock.Time)=="","short seek to prepared silence");
        clock.Receive(0x50000008,"0.500");
        Check(clock.Epoch==4&&partial.At(clock.Time)=="甲","reverse seek restores original cue");
    }
    static void ReviewAndPlayback(){
        const uint pause=0xA0000005u,resume=0xA0000004u;
        var snap=Snapshot.Parse("{\"ranges\":[[0,180]],\"reviewed_ranges\":[[0,1],[100,180]],"+
            "\"review_total\":7,\"review_done\":2,\"review_fallback\":1,\"review_seconds\":2.5,\"review_note\":\"保留初译\"}");
        Check(snap.ReviewProgress()=="审校 2 / 7 批  ·  回退 1 批  ·  2.5 秒  ·  保留初译","batch progress and fallback");
        Check(snap.Ahead(1)==179&&snap.Ahead(1,true)==0,"reviewed ranges have holes");
        Check(snap.Prepared(100,120,180,true)&&!snap.Prepared(0,120,180,true),"honor reviewed goal and tail");
        var b=new BufferControl();
        Check(b.Update(true,snap,1,180,false,120,false,0)==0,"flow plays draft");
        Check(b.Update(true,snap,1,180,true,120,false,1)==0,"flow waits only for draft");
        Check(b.Update(true,snap,1,180,false,120,true,2)==pause,"quality waits even if ordinary buffering disabled");
        b.Playback(1);
        Check(b.Update(false,snap,1,180,false,120,true,3)==0,"single pause");
        snap.reviewed_ranges[0][1]=2;
        Check(b.Update(false,snap,1,180,false,120,true,4)==resume,"quality without wait needs only current slot");
        b.Dispatch(resume,c=>false);
        Check(b.RetryResume(1)==resume,"retry timed out IPC resume");
        b.Dispatch(resume,c=>false);b.Playback(0);b.Playback(1);
        Check(b.RetryResume(1)==0,"new manual pause cancels queued retry");
        Check(b.Update(false,snap,1,180,false,120,true,6)==0,"new manual pause cancels retry");
        b.Seek();
        Check(b.Update(true,snap,1,180,true,120,true,10)==pause,"quality waits for 120 seconds of reviewed subtitles");
        b.Playback(1);
        snap.review_done++;
        Check(b.Update(false,snap,1,180,true,120,true,50010)==0,"progress inside a slot");
        Check(b.Update(false,snap,1,180,true,120,true,90010)==0,"no premature timeout after 60 seconds with progress");
        snap.reviewed_ranges[0][1]=50;
        Check(b.Update(false,snap,1,180,true,120,true,95010)==0,"contiguous coverage updates timer");
        Check(b.Update(false,snap,1,180,true,120,true,145010)==0,"still waiting for 120 second goal");
        snap.reviewed_ranges[0][1]=100;
        Check(b.Update(false,snap,1,180,true,120,true,145020)==resume,"adjacent reviewed windows meet goal");
        b.Playback(0);
        Check(b.Update(true,snap,98,180,true,120,true,145030)==0,"no stutter after initial buffering");
        snap.reviewed_ranges=null;b.Seek();
        Check(b.Update(true,snap,1,180,false,0,true,Int32.MaxValue-30000)==pause,"missing review ranges not yet ready");
        b.Playback(1);
        Check(b.Update(false,snap,1,180,false,0,true,Int32.MinValue+29998)==0,"before timeout across tick wrap");
        Check(b.Update(false,snap,1,180,false,0,true,Int32.MinValue+29999)==resume&&b.TimedOut&&b.Bypassing,"fallback after 60 seconds");
        b.Playback(0);
        Check(b.Update(true,snap,1,180,false,0,true,0)==0,"timeout must not cause repeat pausing");
        b.Seek();
        Check(!b.TimedOut&&!b.Bypassing&&b.Update(true,snap,22,180,false,0,true,10)==pause,"seek resets timeout");
        b.Playback(1);b.Playback(0);
        Check(b.Bypassing&&b.Update(true,snap,22,180,false,0,true,20)==0,"manual bypass");
        b.Playback(1);
        Check(b.Update(false,snap,22,180,false,0,true,80000)==0,"manual pause cannot time out");
        snap.reviewed_ranges=snap.ranges;
        Check(b.Update(false,snap,22,180,false,0,true,81000)==0&&!b.Bypassing,"finish review while manually paused");
        snap.reviewed_ranges=null;b.Playback(0);
        Check(b.Update(true,snap,22,180,false,0,true,82000)==pause,"wait for next gap");
        b.Playback(1);snap.error=true;
        Check(b.Update(false,snap,22,180,false,0,true,82100)==resume,"release on failure");
        b.Playback(0);snap.error=false;
        Check(b.Update(true,snap,180,180,false,0,true,82200)==0,"never pause beyond duration");
        Check(b.Update(true,snap,179,180,false,0,true,82300)==pause,"last slot");
        b.Playback(1);snap.done=true;
        Check(b.Update(false,snap,179,180,false,0,true,82400)==resume,"completed legacy job has no reviewed ranges");
    }
    static void ReleaseAndRetry(){
        const uint pause=0xA0000005u,resume=0xA0000004u;
        var clock=Playing();
        var b=clock.Buffer;
        var snap=new Snapshot();
        Check(clock.WorkerPosition(true,0,true,120,false)=="0.000 1 45.000 0 0 0","playing has no automatic goal");
        clock.Receive(0x50000002,"1");
        Check(b.Release(1)==0&&b.RetryResume(1)==0,"changing style during manual pause never resumes");
        Check(clock.WorkerPosition(false,0,true,120,false)=="0.000 0 45.000 0 1 0","manual pause allows review");
        clock.Receive(0x50000002,"0");
        Check(b.Update(true,snap,0,45,true,120,false,0)==pause,"flow requested prefill");
        Check(b.Release(1)==0,"an unacknowledged pause is not owned");
        Check(b.Update(true,snap,0,45,true,120,false,1)==pause,"request pause again");
        clock.Receive(0x50000002,"1");
        foreach(int goal in new[]{0,30,60,120}){
            Check(clock.WorkerPosition(true,0,true,goal,false)=="0.000 1 45.000 0 1 "+goal,"automatic flow prefill "+goal);
            Check(clock.WorkerPosition(true,0,true,goal,true)=="0.000 1 45.000 0 1 0","quality prioritizes review "+goal);
        }
        Check(clock.WorkerPosition(true,0,false,120,false).EndsWith(" 1 0"),"disabled wait never requests a goal");
        int sends=0;
        b.Dispatch(b.Release(1),c=>{Check(c==resume,"release auto pause on worker error");sends++;return false;});
        Check(!b.Waiting&&b.Release(1)==0,"second job reset cannot double-release");
        Check(b.Update(false,snap,0,45,false,0,true,2)==0,"do not retry in same tick");
        b.Dispatch(b.RetryResume(1),c=>{Check(c==resume,"retry while worker absent");sends++;return false;});
        b.Dispatch(b.RetryResume(1),c=>{Check(c==resume,"retry survives repeated timeout");sends++;return true;});
        Check(sends==3&&b.RetryResume(1)==0,"successful resume sent only once");
        foreach(string action in new[]{"play","pause","unload","reentrant-pause","reentrant-unload"}){
            clock.Receive(0x50000001,"2");
            clock.Receive(0x50000002,"0");
            Check(b.Update(true,snap,0,45,false,0,true,3)==pause,"quality auto pause before "+action);
            clock.Receive(0x50000002,"1");
            b.Dispatch(b.Release(1),c=>{
                if(action=="reentrant-pause")clock.Receive(0x50000002,"1");
                if(action=="reentrant-unload")clock.Receive(0x50000001,"0");
                return false;
            });
            if(action=="pause")clock.Receive(0x50000002,"1");
            if(action=="play")clock.Receive(0x50000002,"0");
            if(action=="unload")clock.Receive(0x50000001,"0");
            Check(b.RetryResume(1)==0,"superseded resume canceled on "+action);
        }
    }
    static void StableCurrentLine(){
        var clock=Playing();
        var draft=Snapshot.Parse("{\"rows\":[[0,1,\"初译\"],[1,2,\"第二句\"]]}");
        var reviewed=Snapshot.Parse("{\"rows\":[[0,1,\"审后\"],[1,2,\"审后第二句\"]]}");
        var line=new CaptionLatch();
        clock.Receive(0x50000007,"0.450");
        Check(line.Read(draft,clock,0,false)=="","quality must not lock hidden initial draft");
        Check(line.Read(reviewed,clock,0,true)=="审后","first reviewed cue at frozen time");
        line.Clear();
        Check(line.Read(new Snapshot(),clock,0,true)=="","no initial line");
        Check(line.Read(draft,clock,0,true)=="初译","late draft can appear");
        clock.Receive(0x50000002,"1");
        Check(line.Read(reviewed,clock,0,true)=="初译","review never rewrites visible paused cue");
        Check(line.Read(new Snapshot(),clock,0,true)=="初译","temporary missing row does not flash");
        clock.Receive(0x50000008,"0.450");
        Check(line.Read(reviewed,clock,0,true)=="审后","seek unlocks same cue");
        Check(line.Read(draft,clock,100,true)=="初译","changing offset unlocks cue");
        clock.Receive(0x50000007,"1.100");
        Check(line.Read(reviewed,clock,100,true)=="审后第二句","next cue uses reviewed text");
        line.Clear();
        Check(line.Read(draft,clock,100,true)=="第二句","switch resets latch");
        clock.Receive(0x50000007,"2.100");
        Check(line.Read(draft,clock,100,true)=="","precise end");
    }
    static void ShortReplies(){
        var clock=Playing();
        var line=new CaptionLatch();
        var saved=Snapshot.Parse("{\"done\":true,\"rows\":[[1.21,1.25,\"はい\"],[1.8,2.5,\"次の人\"]]}");
        Check(saved.At(1.24)=="はい"&&saved.At(1.25)=="","raw lookup keeps the original end");
        for(int ms=1120;ms<=1920;ms+=80){
            clock.Time=ms/1000.0;
            string expected=ms<1210?"":ms<1760?"はい":ms<1800?"":"次の人";
            Check(line.Read(saved,clock,0,true)==expected,"40 ms reply between 80 ms ticks at "+ms);
        }
        Check(saved.At(1.28)=="","overlay never changes source times");
        clock.Receive(0x50000008,"1.28");
        Check(line.Read(saved,clock,0,true)=="","seek after short cue stays blank");
        clock.Time=1.36;
        Check(line.Read(saved,clock,0,true)=="","expired cue stays hidden on the next tick");
        clock.Receive(0x50000008,"1.22");
        Check(line.Read(saved,clock,0,true)=="はい","seek into short cue is valid");
        clock.Time=1.40;
        Check(line.Read(saved,clock,0,true)=="はい","short cue remains readable");
        Check(line.Read(saved,clock,100,true)=="","offset change cannot restore an expired line");
        clock.Time=1.48;
        Check(line.Read(saved,clock,100,true)=="","new offset starts a new playback window");
        line.Clear();
        Check(line.Read(saved,clock,0,true)=="","job reset cannot resurrect a short cue");
        var adjacent=Snapshot.Parse("{\"rows\":[[1.21,1.25,\"短\"],[1.31,2.1,\"下句\"]]}");
        clock.Time=1.2;
        Check(line.Read(new Snapshot(),clock,0,true)=="","blank before late snapshot");
        clock.Time=1.28;
        Check(line.Read(adjacent,clock,0,true)=="短","late arrival within playback window");
        clock.Time=1.31;
        Check(line.Read(adjacent,clock,0,true)=="下句","never cover a new line");
        var nested=Snapshot.Parse("{\"rows\":[[1,1.55,\"主句\"],[1.21,1.25,\"答复\"]]}");
        clock.Time=1.22;
        Check(line.Read(nested,clock,0,true)=="答复","overlapping reply starts");
        clock.Time=1.28;
        Check(line.Read(nested,clock,0,true)=="主句","active cue beats short extension");
        clock.Time=1.60;
        Check(line.Read(nested,clock,0,true)=="","nested reply never returns after the active cue");
        clock.Receive(0x50000008,"1.42");
        Check(line.Read(nested,clock,0,true)=="主句","seek after a nested reply");
        Check(saved.Replay(1.4,300)<0,"delayed first cue not yet replayable");
        Check(Math.Abs(saved.Replay(1.95,300)-1.51)<.0001,"replay delayed cue at shifted time");
        Check(Math.Abs(saved.Replay(1.6,-300)-1.5)<.0001,"replay advanced cue at shifted time");
        Check(saved.Replay(.1,-1300)==0,"replay cannot seek before media");
        var edge=Snapshot.Parse("{\"rows\":[[1.1,1.3,\"短句\"]]}");
        Check(edge.Replay(1.2,100)==1.2,"shifted replay starts exactly at a millisecond boundary");
        clock.Receive(0x50000008,"1.400");
        Check(line.Read(edge,clock,100,true)=="","seek exactly to the shifted end");
    }
    static void Main(){
        CultureInfo.CurrentCulture=new CultureInfo("de-DE");
        BackgroundPlayback();
        PausedTranslation();
        SeekAcrossPartialRanges();
        ReviewAndPlayback();
        ReleaseAndRetry();
        StableCurrentLine();
        ShortReplies();
        var perf=new System.Web.Script.Serialization.JavaScriptSerializer()
            .Deserialize<PerformanceData>("{\"asr_done\":3,\"asr_total\":12}");
        Check(perf.RecognitionProgress().Contains("3 / 12 段  ·  25%"),"progress by recognized slots");
        perf.asr_workers=2;
        Check(perf.RecognitionProgress().Contains("双片段识别"),"parallel speech label");
        perf.asr_workers=3;
        Check(perf.RecognitionProgress().Contains("3 段并行识别"),"two CPU workers and a GPU helper");
        perf.asr_workers=2;
        perf.asr_done=15;
        Check(!perf.RecognitionProgress().Contains("双片段识别"),"hide worker label after speech ends");
        Check(perf.RecognitionProgress().Contains("100%"),"ignore out-of-range recognition progress");
        perf.asr_total=0;
        Check(!perf.RecognitionProgress().Contains("%"),"no denominator yet");
        var helper=new System.Web.Script.Serialization.JavaScriptSerializer()
            .Deserialize<PerformanceData>("{\"asr_done\":6,\"asr_total\":12,\"assist_note\":\"GPU 辅助识别中\",\"assist_done\":2,\"gpu_note\":\"正在翻译\"}");
        Check(helper.AssistProgress().Contains("GPU 已协助 2 段")&&helper.AssistProgress().Contains("GPU 辅助识别中"),"assistant work counter and state");
        Check(helper.RecognitionProgress().Contains("6 / 12 段")&&helper.gpu_note=="正在翻译","assistant never added to total twice or merged into translation state");
        helper.assist_note="显存不足，GPU 仅翻译";
        Check(helper.AssistProgress().Contains("显存不足，GPU 仅翻译"),"helper fallback explanation");
        helper.assist_note=null;
        Check(helper.AssistProgress()=="GPU 已协助 2 段","preserve helper total after completion");
        Check(PerformanceData.Rate(2050,1)=="—"&&PerformanceData.Rate(123,.1)=="—","hide instant cache rates");
        Check(PerformanceData.Rate(.87,5)=="0.87×","render valid rates");
        Snapshot x=Snapshot.Parse(File.ReadAllText("tests/sample.json"));
        Check(x.At(.239)==""&&x.At(.24)=="你好","start edge");
        Check(x.At(1.24)=="再见"&&x.At(1.5)=="","end edge");
        Check(x.At(3600)==""&&x.At(.6)=="你好","seek backward");
        Check(x.Buffered(17.98)&&!x.Buffered(18),"ready boundary");
        Check(x.Buffered(120.1)&&!x.Buffered(45),"hole");
        Check(x.Ahead(17)==1&&x.Ahead(50)==0,"count consecutive seconds");
        Check(x.Replay(5)==1.24&&x.Replay(.1)<0,"replay previous cue");
        Check(!x.Prepared(5,30,138)&&x.Prepared(5,0,138),"buffer duration");
        Check(x.Prepared(136,60,138),"short end");
        var clock=new MediaClock();
        clock.Receive(0x50000001,"2");
        clock.Receive(0x50000003,"TITLE|author|description|not-a-file|3500.500");
        Check(clock.NeedList,"playlist requested");
        clock.Receive(0x50000006,"x|Timeline.cs|1");
        Check(clock.FileName=="Timeline.cs","playlist fallback");
        clock.Receive(0x5000000C,"2");
        Check(clock.Track==2,"track");
        clock.Receive(0x50000008,"12.304");
        Check(clock.Position(true)=="12.304 1 3500.500 1","invariant clock");
        Check(clock.Position(false,500)=="11.804 0 3500.500 1"&&clock.Time==12.304,"worker schedules offset subtitle location, player clock unchanged");
        Check(clock.Position(true,15000)=="0.000 1 3500.500 1","delayed start clamped for worker");
        clock.Receive(0x50000007,"12.305");
        Check(clock.Epoch==1,"ordinary progress");
        var b=clock.Buffer;b.Enabled=true;
        Check(b.Decide(false,false)==0,"never unpause manual pause");
        Check(b.Decide(true,false)==0xA0000005,"pause once");
        clock.Receive(0x50000002,"1");
        Check(b.Decide(false,false)==0,"keep waiting");
        Check(b.Decide(false,true)==0xA0000004,"resume after ready");
        b.Decide(true,false);b.Playback(1);b.Playback(0);
        Check(b.Decide(true,false)==0,"manual resume wins");
        clock.Receive(0x50000001,"0");
        Check(clock.Track==0&&clock.Time==0&&clock.FileName=="","clear old media");
        Console.WriteLine("PASS {0} clock, overlay and buffer checks",n);
    }
}
