// Windows/Wine desktop smoke test. Exercise DIB allocation, cache reuse,
// empty gaps, frequent focus changes and disposal on the actual UI thread.
using System;
using System.Diagnostics;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows.Forms;

class SurfaceTests {
    sealed class Layer:Form {
        public Layer(){
            ShowInTaskbar=false;
            FormBorderStyle=FormBorderStyle.None;
            StartPosition=FormStartPosition.Manual;
            Bounds=new Rectangle(12,12,230,75);
        }
        protected override CreateParams CreateParams {
            get{var c=base.CreateParams;c.ExStyle|=0x080800A0;return c;}
        }
        protected override bool ShowWithoutActivation{get{return true;}}
    }

    [DllImport("user32.dll")] static extern uint GetGuiResources(IntPtr process,uint flags);
    static int rendered,shown;
    static void Expect(bool condition,string name){
        if(!condition)throw new Exception(name);
    }
    static void Show(PixelSurface s,IntPtr h,Rectangle box,bool change,bool empty){
        int prior=rendered;
        Expect(s.Present(h,box,change,delegate(Graphics g){
            rendered++;
            if(!empty)g.FillRectangle(Brushes.White,20,40,54,15);
        }),"UpdateLayeredWindow failed");
        Expect(rendered==prior+(change?1:0),"Unexpected bitmap rebuild");
        shown++;
    }
    static void Stress(IntPtr h,int loops){
        var s=new PixelSurface();
        try{
            for(int i=0;i<loops;i++){
                int w=i%3==0?640:320;
                var box=new Rectangle(40,42,w,89);
                Show(s,h,box,true,false);
                Show(s,h,box,false,false);
                Show(s,h,box,true,true);
                Show(s,h,box,true,false);
                if(i%64==0)Application.DoEvents();
            }
        }finally{s.Dispose();s.Dispose();}
    }
    [STAThread]
    static void Main(){
        if(Environment.OSVersion.Platform!=PlatformID.Win32NT)
            throw new PlatformNotSupportedException("Requires an isolated Windows desktop.");
        using(var w=new Layer())
        using(var p=Process.GetCurrentProcess()){
            w.Show();
            Application.DoEvents();
            Stress(w.Handle,20);
            GC.Collect();GC.WaitForPendingFinalizers();p.Refresh();
            uint gdi=GetGuiResources(p.Handle,0);
            long initial=p.PrivateMemorySize64;
            for(int i=0;i<4;i++)Stress(w.Handle,150);
            Application.DoEvents();
            GC.Collect();GC.WaitForPendingFinalizers();p.Refresh();
            long delta=p.PrivateMemorySize64-initial;
            uint final=GetGuiResources(p.Handle,0);
            Console.WriteLine("updates {0}, redraws {1}, GDI {2} -> {3}, private memory delta {4}",shown,rendered,gdi,final,delta);
            Expect(final==0||gdi==0||final<=gdi+5,"GDI growth");
            Expect(delta<32*1024*1024,"Unexpected private memory growth");
            Expect(shown==2480&&rendered==1860,"Unexpected number of updates");
        }
    }
}
