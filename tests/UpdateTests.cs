using System;
using System.IO;
using System.Linq;
using System.Reflection;

class UpdateTests {
    static void Assert(bool ok,string message){if(!ok)throw new Exception(message);}
    static void Reject(Action test){
        try{test();}
        catch(InvalidOperationException){return;}
        catch(InvalidDataException){return;}
        catch(System.Security.Cryptography.CryptographicException){return;}
        catch(IOException){return;}
        throw new Exception("accepted invalid update");
    }

    static void Upgrade(byte[] data,byte[] bad,Version from,string previous){
        string root=Path.Combine("build","patchtest-"+Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(Path.Combine(root,"engine"));
        Directory.CreateDirectory(Path.Combine(root,"py"));
        try{
            string[] kept={"engine/mpc-hc64.exe","engine/mpc-hc64.ini","py/pythonw.exe","unchanged.txt"};
            foreach(string f in kept)File.WriteAllText(Path.Combine(root,f),"untouched");
            foreach(string f in Directory.GetFiles("build/before22"))
                File.Copy(f,Path.Combine(root,Path.GetFileName(f)));
            // Reconstruct the exact older version from its verified payload.
            // This needs neither a full installer nor a snapshot of the live pkg/.
            if(previous!=null)Release.Apply(File.ReadAllBytes(previous),root);
            Assert(Release.Installed(root)==from,"unexpected starting version");
            var before=Directory.GetFiles(root).ToDictionary(f=>f,f=>File.ReadAllBytes(f));
            Reject(()=>Release.Apply(bad,root));

            string target=Path.Combine(root,"targets.json"),backup=Path.Combine(root,"targets.hold");
            if(File.Exists(target))File.Move(target,backup);
            Directory.CreateDirectory(target);
            Reject(()=>Release.Apply(data,root));
            Directory.Delete(target);
            if(File.Exists(backup))File.Move(backup,target);
            Assert(Release.Installed(root)==from,"failed upgrade changed version");
            Assert(Directory.GetFiles(root).Length==before.Count,"failed upgrade left extra files");
            foreach(var file in before)
                Assert(file.Value.SequenceEqual(File.ReadAllBytes(file.Key)),"failed upgrade changed "+file.Key);

            Release.Apply(data,root);
            foreach(string f in Release.Allowed)
                Assert(File.ReadAllBytes(Path.Combine("pkg",f)).SequenceEqual(File.ReadAllBytes(Path.Combine(root,f))),f+" differs");
            foreach(string f in kept)
                Assert(File.ReadAllText(Path.Combine(root,f))=="untouched","unexpected overwrite of "+f);
            Assert(Release.Installed(root)==new Version("2.4.0.0"),"wrong final version");
            Reject(()=>Release.Apply(data,root));
            if(previous!=null)Reject(()=>Release.Apply(File.ReadAllBytes(previous),root));
            Console.WriteLine("PASS upgrade from "+from+" to 2.4.0, all 9 files, preservation, tamper, invalid destination, retry and version checks");
        }finally{Directory.Delete(root,true);}
    }

    static void Main(string[] args){
        var data=File.ReadAllBytes(args.Length>0?args[0]:"build/latest240.json");
        var patch=Assembly.Load(File.ReadAllBytes("build/Kumo-2.4.0-Upgrade.exe"));
        using(var s=patch.GetManifestResourceStream("release"))
            Assert(s!=null&&data.SequenceEqual(Release.Read(s)),"embedded payload differs");
        var item=Release.Verify(data);
        Assert(item.version=="2.4.0.0"&&patch.GetName().Version==new Version(item.version),"version mismatch");
        Assert(item.notes==File.ReadAllText("updates/notes.txt").Trim(),"release notes mismatch");
        Assert(item.files.Length==9,"unexpected file count");
        Console.WriteLine("PASS verified signature, embedded payload, version "+item.version+" and notes");
        item.RequireNewer(new Version("2.1.0.0"));
        Reject(()=>item.RequireNewer(new Version("2.0.0.0")));
        for(int build=0;build<=13;build++)item.RequireNewer(new Version(2,2,build,0));
        item.RequireNewer(new Version("2.3.0.0"));
        item.RequireNewer(new Version("2.3.1.0"));
        item.RequireNewer(new Version("2.3.2.0"));
        item.RequireNewer(new Version("2.3.3.0"));
        item.RequireNewer(new Version("2.3.4.0"));
        item.RequireNewer(new Version("2.3.5.0"));
        item.RequireNewer(new Version("2.3.6.0"));
        item.RequireNewer(new Version("2.3.7.0"));
        item.RequireNewer(new Version("2.3.8.0"));
        Reject(()=>item.RequireNewer(new Version("2.4.0.0")));
        Reject(()=>item.RequireNewer(new Version("9.0.0.0")));
        var bad=(byte[])data.Clone();bad[90]=(byte)(bad[90]==65?66:65);
        Reject(()=>Release.Verify(bad));

        Upgrade(data,bad,new Version("2.1.0.0"),null);
        Upgrade(data,bad,new Version("2.2.13.0"),"build/latest2213.json");
        Upgrade(data,bad,new Version("2.3.0.0"),"build/latest230.json");
        Upgrade(data,bad,new Version("2.3.1.0"),"build/latest231.json");
        Upgrade(data,bad,new Version("2.3.2.0"),"build/latest232.json");
        Upgrade(data,bad,new Version("2.3.3.0"),"build/latest233.json");
        Upgrade(data,bad,new Version("2.3.4.0"),"build/latest234.json");
        Upgrade(data,bad,new Version("2.3.5.0"),"build/latest235.json");
        Upgrade(data,bad,new Version("2.3.6.0"),"build/latest236.json");
        Upgrade(data,bad,new Version("2.3.7.0"),"build/latest237.json");
        Upgrade(data,bad,new Version("2.3.8.0"),"build/latest238.json");
    }
}
