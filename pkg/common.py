from pathlib import Path
import os,time,json

ROOT=Path(__file__).resolve().parent

def atomic(path,text):
    temp=path.with_suffix(path.suffix+f'.{os.getpid()}.tmp')
    temp.write_text(text,encoding='utf-8')
    for i in range(10):
        try:
            temp.replace(path)
            return
        except PermissionError:
            if i==9: raise
            time.sleep(.04)

def write_state(path,msg,**fields):
    atomic(path,json.dumps(dict(message=msg,**fields),ensure_ascii=False,separators=(',',':')))

def export_metadata(folder,dest):
    """Match a sidecar to the actual SRT. Older exports lack a digest
    and may restore counts, but cannot disambiguate simultaneous lines."""
    import hashlib
    try:
        path=folder/'review.meta'
        if path.stat().st_size>4*1024*1024:return {}
        meta=json.loads(path.read_text('utf-8'))
        info=dest.stat()
        if not isinstance(meta,dict) or meta.get('stamp')!=info.st_mtime_ns:return {}
        if 'srt_hash' in meta:
            if not 0<info.st_size<=12*1024*1024:return {}
            if meta['srt_hash']!=hashlib.sha256(dest.read_bytes()).hexdigest():return {}
        return meta
    except (OSError,ValueError,TypeError,OverflowError,RecursionError):return {}

def timestamp(seconds):
    ms=max(0,round(seconds*1000))
    h,ms=divmod(ms,3600000)
    m,ms=divmod(ms,60000)
    return f'{h:02}:{m:02}:{ms//1000:02},{ms%1000:03}'


