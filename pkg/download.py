"""Verified, restartable local model store. No credentials or user media are sent."""
from pathlib import Path
import hashlib,os,re,sys,shutil,time,traceback,json,subprocess
import urllib.request,urllib.error
from http.client import IncompleteRead
sys.path.insert(0,str(Path(__file__).resolve().parent))
from common import atomic,ROOT,write_state
ASR={'duo':'csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/2365baeacb507f821a0c8120fcee3d484dba7a07',
     'asr':'Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120',
     'anime':'quantumcookie/anime-whisper-ct2-int8/resolve/7e132355e4f7f15640efe9bdebe13ee55fafe02e',
     'turbo':'mobiuslabsgmbh/faster-whisper-large-v3-turbo/resolve/0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf'}
# Keep this manifest in the signed script. Existing updaters only admit
# nine files, including the two original recognition model manifests.
SENSE_HASHES={
    'model.int8.onnx':'c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51',
    'tokens.txt':'f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc',
}
ANIME_HASHES={
    'config.json':'a9306624f5ec14270a014b647e5c316b6e03a662c369758d1b90697a7b0655b9',
    'preprocessor_config.json':'7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711',
    'tokenizer.json':'f70c9740a90657b489cf05b0fa0605c1d497db542f11a70a8cc80a025c94c7d8',
    'vocabulary.json':'c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1',
    'model.bin':'36c7d62510b41708edee2b850f642d2c164f5595da547552cea8e743c3abcd84',
}
MT_FILE='Hy-MT3-7B-Q4_K_M.gguf'
MT_URL='tencent/Hy-MT3-7B-GGUF/resolve/4447cb3fa166b0a9b7219fe942a7fa979ac46423/'+MT_FILE
MT_HASH='e08a5098918c6615e1a84fbe714637237bfdc832e17761bdde4bb65878eb17c9'
SAKURA_FILE='sakura.gguf'
SAKURA_URL='SakuraLLM/Sakura-7B-Qwen2.5-v1.0-GGUF/resolve/24393225dfab4750c6fb9ec2468fb76ad3d2dd1d/sakura-7b-qwen2.5-v1.0-iq4xs.gguf'
SAKURA_HASH='30e82ca13bc1e321f4f7b77459d533d483d46200522dc5c31eef9d2f2a6335d6'
HOST='https://huggingface.co/'
CHUNK=24_000_000
SIZES={'sense/model.int8.onnx':239233841,'sense/tokens.txt':315894,
       'turbo/model.bin':1617884929,'asr/model.bin':483546902,'anime/model.bin':767556793,
       MT_FILE:5145531232,SAKURA_FILE:4250298208}

# NVIDIA Windows redistributable manifests for CUDA 12.8.1 and cuDNN 9.10.2.
GPU_COMPONENTS=(
    ('cuda_cudart','cudart',
     'https://developer.download.nvidia.com/compute/cuda/redist/cuda_cudart/windows-x86_64/cuda_cudart-windows-x86_64-12.8.90-archive.zip',
     '4a39058fd8519444a81cfc7ae055d136f48d1a31ffa41ae255b35b2edd61e13b',3037735),
    ('libcublas','cublas',
     'https://developer.download.nvidia.com/compute/cuda/redist/libcublas/windows-x86_64/libcublas-windows-x86_64-12.8.4.1-archive.zip',
     '57a470112cec7e112c95253dde8b3c7184d795dbd92b0bde77a4cb7f8c94c8aa',563660944),
    ('cuda_nvrtc','nvrtc',
     'https://developer.download.nvidia.com/compute/cuda/redist/cuda_nvrtc/windows-x86_64/cuda_nvrtc-windows-x86_64-12.8.93-archive.zip',
     'a63302a077f0248a743a1a7caa7dbd80d0fac56c6cfa9c41fa05fac9b7e5eda5',305588898),
    ('cudnn','cudnn',
     'https://developer.download.nvidia.com/compute/cudnn/redist/cudnn/windows-x86_64/cudnn-windows-x86_64-9.10.2.21_cuda12-archive.zip',
     'c1a4567d822ebda7373fa1f19255dff4942302de741f830160b6c7d1fb31af23',683336095),
)
GPU_REQUIRED=('cudart64_12.dll','cublas64_12.dll','cublaslt64_12.dll','cudnn64_9.dll','cudnn_ops64_9.dll',
              'cudnn_adv64_9.dll','cudnn_cnn64_9.dll','cudnn_graph64_9.dll','cudnn_heuristic64_9.dll',
              'cudnn_engines_precompiled64_9.dll','cudnn_engines_runtime_compiled64_9.dll',
              'nvrtc64_120_0.dll','nvrtc-builtins64_128.dll')

