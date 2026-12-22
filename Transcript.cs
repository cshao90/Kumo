using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using System.Web.Script.Serialization;

// Read only the selected time range from the existing speech cache. A worker
// state can name a 16-hex cache ID, never a file path. Missing/corrupt data
// is shown as unavailable and cannot replace text on the playback timeline.
internal static class Transcript {
    const int Span=18, MaxBytes=262144;
    const string Schema="speech236";
    internal static bool ValidId(string key){
        if(key==null||key.Length!=16)return false;
        foreach(char c in key)if(!(c>='0'&&c<='9'||c>='a'&&c<='f'))return false;
        return true;
    }
    static bool Folder(string path){
        var info=new DirectoryInfo(path);
        return info.Exists&&(info.Attributes&FileAttributes.ReparsePoint)==0;
    }
    internal static double Time(object value){
        if(!(value is int||value is long||value is decimal||value is double))return Double.NaN;
        double n=Convert.ToDouble(value,CultureInfo.InvariantCulture);
        return n>=0.0&&n<=1e9?n:Double.NaN;
    }
    static object[] Values(object value){
        var list=value as System.Collections.ArrayList;
        return list==null?value as object[]:list.ToArray();
    }
    static object[] Load(string path){
        var f=new FileInfo(path);
        if(!f.Exists||f.Length<=0||f.Length>MaxBytes||(f.Attributes&FileAttributes.ReparsePoint)!=0)return null;
        // Bound bytes even if the worker replaces this slot between stat/open.
        using(var stream=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete)){
            if(stream.Length<=0||stream.Length>MaxBytes)return null;
            var buffer=new byte[(int)stream.Length];
            for(int n=0;n<buffer.Length;){
                int count=stream.Read(buffer,n,buffer.Length-n);
                if(count==0)return null;
                n+=count;
            }
            string json=new UTF8Encoding(false,true).GetString(buffer);
            var reader=new JavaScriptSerializer {MaxJsonLength=MaxBytes,RecursionLimit=10};
            return Values(reader.DeserializeObject(json));
        }
    }
    // Null = no verified local data. Empty = the examined interval has no words.
    internal static string At(string subtitles,string key,double a,double b){
        if(!ValidId(key)||!(a>=0&&a<b&&b<=1e9&&b-a<=2*Span))return null;
        try{
            string cache=Path.Combine(subtitles,".cache");
            string root=Path.Combine(cache,"speech-"+key);
            if(!Folder(subtitles)||!Folder(cache)||!Folder(root))return null;
            // A quiet cut may move by up to 950 ms and the final packet may
            // absorb the remaining two seconds. Inspect neighbouring slots.
            int first=Math.Max(0,(int)Math.Floor((a-2.01)/Span)),last=(int)Math.Floor((b+.96)/Span);
            var hits=new List<string>();
            string exact=null;
            int equal=0;
            double middle=(a+b)/2;
            bool covered=false;
            for(int n=first;n<=last;n++){
                var item=Load(Path.Combine(root,n.ToString(CultureInfo.InvariantCulture)+".asr"));
                if(item==null)continue;
                if(item.Length<6||item.Length>8||item[5] as string!=Schema||item[3] as string!="ja")return null;
                var limits=Values(item[4]);
                var rows=Values(item[0]);
                if(limits==null||limits.Length!=2||rows==null||rows.Length>512)return null;
                double lo=Time(limits[0]),hi=Time(limits[1]);
                if(!(lo<hi&&Math.Abs(lo-n*Span)<=(n==0?.001:.951)&&hi<=(n+1)*Span+2.001))return null;
                if(lo<=middle&&middle<hi)covered=true;
                double previous=lo-.001;
                foreach(object entry in rows){
                    var row=Values(entry);
                    if(row==null||row.Length!=3)return null;
                    double x=Time(row[0]),y=Time(row[1]);
                    string line=row[2] as string;
                    if(!(previous<=x&&x<y&&y<=hi+.001)||String.IsNullOrWhiteSpace(line)||line.Length>1024)return null;
                    previous=x;
                    if(Math.Min(b,y)-Math.Max(a,x)<=.0005)continue;
                    // SRT times are rounded to milliseconds. Prefer a matching
                    // turn so a brief interruption is not attributed to its host.
                    if(Math.Abs(x-a)<=.00051&&Math.Abs(y-b)<=.00051){equal++;exact=line;}
                    if(hits.Count<12)hits.Add(line);
                }
            }
            if(equal==1)return exact;
            if(hits.Count==0&&!covered)return null;
            return String.Join(Environment.NewLine,hits.ToArray());
        }catch(IOException){return null;}
        catch(UnauthorizedAccessException){return null;}
        catch(InvalidOperationException){return null;}
        catch(IndexOutOfRangeException){return null;}
        catch(System.Runtime.Serialization.SerializationException){return null;}
        catch(ArgumentException){return null;}
        catch(FormatException){return null;}
        catch(OverflowException){return null;}
        catch(System.Security.SecurityException){return null;}
    }
}
