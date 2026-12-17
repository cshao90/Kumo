using System;
using System.Reflection;
using System.Windows.Forms;
[assembly:AssemblyTitle("Kumo 升级程序")]
[assembly:AssemblyVersion("2.3.4.0")]
class Upgrade {
    [STAThread] static void Main(){
        Application.EnableVisualStyles();
        try{using(var s=Assembly.GetExecutingAssembly().GetManifestResourceStream("release"))UpdateUI.Bootstrap(Release.Read(s));}
        catch(Exception ex){MessageBox.Show(ex.Message,"Kumo 升级",MessageBoxButtons.OK,MessageBoxIcon.Warning);}
    }
}
