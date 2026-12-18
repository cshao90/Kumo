using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;

internal static class PlayerLocale {
    // MPC-HC's profile parser is case-insensitive but does not trim key names.
    // The language codes in Translations.cpp are 0 (built-in) and 2052.
    static string Change(string text,bool english,bool managed){
        string[] parts=Regex.Split(text,"(\\r\\n|\\n|\\r)");
        string language=english?"0":"2052";
        bool found=false,settings=false;
        int header=-1;
        for(int i=0;i<parts.Length;i+=2){
            string line=parts[i];
            if(line.StartsWith("[",StringComparison.Ordinal)){
                int end=line.IndexOf(']');
                if(end<0)continue;
                settings=String.Equals(line.Substring(1,end-1),"Settings",StringComparison.OrdinalIgnoreCase);
                if(settings)header=i;
                continue;
            }
            if(!settings)continue;
            int split=line.IndexOf('=');
            if(split<1)continue;
            string key=line.Substring(0,split),value;
            if(String.Equals(key,"InterfaceLanguage",StringComparison.OrdinalIgnoreCase)){
                found=true;
                value=language;
            }else if(managed&&String.Equals(key,"D3DFullScreen",StringComparison.OrdinalIgnoreCase)){
                value="0";
            }else continue;
            string old=line.Substring(split+1);
            string suffix=Regex.Match(old,@"[ \t]*(?:[;#].*)?$").Value;
            parts[i]=key+"="+value+suffix;
        }
        if(!found){
            string entry="InterfaceLanguage="+language;
            string newline=parts.Length>1?parts[1]:"\r\n";
            if(header>=0){
                if(header+1<parts.Length)newline=parts[header+1];
                parts[header]+=newline+entry;
            }else{
                bool ended=parts.Length>1&&parts[parts.Length-1]=="";
                parts[parts.Length-1]+=(ended||text==""?"":newline)+"[Settings]"+newline+entry+(ended?newline:"");
            }
        }
        return String.Concat(parts);
    }

    internal static void Prepare(string path,bool english,bool managed){
        if(!File.Exists(path))return;
        byte[] data=File.ReadAllBytes(path);
        // MPC-HC writes UTF-8 with a BOM. Fresh Kumo profiles use UTF-16.
        // For BOM-less UTF-8 or legacy ANSI use a one-byte mapping to keep
        // all non-ASCII bytes intact while editing only ASCII keys/values.
        Encoding enc;
        if(data.Length>=2&&data[0]==0xff&&data[1]==0xfe)enc=new UnicodeEncoding(false,true,true);
        else if(data.Length>=2&&data[0]==0xfe&&data[1]==0xff)enc=new UnicodeEncoding(true,true,true);
        else if(data.Length>=3&&data[0]==0xef&&data[1]==0xbb&&data[2]==0xbf)enc=new UTF8Encoding(true,true);
        else enc=Encoding.GetEncoding(28591);
        int prefix=enc.GetPreamble().Length;
        string text=enc.GetString(data,prefix,data.Length-prefix);
        string updated=Change(text,english,managed);
        if(updated==text)return;
        byte[] body=enc.GetBytes(updated);
        string temp=path+"."+Guid.NewGuid().ToString("N")+".tmp";
        try{
            using(var file=new FileStream(temp,FileMode.CreateNew,FileAccess.Write,FileShare.None)){
                file.Write(data,0,prefix);
                file.Write(body,0,body.Length);
                file.Flush(true);
            }
            if(!data.SequenceEqual(File.ReadAllBytes(path)))
                throw new IOException("MPC-HC settings changed during launch.");
            File.Replace(temp,path,null);
        }finally{
            if(File.Exists(temp))File.Delete(temp);
        }
    }
}
