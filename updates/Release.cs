using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

public sealed class SignedData {public string payload{get;set;} public string signature{get;set;}}
public sealed class Entry {
    public string name{get;set;}
    public string sha256{get;set;}
    public int size{get;set;}
    public string gzip{get;set;}
}
public sealed class Release {
    public string product{get;set;}
    public string version{get;set;}
    public string minimum{get;set;}
    public string notes{get;set;}
    public Entry[] files{get;set;}
    public const string Origin="https://kumo-desktop-updates.linenorchid3.chatgpt.site";
    public static readonly string Data=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"KumoData");
    public static readonly string Install=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Programs","Kumo");
    public static readonly string Pending=Path.Combine(Data,"pending.kumo");
    public static readonly string Auto=Path.Combine(Data,"check-updates.txt");
    const int Max=12*1024*1024;
    public static readonly string[] Allowed={"使用说明.txt","common.py","contextual.py","download.py","live.py","targets.json","asr.sha256","turbo.sha256","Kumo.exe"};
    public static string Short(Version value){
        if(value.Revision>0)return value.ToString(4);
        if(value.Build>0||(value.Build==0&&value>=new Version(2,4,0)))return value.ToString(3);
        return value.ToString(2);
    }
    public static Version Installed(string root){
        string path=Path.Combine(root,"Kumo.exe");
        if(!File.Exists(path)||!File.Exists(Path.Combine(root,"engine","mpc-hc64.exe"))||!File.Exists(Path.Combine(root,"py","pythonw.exe")))
            throw new InvalidOperationException(Ui.T("没有找到已安装的 Kumo 2.1 或更高版本。请使用完整安装包。","Kumo 2.1 or later was not found in the default folder. Use the full installer."));
        AssemblyName a=AssemblyName.GetAssemblyName(path);
        if(a.Name!="Kumo")throw new InvalidDataException(Ui.T("播放器文件与预期不符。","The installed player file does not match Kumo."));
        return a.Version;
    }
    public static byte[] Read(Stream stream,int max=Max){
        using(var data=new MemoryStream()){
            int n;byte[] block=new byte[32768];
            while((n=stream.Read(block,0,block.Length))>0){
                if(data.Length+n>max)throw new InvalidDataException(Ui.T("更新包超出大小限制。","The update exceeds the size limit."));
                data.Write(block,0,n);
            }
            return data.ToArray();
        }
    }
    public static byte[] Fetch(){
        ServicePointManager.SecurityProtocol|=SecurityProtocolType.Tls12;
        var req=(HttpWebRequest)WebRequest.Create(Origin+"/latest.json?t="+DateTime.UtcNow.Ticks);
        req.AllowAutoRedirect=false;req.Timeout=20000;req.ReadWriteTimeout=20000;
        req.UserAgent="Kumo Windows Update";req.Accept="application/json";
        using(var r=(HttpWebResponse)req.GetResponse()){
            if(r.StatusCode!=HttpStatusCode.OK||r.ContentLength>Max)throw new IOException(Ui.T("更新服务暂不可用。","The update service is temporarily unavailable."));
            using(var stream=r.GetResponseStream())return Read(stream);
        }
    }
    public static Release Verify(byte[] buf){
        if(buf==null||buf.Length>Max)throw new InvalidDataException(Ui.T("更新包过大。","The update package is too large."));
        var js=new JavaScriptSerializer{MaxJsonLength=Max,RecursionLimit=12};
        var env=js.Deserialize<SignedData>(Encoding.UTF8.GetString(buf));
        if(env==null||env.signature==null||env.payload==null)throw new InvalidDataException(Ui.T("更新文件格式错误。","The update file has an invalid format."));
        byte[] data=Convert.FromBase64String(env.payload);
        using(var rsa=new RSACryptoServiceProvider()){
            rsa.PersistKeyInCsp=false;
            rsa.FromXmlString(UpdateKey.Xml);
            if(!rsa.VerifyData(data,CryptoConfig.MapNameToOID("SHA256"),Convert.FromBase64String(env.signature)))
                throw new InvalidDataException(Ui.T("更新签名无效。已拒绝更新。","The signature is invalid. Kumo blocked the update."));
        }
        var value=js.Deserialize<Release>(new UTF8Encoding(false,true).GetString(data));
        if(value.product!="Kumo.Windows.x64"||new Version(value.version).Revision<0||new Version(value.minimum)>new Version(value.version))
            throw new InvalidDataException(Ui.T("更新包不适用于当前软件。","This update is incompatible with this installation."));
        if(value.files==null||value.files.Length==0||!value.files.Select(x=>x.name).SequenceEqual(Allowed))
            throw new InvalidDataException(Ui.T("升级文件列表不正确。","The update contains an unexpected list of files."));
        return value;
    }
    public void RequireNewer(Version local){
        if(new Version(version)<=local)throw new InvalidOperationException(Ui.T("已是当前版本或更高版本。","The same or a newer version is already installed."));
        if(new Version(minimum)>local)throw new InvalidOperationException(Ui.T("当前版本太旧，请下载完整安装包。","This version is too old to update. Download the full installer."));
    }
    static byte[] Decode(Entry item){
        if(item.size<=0||item.size>Max)throw new InvalidDataException(Ui.T("文件长度错误。","Invalid file size."));
        using(var gz=new GZipStream(new MemoryStream(Convert.FromBase64String(item.gzip)),CompressionMode.Decompress))
        using(var sha=SHA256.Create()){
            byte[] content=Read(gz,item.size);
            if(content.Length!=item.size||BitConverter.ToString(sha.ComputeHash(content)).Replace("-","").ToLowerInvariant()!=item.sha256)
                throw new InvalidDataException(Ui.T("文件校验失败 · ","File verification failed · ")+item.name);
            return content;
        }
    }
    public static void Queue(byte[] data,Version current){
        var r=Verify(data);r.RequireNewer(current);
        foreach(Entry f in r.files)Decode(f);
        Directory.CreateDirectory(Data);
        string temp=Pending+"."+Guid.NewGuid().ToString("N");
        try{
            File.WriteAllBytes(temp,data);
            if(File.Exists(Pending))File.Replace(temp,Pending,null);else File.Move(temp,Pending);
        }finally{if(File.Exists(temp))File.Delete(temp);}
    }
    static void Regular(string path){
        if(Directory.Exists(path)||(File.Exists(path)&&(File.GetAttributes(path)&FileAttributes.ReparsePoint)!=0))
            throw new IOException(Ui.T("目标不是普通程序文件。","An update destination is not a regular file."));
    }
    // Stage a complete set before changing the first file. Kumo.exe is replaced last.
    public static void Apply(byte[] raw,string root){
        var r=Verify(raw);
        using(var guard=new Mutex(false,@"Local\KumoUpdate22")){
            try{if(!guard.WaitOne(0))throw new IOException(Ui.T("另一个更新正在运行。","Another update is already running."));}catch(AbandonedMutexException){}
            try{
                r.RequireNewer(Installed(root));
                string tmp=Path.Combine(root,".staging-"+Guid.NewGuid().ToString("N"));
                Directory.CreateDirectory(tmp);
                var changed=new List<string>();
                bool keep=false;
                try{
                    foreach(Entry file in r.files){
                        string dst=Path.Combine(root,file.name);
                        Regular(dst);
                        File.WriteAllBytes(Path.Combine(tmp,file.name),Decode(file));
                    }
                    var staged=AssemblyName.GetAssemblyName(Path.Combine(tmp,"Kumo.exe"));
                    if(staged.Name!="Kumo"||staged.Version!=new Version(r.version))throw new InvalidDataException(Ui.T("程序版本不匹配。","The program version does not match the update."));
                    foreach(Entry file in r.files){
                        string dst=Path.Combine(root,file.name),src=Path.Combine(tmp,file.name);
                        if(File.Exists(dst))File.Replace(src,dst,src+".bak");
                        else File.Move(src,dst);
                        changed.Add(file.name);
                    }
                }catch{
                    for(int i=changed.Count-1;i>=0;i--){
                        string name=changed[i],dst=Path.Combine(root,name),backup=Path.Combine(tmp,name+".bak");
                        try{
                            if(File.Exists(backup))File.Replace(backup,dst,null);else File.Delete(dst);
                        }catch{keep=true;}
                    }
                    if(keep)throw new IOException(Ui.T("部分文件恢复失败。原文件保留在 ","Some files could not be restored. The original files are in ")+tmp);
                    throw;
                }finally{
                    if(!keep)try{Directory.Delete(tmp,true);}catch(IOException){}
                }
            }finally{guard.ReleaseMutex();}
        }
    }
}
