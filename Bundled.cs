// Kumo, GPL-3.0. Materialize a verified, content-addressed script set.
// The signed 2.2+ updater only accepts nine named files. Embedding the
// modules in Kumo.exe keeps both upgrade and setup using the same bytes.
using System;
using System.IO;
using System.Text;
using System.Linq;
using System.Reflection;
using System.Security.Cryptography;
using System.Collections.Generic;

internal static class Bundled {
    internal static readonly string[] Names={
        "live.py","timed_jp.py","common.py","contextual.py","download.py","targets.json","asr.sha256","turbo.sha256",
        "evidence.py","hushed.py","lowvoice.py","acoustic.py","agreement.py","routing.py","utterances.py","phrasing.py","discourse.py","intent.py","interjections.py","haas.py","harmonic.py","transducer.py",
        "lab_models.py","kana.txt","UNICODE-LICENSE.txt","HAAS-LICENSE.txt","WhisperJAV-MIT.txt",
        "COPYING.txt","使用说明.txt"
    };
    const string Prefix="Kumo.";
    static Dictionary<string,byte[]> Load(){
        var asm=typeof(Bundled).Assembly;
        var map=new Dictionary<string,byte[]>(StringComparer.Ordinal);
        foreach(string name in Names){
            using(Stream source=asm.GetManifestResourceStream(Prefix+name)){
                if(source==null||source.Length<=0||source.Length>4*1024*1024)
                    throw new InvalidDataException(Ui.T("字幕组件不完整，请重新下载。","Incomplete Kumo binary. Download it again.")+" "+name);
                using(var data=new MemoryStream()){
                    source.CopyTo(data);
                    map.Add(name,data.ToArray());
                }
            }
        }
        return map;
    }
    static string Hex(byte[] data){
        return BitConverter.ToString(data).Replace("-","").ToLowerInvariant();
    }
    static string Id(Dictionary<string,byte[]> items){
        using(var h=SHA256.Create()){
            var manifest=new StringBuilder();
            foreach(string name in Names)
                manifest.Append(name).Append(" ").Append(Hex(h.ComputeHash(items[name]))).Append('\n');
            return Hex(h.ComputeHash(Encoding.ASCII.GetBytes(manifest.ToString()))).Substring(0,24);
        }
    }
    static void CheckDir(string root){
        if((File.GetAttributes(root)&FileAttributes.ReparsePoint)!=0)
            throw new IOException(Ui.T("字幕组件目录不能是链接。","Subtitle folders must be regular directories.")+" "+root);
    }
    static bool Match(string root,Dictionary<string,byte[]> items){
        CheckDir(root);
        if(Directory.EnumerateFileSystemEntries(root).Take(Names.Length+1).Count()!=Names.Length)return false;
        foreach(string name in Names){
            var disk=new FileInfo(Path.Combine(root,name));
            if(!disk.Exists||(disk.Attributes&FileAttributes.ReparsePoint)!=0||disk.Length!=items[name].Length||
               !File.ReadAllBytes(disk.FullName).SequenceEqual(items[name]))return false;
        }
        return true;
    }
    internal static string Materialize(string storage){
        var items=Load();
        string root=Path.Combine(storage,"runtime");
        Directory.CreateDirectory(storage);
        CheckDir(storage);
        Directory.CreateDirectory(root);
        CheckDir(root);
        string path=Path.Combine(root,Id(items));
        if(!Directory.Exists(path)){
            // Stage under the same local parent. Another player may win the
            // race. A competing directory must also pass the byte check.
            string temp=Path.Combine(root,"new-"+Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(temp);
            try{
                foreach(string name in Names){
                    byte[] payload=items[name];
                    using(var f=new FileStream(Path.Combine(temp,name),FileMode.CreateNew,FileAccess.Write,FileShare.None))
                        f.Write(payload,0,payload.Length);
                }
                try{Directory.Move(temp,path);}
                catch(IOException){if(!Directory.Exists(path))throw;}
            }finally{
                if(Directory.Exists(temp)){
                    CheckDir(temp);
                    foreach(string name in Names)File.Delete(Path.Combine(temp,name));
                    Directory.Delete(temp);
                }
            }
        }
        // The lookup folder for -I -B is strictly the embedded file set.
        // Never run a local edit, an extra import, or a partially written build.
        if(!Match(path,items))throw new IOException(Ui.T(
            "字幕脚本目录已变更。请先移走以下目录，再重新启动。","Move the modified Kumo runtime directory aside and restart.")+
            Environment.NewLine+path);
        return path;
    }
}
