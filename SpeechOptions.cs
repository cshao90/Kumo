using System;
using System.IO;
using System.Linq;

// The 2.3.8 "duo" profile is still a two-model profile. A stored choice
// without an explicit prefix must not start requiring additional weights.
internal enum JapanesePass { Standard, CrossCheck, Adaptive }

internal static class SpeechOptions {
    internal static bool ReadTextChoice(string data){
        try{return File.ReadAllText(Path.Combine(data,"jp-text.txt")).Trim()=="1";}
        catch(IOException){return false;}
        catch(UnauthorizedAccessException){return false;}
    }
    internal static void SaveTextChoice(string data,bool on){
        string target=Path.Combine(data,"jp-text.txt");
        string temp=target+"."+Guid.NewGuid().ToString("N")+".tmp";
        try{
            File.WriteAllText(temp,on?"1":"0",System.Text.Encoding.ASCII);
            if(File.Exists(target))File.Replace(temp,target,null);
            else File.Move(temp,target);
        }finally{if(File.Exists(temp))File.Delete(temp);}
    }
    // A trial installation may already have the exact same optional files.
    // Reuse those in place, but never read the trial's settings or subtitle cache.
    internal static bool TrialModels(string data,bool adaptive){
        var parent=Directory.GetParent(data);
        return parent!=null&&!ReadyAt(Path.Combine(data,"models"),adaptive)
            &&ReadyAt(Path.Combine(parent.FullName,"KumoSubtitleLab","models"),adaptive);
    }
    internal static bool Ready(string data,bool adaptive){
        return ReadyAt(Path.Combine(data,"models"),adaptive)||TrialModels(data,adaptive);
    }
    internal static bool ReadyAt(string models,bool adaptive=false){
            string[] expected={"turns/onnx/model.onnx","reazon/tokens.txt",
                "reazon/decoder-epoch-99-avg-1.int8.onnx","reazon/joiner-epoch-99-avg-1.int8.onnx",
                "reazon/encoder-epoch-99-avg-1.int8.onnx"};
            long[] sizes={5986908L,45754L,2959337L,2696970L,154670139L};
            if(!GroupReady(models,"acoustic.ready","acoustic-1",expected,sizes))return false;
            if(!adaptive)return true;
            string[] extra={"config.json","decoder_joint.onnx","decoder_step.onnx","encoder.onnx",
                            "encoder_weights.bin","mel_filterbank.f32","mel_window.f32","vocab.json"};
            return GroupReady(models,"haas.ready","haas-ja-1.5-1",
                extra.Select(name=>"haas/Haas-ja-v1.5-int8/"+name).ToArray(),
                new long[]{829,7893705,25046229,1046376,655100928,131584,1600,23661});
    }
    static bool GroupReady(string models,string label,string version,string[] expected,long[] sizes){
        var marker=Path.Combine(models,label);
        try{
            var record=new FileInfo(marker);
            if(!record.Exists||record.Length>4096)return false;
            var files=File.ReadAllLines(marker);
            if(files.Length!=expected.Length+1||files[0]!=version||
                    !files.Skip(1).SequenceEqual(expected))return false;
            // Fast UI check. The worker also verifies every SHA-256 before use.
            for(int i=0;i<expected.Length;i++){
                var entry=new FileInfo(Path.Combine(models,expected[i]));
                if(!entry.Exists||entry.Length!=sizes[i])return false;
            }
            return true;
        }catch(Exception){return false;}
    }
}