# Windows x64 assets from the same official llama.cpp release as the CPU engine.
LLAMA_RELEASE='https://github.com/ggml-org/llama.cpp/releases/download/b13335/'
CUDA_LLAMA_ASSET=('llama-b13335-bin-win-cuda-12.4-x64.zip',
                  '876b77f3cfbf8f4cdc36283583da78111d9d911bc91384513613372ee9519ea1',388025552)
CUDA_RUNTIME_ASSET=('cudart-llama-bin-win-cuda-12.4-x64.zip',
                    '8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6',391443627)
LLAMA_CUDA_DLLS=('cudart64_12.dll','cublas64_12.dll','cublaslt64_12.dll')
LLAMA_ENGINE_FILES=('llama-server.exe','llama-server-impl.dll','llama.dll','ggml-cuda.dll','ggml.dll','ggml-base.dll')

def gpu_directory(base):
    return base/'gpu-runtime'/'cuda12.8-cudnn9.10'

def gpu_ready(base):
    folder=gpu_directory(base)
    return (folder/'ready').is_file() and all((folder/name).is_file() for name in GPU_REQUIRED)

def translation_directory(base):
    return base/'gpu-runtime'/'llama-b13335-cuda12.4'

def translation_environment(runtime,base=None):
    # Keep the parent's CUDA setup untouched while ASR runs on another
    # thread. Remove only Kumo's runtime entries from the child's search
    # path, then add back the selected one (neither for CPU translation).
    env=os.environ.copy()
    def key(path):
        return os.path.normcase(os.path.normpath(str(path).strip('"')))
    exclude=set()
    if base is not None:
        exclude.update((key(gpu_directory(base)),key(translation_directory(base)/'runtime')))
    entries=[]
    if runtime is not None:
        exclude.add(key(runtime))
        entries.append(str(runtime))
    entries.extend(path for path in env.get('PATH','').split(os.pathsep)
                   if path and key(path) not in exclude)
    env['PATH']=os.pathsep.join(entries)
    return env

def translation_cuda(base):
    """Return the installed, probed engine and runtime, or None."""
    root=translation_directory(base)
    try:selection=(root/'ready').read_text('ascii').strip()
    except (OSError,UnicodeError):return None
    if selection=='shared':
        runtime=gpu_directory(base)
        if not gpu_ready(base):return None
    elif selection=='bundled':
        runtime=root/'runtime'
    else:return None
    if not all((runtime/name).is_file() for name in LLAMA_CUDA_DLLS):return None
    if not all((root/'engine'/name).is_file() for name in LLAMA_ENGINE_FILES):return None
    return root/'engine'/'llama-server.exe',runtime

