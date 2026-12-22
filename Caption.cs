using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;
using System.Windows.Forms;

sealed class Caption:Form {
    [StructLayout(LayoutKind.Sequential)] struct Rect {public int L,T,R,B;}
    [DllImport("user32.dll")] static extern bool GetClientRect(IntPtr h,out Rect r);
    [DllImport("user32.dll")] static extern bool ClientToScreen(IntPtr h,ref Point p);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr h,uint flags);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h,out int pid);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr h,int how);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll",EntryPoint="SetWindowLongPtrW",SetLastError=true)]
    static extern IntPtr SetWindowLongPtr(IntPtr h,int index,IntPtr value);
    [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr h,uint cmd);
    [DllImport("user32.dll",EntryPoint="GetWindowLongW")]
    static extern int GetStyle(IntPtr h,int index);
    [DllImport("user32.dll")]
    static extern bool SetWindowPos(IntPtr h,IntPtr after,int x,int y,int width,int height,uint flags);
    const int GwlStyle=-16,GwlExStyle=-20,GwlpOwner=-8,Topmost=8,ToolWindow=0x80;
    const uint Prev=3,OwnerWindow=4,NoMoveOrActivate=0x0213; // NOSIZE|NOMOVE|NOACTIVATE|NOOWNERZORDER
    const uint ColorKey=0x00030201; // COLORREF for RGB(1,2,3)
    static readonly IntPtr TopMostBand=new IntPtr(-1),NormalBand=new IntPtr(-2);
    delegate bool EnumWindow(IntPtr h,IntPtr param);
    [DllImport("user32.dll")] static extern bool EnumThreadWindows(uint tid,EnumWindow visit,IntPtr param);
    [DllImport("user32.dll")] static extern bool GetLayeredWindowAttributes(IntPtr h,out uint key,out byte alpha,out uint flags);
    [DllImport("user32.dll")] static extern bool SetLayeredWindowAttributes(IntPtr h,uint key,byte alpha,uint flags);
    IntPtr lastView,lastForeground,fullView;
    IntPtr lastAnchor;
    int nextScan,nextCheck,nextPosition,nextRedraw;
    bool refreshSurface;
    string line="";
    int size;
    readonly PixelSurface pixels=new PixelSurface();
    bool fallback;
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr h);
    protected override void OnActivated(EventArgs e){
        base.OnActivated(e);
        // A closed modal panel can leave its transparent sibling with focus
        // on some window managers. Only relinquish our own focus. Never try
        // to reactivate the player after a switch to an unrelated window.
        if(!IsDisposed&&IsHandleCreated)BeginInvoke(new Action(delegate{
            if(IsDisposed||!IsHandleCreated||GetForegroundWindow()!=Handle)return;
            IntPtr owner=GetWindow(Handle,OwnerWindow);
            if(owner!=IntPtr.Zero&&owner==lastView&&IsWindowVisible(owner)&&!IsIconic(owner))
                SetForegroundWindow(owner);
        }));
    }
    protected override void Dispose(bool disposing){
        if(disposing)pixels.Dispose();
        base.Dispose(disposing);
    }
    protected override void OnPaintBackground(PaintEventArgs e){
        if(fallback)base.OnPaintBackground(e);
    }
    public Caption() {
        AutoScaleMode=AutoScaleMode.None;StartPosition=FormStartPosition.Manual;
        FormBorderStyle=FormBorderStyle.None;
        ShowInTaskbar=false;DoubleBuffered=true;Text=Ui.T("Kumo AI 字幕","Kumo AI subtitles");
    }
    protected override bool ShowWithoutActivation{get{return true;}}
    protected override CreateParams CreateParams {
        get{CreateParams c=base.CreateParams;c.ExStyle|=0x080800A0;return c;}
    }
    protected override void WndProc(ref Message m){
        if(m.Msg==0x007E||m.Msg==0x031E||m.Msg==0x02E0)refreshSurface=true; // display, DWM or DPI
        if(m.Msg==0x84){m.Result=new IntPtr(-1);return;}base.WndProc(ref m);
    }
    static bool Geometry(IntPtr window,out Rectangle box){
        Rect r;Point p=new Point();
        box=Rectangle.Empty;
        if(window==IntPtr.Zero||IsIconic(window)||!IsWindowVisible(window)||!GetClientRect(window,out r)||
           !ClientToScreen(window,ref p)||r.R<160||r.B<130)return false;
        box=new Rectangle(p.X,p.Y,r.R,r.B);
        return true;
    }
    static bool Fullscreen(IntPtr view,Rectangle area){
        Rectangle screen=Screen.FromHandle(view).Bounds;
        return area.Left<=screen.Left+3&&area.Top<=screen.Top+3&&area.Right>=screen.Right-3&&area.Bottom>=screen.Bottom-3;
    }
    static bool IsVideoPopup(IntPtr h,IntPtr main,int pid){
        // MPC's dedicated full-screen output may be shown without activation.
        // Exclude ordinary owned dialogs, menus and other processes.
        int owner;Rectangle rect;
        return h!=IntPtr.Zero&&h!=main&&GetWindow(h,OwnerWindow)==IntPtr.Zero&&GetWindowThreadProcessId(h,out owner)!=0&&owner==pid&&
               (GetStyle(h,GwlStyle)&unchecked((int)0x80000000))!=0&&
               (GetStyle(h,GwlExStyle)&ToolWindow)!=0&&Geometry(h,out rect)&&Fullscreen(h,rect);
    }
    IntPtr VideoWindow(IntPtr player,int pid,int now,bool switched){
        IntPtr main=GetAncestor(player,2); // GA_ROOT, independent of the active application
        int owner;
        uint tid=GetWindowThreadProcessId(main,out owner);
        if(main==IntPtr.Zero||tid==0||owner!=pid)return IntPtr.Zero;
        if(IsVideoPopup(fullView,main,pid))return fullView;
        if(switched||fullView!=IntPtr.Zero||unchecked(now-nextScan)>=0){
            fullView=IntPtr.Zero;
            nextScan=unchecked(now+500);
            EnumThreadWindows(tid,delegate(IntPtr h,IntPtr arg){
                if(!IsVideoPopup(h,main,pid))return true;
                fullView=h;
                return false;
            },IntPtr.Zero);
        }
        return fullView!=IntPtr.Zero?fullView:main;
    }
    static bool Pinned(IntPtr h){return (GetStyle(h,GwlExStyle)&Topmost)!=0;}
    bool AlignLayer(IntPtr view,int now,bool force){
        IntPtr h=Handle;
        bool top=Pinned(view),mismatch=top!=Pinned(h);
        IntPtr anchor=GetWindow(view,Prev);
        // Leave a correctly stacked pair alone. No activation, no global
        // always-on-top and no changes to MPC or to the settings window.
        if(anchor==h&&!mismatch){lastAnchor=IntPtr.Zero;return false;}
        if(anchor==h)anchor=GetWindow(h,Prev);
        // HWND_NOTOPMOST is a no-op for an already normal window.
        // HWND_TOP is safe here only when the player itself heads its band.
        bool sameBand=anchor!=IntPtr.Zero&&Pinned(anchor)==top;
        if(!sameBand)anchor=top?TopMostBand:(mismatch?NormalBand:IntPtr.Zero);
        if(!force&&anchor==lastAnchor&&unchecked(now-nextPosition)<0)return false;
        lastAnchor=anchor;nextPosition=unchecked(now+500);
        // Prefer a single move directly below the other application. Never
        // promote the overlay on its own when the video is non-topmost.
        bool placed=SetWindowPos(h,anchor,0,0,0,0,NoMoveOrActivate);
        if(sameBand&&Pinned(h)!=top&&Pinned(view)==top){
            if(!SetWindowPos(h,top?TopMostBand:NormalBand,0,0,0,0,NoMoveOrActivate))return placed;
            placed=SetWindowPos(h,anchor,0,0,0,0,NoMoveOrActivate);
        }
        return placed;
    }
    public void Display(IntPtr player,int pid,string text){
        int now=Environment.TickCount;
        IntPtr foreground=GetForegroundWindow();
        bool switched=foreground!=lastForeground;
        lastForeground=foreground;
        IntPtr view=VideoWindow(player,pid,now,switched);
        Rectangle area;
        if(!Geometry(view,out area)){
            if(Visible)Hide();
            lastView=IntPtr.Zero;
            return;
        }
        if(!Visible&&String.IsNullOrEmpty(text))return;
        bool attach=lastView!=view||!IsHandleCreated||GetWindow(Handle,OwnerWindow)!=view;
        if(attach){
            SetWindowLongPtr(Handle,GwlpOwner,view);
            if(GetWindow(Handle,OwnerWindow)!=view)throw new System.ComponentModel.Win32Exception();
            lastView=view;
        }
        int height=area.Height,width=area.Width;
        size=Math.Max(15,Math.Min(64,Math.Min(height/17,width/24)));
        int band=Math.Min(height/2,4*size+12);
        bool full=Fullscreen(view,area);
        int bottom=Math.Min(height/3,full?Math.Max(42,height/12):Math.Max(86,height/8));
        Rectangle box=new Rectangle(area.X+width/24,area.Y+height-bottom-band,width-width/12,band);
        bool restored=IsIconic(Handle);
        if(restored)ShowWindow(Handle,4); // SW_SHOWNOACTIVATE
        bool moved=Bounds!=box,changed=text!=line;
        line=text;
        if(moved)Bounds=box;
        bool reveal=!Visible||!IsWindowVisible(Handle);
        if(!Visible)Show();
        if(!IsWindowVisible(Handle))
            SetWindowPos(Handle,IntPtr.Zero,0,0,0,0,NoMoveOrActivate|0x44); // SHOWWINDOW|NOZORDER
        bool force=switched||restored||reveal||attach||moved||refreshSurface;
        if(force||unchecked(now-nextCheck)>=0){
            nextCheck=unchecked(now+320);
            if(AlignLayer(view,now,force))refreshSurface=true;
            if(fallback)
            {
                uint key,flags;byte alpha;
                if(!GetLayeredWindowAttributes(Handle,out key,out alpha,out flags)||
                   ((flags&1)==0||key!=ColorKey||((flags&2)!=0&&alpha!=255))){
                    if(SetLayeredWindowAttributes(Handle,ColorKey,255,1))refreshSurface=true;
                }
            }
        }
        // Repaint even a paused, unchanged cue after focus/composition
        // changes. An inter-cue gap clears pixels without hiding the popup.
        // A compositor reset may arrive just after the focus notification.
        // Refresh an unchanged, nonempty background cue at low frequency.
        bool stalled=foreground!=view&&text.Length>0&&unchecked(now-nextRedraw)>=0;
        if(force||changed||refreshSurface||stalled){
            nextRedraw=unchecked(now+1200);
            refreshSurface=false;
            if(!fallback){
                try{
                    if(pixels.Present(Handle,box,changed||moved||reveal,DrawCue))return;
                    throw new System.ComponentModel.Win32Exception();
                }catch(Exception e){
                    // Keep the original paint path for older display drivers.
                    Startup.Record("Caption surface",e);
                    fallback=true;
                    pixels.Dispose();
                    BackColor=TransparencyKey=Color.FromArgb(1,2,3);
                    SetLayeredWindowAttributes(Handle,ColorKey,255,1);
                }
            }
            Invalidate();
            Update();
        }
    }
    protected override void OnPaint(PaintEventArgs e){
        if(!fallback)return;
        DrawCue(e.Graphics);
    }
    void DrawCue(Graphics graphics){
        if(line.Length==0)return;
        graphics.SmoothingMode=SmoothingMode.AntiAlias;
        using(var font=new Font("Microsoft YaHei UI",size,FontStyle.Bold,GraphicsUnit.Pixel))
        using(var format=new StringFormat())
        using(var path=new GraphicsPath())
        using(var stroke=new Pen(Color.Black,Math.Max(3,size*.13f))){
            format.Alignment=StringAlignment.Center;
            format.LineAlignment=StringAlignment.Far;
            var area=new RectangleF(7,5,ClientSize.Width-14,ClientSize.Height-10);
            int px=size;
            while(px>12&&graphics.MeasureString(line,font,(int)(area.Width*size/px)).Height*px/size>area.Height)px--;
            path.AddString(line,font.FontFamily,(int)FontStyle.Bold,px,area,format);
            stroke.LineJoin=LineJoin.Round;
            graphics.DrawPath(stroke,path);graphics.FillPath(Brushes.White,path);
        }
    }
}

