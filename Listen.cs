using System;
using System.Drawing;
using System.Globalization;
using System.Windows.Forms;

// Read-only session view. Time stamps always belong to the original audio.
// Do not persist extra lyrics, intermediate ASR strings, audio or identities.
internal static class ListenDialog {
    static readonly string[] Zh={"","听写存疑","疑似漏听","补回对白","复听改字","换人拆句","对齐时间","声音重叠","插话已分行","人声待核对"};
    static readonly string[] En={"","ASR disagreement","Possible gap","Recovered speech","ASR revision","Turn split","Timing adjusted","Voices overlap","Separate reply","Possible voice"};
    internal static string Category(double code,bool english){
        if(!(code>=1&&code<Zh.Length&&code==Math.Truncate(code)))return "";
        return (english?En:Zh)[(int)code];
    }
    internal static string Stamp(double seconds){
        if(!(seconds>=0&&seconds<=1e9))return "";
        long ticks=(long)Math.Floor(seconds*10.0+.00001);
        return String.Format(CultureInfo.InvariantCulture,"{0:00}:{1:00}:{2:00}.{3}",
            ticks/36000,ticks/600%60,ticks/10%60,ticks%10);
    }
    internal static bool Valid(double[] point){
        return point!=null&&point.Length==3&&point[0]>=0&&point[1]>point[0]&&
               point[1]<=1e9&&Category(point[2],false)!="";
    }
    internal static bool Gap(double[] point){
        return Valid(point)&&(point[2]==2||point[2]==9);
    }
    internal static bool HasCues(Snapshot view){
        return view!=null&&Transcript.ValidId(view.listen_key)&&view.rows!=null&&view.rows.Length!=0;
    }
    internal static bool HasPoints(Snapshot view){
        return view!=null&&view.listen!=null&&Array.Exists(view.listen,Valid);
    }
    static TextBox ReadOnlyBox(string label){
        return new TextBox{ReadOnly=true,Multiline=true,ScrollBars=ScrollBars.Vertical,
            BackColor=SystemColors.Window,TabStop=false,Dock=DockStyle.Fill,AccessibleName=label};
    }
    internal static double? Choose(Form owner,Snapshot snapshot,double now,string subtitles){
        using(var dialog=new Form()){
            dialog.Text=Ui.T("Kumo · 听写核对","Kumo · Check audio");
            dialog.StartPosition=FormStartPosition.CenterParent;
            dialog.MinimizeBox=false;
            dialog.ShowInTaskbar=false;
            dialog.Font=owner.Font;
            dialog.ClientSize=new Size(730,502);
            var message=new Label{Left=16,Top=13,Width=695,Height=46,
                Anchor=AnchorStyles.Top|AnchorStyles.Left|AnchorStyles.Right,
                Text=Ui.T("标记只提示可能的问题。选择一行对照日文听写和当前字幕。双击或点「回听」，从原声前 0.75 秒播放。列表在打开时更新。",
                        "Select a row to compare the Japanese transcript and the current subtitle. Double-click or choose Replay to start 0.75 seconds earlier. Flags are hints. Reopen to refresh.")};
            var table=new ListView{Left=16,Top=60,Width=698,Height=248,View=View.Details,
                FullRowSelect=true,HideSelection=false,MultiSelect=false,HeaderStyle=ColumnHeaderStyle.Nonclickable,
                Anchor=AnchorStyles.Left|AnchorStyles.Right|AnchorStyles.Top|AnchorStyles.Bottom};
            table.Columns.Add(Ui.T("原声时间","Audio time"),116);
            table.Columns.Add(Ui.T("核对原因","Reason"),164);
            table.Columns.Add(Ui.T("目前字幕","Current subtitle"),381);
            var play=new Button{Left=460,Top=451,Width=119,Height=34,Text=Ui.T("回听","Replay"),
                Anchor=AnchorStyles.Bottom|AnchorStyles.Right,Enabled=false};
            var close=new Button{Left=595,Top=451,Width=119,Height=34,Text=Ui.T("返回","Back"),
                Anchor=AnchorStyles.Bottom|AnchorStyles.Right,DialogResult=DialogResult.Cancel};
            bool flagged=HasPoints(snapshot);
            var scope=new ComboBox{Left=17,Top=455,Width=246,DropDownStyle=ComboBoxStyle.DropDownList,
                AccessibleName=Ui.T("核对范围","Review scope"),Anchor=AnchorStyles.Left|AnchorStyles.Bottom};
            if(flagged)scope.Items.Add(Ui.T("所有标记","All flags"));
            int gaps=-1,all=-1;
            if(flagged&&Array.Exists(snapshot.listen,Gap))
                gaps=scope.Items.Add(Ui.T("只看漏听线索","Possible gaps only"));
            if(HasCues(snapshot))
                all=scope.Items.Add(Ui.T("显示全部字幕","Show all subtitles"));
            scope.Enabled=scope.Items.Count>1;
            if(scope.Items.Count>0)scope.SelectedIndex=0;
            var compare=new TableLayoutPanel{Left=13,Top=318,Height=118,Width=704,ColumnCount=2,RowCount=2,
                    Anchor=AnchorStyles.Left|AnchorStyles.Right|AnchorStyles.Bottom};
            compare.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,50));
            compare.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,50));
            compare.RowStyles.Add(new RowStyle(SizeType.Percent,23));
            compare.RowStyles.Add(new RowStyle(SizeType.Percent,77));
            bool supplied=snapshot.HasJapaneseTrack;
            string from=supplied?Ui.T("日文原稿","Japanese captions"):Ui.T("该时段的日语听写","Japanese transcript");
            string to=Ui.T("当前字幕","Current subtitle");
            var jp=ReadOnlyBox(from);
            var current=ReadOnlyBox(to);
            compare.Controls.Add(new Label{Dock=DockStyle.Fill,Text=from},0,0);
            compare.Controls.Add(new Label{Dock=DockStyle.Fill,Text=to},1,0);
            compare.Controls.Add(jp,0,1);compare.Controls.Add(current,1,1);
            dialog.Controls.AddRange(new Control[]{message,table,compare,scope,play,close});
            dialog.AcceptButton=play;dialog.CancelButton=close;
            double? selected=null;
            EventHandler choose=(s,e)=>{
                if(table.SelectedItems.Count!=1)return;
                selected=((double[])table.SelectedItems[0].Tag)[0];
                dialog.DialogResult=DialogResult.OK;
            };
            play.Click+=choose;table.ItemActivate+=choose;
            double anchor=now;
            string noCue=Ui.T("（无字幕）","(No cue)");
            table.SelectedIndexChanged+=(s,e)=>{
                play.Enabled=table.SelectedItems.Count==1;
                if(!play.Enabled){current.Text="";jp.Text="";return;}
                var pick=table.SelectedItems[0];
                var span=(double[])pick.Tag;
                anchor=span[0];
                var text=supplied?snapshot.JapaneseLine((int)span[2]):Transcript.At(subtitles,snapshot.listen_key,span[0],span[1]);
                jp.Text=text==null?(supplied?Ui.T("未找到对应的原句","No matching source line"):Ui.T("听写缓存不可用","Speech cache unavailable"))
                    :String.IsNullOrWhiteSpace(text)?Ui.T("此处无日语听写","No transcript here"):text;
                current.Text=pick.SubItems[2].Text;
            };
            table.SizeChanged+=(s,e)=>table.Columns[2].Width=Math.Max(96,table.ClientSize.Width-
                    table.Columns[0].Width-table.Columns[1].Width-SystemInformation.VerticalScrollBarWidth-5);
            Action fill=()=>{
                table.BeginUpdate();
                table.Items.Clear();
                current.Text="";jp.Text="";play.Enabled=false;
                ListViewItem nearest=null;
                double best=Double.PositiveInfinity;
                Action<double,double,string,string,int> add=(a,b,label,value,index)=>{
                    var text=String.IsNullOrWhiteSpace(value)?noCue:value.Replace("\r\n"," / ").Replace("\n"," / ").Replace("\r"," / ");
                    var item=new ListViewItem(new[]{Stamp(a),label,text}){Tag=new[]{a,b,(double)index}};
                    table.Items.Add(item);
                    var distance=a<=anchor&&anchor<b?0:Math.Abs(a-anchor);
                    // Prefer the latest onset when a reply is nested inside a long line.
                    if(distance<best||distance==0&&best==0){best=distance;nearest=item;}
                };
                if(all>=0&&scope.SelectedIndex==all&&HasCues(snapshot)){
                    for(int i=0;i<snapshot.rows.Length;i++){
                        var row=snapshot.rows[i];
                        if(row==null||row.Length!=3||!(row[2] is string))continue;
                        double a=Transcript.Time(row[0]),b=Transcript.Time(row[1]);
                        if(a<b)add(a,b,Ui.T("字幕","Subtitle"),(string)row[2],i);
                    }
                }else if(snapshot.listen!=null){
                    foreach(var point in snapshot.listen){
                        if(!Valid(point)||(gaps>=0&&scope.SelectedIndex==gaps&&!Gap(point)))continue;
                        add(point[0],point[1],Category(point[2],Ui.English),snapshot.TextForFlag(point),-1);
                    }
                }
                table.EndUpdate();
                if(nearest!=null){nearest.Selected=true;nearest.Focused=true;nearest.EnsureVisible();}
            };
            scope.SelectedIndexChanged+=(s,e)=>fill();
            dialog.Shown+=(s,e)=>{fill();table.Focus();};
            dialog.AutoScaleDimensions=new SizeF(96F,96F);
            dialog.AutoScaleMode=AutoScaleMode.Dpi;
            dialog.MinimumSize=new Size(590,422);
            return dialog.ShowDialog(owner)==DialogResult.OK?selected:null;
        }
    }
}