def llama_package(root,part,asset,state):
    from zipfile import ZipFile
    name,digest,size=asset
    folder=root/part
    folder.mkdir(parents=True,exist_ok=True)
    marker=folder/'package.json'
    try:
        saved=json.loads(marker.read_text('utf-8'))
        if saved['sha256']==digest and saved['files'] and all(
            Path(file).name==file and (folder/file).stat().st_size==length
            for file,length in saved['files'].items()):
            return
    except (OSError,ValueError,TypeError,KeyError,AttributeError):pass
    archive=root/name
    label='翻译引擎' if part=='engine' else '兼容 CUDA 运行库'
    last=0
    def report(n,total,step):
        nonlocal last
        now=time.monotonic()
        if not step and now-last<.35:return
        last=now
        message=step or f'{n/1e6:.0f} / {total/1e6:.0f} MB'
        write_state(state,label+' · '+message,progress=min(99,round(100*n/total)) if total else 0)
    fetch(archive,LLAMA_RELEASE+name,digest,size,report)
    report(size,size,'正在解包')
    lengths={}
    with ZipFile(archive) as bundle:
        for member in bundle.infolist():
            file=member.filename.lower()
            if part=='engine':
                selected=(file in ('llama-server.exe','license-llvm-openmp')
                          or bool(re.fullmatch(r'(ggml[-a-z0-9]*|llama|llama-common|llama-server-impl|mtmd|libomp)\.dll',file)))
            else:selected=file in LLAMA_CUDA_DLLS
            if not selected:continue
            if file in lengths:raise ValueError('翻译组件中含重复文件')
            temp=folder/(file+'.tmp')
            with bundle.open(member) as src,temp.open('wb') as dst:
                shutil.copyfileobj(src,dst)
            temp.replace(folder/file)
            lengths[file]=member.file_size
    required=LLAMA_ENGINE_FILES if part=='engine' else LLAMA_CUDA_DLLS
    if not set(required)<=lengths.keys():raise ValueError('GPU 翻译组件缺少必需文件')
    atomic(marker,json.dumps(dict(sha256=digest,files=lengths)))
    archive.unlink()

