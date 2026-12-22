// Verify the actual desktop binary, not the helper test executable.
using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Reflection;
using System.Threading;

class PackageTests {
    static void Require(bool ok,string detail){
        if(!ok)throw new InvalidDataException(detail);
    }
    static void Main(string[] args){
        if(args.Length!=1)throw new ArgumentException("PackageTests <Kumo.exe>");
        var asm=Assembly.LoadFile(Path.GetFullPath(args[0]));
        Require(asm.GetName().Version.ToString()=="2.4.0.0","Unexpected file version.");
        Require(asm.EntryPoint!=null&&asm.EntryPoint.IsDefined(typeof(STAThreadAttribute),false),"Missing STA entry.");
        Require(asm.GetType("UpdateUI")!=null&&asm.GetType("Bundled")!=null,"Missing player components.");
        PortableExecutableKinds kind;
        ImageFileMachine platform;
        asm.ManifestModule.GetPEKind(out kind,out platform);
        Require(platform==ImageFileMachine.AMD64,"Expected x64 Windows application.");
        var embedded=new HashSet<string>(asm.GetManifestResourceNames());
        int checkedFiles=0;
        foreach(var source in File.ReadAllLines("build/resources.txt")){
            if(String.IsNullOrWhiteSpace(source))continue;
            var name="Kumo."+Path.GetFileName(source);
            Require(embedded.Remove(name),"Missing or duplicated resource "+source);
            using(var input=asm.GetManifestResourceStream(name))
            using(var result=new MemoryStream()){
                input.CopyTo(result);
                Require(result.Length>0&&File.ReadAllBytes(source).SequenceEqual(result.ToArray()),"Source differs from binary "+source);
            }
            checkedFiles++;
        }
        Require(checkedFiles==29&&embedded.Count==0,"Unexpected resource list.");
        Console.WriteLine("PASS actual PE, STA entry, "+checkedFiles+" source-matched resources, release updater present");
    }
}