// A premultiplied per-pixel overlay. Each update replaces the complete
// bitmap, including the empty frame between cues. There is no intermediate
// black frame or chroma key. Keep a single reusable top-down DIB per window.
sealed class PixelSurface:IDisposable {
    [StructLayout(LayoutKind.Sequential)] struct Header {
        public uint bytes;
        public int width,height;
        public ushort planes,bits;
        public uint compression,imageSize;
        public int xppm,yppm;
        public uint colors,important;
    }
    [StructLayout(LayoutKind.Sequential,Pack=1)] struct Blend {
        public byte op,flags,opacity,alpha;
    }
    [DllImport("gdi32.dll")] static extern IntPtr CreateCompatibleDC(IntPtr dc);
    [DllImport("gdi32.dll")] static extern IntPtr CreateDIBSection(IntPtr dc,ref Header info,uint format,out IntPtr data,IntPtr map,uint offset);
    [DllImport("gdi32.dll")] static extern IntPtr SelectObject(IntPtr dc,IntPtr item);
    [DllImport("gdi32.dll")] static extern bool DeleteObject(IntPtr h);
    [DllImport("gdi32.dll")] static extern bool DeleteDC(IntPtr h);
    [DllImport("user32.dll",SetLastError=true)] static extern bool UpdateLayeredWindow(IntPtr hwnd,
        IntPtr destDC,ref Point position,ref Size size,IntPtr sourceDC,ref Point origin,uint key,ref Blend blend,uint flags);
    IntPtr dc,dib,bits,old;
    Size current;
    bool valid;
    void Prepare(Size size){
        if(dc!=IntPtr.Zero&&current==size)return;
        Dispose();
        int bytes=checked(4*size.Width*size.Height);
        if(size.Width<1||size.Height<1||bytes>64*1024*1024)throw new ArgumentOutOfRangeException("size");
        var info=new Header{bytes=(uint)Marshal.SizeOf(typeof(Header)),width=size.Width,height=-size.Height,
            planes=1,bits=32,imageSize=(uint)bytes};
        dc=CreateCompatibleDC(IntPtr.Zero);
        if(dc==IntPtr.Zero)throw new System.ComponentModel.Win32Exception();
        dib=CreateDIBSection(dc,ref info,0,out bits,IntPtr.Zero,0);
        if(dib==IntPtr.Zero||bits==IntPtr.Zero)throw new System.ComponentModel.Win32Exception();
        old=SelectObject(dc,dib);
        if(old==IntPtr.Zero||old==new IntPtr(-1))throw new System.ComponentModel.Win32Exception();
        current=size;
    }
    public bool Present(IntPtr h,Rectangle rect,bool changed,Action<Graphics> draw){
        Prepare(rect.Size);
        if(!valid||changed){
            valid=false;
            using(var buffer=new Bitmap(current.Width,current.Height,4*current.Width,
                    System.Drawing.Imaging.PixelFormat.Format32bppPArgb,bits))
            using(var g=Graphics.FromImage(buffer)){
                g.Clear(Color.Transparent);
                draw(g);
            }
            valid=true;
        }
        var blend=new Blend{opacity=255,alpha=1};
        var origin=Point.Empty;
        var top=rect.Location;
        return UpdateLayeredWindow(h,IntPtr.Zero,ref top,ref current,dc,ref origin,0,ref blend,2);
    }
    public void Dispose(){
        if(dc!=IntPtr.Zero&&old!=IntPtr.Zero&&old!=new IntPtr(-1))SelectObject(dc,old);
        if(dib!=IntPtr.Zero)DeleteObject(dib);
        if(dc!=IntPtr.Zero)DeleteDC(dc);
        dc=dib=bits=old=IntPtr.Zero;
        current=Size.Empty;
        valid=false;
    }
}
