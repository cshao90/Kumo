"""Read-only, range-addressable ZIP of verified model files without extra disk copies."""
import os,io,struct,hashlib,zlib,zipfile,sys,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent/'pkg'))
from download import files
class Pack(io.RawIOBase):
    def __init__(self,index):
        self.pos=0;self.size=0;self.blocks=[]
        central=[]
        for key,length,crc in index:
            file=Path(key)
            if not file.is_file() or file.stat().st_size!=length:raise ValueError('Model file missing: '+key)
            name=('Kumo-Models/'+key.removeprefix('models/')).encode('utf-8')
            limit=0xffffffff
            date=0x5821
            size=min(limit,length)
            sizes=struct.pack('<QQ',length,length) if length>=limit else b''
            offset=struct.pack('<Q',self.size) if self.size>=limit else b''
            def extra(data):return struct.pack('<HH',1,len(data))+data if data else b''
            local=extra(sizes)
            record=extra(sizes+offset)
            version=45 if record else 20
            header=struct.pack('<I5H3I2H',0x04034b50,version,2048,0,0,date,crc,size,size,len(name),len(local))
            central.append(struct.pack('<I6H3I5H2I',0x02014b50,version,version,2048,0,0,date,crc,size,size,len(name),len(record),0,0,0,0,min(limit,self.size))+name+record)
            self.add(header+name+local)
            self.blocks.append((self.size,self.size+length,file));self.size+=length
        start=self.size
        count=len(central)
        self.add(b''.join(central))
        length=self.size-start
        if start>=0xffffffff or length>=0xffffffff or count>=0xffff:
            pos=self.size
            self.add(struct.pack('<IQHHIIQQQQ',0x06064b50,44,45,45,0,0,count,count,length,start))
            self.add(struct.pack('<IIQI',0x07064b50,0,pos,1))
        count=min(count,0xffff)
        self.add(struct.pack('<I4H2IH',0x06054b50,0,0,count,count,min(length,0xffffffff),min(start,0xffffffff),0))
    def add(self,data):
        self.blocks.append((self.size,self.size+len(data),data))
        self.size+=len(data)
    def seekable(self):return True
    def readable(self):return True
    def tell(self):return self.pos
    def seek(self,n,whence=0):
        pos=[0,self.pos,self.size][whence]+n
        if pos<0:raise ValueError('bad offset')
        self.pos=pos
        return pos
    def read(self,n=-1):
        end=min(self.size,self.pos+n) if n>=0 else self.size
        result=bytearray()
        for start,stop,data in self.blocks:
            if self.pos>=end:break
            if self.pos>=stop:continue
            offset=self.pos-start
            amount=min(stop,end)-self.pos
            if isinstance(data,bytes):result.extend(data[offset:offset+amount])
            else:
                with data.open('rb') as f:
                    f.seek(offset)
                    result.extend(f.read(amount))
            self.pos+=amount
        return bytes(result)
def create_index():
    index=[]
    sources=[('models/'+name,h) for name,url,h in files('turbo')]
    sources.extend((str(p),None) for p in sorted(Path('licenses').glob('*')) if p.is_file())
    for fn,h in sources:
        crc=0;hasher=hashlib.sha256()
        with open(fn,'rb') as f:
            while data:=f.read(1024*1024):
                crc=zlib.crc32(data,crc);hasher.update(data)
        if h:assert hasher.hexdigest()==h,fn
        index.append([fn,os.path.getsize(fn),crc])
    pack=Pack(index)
    with zipfile.ZipFile(pack) as z:
        assert z.testzip()==None
        print([(a.filename,a.file_size) for a in z.infolist()][:6],flush=True)
    pack.seek(0)
    h=hashlib.sha256()
    while data:=pack.read(1024*1024):h.update(data)
    Path('build/pack.json').write_text(json.dumps(index))
    Path('build/pack.sha256').write_text(h.hexdigest()+'  Kumo-2.3.7-Models.zip\n')
    print(pack.size,h.hexdigest(),flush=True)
if __name__=='__main__':create_index()
