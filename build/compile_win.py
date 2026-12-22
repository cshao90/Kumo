"""Build the x64 player from a .NET Framework 4.8 Developer Command Prompt."""
from pathlib import Path
import subprocess


def build():
    sources = [
        "Ui.cs", "StatusText.cs", "PlayerLocale.cs", "Timeline.cs", "Host.cs",
        "Caption.cs", "Worker.cs", "Panel.cs", "Storage.cs", "SpeechOptions.cs",
        "Listen.cs", "Transcript.cs", "Bundled.cs", "updates/Release.cs",
        "updates/UpdateKey.cs", "updates/UpdateUI.cs",
    ]
    args = ["csc", "/nologo", "/target:winexe", "/platform:x64", "/codepage:65001",
            "/optimize+", "/out:pkg\\Kumo.exe", "/win32icon:Kumo.ico"]
    for ref in ("System.Windows.Forms", "System.Drawing", "System.Web.Extensions", "System.Web",
                "System.Xml", "System.Configuration", "System.Security"):
        args.append("/r:"+ref+".dll")
    resources = set()
    for item in Path("build/resources.txt").read_text(encoding="utf-8").splitlines():
        p = Path(item)
        if not p.is_file() or p.is_symlink() or p.name in resources:
            raise ValueError(f"Missing or duplicate resource {item}")
        resources.add(p.name)
        args.append(f"/resource:{p},Kumo.{p.name}")
    subprocess.run([*args, *sources], check=True)


if __name__ == "__main__":
    build()
