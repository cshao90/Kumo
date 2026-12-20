using System;
using System.IO;
class CacheTests {
    static void Check(bool ok){if(!ok)throw new Exception("cache test failed");}
    static void Main(){
        string root=Path.Combine(Path.GetTempPath(),Guid.NewGuid().ToString());
        string folder=Path.Combine(root,"Subtitles"), cache=Path.Combine(folder,".cache");
        string old=Path.Combine(cache,"abcdef0123456789"),recent=Path.Combine(cache,"speech-abcdef0123456789");
        Directory.CreateDirectory(old);Directory.CreateDirectory(recent);
        try{
            string pref=Path.Combine(root,"prefs21.txt");
            var oldPrefs=new[]{"1","ja","zh-Hant","0","0","120","gpu-asr"};
            File.WriteAllLines(pref,oldPrefs);
            var migrated=Host.ReadPreferences(pref);
            Check(String.Join("|",migrated)=="1|ja|zh-Hant|1|0|120|gpu-asr");
            Check(String.Join("|",File.ReadAllLines(pref))==String.Join("|",migrated));
            File.WriteAllLines(pref,oldPrefs);
            Check(Host.ReadPreferences(pref)[3]=="0");
            string translationPref=Path.Combine(root,"translation23.txt");
            var chinese=TranslationOptions.Read(translationPref);
            Check(chinese.Arguments("zh")=="natural on flow");
            Check(chinese.Arguments("zh-Hant")=="natural on flow");
            Check((int)ReviewMode.Off==0&&(int)ReviewMode.Focused==1&&(int)ReviewMode.Semantic==2&&(int)ReviewMode.Prefer==3);
            foreach(bool faithful in new[]{true,false})foreach(ReviewMode review in Enum.GetValues(typeof(ReviewMode)))foreach(bool quality in new[]{true,false}){
                chinese.Faithful=faithful;chinese.Review=review;chinese.Quality=quality;
                chinese.Save(translationPref);
                string setting=review==ReviewMode.Off?"off":review==ReviewMode.Focused?"on":review==ReviewMode.Semantic?"semantic":"prefer";
                Check(String.Join("|",File.ReadAllLines(translationPref))==(faithful?"faithful":"natural")+"|"+setting+"|"+(quality?"quality":"flow"));
                chinese=TranslationOptions.Read(translationPref);
                Check(chinese.Review==review&&chinese.Faithful==faithful&&chinese.Quality==quality);
                foreach(string source in new[]{"auto","ja","fr","ko"}){
                    foreach(string target in new[]{"original","ja","en","custom-Chinese"}){
                        Check(chinese.Arguments(target,source)=="natural off flow");
                        Check(!chinese.WaitForReview(target));
                    }
                    string expected=(setting=="semantic"||setting=="prefer")&&source!="auto"&&source!="ja"?"on":setting;
                    bool wait=quality&&review!=ReviewMode.Off;
                    foreach(string target in new[]{"zh","zh-Hant"}){
                        Check(chinese.Arguments(target,source)==(faithful?"faithful ":"natural ")+expected+(wait?" quality":" flow"));
                        Check(chinese.WaitForReview(target)==wait);
                    }
                }
                Check(chinese.Review==review);
            }
            File.WriteAllText(translationPref,"natural\nunknown\nquality");
            Check(TranslationOptions.Read(translationPref).Arguments("zh")=="natural on quality");
            File.WriteAllText(translationPref,"invalid");
            Check(TranslationOptions.Read(translationPref).Arguments("zh")=="natural on flow");
            Check(String.Join("|",File.ReadAllLines(pref))==String.Join("|",oldPrefs));
            Console.WriteLine("PASS all 16 Chinese translation preferences, review modes, language restrictions, old settings preserved");
            string fresh=Path.Combine(root,"fresh.txt");
            Check(Host.ReadPreferences(fresh).Length==0);
            File.WriteAllLines(fresh,new[]{"0","auto","zh","0","1","0","gpu-mt"});
            Check(String.Join("|",Host.ReadPreferences(fresh))=="0|auto|zh|0|1|0|gpu-mt");
            Check(Host.ValidDevice("gpu-mt")&&!Host.ValidDevice("unknown"));
            Check(String.Join("|",Host.SpeechModels)=="turbo|asr|anime|duo");
            Check(String.Join("|",Host.Translators)=="hy|sakura");
            string choice=Path.Combine(root,"choice21.txt");
            foreach(string speech in Host.SpeechModels)foreach(string translation in Host.Translators){
                string selection=Host.ModelChoice(speech,translation);
                Check(selection==speech+(translation=="hy"?"":"+sakura"));
                File.WriteAllText(choice,selection+"\n");
                string restoredSpeech,restoredTranslation;
                Host.ParseChoice(File.ReadAllText(choice),out restoredSpeech,out restoredTranslation);
                Check(restoredSpeech==speech&&restoredTranslation==translation);
                foreach(string source in new[]{"auto","ja","en"})foreach(string target in new[]{"zh","zh-Hant","original","en","custom-English"}){
                    bool japanese=source=="auto"||source=="ja";
                    bool valid=((speech!="anime"&&speech!="duo")||japanese)&&(target=="original"||translation=="hy"||
                        (japanese&&(target=="zh"||target=="zh-Hant")));
                    Check((Host.ModelConflict(speech,translation,source,target)=="")==valid);
                    if(valid){
                        bool forced=speech=="anime"||speech=="duo"||(translation=="sakura"&&target!="original");
                        Check(Host.EffectiveSource(speech,translation,source,target)==(forced?"ja":source));
                    }
                }
            }
            string models=Path.Combine(root,"models");
            Directory.CreateDirectory(Path.Combine(models,"anime"));
            File.WriteAllText(Path.Combine(models,"anime.ready"),"1");
            Check(!Host.ModelsReady(models,"anime","sakura","original"));
            File.WriteAllText(Path.Combine(models,"anime","model.bin"),"model");
            Check(Host.ModelsReady(models,"anime","sakura","original"));
            Check(!Host.ModelsReady(models,"anime","sakura","zh"));
            File.WriteAllText(Path.Combine(models,"Hy-MT3-7B-Q4_K_M.gguf"),"hy");
            Check(Host.ModelsReady(models,"anime","hy","zh"));
            Check(!Host.ModelsReady(models,"anime","sakura","zh"));
            File.WriteAllText(Path.Combine(models,"sakura.gguf"),"sakura");
            Check(Host.ModelsReady(models,"anime","sakura","zh-Hant"));
            Check(!Host.ModelsReady(models,"turbo","sakura","zh"));
            Directory.CreateDirectory(Path.Combine(models,"turbo"));
            Directory.CreateDirectory(Path.Combine(models,"sense"));
            File.WriteAllText(Path.Combine(models,"duo.ready"),"1");
            File.WriteAllText(Path.Combine(models,"turbo","model.bin"),"turbo");
            Check(!Host.SpeechReady(models,"duo"));
            File.WriteAllText(Path.Combine(models,"sense","model.int8.onnx"),"ctc");
            Check(!Host.SpeechReady(models,"duo"));
            File.WriteAllText(Path.Combine(models,"sense","tokens.txt"),"vocab");
            Check(Host.ModelsReady(models,"duo","sakura","zh"));
            File.Delete(Path.Combine(models,"turbo","model.bin"));
            Check(!Host.SpeechReady(models,"duo"));
            Console.WriteLine("PASS all eight model pairs, 120 language combinations, old settings, independent model readiness and transcript-only mode");
            Check(String.Join("|",Host.DeviceModes)=="auto|gpu-asr|cpu|gpu-both|gpu-mt|gpu-assist");
            File.WriteAllLines(fresh,new[]{"0","ja","zh","0","1","30","gpu-assist"});
            Check(String.Join("|",Host.ReadPreferences(fresh))=="0|ja|zh|0|1|30|gpu-assist");
            foreach(string key in Host.DeviceModes){
                Check(Host.ValidDevice(key));
                Check(Worker.IsFast("\"a film.mp4\" 0 \"job.json\" ja \"model folder\" turbo \"zh\" fast "+key));
                Check(!Worker.IsFast("\"a fast film.mp4\" 0 \"job.json\" ja \"model folder\" turbo \"zh\" balanced "+key));
                foreach(string translation in Host.Translators){
                    Check(Worker.IsFast("\"a film.mp4\" 0 \"job.json\" ja \"model folder\" anime \"zh\" fast "+key+" "+translation));
                    Check(!Worker.IsFast("\"a fast film.mp4\" 0 \"job.json\" ja \"model folder\" anime \"zh\" balanced "+key+" "+translation));
                    foreach(string tail in new[]{" natural on flow"," faithful on quality"," natural off flow"," natural semantic flow"," faithful semantic quality"," natural prefer flow"," faithful prefer quality"}){
                        Check(Worker.IsFast("\"a film.mp4\" 0 \"job.json\" ja \"model folder\" anime \"zh\" fast "+key+" "+translation+tail));
                        Check(!Worker.IsFast("\"a fast film.mp4\" 0 \"job.json\" ja \"model folder\" anime \"zh\" balanced "+key+" "+translation+tail));
                    }
                }
            }
            Check(Worker.IsFast("args fast")&&!Worker.IsFast("args fast unknown"));
            Check(Host.NextGpuComponent("gpu-assist",false,false)=="gpu-translation");
            Check(Host.NextGpuComponent("gpu-assist",true,false)=="gpu-translation");
            Check(Host.NextGpuComponent("gpu-assist",false,true)=="gpu");
            Check(Host.NextGpuComponent("gpu-assist",true,true)=="gpu-translation");
            Check(Host.AfterAsrCrash("gpu-assist")=="gpu-mt");
            Console.WriteLine("PASS GPU assistance preferences, translation-first installation, ASR crash fallback and all OMP profiles");
            foreach(string mode in new[]{"auto","gpu-both"}){
                Check(Host.NextGpuComponent(mode,false)=="gpu");
                Check(Host.NextGpuComponent(mode,true)=="gpu-translation");
                Check(Host.AfterAsrCrash(mode)=="gpu-mt");
            }
            Check(Host.NextGpuComponent("gpu-mt",false)=="gpu-translation");
            Check(Host.NextGpuComponent("gpu-asr",true)=="gpu");
            Check(Host.AfterAsrCrash("gpu-asr")=="cpu");
            string file=Path.Combine(root,"movie.mp4");
            string failed=Host.AsrKey(file,1,"turbo","ja");
            foreach(string language in new[]{"zh","zh-Hant","original"})
                foreach(string translator in Host.Translators){
                    string effective=Host.EffectiveSource("turbo",translator,"ja",language);
                    Check(Host.AsrKey(file,1,"turbo",effective)==failed);
                }
            Check(Host.AsrKey(file,1,"turbo",Host.EffectiveSource("turbo","sakura","auto","zh"))==failed);
            Check(Host.AsrKey(file,1,"turbo",Host.EffectiveSource("turbo","hy","auto","zh"))!=failed);
            Check(Host.AsrKey(file,1,"turbo","en")!=failed);
            Check(Host.AsrKey(file,1,"asr","ja")!=failed);
            Check(Host.AsrKey(file,0,"turbo","ja")!=failed);
            Check(Host.AsrKey(file+"2",1,"turbo","ja")!=failed);
            Console.WriteLine("PASS GPU ASR crash identity independent of target, translator and review profile");
            Console.WriteLine("PASS one-time whole-file preference migration, device routing and ASR crash recovery");
            string cuda=Path.Combine(root,"cuda12.8-cudnn9.10");
            Directory.CreateDirectory(cuda);
            File.WriteAllText(Path.Combine(cuda,"ready"),"1");
            File.WriteAllText(Path.Combine(cuda,"cudnn64_9.dll"),"1");
            Check(!Host.CheckGpuPackage(root,"gpu"));
            foreach(string name in Host.AsrRuntime)File.WriteAllText(Path.Combine(cuda,name),"ok");
            Check(Host.CheckGpuPackage(root,"gpu"));
            string mt=Path.Combine(root,"llama-b13335-cuda12.4");
            Directory.CreateDirectory(Path.Combine(mt,"engine"));
            File.WriteAllText(Path.Combine(mt,"ready"),"shared");
            foreach(string name in Host.MtEngine)File.WriteAllText(Path.Combine(mt,"engine",name),"ok");
            Check(Host.CheckGpuPackage(root,"gpu-translation"));
            File.Delete(Path.Combine(cuda,"cublas64_12.dll"));
            Check(!Host.CheckGpuPackage(root,"gpu"));
            Check(!Host.CheckGpuPackage(root,"gpu-translation"));
            File.WriteAllText(Path.Combine(mt,"ready"),"bundled");
            Directory.CreateDirectory(Path.Combine(mt,"runtime"));
            foreach(string name in Host.MtRuntime)File.WriteAllText(Path.Combine(mt,"runtime",name),"ok");
            Check(Host.CheckGpuPackage(root,"gpu-translation"));
            Console.WriteLine("PASS incomplete ASR component, shared and private GPU runtime detection");
            string srt=Path.Combine(folder,"keep.srt"),model=Path.Combine(root,"qwen.gguf"),other=Path.Combine(old,"note.txt");
            string a=Path.Combine(old,"1.json"),b=Path.Combine(recent,"2.asr");
            foreach(var f in new[]{srt,model,other,a,b})File.WriteAllText(f,"abc");
            File.SetLastWriteTimeUtc(a,DateTime.UtcNow.AddDays(-40));
            Directory.SetLastWriteTimeUtc(old,DateTime.UtcNow.AddDays(-40));
            Check(SubtitleStorage.Scan(folder,null)==6);
            Check(SubtitleStorage.Scan(folder,DateTime.UtcNow.AddDays(-30))==3);
            Check(!File.Exists(a)&&File.Exists(b));
            Check(SubtitleStorage.Scan(folder,DateTime.UtcNow.AddSeconds(2))==3);
            Check(!File.Exists(b)&&File.Exists(srt)&&File.Exists(model)&&File.Exists(other));
            Console.WriteLine("PASS cache size, age, manual purge, SRT, model and unrelated file preservation");
        }finally{Directory.Delete(root,true);}
    }
}