def probe_translation_cuda(exe,runtime):
    try:
        result=subprocess.run([str(exe),'--list-devices'],cwd=exe.parent,
                              env=translation_environment(runtime),stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=25,
                              creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    except (OSError,subprocess.TimeoutExpired):return False
    return result.returncode==0 and bool(re.search(rb'^\s*CUDA0\s*:',result.stdout,re.M))

def install_translation_cuda(base,state):
    if sys.platform!='win32':raise OSError('GPU 翻译组件适用于 Windows x64')
    ready=translation_cuda(base)
    if ready is not None and probe_translation_cuda(*ready):
        write_state(state,'GPU 翻译已就绪',progress=100,done=True)
        return
    root=translation_directory(base)
    (root/'ready').unlink(missing_ok=True)
    llama_package(root,'engine',CUDA_LLAMA_ASSET,state)
    exe=root/'engine'/'llama-server.exe'
    write_state(state,'正在检查 CUDA 设备和运行库',progress=99)
    if gpu_ready(base) and probe_translation_cuda(exe,gpu_directory(base)):
        selection='shared'
    else:
        llama_package(root,'runtime',CUDA_RUNTIME_ASSET,state)
        if not probe_translation_cuda(exe,root/'runtime'):
            raise OSError('翻译引擎没有检测到可用的 CUDA 设备，请检查 NVIDIA 驱动')
        selection='bundled'
    atomic(root/'ready',selection)
    write_state(state,'GPU 翻译已就绪',progress=100,done=True)

def selection(mode,mt='hy'):
    speech,sep,suffix=mode.partition('+')
    if speech not in ASR or (sep and suffix!='sakura') or mt not in ('hy','sakura'):
        raise ValueError('不支持的模型组合')
    return speech,suffix or mt

def translation_file(mt):
    if mt=='sakura':return SAKURA_FILE,SAKURA_URL,SAKURA_HASH
    return MT_FILE,MT_URL,MT_HASH

def files(mode,mt='hy'):
    requested,mt=selection(mode,mt)
    speech='turbo' if requested=='duo' else requested
    if speech=='anime':
        hashes=ANIME_HASHES
    else:
        entries=(line.split() for line in (ROOT/(speech+'.sha256')).read_text('ascii').splitlines())
        hashes={name:digest for digest,name in entries}
    for name,digest in hashes.items():
        yield speech+'/'+name,ASR[speech]+'/'+name,digest
    if requested=='duo':
        for name,digest in SENSE_HASHES.items():
            yield 'sense/'+name,ASR[requested]+'/'+name,digest
    yield translation_file(mt)

def verified(path,digest):
    if not path.is_file():return False
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()==digest

def fetch(path,url,digest,size,report,opener=urllib.request.urlopen,sleep=time.sleep):
    if verified(path,digest):return
    path.parent.mkdir(exist_ok=True,parents=True)
    partial=path.with_name(path.name+'.part')
    failed=0
    resets=0
    high_water=0
    while True:
        start=partial.stat().st_size if partial.exists() else 0
        if start and (start==size or not size) and verified(partial,digest):
            partial.replace(path)
            return
        if size and start>=size:
            partial.unlink()
            start=0
        try:
            headers={'User-Agent':'Kumo/2.1','Accept-Encoding':'identity'}
            if size:headers['Range']=f'bytes={start}-{min(start+CHUNK,size)-1}'
            with opener(urllib.request.Request(url,headers=headers),timeout=60) as r:
                expected=int(r.headers.get('Content-Length','0'))
                if r.status==206:
                    requested_end=min(start+CHUNK,size)
                    match=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)',r.headers.get('Content-Range',''))
                    if not match:raise OSError('服务器返回的文件分段不匹配')
                    first,last,total=map(int,match.groups())
                    if first!=start or total!=size or not first<=last<requested_end or (
                            expected and expected!=last-first+1):
                        raise OSError('服务器返回的文件分段不匹配')
                    expected=last-first+1
                elif r.status==200:
                    # A server ignoring Range must send the whole file. An
                    # HTML error page or a truncated response cannot be the
                    # next chunk. Preserve a valid partial when length is known.
                    if size and expected and expected!=size:
                        raise OSError('服务器返回的文件长度不匹配')
                    start=0
                    if size:expected=size
                else:raise OSError(f'下载失败 HTTP {r.status}')
                pos=start
                with partial.open('ab' if start else 'wb') as dst:
                    while block:=r.read(512*1024):
                        pos+=len(block)
                        if pos>(size or 64_000_000) or (expected and pos-start>expected):
                            raise OSError('文件大小超出预期')
                        dst.write(block)
                        report(pos,size or expected,'')
                if pos==start or (expected and pos-start<expected):raise OSError('连接提前中断')
            if size and pos<size:
                # Do not reset retries after a 416 restart unless we got
                # farther than the same failed range on the previous attempt.
                if pos>high_water:
                    high_water=pos
                    failed=0
                continue
            report(pos,size,'校验文件')
            if verified(partial,digest):
                partial.replace(path)
                return
            partial.unlink(missing_ok=True)
            resets+=1
            if resets>=2:raise ValueError('下载的模型未通过 SHA-256 校验')
        except (OSError,IncompleteRead) as e:
            if getattr(e,'errno',0)==28:raise
            if getattr(e,'code',0)==416:partial.unlink(missing_ok=True)
            failed+=1
            if failed>=8:raise
            report(start,size,f'连接中断，重试 {failed}/7')
            sleep(min(30,2**failed))

