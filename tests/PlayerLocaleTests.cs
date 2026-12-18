using System;
using System.IO;
using System.Linq;
using System.Text;

class PlayerLocaleTests {
    static void Check(bool ok,string message){if(!ok)throw new Exception(message);}
    static void Test(string path,Encoding enc,string input,string expected,bool english,bool managed){
        byte[] bytes=enc.GetPreamble().Concat(enc.GetBytes(input)).ToArray();
        File.WriteAllBytes(path,bytes);
        PlayerLocale.Prepare(path,english,managed);
        Check(File.ReadAllBytes(path).SequenceEqual(enc.GetPreamble().Concat(enc.GetBytes(expected))),"unexpected profile "+enc.WebName);
        File.SetLastWriteTimeUtc(path,new DateTime(2023,7,1,0,0,0,DateTimeKind.Utc));
        DateTime stamp=File.GetLastWriteTimeUtc(path);
        PlayerLocale.Prepare(path,english,managed);
        Check(File.GetLastWriteTimeUtc(path)==stamp,"unchanged file rewritten");
    }
    static void Main(){
        string root=Path.Combine(Path.GetTempPath(),Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(root);
        string path=Path.Combine(root,"mpc-hc64.ini");
        try{
            PlayerLocale.Prepare(path,true,true);
            Check(!File.Exists(path),"created missing profile");
            int count=0;
            foreach(var enc in new Encoding[]{new UTF8Encoding(true),new UTF8Encoding(false),Encoding.Unicode,Encoding.BigEndianUnicode}){
                foreach(string nl in new[]{"\r\n","\n","\r"}){
                    string before="; test"+nl+"[Settings]"+nl+"InterfaceLanguage=2052"+nl+"D3DFullScreen=1"+nl;
                    string other="[Files]"+nl+"Name=C:\\视频\\にほんご\\é.mp4"+nl+"InterfaceLanguage=2052"+nl+"D3DFullScreen=1";
                    Test(path,enc,before+other,before.Replace("=2052","=0").Replace("=1","=0")+other,true,true);
                    Test(path,enc,before+other,before.Replace("=2052","=0")+other,true,false);
                    Test(path,enc,other,other+nl+"[Settings]"+nl+"InterfaceLanguage=2052",false,true);
                    Test(path,enc,"[Settings]"+nl+other,"[Settings]"+nl+"InterfaceLanguage=0"+nl+other,true,true);
                    Test(path,enc,"[Settings]"+nl+"InterfaceLanguage=0"+nl,"[Settings]"+nl+"InterfaceLanguage=2052"+nl,false,true);
                    count+=5;
                }
            }
            Test(path,new UTF8Encoding(false),"[settings]\ninterfacelanguage=0 ; menu\r\nD3DFullScreen=1\n[Paths]\nA=B\n",
                "[settings]\ninterfacelanguage=2052 ; menu\r\nD3DFullScreen=0\n[Paths]\nA=B\n",false,true);
            Test(path,new UTF8Encoding(true),"[Settings]","[Settings]\r\nInterfaceLanguage=0",true,true);
            Test(path,new UTF8Encoding(false),"","[Settings]\r\nInterfaceLanguage=2052",false,false);
            Test(path,Encoding.GetEncoding(28591),"[Settings]\nName=\u00e9","[Settings]\nInterfaceLanguage=0\nName=\u00e9",true,false);
            Check(Directory.GetFiles(root).Length==1,"leftover temp file");
            Console.WriteLine("PASS "+(count+4)+" MPC-HC locale, encoding, fullscreen and no-op profiles plus missing-file check");
        }finally{Directory.Delete(root,true);}
    }
}
