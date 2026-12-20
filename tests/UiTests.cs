using System;
using System.Globalization;
using System.Collections.Generic;
using System.IO;
using System.Web.Script.Serialization;

class UiTests {
    static int count;
    static void Check(bool ok,string label){
        count++;
        if(!ok)throw new Exception("UI test failed: "+label);
    }
    static void Main(){
        string root=Path.Combine(Path.GetTempPath(),Guid.NewGuid().ToString("N"));
        string pref=Path.Combine(root,"KumoData","ui-language.txt");
        try{
            var zh=CultureInfo.GetCultureInfo("zh-CN");
            var en=CultureInfo.GetCultureInfo("en-US");
            Check(Ui.Read(pref,en),"English Windows");
            Check(Ui.Read(pref,CultureInfo.GetCultureInfo("ja-JP")),"English on other systems");
            Check(!Ui.Read(pref,zh),"Chinese Windows");
            Check(!Ui.Read(pref,CultureInfo.GetCultureInfo("zh-TW")),"Traditional Chinese Windows");
            Ui.Save(pref,true);
            Check(File.ReadAllText(pref)=="en"&&Ui.Read(pref,zh),"English override");
            Ui.Save(pref,false);
            Check(File.ReadAllText(pref)=="zh"&&!Ui.Read(pref,en),"Chinese override");
            Check(Directory.GetFiles(Path.GetDirectoryName(pref)).Length==1,"no temporary files");
            File.WriteAllText(pref,"unknown");
            Check(Ui.Read(pref,en)&&!Ui.Read(pref,zh),"damaged preference");
            var map=new JavaScriptSerializer().Deserialize<Dictionary<string,string>>(File.ReadAllText("pkg/targets.json"));
            foreach(var entry in map){
                string name=StatusText.Language(entry.Value);
                Check(Host.TargetCode(map,entry.Key)==entry.Key,entry.Key);
                Check(Host.TargetCode(map,entry.Value)==entry.Key,entry.Value);
                Check(Host.TargetCode(map,name)==entry.Key,name);
                Check(Host.TargetCode(map,name.ToUpperInvariant())==entry.Key,"case "+name);
            }
            Check(Host.TargetCode(map,"Original")=="original","Original");
            Check(Host.TargetCode(map,"原文")=="original","原文");
            Check(Host.TargetCode(map,"Fictional")==null,"custom");
            foreach(bool english in new[]{true,false})
                foreach(string speech in Host.SpeechModels)
                    foreach(string translation in Host.Translators)
                        foreach(bool original in new[]{true,false}){
                            string prompt=SubtitlePanel.ImportDescription(speech,translation,original,english);
                            Check(speech=="duo"?prompt.Contains("turbo")&&prompt.Contains("sense")&&!prompt.Contains("duo"):
                                prompt.Contains(speech)&&!prompt.Contains("sense"),"import directories "+speech);
                            Check(original?!prompt.Contains(".gguf"):prompt.Contains(Host.TranslationFile(translation)),"import translator "+translation);
                        }
            Console.WriteLine("PASS interface preference and language codes: "+count+" checks");
        }finally{if(Directory.Exists(root))Directory.Delete(root,true);}
    }
}
