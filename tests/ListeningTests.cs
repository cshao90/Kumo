using System;
using System.IO;
using System.Linq;
class ListeningTests {
    static int count=0;
    static void Check(bool ok,[System.Runtime.CompilerServices.CallerLineNumber] int line=0){
        count++;
        if(!ok)throw new Exception("Listening check "+count+" failed at line "+line);
    }
    static void Main(){
        string root=Path.Combine(Path.GetTempPath(),Guid.NewGuid().ToString());
        Directory.CreateDirectory(root);
        try{
            Check(StatusText.English("点下方“下载或继续下载”准备复听模型")=="Choose Download or resume to get the listening models.");
            Check(StatusText.English("临时字幕 · 正在复听")=="Preview subtitle · Checking the audio.");
            Check(StatusText.English("临时字幕")=="Preview subtitle");
            Check(StatusText.English("正在复听")=="Checking the audio.");
            Check(StatusText.English("临时字幕 · 正在复听\nGPU")=="Preview subtitle · Checking the audio.\nGPU");
            Check(typeof(Host).Assembly.GetName().Version.ToString()=="2.4.0.0");
            Check(Release.Short(new Version(2,2,0,0))=="2.2");
            Check(Release.Short(new Version(2,3,8,0))=="2.3.8");
            Check(Release.Short(new Version(2,4,0,0))=="2.4.0");
            Check(Release.Short(new Version(2,4,0,1))=="2.4.0.1");
            Check(Release.Short(new Version(2,4))=="2.4");
            Check(Host.Quote(@"D:\")=="\"D:\\.\"");
            Check(Host.Quote(@"E:\offline data\")=="\"E:\\offline data\\.\"");
            Check(Host.Quote(@"D:\media\title.avi")=="\"D:\\media\\title.avi\"");
            Check(Release.Data.EndsWith("KumoData"));
            Check(Release.Install.EndsWith(Path.Combine("Programs","Kumo")));
            Check(Host.Runtime==AppDomain.CurrentDomain.BaseDirectory);
            string fresh=Path.Combine(root,"first-launch");
            Directory.CreateDirectory(fresh);
            var profile=Path.Combine(fresh,"choice21.txt");
            Check(!File.Exists(profile));
            foreach(string chosen in new[]{"anime+sakura","duo+sakura","duo","turbo","cross|duo","haas|duo+sakura"}){
                File.WriteAllText(profile,chosen);
                string oldSpeech,oldMt;
                var oldPass=Host.ParseSettings(chosen,out oldSpeech,out oldMt);
                Check(chosen==Host.SettingsChoice(oldSpeech,oldMt,oldPass));
                Check(File.ReadAllText(profile)==chosen);
                if(!chosen.Contains("|"))Check(oldPass==JapanesePass.Standard);
            }
            Check(Directory.GetFileSystemEntries(fresh).Length==1);
            Check(!SpeechOptions.ReadTextChoice(fresh));
            foreach(bool useText in new[]{true,false,true}){
                SpeechOptions.SaveTextChoice(fresh,useText);
                Check(SpeechOptions.ReadTextChoice(fresh)==useText);
            }
            File.WriteAllText(Path.Combine(fresh,"jp-text.txt"),"unknown");
            Check(!SpeechOptions.ReadTextChoice(fresh));
            Check(File.ReadAllText(profile)=="haas|duo+sakura");
            Check(StatusText.English("未找到可用日文字幕，请下载语音模型")=="No usable Japanese captions. Download speech models.");
            Check(StatusText.English("可读取日文字幕，听写需另下载模型")=="Japanese text is ready. Speech models are optional.");
            Check(Host.TextReady(fresh,true,"duo","sakura","original"));
            Check(!Host.TextReady(fresh,false,"duo","sakura","original"));
            Check(!Host.TextReady(fresh,true,"anime","sakura","original"));
            Check(!Host.TextReady(fresh,true,"duo","sakura","zh"));
            File.WriteAllText(Path.Combine(fresh,Host.TranslationFile("sakura")),"placeholder");
            Check(Host.TextReady(fresh,true,"duo","sakura","zh"));
            Check(!Host.TextReady(fresh,true,"duo","hy","zh"));
            Check(!Host.ModelsReady(fresh,"duo","sakura","zh"));
            string local=Path.Combine(root,"test-sandbox");
            string[] releases=new string[4];
            System.Threading.Tasks.Parallel.For(0,releases.Length,i=>releases[i]=Bundled.Materialize(local));
            var stored=releases[0];
            Check(Directory.Exists(stored)&&releases.All(r=>r==stored));
            Check(stored.StartsWith(Path.Combine(local,"runtime")));
            Check(File.ReadAllBytes(Path.Combine(stored,"live.py")).SequenceEqual(File.ReadAllBytes("pkg/live.py")));
            Check(File.ReadAllBytes(Path.Combine(stored,"kana.txt")).SequenceEqual(File.ReadAllBytes("pkg/kana.txt")));
            Check(File.ReadAllBytes(Path.Combine(stored,"使用说明.txt")).SequenceEqual(File.ReadAllBytes("pkg/使用说明.txt")));
            Check(Directory.GetFiles(stored).Length==Bundled.Names.Length);
            File.WriteAllText(Path.Combine(stored,"unexpected.py"),"");
            bool rejected=false;
            try{Bundled.Materialize(local);}catch(IOException){rejected=true;}
            Check(rejected);
            File.Delete(Path.Combine(stored,"unexpected.py"));
            Check(Bundled.Materialize(local)==stored);
            File.WriteAllText(Path.Combine(stored,"haas.py"),"modified");
            rejected=false;
            try{Bundled.Materialize(local);}catch(IOException){rejected=true;}
            Check(rejected);
            Check(!SpeechOptions.ReadyAt(root));
            string[] required={"acoustic-1","turns/onnx/model.onnx","reazon/tokens.txt",
                "reazon/decoder-epoch-99-avg-1.int8.onnx","reazon/joiner-epoch-99-avg-1.int8.onnx",
                "reazon/encoder-epoch-99-avg-1.int8.onnx"};
            long[] sizes={0,5986908,45754,2959337,2696970,154670139};
            string marker=Path.Combine(root,"acoustic.ready");
            File.WriteAllLines(marker,required);
            for(int i=1;i<required.Length;i++){
                Check(!SpeechOptions.ReadyAt(root));
                string file=Path.Combine(root,required[i]);
                Directory.CreateDirectory(Path.GetDirectoryName(file));
                using(var f=File.OpenWrite(file))f.SetLength(sizes[i]);
            }
            Check(SpeechOptions.ReadyAt(root));
            Check(!SpeechOptions.ReadyAt(root,true));
            string stable=Path.Combine(root,"production","KumoData");
            string trial=Path.Combine(root,"production","KumoSubtitleLab","models");
            foreach(string models in new[]{trial,Path.Combine(stable,"models")}){
                for(int i=1;i<required.Length;i++){
                    string file=Path.Combine(models,required[i]);
                    Directory.CreateDirectory(Path.GetDirectoryName(file));
                    using(var f=File.OpenWrite(file))f.SetLength(sizes[i]);
                }
                File.WriteAllLines(Path.Combine(models,"acoustic.ready"),required);
                Check(SpeechOptions.Ready(stable,false));
                Check(!SpeechOptions.Ready(stable,true));
                Check(SpeechOptions.TrialModels(stable,false)==(models==trial));
            }
            foreach(bool english in new[]{true,false}){
                var prompt=SubtitlePanel.ImportDescription("duo","sakura",false,english,JapanesePass.Adaptive,true);
                Check(prompt.Contains("sakura.gguf")&&prompt.Contains("iq4xs.gguf"));
                Check(!prompt.Contains("turbo")&&!prompt.Contains("haas"));
            }
            string speech,translator;
            foreach(string s in Host.SpeechModels)foreach(string t in Host.Translators)
                foreach(JapanesePass pass in Enum.GetValues(typeof(JapanesePass))){
                    var choice=Host.SettingsChoice(s,t,pass);
                    Check(Host.ParseSettings(choice,out speech,out translator)==(s=="duo"?pass:JapanesePass.Standard));
                    Check(speech==s&&translator==t);
                }
            foreach(var raw in new[]{"haas|bad","haas|anime+sakura","cross|turbo","cross|duo+bad","invalid|duo"})
                Check(Host.ParseSettings(raw,out speech,out translator)==JapanesePass.Standard);
            Check(SubtitlePanel.ImportDescription("duo","sakura",false,true,JapanesePass.Adaptive).Contains("haas"));
            Check(SubtitlePanel.ImportDescription("duo","sakura",false,true,JapanesePass.CrossCheck).Contains("reazon"));
            Check(!SubtitlePanel.ImportDescription("duo","sakura",false,true).Contains("haas"));
            Check(!SubtitlePanel.ImportDescription("duo","sakura",false,true).Contains("turns"));
            File.WriteAllLines(marker,required.Take(3));
            Check(!SpeechOptions.ReadyAt(root));
            File.WriteAllLines(marker,required);
            File.WriteAllText(Path.Combine(root,required[2]),"broken");
            Check(!SpeechOptions.ReadyAt(root));
            foreach(bool english in new bool[]{true,false}){
                string message=SubtitlePanel.ImportDescription("duo","sakura",false,english,JapanesePass.CrossCheck);
                Check(message.Contains("reazon")&&message.Contains("turns")&&message.Contains("sakura.gguf"));
                Check(!SubtitlePanel.ImportDescription("anime","sakura",true,english).Contains("turns"));
            }
            Check(ListenDialog.Stamp(3665.19)=="01:01:05.1");
            Check(ListenDialog.Stamp(0d)=="00:00:00.0");
            Check(!ListenDialog.Valid(new[]{-2d,2d,1d}));
            Check(!ListenDialog.Valid(new[]{0d,2d,Double.NaN}));
            Check(!ListenDialog.Valid(new[]{0d,2d,1.5}));
            Check(ListenDialog.Valid(new[]{0d,2d,8d}));
            Check(!ListenDialog.Valid(new[]{0d,2d,10d}));
            Check(ListenDialog.Gap(new[]{0d,2d,9d}));
            Check(ListenDialog.Gap(new[]{0d,2d,2d}));
            Check(!ListenDialog.Gap(new[]{0d,2d,7d}));
            Check(!ListenDialog.Gap(new[]{0d,0d,9d}));
            Check(!ListenDialog.Gap(null));
            Check(ListenDialog.Category(9,true)=="Possible voice");
            Check(ListenDialog.Category(9,false)=="人声待核对");
            Check(!ListenDialog.Valid(new[]{0d,0d,1d}));
            var snapshot=Snapshot.Parse("{\"listen\":[[3.12,4.3,2]],\"rows\":[[3.12,4.3,\"测试\"]]}");
            Check(ListenDialog.Valid(snapshot.listen[0])&&snapshot.At(3.5)=="测试");
            Check(Snapshot.Parse("{}").listen==null);
            foreach(string sourceKind in new[]{"external","embedded","audio"}){
                string serialized="{\"jp_text\":\""+sourceKind+"\",\"rows\":[[0,7,\"一句\"],[3,5,\"二句\"],[8,8.25,\"再见\"]]}";
                var lines=Snapshot.Parse(serialized);
                Check(lines.jp_text==sourceKind);
                Check(lines.At(1.9)=="一句");
                Check(lines.At(3.2)==(sourceKind=="audio"?"二句":"一句\n二句"));
                Check(lines.At(5.1)=="一句");
                Check(lines.At(8.1)=="再见");
                if(sourceKind!="audio")Check(lines.CueAt(8.35,8.2)==null);
            }
            Check(StatusText.English("已读取原稿，保留无法读取的原有字幕文件")=="Source loaded. Unreadable export left untouched.");
            var side=Snapshot.Parse("{\"jp_text\":\"external\",\"jp_lines\":[\"わかった。\",null],\"rows\":[[17,19,\"知道了。\"],[18,19,\"嗯。\"]]}");
            Check(side.HasJapaneseTrack&&side.JapaneseLine(0)=="わかった。");
            Check(side.JapaneseLine(1)==null&&side.JapaneseLine(-1)==null&&side.JapaneseLine(2)==null);
            side.jp_text="embedded";
            Check(side.HasJapaneseTrack&&side.JapaneseLine(0)=="わかった。");
            side.jp_text="audio";
            Check(!side.HasJapaneseTrack&&side.JapaneseLine(0)==null);
            side.jp_text="external";
            side.jp_lines=new string[]{"別の字幕"};
            Check(side.JapaneseLine(0)==null);
            var scan=Snapshot.Parse("{\"jp_text\":\"scanning\",\"jp_read\":420}");
            Check(scan.jp_read==420&&!scan.HasJapaneseTrack);
            // A second line can be loaded late from a neighbouring slot.
            foreach(string kind in new[]{"external","embedded","audio"}){
                foreach(double until in new[]{21d,23d,24d}){
                    var frozen=new MediaClock{Time=19d};
                    var latch=new CaptionLatch();
                    var old=new Snapshot{jp_text=kind,rows=new object[][]{new object[]{18d,23d,"第二句"}}};
                    var full=new Snapshot{jp_text=kind,
                        rows=new object[][]{new object[]{16d,until,"第一句"},new object[]{18d,23d,"第二句"}},
                        listen=new double[][]{new[]{18d,23d,8d}}};
                    Check(latch.Read(old,frozen,0,true)=="第二句");
                    Check(latch.Read(full,frozen,0,false)=="第二句");
                    string combo=kind=="audio"?"— 第一句\n— 第二句":"第一句\n第二句";
                    Check(latch.Read(full,frozen,0,true)==combo);
                    full.rows[1][2]="审校改动";
                    Check(latch.Read(full,frozen,0,true)==combo);
                    frozen.Time=Math.Min(until,23d);
                    Check(latch.Read(full,frozen,0,true)==full.At(frozen.Time));
                }
            }
            var over=Snapshot.Parse("{\"subtitle_duration\":90.0,\"ranges\":[[72,90]],\"reviewed_ranges\":[[72,90]]}");
            Check(over.EffectiveDuration(90.2)==90&&over.EffectiveDuration(89.8)==89.8);
            Check(over.Prepared(79,30,90.2)&&over.Prepared(90.02,30,90.2));
            Check(!over.Prepared(70,30,90.2));
            Check(new Snapshot{subtitle_duration=Double.NaN}.EffectiveDuration(90.2)==90.2);
            foreach(bool quality in new[]{false,true}){
                var wait=new BufferControl();
                Check(wait.Update(true,new Snapshot(),79,90.2,true,30,quality,100)==0xA0000005u);
                wait.Playback(1);
                Check(wait.Update(false,over,79,90.2,true,30,quality,500)==0xA0000004u);
                Check(wait.Update(true,over,90.1,90.2,true,30,quality,650)==0);
                Check(!wait.Waiting&&!wait.TimedOut);
            }
            Check(StatusText.English("字幕已生成，保留旧文件，本次未覆盖")=="Subtitles ready. Existing export left untouched.");
            // Two separate interjections inside the same long turn.
            foreach(string kind in new[]{"external","embedded","audio"}){
                var group=Snapshot.Parse("{\"jp_text\":\""+kind+"\",\"listen\":[[1,2,8],[3,4,8],[4.5,6.5,8]],\"rows\":[[0,6,\"还需要一会儿\"],[1,2,\"嗯\"],[3,4,\"好\"],[4.5,6.5,\"没事\"]]}");
                Check(group.At(1)==(kind=="audio"?"— 还需要一会儿\n— 嗯":"还需要一会儿\n嗯"));
                Check(group.At(2.4)=="还需要一会儿");
                Check(group.At(3)==(kind=="audio"?"— 还需要一会儿\n— 好":"还需要一会儿\n好"));
                Check(group.At(5)==(kind=="audio"?"— 还需要一会儿\n— 没事":"还需要一会儿\n没事"));
                Check(group.At(6)=="没事");
                Check(group.At(6.5)=="");
                Check(group.At(3.5)==group.At(3));
            }
            Check(ListenDialog.Category(1,true)=="ASR disagreement");
            Check(ListenDialog.Category(7,false)=="声音重叠");
            Check(ListenDialog.Category(8,true)=="Separate reply");
            var duetSnap=Snapshot.Parse("{\"listen\":[[3.12,4.3,8]],\"rows\":[[1,7,\"外面下雪了\"],[3.12,4.3,\"是吗？\"]]}");
            Check(duetSnap.TextForFlag(duetSnap.listen[0])=="是吗？");
            Check(duetSnap.At(3.4)=="— 外面下雪了\n— 是吗？");
            Check(duetSnap.TextForFlag(new[]{7.5,8.0,2.0})=="");
            Check(duetSnap.TextForFlag(null)=="");
            string sid="ab0123456789cdef";
            Check(!Transcript.ValidId(null)&&!Transcript.ValidId("../foo"));
            Check(Transcript.ValidId(sid)&&!Transcript.ValidId("AB0123456789cdef"));
            Check(!Transcript.ValidId(sid+"\n")&&!Transcript.ValidId(sid.Replace("a","/")));
            Check(!ListenDialog.HasCues(null)&&!ListenDialog.HasPoints(null));
            Check(ListenDialog.HasPoints(snapshot)&&!ListenDialog.HasCues(snapshot));
            snapshot.listen_key=sid;
            Check(ListenDialog.HasCues(snapshot));
            string subs=Path.Combine(root,"Subtitles");
            string spoken=Path.Combine(subs,".cache","speech-"+sid);
            string block=Path.Combine(spoken,"0.asr"),next=Path.Combine(spoken,"1.asr");
            Check(Transcript.At(subs,sid,1,2)==null);
            Directory.CreateDirectory(spoken);
            string record="[[[1.0,6.5,\"先に帰ります。\"],[3.15,3.7,\"はい\"],[17.9,18.4334,\"次の駅\"]],\"\",\"\",\"ja\",[0.0,18.5],\"speech236\",[],[]]";
            File.WriteAllText(block,record);
            Check(Transcript.At(subs,sid,1,6.5)=="先に帰ります。");
            Check(Transcript.At(subs,sid,3.15,3.7)=="はい");
            Check(Transcript.At(subs,sid,3.2,3.6)=="先に帰ります。"+Environment.NewLine+"はい");
            Check(Transcript.At(subs,sid,7,8)=="");
            Check(Transcript.At(subs,sid,18.05,18.4)=="次の駅");
            Check(Transcript.At(subs,sid,18.7,19.6)==null);
            File.WriteAllText(next,"[[[18.51,19.01,\"着いたよ\"]],\"\",\"\",\"ja\",[18.5,36],\"speech236\"]");
            Check(Transcript.At(subs,sid,18.7,19.6)=="着いたよ");
            Check(Transcript.At(subs,sid,17.9,19.01)=="次の駅"+Environment.NewLine+"着いたよ");
            Check(Transcript.At(subs,sid,20,21)=="");
            Check(Transcript.At(subs,sid,-2,3)==null&&Transcript.At(subs,sid,0,double.NaN)==null);
            Check(Transcript.At(subs,sid,0,168)==null&&Transcript.At(subs,"../"+sid,0,1)==null);
            Check(Double.IsNaN(Transcript.Time(true))&&Double.IsNaN(Transcript.Time("1")));
            foreach(string bad in new[]{record.Replace("speech236","wrong"),record.Replace("1.0","false"),
                record.Replace("3.15","-99"),record.Replace("18.5","870.5"),record.Replace("\"ja\"","\"en\""),
                record.Replace("\"はい\"","null"),record.Substring(0,11),new string('x',262145)}){
                File.WriteAllText(block,bad);
                Check(Transcript.At(subs,sid,1,6.5)==null);
            }
            var crossed=new Snapshot{
                rows=new object[][]{new object[]{4d,9d,"路口左转。"},new object[]{5d,6d,"明白了。"}},
                listen=new double[][]{new[]{5d,6d,8d}}
            };
            Check(crossed.At(4.99)=="路口左转。");
            Check(crossed.At(5d)=="— 路口左转。\n— 明白了。");
            Check(crossed.At(5.99)==crossed.At(5d));
            Check(crossed.At(6d)=="路口左转。");
            Check(crossed.At(9d)=="");
            crossed.listen=new double[][]{new[]{5.3d,6d,8d}};
            Check(crossed.At(5.5)=="明白了。");
            crossed.listen=new double[][]{new[]{5d,6d,7d}};
            Check(crossed.At(5.5)=="明白了。");
            crossed.listen=new double[][]{new[]{5d,6d,8d}};
            crossed.rows[1][2]="路口左转。";
            Check(crossed.At(5.8)=="路口左转。");
            // A reply that outlasts the earlier turn must not keep it on
            // screen. A reply that begins earlier must not be cut short.
            var talk=new Snapshot{
                rows=new object[][]{new object[]{1d,3d,"主句"},new object[]{2d,4d,"接话"}},
                listen=new double[][]{new[]{2d,4d,8d}}
            };
            string both="— 主句\n— 接话";
            Check(talk.At(1.7)=="主句"&&talk.At(2)==both&&talk.At(2.99)==both);
            Check(talk.At(3)=="接话"&&talk.At(3.999)=="接话"&&talk.At(4)=="");
            var device=new MediaClock();
            var held=new CaptionLatch();
            foreach(double t in new[]{1.3,2,2.7,3,3.3,4.1,2.4,1.5,3.5}){
                device.Time=t;
                Check(held.Read(talk,device,0,true)==talk.At(t));
            }
            talk.rows[0][2]="接话";
            talk.rows[1][2]="主句";
            talk.listen[0]=new[]{1d,3d,8d};
            Check(talk.At(1.9)=="接话"&&talk.At(2.1)==both&&talk.At(3d)=="主句");
            Check(talk.TextForFlag(talk.listen[0])=="接话");
            device.Epoch++;
            foreach(double t in new[]{1.3,2,2.7,3,3.3,4.1,2.4,1.5,3.5}){
                device.Time=t;
                Check(held.Read(talk,device,0,true)==talk.At(t));
            }
            talk.rows[1][0]=1d;
            Check(talk.At(1.01)==both&&talk.TextForFlag(talk.listen[0])=="接话");
            talk.listen=new double[][]{new[]{1d,3d,8d},new[]{1d,4d,8d}};
            Check(talk.At(2.5)=="主句");
            talk.listen=null;
            Check(talk.At(2.5)=="主句");
            // Verify the two-line interval for both start orders and every
            // boundary, including short replies and exact end coincidences.
            string pair="— one\n— two";
            foreach(double begin in new[]{.8,1,1.2,1.7,2.4,2.9})
                foreach(double duration in new[]{.3,.8,1.5,2.5}){
                    var a=new object[]{1d,2.5d,"one"};
                    var b=new object[]{begin,begin+duration,"two"};
                    talk.rows=begin<1?new object[][]{b,a}:new object[][]{a,b};
                    talk.listen=new double[][]{new[]{begin,begin+duration,8d}};
                    device.Epoch++;
                    for(int j=0;j<=110;j++){
                        double time=j/20.0;
                        device.Time=time;
                        bool x=time>=1&&time<2.5;
                        bool y=time>=begin&&time<begin+duration;
                        string wanted=x&&y?(begin==1&&duration==1.5?"two":pair):x?"one":y?"two":"";
                        Check(talk.At(time)==wanted);
                        Check(held.Read(talk,device,0,true)==wanted);
                    }
                }
            Console.WriteLine("Kumo listening and timing checks "+count);
        }finally{Directory.Delete(root,true);}
    }
}