def install_gpu(base,state):
    from zipfile import ZipFile
    if sys.platform!='win32':
        raise OSError('GPU 组件适用于 Windows x64')
    folder=gpu_directory(base)
    folder.mkdir(parents=True,exist_ok=True)
    if gpu_ready(base):
        write_state(state,'GPU 组件已就绪',progress=100,done=True)
        return
    completed=0
    size_total=sum(item[-1] for item in GPU_COMPONENTS)
    for name,prefix,url,digest,size in GPU_COMPONENTS:
        marker=folder/(name+'.json')
        try:
            installed=json.loads(marker.read_text('utf-8'))
            files_ok=installed['sha256']==digest and installed['files'] and all(
                Path(file).name==file and (folder/file).stat().st_size==length
                for file,length in installed['files'].items())
        except (OSError,ValueError,TypeError,KeyError,AttributeError):
            files_ok=False
        if not files_ok:
            archive=folder/(name+'.zip')
            def report(n,total,label):
                write_state(state,'GPU 组件 · '+(label or name),
                            progress=round(100*(completed+n)/size_total))
            fetch(archive,url,digest,size,report)
            report(size,size,'正在解包 '+name)
            lengths={}
            with ZipFile(archive) as bundle:
                for member in bundle.infolist():
                    parts=member.filename.split('/')
                    file=parts[-1].lower()
                    if file.startswith(prefix) and file.endswith('.dll') and not file.endswith('.alt.dll') and 'bin' in parts[:-1]:
                        if file in lengths or not re.fullmatch(r'[a-z0-9_-]+\.dll',file):
                            raise ValueError('GPU 组件包含意外文件名')
                        temp=folder/(file+'.tmp')
                        with bundle.open(member) as src,temp.open('wb') as dst:
                            shutil.copyfileobj(src,dst)
                        temp.replace(folder/file)
                        lengths[file]=member.file_size
                    elif file in ('license','license.txt') and len(parts)==2:
                        atomic(folder/(name+'-LICENSE.txt'),bundle.read(member).decode('utf-8','replace'))
            if not lengths:
                raise ValueError('未找到 GPU 组件的运行库')
            atomic(marker,json.dumps(dict(sha256=digest,files=lengths)))
            archive.unlink()
        completed+=size
    if not all((folder/name).is_file() for name in GPU_REQUIRED):
        raise ValueError('GPU 组件缺少必需的运行库')
    atomic(folder/'ready','1')
    write_state(state,'GPU 组件已就绪',progress=100,done=True)

def model_index(marker):
    try:data=json.loads(marker.read_text('utf-8'))
    except (OSError,ValueError):return {}
    return data if isinstance(data,dict) else {}

def text_stamp(base):
    return base/'models'/'text.verified'

def install(base,mode,state,local=None,*,translation_only=False):
    if translation_only and mode not in ('duo','duo+sakura'):
        raise ValueError('不支持的模型组合')
    original=mode.endswith('+original')
    if original:
        mode=mode.removesuffix('+original')
        if mode not in ASR:raise ValueError('不支持的识别模型')
    speech,translator=selection(mode)
    folder=base/'models'
    folder.mkdir(parents=True,exist_ok=True)
    # The Windows host checks this marker for the speech model and checks
    # the selected translator separately. Keep the other GGUF's fingerprint.
    marker=text_stamp(base) if translation_only else folder/(speech+'.ready')
    if translation_only:
        # A translator installation never creates a speech readiness file.
        marker.parent.mkdir(parents=True,exist_ok=True)
    manifest=model_index(marker)
    for name,url,digest in ([translation_file(translator)] if translation_only else files(mode)):
        if original and name==MT_FILE:continue
        target=folder/name
        title={MT_FILE:'Hy-MT3-7B',SAKURA_FILE:'Sakura-7B'}.get(name,
                'SenseVoiceSmall' if name.startswith('sense/') else
                'Anime Whisper' if speech=='anime' else '语音模型')
        last=0
        def report(n,total,label):
            nonlocal last
            if not label and time.monotonic()-last<.35:return
            last=time.monotonic()
            if not label:label=f'{n/1000000:.1f} / {total/1000000:.1f} MB'
            write_state(state,title+' · '+label,progress=round(100*n/total) if total else 0)
        report(0,0,'检查本地文件')
        partial=target.with_name(target.name+'.part')
        if name in SIZES and not target.exists():
            remaining=SIZES[name]-(partial.stat().st_size if partial.exists() else 0)
            if shutil.disk_usage(folder).free<remaining:
                raise OSError('存储空间不足，还需要约 %.2f GB 可用空间'%(remaining/1e9))
        if local:
            if not verified(target,digest):
                src=local/name
                if name==SAKURA_FILE and not src.exists():src=local/SAKURA_URL.rsplit('/',1)[1]
                if not verified(src,digest):raise ValueError('未找到有效的 '+name)
                target.parent.mkdir(exist_ok=True,parents=True)
                shutil.copyfile(src,partial)
                if not verified(partial,digest):raise ValueError('复制失败 '+name)
                partial.replace(target)
        else:
            fetch(target,HOST+url,digest,SIZES.get(name,0),report)
        stat=target.stat()
        manifest[name]=[stat.st_size,stat.st_mtime_ns,digest]
    if speech=='duo' and not translation_only:
        # Both selections use the same verified Turbo files. Do not replace
        # cached translation fingerprints with SenseVoice entries.
        plain=folder/'turbo.ready'
        shared=model_index(plain)
        shared.update({k:v for k,v in manifest.items() if k.startswith('turbo/')})
        atomic(plain,json.dumps(shared))
    atomic(marker,json.dumps(manifest))
    write_state(state,'模型已就绪',progress=100,done=True)

