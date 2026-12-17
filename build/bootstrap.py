from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess,hashlib,re,zipfile,shutil,json
base='https://deb.debian.org/debian/pool/main/'
def download(url,target,h=None):
 f=Path(target)
 if not f.exists():subprocess.run(['curl','-fsSL','--retry','5','--max-time','150',url,'-o',target],check=True)
 if h:assert hashlib.file_digest(f.open('rb'),'sha256').hexdigest()==h,target
 return f
def deb(info):
 pkg,dir,folder,match=info
 listing=download(base+folder+'/',dir+'.html')
 name=next(x for x in re.findall('href="([^"]+.deb)"',listing.read_text()) if x.startswith(pkg+'_') and match in x and x.endswith(('amd64.deb','all.deb')))
 download(base+folder+'/'+name,name)
 subprocess.run(['dpkg-deb','-x',name,dir],check=True)
def run(info):
 name,url,h=info
 download(url,name,h)
 print('got',name,flush=True)
 if name=='mpc.zip':
  with zipfile.ZipFile(name) as z:
   z.extractall('mpc')
  if not Path('../pkg/engine').exists():shutil.move(next(Path('mpc').rglob('mpc-hc64.exe')).parent,'../pkg/engine')
 elif name=='py.zip':
  zipfile.ZipFile(name).extractall('../pkg/py')
  Path('../pkg/py/python312._pth').write_text('python312.zip\n.\nLib/site-packages\nimport site\n')
 elif name=='win.zip':
  with zipfile.ZipFile(name) as z:z.extractall('../pkg/llama',[p for p in z.namelist() if p.endswith('.dll') or p.startswith('LICENSE') or p=='llama-server.exe'])
 elif name=='linux.tar.gz':
  Path('linux').mkdir(exist_ok=True)
  subprocess.run(['tar','xf',name,'--strip-components=1','-C','linux'],check=True)
gh='https://github.com/ggml-org/llama.cpp/releases/download/b13335/llama-b13335-bin-'
files=[('mpc.zip','https://github.com/clsid2/mpc-hc/releases/download/2.8.6/MPC-HC.2.8.6.x64.zip','8a1e8d6904e47f6b4bc4b4e11f6abe031cf930298c6818f43b829435cd880fec'),('py.zip','https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip','4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3'),('win.zip',gh+'win-cpu-x64.zip','aca0b3e0b4869932c8ff912c44b581c607361711c81a82dac134d93301b63c49'),('linux.tar.gz',gh+'ubuntu-x64.tar.gz',None),('vc_redist.x64.exe','https://aka.ms/vs/17/release/vc_redist.x64.exe','cc0ff0eb1dc3f5188ae6300faef32bf5beeba4bdd6e8e445a9184072096b713b'),('MPC-HC-2.8.6.tar.gz','https://codeload.github.com/clsid2/mpc-hc/tar.gz/refs/tags/2.8.6','aedfb065cd1397e4ba909ef5bd25b52052df7a8baa8e55c3648a56940dded261'),('LICENSE.txt','https://raw.githubusercontent.com/ggml-org/llama.cpp/c873d177e/LICENSE',None)]
mono='mono-mcs mono-runtime-sgen mono-runtime-common libmono-corlib4.5-dll libmono-system4.0-cil libmono-system-core4.0-cil libmono-system-drawing4.0-cil libmono-system-windows-forms4.0-cil libmono-system-xml4.0-cil libmono-system-configuration4.0-cil libmono-system-security4.0-cil libmono-security4.0-cil libmono-microsoft-csharp4.0-cil libmono-system-data4.0-cil libmono-system-runtime-serialization4.0-cil libmono-system-web-extensions4.0-cil libmono-system-web4.0-cil libmono-accessibility4.0-cil'.split()
with ThreadPoolExecutor(7) as pool:
 jobs=[pool.submit(run,f) for f in files]+[pool.submit(deb,(p,'mono','m/mono','6.12.0.199')) for p in mono]+[pool.submit(deb,(p,'nsis','n/nsis','3.11-1_')) for p in ['nsis-common','nsis']]+[pool.submit(deb,('7zip','7z','7/7zip','deb13u1~bpo12'))]
 for j in jobs:
  try:j.result()
  except Exception as e:print('ERROR',repr(e))
shutil.copy('LICENSE.txt','../pkg/llama/LICENSE.txt')