class Performance:
    """Adjust stage affinity without unloading models or restarting inference."""
    def __init__(self,clock,path,fast):
        import threading
        self.clock,self.path,self.fast=clock,path,fast
        self.stop=threading.Event()
        self.lock=threading.RLock()
        self.active={'speech':False,'translation':False}
        self._running=dict.fromkeys(self.active,0)
        self._busy_since={}
        self.times={'speech':0.,'translation':0.}
        self.seconds={'speech':0.,'translation':0.}
        self.child=None
        self.started=time.monotonic()
        self.completed=0.;self.total=0.;self.applied={}
        self.error=False
        self.asr_done=0;self.asr_total=0;self.asr_workers=1
        self.shared_vram=False
        self.gpu=False
        self.device='待识别'
        self.translation_device='待翻译'
        self.gpu_note=''
        self.assist_note=''
        self.assist_done=0
        self.assist_active=False
        self.assist_mode=False
        self.translation_full_gpu=False
        self.cpus=self.allowed()
    @staticmethod
    def allowed():
        if os.name=='nt':
            import ctypes
            k=ctypes.windll.kernel32
            k.GetCurrentProcess.restype=ctypes.c_void_p
            process,system=ctypes.c_size_t(),ctypes.c_size_t()
            if k.GetProcessAffinityMask(ctypes.c_void_p(k.GetCurrentProcess()),ctypes.byref(process),ctypes.byref(system)):
                return [n for n in range(64) if process.value&(1<<n)]
        if hasattr(os,'sched_getaffinity'):return sorted(os.sched_getaffinity(0))
        return list(range(os.cpu_count() or 2))
    @staticmethod
    def plan(cpus,paused,fast,speech,translation,gpu=False,translation_gpu=False):
        count=len(cpus)
        budget=count if paused and fast else max(1,count-max(1,count//8))
        if not fast:budget=min(6,budget)
        use=cpus[:budget]
        if speech and translation and budget>=2:
            if gpu:split=min(4 if paused and fast else 2,budget-1)
            elif translation_gpu:
                # Fully offloaded translation needs only a host dispatch
                # thread or two. Share those CPUs with Whisper.
                return use,use[max(1,budget-2):]
            elif paused and fast:split=budget*3//4
            else:split=max(1,budget//2)
            return use[:split],use[split:]
        return use,use
    def bind(self,pid,cpus):
        key=(pid,tuple(cpus))
        if self.applied.get(pid)==key:return
        try:
            if os.name=='nt':
                import ctypes
                k=ctypes.windll.kernel32
                k.OpenProcess.restype=ctypes.c_void_p
                handle=k.OpenProcess(0x0200,False,pid)
                if not handle:raise OSError('OpenProcess')
                try:
                    if not k.SetProcessAffinityMask(ctypes.c_void_p(handle),ctypes.c_size_t(sum(1<<x for x in cpus))):raise OSError('SetProcessAffinityMask')
                finally:k.CloseHandle(ctypes.c_void_p(handle))
            else:
                from pathlib import Path
                for task in Path('/proc',str(pid),'task').iterdir():
                    try:os.sched_setaffinity(int(task.name),set(cpus))
                    except ProcessLookupError:pass
            self.applied[pid]=key
        except OSError:self.error=True
    def set_translation_device(self,name,full_gpu=False):
        with self.lock:
            self.translation_device=name
            self.translation_full_gpu=full_gpu
        self.tick()
    def can_assist(self):
        with self.lock:
            child=self.child
            if not self.translation_full_gpu or self.active['translation'] or child is None:
                return False
            try:return child.poll() is None
            except OSError:return False
    def tick(self):
        try:
            fields=self.clock.read_text('ascii').split()
            paused=len(fields)>4 and fields[4]=='1'
        except OSError:paused=False
        with self.lock:
            speech,translation=self.plan(self.cpus,paused,self.fast,gpu=self.gpu,
                                         translation_gpu=self.translation_full_gpu,**self.active)
            self.bind(os.getpid(),speech)
            child=self.child
            if child is not None and child.poll() is None:self.bind(child.pid,translation)
            now=time.monotonic()
            elapsed=now-self.started
            times=self.times.copy()
            for name,start in self._busy_since.items():times[name]+=now-start
            rates={k:self.seconds[k]/seconds if seconds>0 else 0 for k,seconds in times.items()}
            eta=(self.total-self.completed)*elapsed/self.completed if self.completed>0 and self.completed<self.total else -1
            mode='暂停全速' if paused and self.fast else '播放流畅' if self.fast else '节能'
            text=mode+' · '+self.device+' · '+self.translation_device
            if self.error:text+='（调度受系统限制）'
            atomic(self.path,json.dumps(dict(mode=text,gpu_note=self.gpu_note,asr_rate=rates['speech'],mt_rate=rates['translation'],eta=eta,
                                             assist_note=self.assist_note,assist_done=self.assist_done,
                                             asr_seconds=times['speech'],mt_seconds=times['translation'],
                                             asr_done=self.asr_done,asr_total=self.asr_total,asr_workers=self.asr_workers+int(self.assist_active),
                                             asr_cpus=len(speech),mt_cpus=len(translation),elapsed=elapsed),ensure_ascii=False))
    def run(self):
        while not self.stop.wait(1):
            try:self.tick()
            except (OSError,RuntimeError):pass
    def __enter__(self):
        import threading
        self.thread=threading.Thread(target=self.run,daemon=True)
        self.tick();self.thread.start();return self
    def __exit__(self,*args):
        self.stop.set();self.thread.join(3)
        try:self.tick()
        except (OSError,RuntimeError):pass
        finally:self.bind(os.getpid(),self.cpus)
    def review_stage(self):
        # The translator has a single request slot. Hold its CPU affinity and
        # block GPU assist, without charging a second pass to translation rate.
        from contextlib import contextmanager
        @contextmanager
        def reviewing():
            with self.lock:
                self._running['translation']+=1
                self.active['translation']=True
            try:
                self.tick()
                yield
            finally:
                with self.lock:
                    self._running['translation']-=1
                    self.active['translation']=self._running['translation']>0
                self.tick()
        return reviewing()
    def stage(self,name,duration):
        from contextlib import contextmanager
        @contextmanager
        def measured():
            with self.lock:
                if not self._running[name]:self._busy_since[name]=time.monotonic()
                self._running[name]+=1
                self.active[name]=True
            completed=False
            try:
                self.tick()
                yield
                completed=True
            finally:
                with self.lock:
                    # Count the union of busy intervals across concurrent workers.
                    now=time.monotonic()
                    self.times[name]+=now-self._busy_since.pop(name)
                    self._running[name]-=1
                    self.active[name]=self._running[name]>0
                    if self.active[name]:self._busy_since[name]=now
                    if completed:self.seconds[name]+=max(0,duration)
                # Give idle CPUs back immediately, including when ASR reaches
                # EOF while the translator still has a large backlog.
                self.tick()
        return measured()
