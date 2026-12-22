using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;

sealed class Worker:IDisposable {
    [DllImport("kernel32.dll")] static extern IntPtr CreateJobObject(IntPtr attr,string name);
    [DllImport("kernel32.dll")] static extern bool SetInformationJobObject(IntPtr job,int info,IntPtr ptr,int size);
    [DllImport("kernel32.dll")] static extern bool AssignProcessToJobObject(IntPtr job,IntPtr process);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
    IntPtr job;
    public Process Proc;
    internal static bool IsFast(string args){
        // Preserve older launch formats as well as the 2.3 review options.
        var fields=args.Split(' ');
        int last=fields.Length-1;
        if(last>=3&&(fields[last]=="flow"||fields[last]=="quality")&&
            (fields[last-1]=="on"||fields[last-1]=="off"||fields[last-1]=="semantic"||fields[last-1]=="prefer")&&
            (fields[last-2]=="natural"||fields[last-2]=="faithful"))last-=3;
        if(last>0&&Array.IndexOf(Host.Translators,fields[last])>=0)last--;
        return fields[last]=="fast"||(last>0&&fields[last-1]=="fast"&&Host.ValidDevice(fields[last]));
    }
    public Worker(string script,string args,JapanesePass pass=JapanesePass.Standard,bool useJapaneseText=false,bool textOnly=false,bool reuseTrial=false) {
        // JOBOBJECT_EXTENDED_LIMIT_INFORMATION on x64. Also stop the local LLM on exit.
        job=CreateJobObject(IntPtr.Zero,null);
        IntPtr ptr=Marshal.AllocHGlobal(144);
        try{
            Marshal.Copy(new byte[144],0,ptr,144);
            Marshal.WriteInt32(ptr,16,0x2000);
            if(job==IntPtr.Zero||!SetInformationJobObject(job,9,ptr,144))throw new Exception("无法创建字幕任务");
            var info=new ProcessStartInfo(Path.Combine(Host.Runtime,"py","pythonw.exe"),"-I -B -X utf8 \""+Path.Combine(Host.Root,script)+"\" "+args);
            info.WorkingDirectory=Host.Runtime;info.UseShellExecute=false;info.CreateNoWindow=true;
            info.EnvironmentVariables["KUMO_JP_PASS"]=pass==JapanesePass.Adaptive?"haas":pass==JapanesePass.CrossCheck?"cross":"standard";
            info.EnvironmentVariables["KUMO_JP_TEXT"]=useJapaneseText?"1":"0";
            info.EnvironmentVariables["KUMO_REQUIRE_TEXT"]=useJapaneseText&&textOnly?"1":"0";
            info.EnvironmentVariables["KUMO_REUSE_SPEECH"]=reuseTrial?"1":"0";
            info.EnvironmentVariables["HF_HUB_OFFLINE"]="1";
            info.EnvironmentVariables["HF_HUB_DISABLE_TELEMETRY"]="1";
            bool fast=script=="live.py"&&IsFast(args);
            info.EnvironmentVariables["OMP_NUM_THREADS"]=fast?Math.Max(1,Math.Min(12,Environment.ProcessorCount-1)).ToString():"2";
            Proc=Process.Start(info);
            if(!AssignProcessToJobObject(job,Proc.Handle)&&!Proc.HasExited){
                Proc.Kill();throw new Exception("无法管理字幕进程");
            }
        }catch{Dispose();throw;}
        finally{Marshal.FreeHGlobal(ptr);}
    }
    public void Dispose(){
        if(job!=IntPtr.Zero){CloseHandle(job);job=IntPtr.Zero;}
        if(Proc!=null){Proc.Dispose();Proc=null;}
    }
}
