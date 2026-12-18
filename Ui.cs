using System;
using System.Globalization;
using System.IO;
using System.Text;

// Shared with the bootstrapper. The UI locale is never a model parameter.
internal static class Ui {
    static readonly string Preference=Path.Combine(Environment.GetFolderPath(
        Environment.SpecialFolder.LocalApplicationData),"KumoData","ui-language.txt");
    internal static bool English {get;private set;}
    static Ui(){English=Read(Preference,CultureInfo.CurrentUICulture);}
    internal static string T(string zh,string en){return English?en:zh;}
    internal static bool Read(string path,CultureInfo system){
        try{
            if(File.Exists(path)){
                string code=File.ReadAllText(path).Trim();
                if(code=="en"||code=="zh")return code=="en";
            }
        }catch(IOException){}catch(UnauthorizedAccessException){}
        return !String.Equals(system.TwoLetterISOLanguageName,"zh",StringComparison.OrdinalIgnoreCase);
    }
    internal static void Save(string path,bool english){
        Directory.CreateDirectory(Path.GetDirectoryName(path));
        string tmp=path+"."+Guid.NewGuid().ToString("N")+".tmp";
        try{
            File.WriteAllText(tmp,english?"en":"zh",Encoding.ASCII);
            if(File.Exists(path))File.Replace(tmp,path,null);
            else File.Move(tmp,path);
        }finally{if(File.Exists(tmp))File.Delete(tmp);}
    }
    internal static bool Choose(bool english){
        English=english;
        try{Save(Preference,english);return true;}
        catch(IOException){return false;}
        catch(UnauthorizedAccessException){return false;}
        catch(PlatformNotSupportedException){return false;}
    }
}
