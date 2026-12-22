// Run only next to a trusted, locally built Kumo.exe on an isolated desktop.
// Check the bitmap prepared by the real assembly. This is independent of
// the OS compositor and cannot measure how often the screen itself refreshes.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Windows.Forms;

internal static class FrameReadback {
    static object Field(object instance,string name) {
        return instance.GetType().GetField(name,BindingFlags.NonPublic|BindingFlags.Instance).GetValue(instance);
    }
    static int[] Read(Form caption) {
        if((bool)Field(caption,"fallback"))throw new Exception("Fallback rendering, no layered frame");
        object surface=Field(caption,"pixels");
        if(!(bool)Field(surface,"valid"))throw new Exception("Incomplete frame");
        Size size=(Size)Field(surface,"current");
        IntPtr address=(IntPtr)Field(surface,"bits");
        if(size.Width<=0||size.Height<=0||address==IntPtr.Zero)
            throw new Exception("Missing surface");
        int[] pixels=new int[checked(size.Width*size.Height)];
        Marshal.Copy(address,pixels,0,pixels.Length);
        return pixels;
    }
    static void Match(int[] expected,int[] observed) {
        if(expected.Length!=observed.Length)throw new Exception("Geometry changed");
        for(int i=0;i<expected.Length;i++)if(expected[i]!=observed[i])throw new Exception("Partial frame");
    }
    static int Bright(int[] pixels) {
        int count=0;
        for(int i=0;i<pixels.Length;i++){
            uint p=(uint)pixels[i];
            if((p&255)>190&&((p>>8)&255)>190&&((p>>16)&255)>190&&(p>>24)>190)count++;
        }
        return count;
    }
    [STAThread]
    public static void Main(string[] args) {
        if((args.Length!=1&&(args.Length!=2||args[1]!="--glyphs"))||args[0]!="--local-test"||Environment.OSVersion.Platform!=PlatformID.Win32NT)
            throw new ArgumentException("Requires an isolated Windows desktop and --local-test");
        var app=Assembly.LoadFrom(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"Kumo.exe"));
        var type=app.GetType("Caption",true);
        var show=type.GetMethod("Display",BindingFlags.Instance|BindingFlags.Public);
        using(var owner=new Form())
        using(var caption=(Form)Activator.CreateInstance(type,true)) {
            owner.StartPosition=FormStartPosition.Manual;
            owner.Bounds=new Rectangle(105,105,338,315);
            owner.Text="Display test";
            owner.Show();
            Application.DoEvents();
            int pid=Process.GetCurrentProcess().Id;
            string[] samples={"Hi","Testing the next cue",""};
            int[][] data=new int[3][];
            for(int k=0;k<3;k++){
                show.Invoke(caption,new object[]{owner.Handle,pid,samples[k]});
                Application.DoEvents();
                data[k]=Read(caption);
            }
            int first=Bright(data[0]),second=Bright(data[1]);
            if(first<=0||second<=first*2||Bright(data[2])!=0)throw new Exception("Unexpected reference");
            foreach(int p in data[2])if(((uint)p>>24)!=0)throw new Exception("A transparent gap retains ink");
            int visible=0,blank=0;
            for(int i=0;i<320;i++){
                int k=i%32==31?2:i%2;
                show.Invoke(caption,new object[]{owner.Handle,pid,samples[k]});
                Match(data[k],Read(caption));
                Application.DoEvents();
                Match(data[k],Read(caption));
                if(k==2)blank++;else visible++;
            }
            Console.WriteLine("PASS real Kumo rendered buffers {0} visible {1} deliberate gaps {2} pixel reads {3} {4}",
                visible,blank,(visible+blank)*2,first,second);
            if(args.Length==1)return;
            // Each series uses different characters from the same script. This checks
            // for a repeated missing-glyph box. It is not an OCR or readability test.
            using(var font=new Font("Microsoft YaHei UI",30,FontStyle.Bold,GraphicsUnit.Pixel))
                Console.WriteLine("Selected font "+font.FontFamily.Name);
            string[] groups={"ABCQ","\u65e9\u5b89\u665a\u996d","\u8d77\u5e8a\u5403\u4f86","\u3042\u3044\u306e\u306f","\u30a2\u30a4\u30ab\u30f3"};
            foreach(string group in groups){
                var seen=new System.Collections.Generic.HashSet<string>();
                var sizes=new System.Collections.Generic.List<string>();
                foreach(char c in group) {
                    string sample=new string(c,2);
                    show.Invoke(caption,new object[]{owner.Handle,pid,sample});
                    Application.DoEvents();
                    int[] p=Read(caption);
                    byte[] v=new byte[p.Length*4];
                    Buffer.BlockCopy(p,0,v,0,v.Length);
                    seen.Add(Convert.ToBase64String(v));
                    sizes.Add(Bright(p).ToString());
                }
                if(seen.Count!=group.Length || sizes.Contains("0"))
                    throw new Exception("Missing or identical character images. Check the system fonts.");
                Console.WriteLine("Glyph set first code U+"+((int)group[0]).ToString("X4")+" distinct "+seen.Count+" of "+group.Length+" pixel counts "+String.Join(",",sizes.ToArray()));
            }
        }
    }
}