def check_translation(folder,mode,mt='hy'):
    """Cached speech needs no ASR weights. Never manufacture ASR readiness."""
    check(folder,mode,mt=mt,translation_only=True)

def check(folder,mode,speech_only=False,mt='hy',*,translation_only=False):
    if translation_only and speech_only:raise ValueError('模型检查参数冲突')
    speech,mt=selection(mode,mt)
    marker=folder/(speech+'.ready')
    data=model_index(marker)
    # Translator-only repair can be more recent than the original speech
    # marker. A matching fingerprint from either path avoids repeatedly
    # reading several GB. Neither path creates a speech marker here.
    cached=model_index(text_stamp(folder.parent)) if translation_only and speech=='duo' else {}
    actual=data.copy()
    required=[translation_file(mt)] if translation_only else files(speech,mt)
    for name,_,digest in required:
        if speech_only and name in (MT_FILE,SAKURA_FILE):continue
        target=folder/name
        stat=target.stat()
        actual[name]=[stat.st_size,stat.st_mtime_ns,digest]
        if actual[name] in (data.get(name),cached.get(name)):continue
        # A translator installed for another speech profile is shared.
        # Only use the record for this exact file, size, mtime and digest.
        previous=translation_only and speech=='duo' and any(
            model_index(folder/(profile+'.ready')).get(name)==actual[name]
            for profile in ('turbo','asr','anime'))
        if not previous and not verified(target,digest):
            raise ValueError('模型损坏，请选择“检查并修复模型”')
        if translation_only and speech=='duo':
            cached[name]=actual[name]
            try:atomic(text_stamp(folder.parent),json.dumps(cached))
            except OSError:pass  # A read-only installation can still play.
    if not speech_only and not translation_only and actual!=data:
        atomic(marker,json.dumps(actual))

def install_selected(base,mode,status,local=None):
    if mode.endswith('+text'):
        if os.environ.get('KUMO_JP_TEXT')!='1':raise ValueError('未开启日文字幕优先')
        return install(base,mode.removesuffix('+text'),status,local,translation_only=True)
    if mode not in ('duo+original','turbo+original','asr+original','anime+original'):
        selection(mode)  # reject malformed choices before any optional download
    choice=os.environ.get('KUMO_JP_PASS','standard')
    if mode.split('+',1)[0]=='duo' and choice in ('cross','haas'):
        import lab_models
        lab_models.install(base,status,local,choice=='haas')
    return install(base,mode,status,local)

if __name__=='__main__':
    base,mode,status,*local=sys.argv[1:]
    status=Path(status)
    try:
        if mode=='gpu':install_gpu(Path(base),status)
        elif mode=='gpu-translation':install_translation_cuda(Path(base),status)
        else:
            directory=Path(local[0]) if local else None
            install_selected(Path(base),mode,status,directory)
    except Exception as e:
        atomic(status.with_suffix('.log'),traceback.format_exc())
        label='GPU 组件准备失败' if mode.startswith('gpu') else '模型准备失败'
        write_state(status,label+' · '+str(e).split('?')[0][:120],error=True)
        sys.exit(1)
