"""Create a Kumo desktop release. Signing key is deliberately outside the project."""
import os,json,base64,gzip,hashlib,sys
from pathlib import Path
from cryptography.hazmat.primitives import serialization,hashes
from cryptography.hazmat.primitives.asymmetric import rsa,padding
if not os.environ.get('KUMO_SIGNING_KEY'):
    raise SystemExit('Set KUMO_SIGNING_KEY to a private key path outside the checkout.')
keyfile=Path(os.environ['KUMO_SIGNING_KEY']).expanduser().resolve()
if keyfile.is_relative_to(Path(__file__).resolve().parents[1]):
    raise SystemExit('Keep the signing key outside the checkout.')
def b64(x):return base64.b64encode(x).decode('ascii')
def num(n):return b64(n.to_bytes((n.bit_length()+7)//8,'big'))
if sys.argv[1]=='init':
    if not keyfile.is_file():
        keyfile.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
        new=rsa.generate_private_key(public_exponent=65537,key_size=3072)
        with os.fdopen(os.open(keyfile,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),'wb') as f:
            f.write(new.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
key=serialization.load_pem_private_key(keyfile.read_bytes(),password=None)
pub=key.public_key().public_numbers()
pinned='sealed class UpdateKey { public const string Xml="<RSAKeyValue><Modulus>'+num(pub.n)+'</Modulus><Exponent>'+num(pub.e)+'</Exponent></RSAKeyValue>"; }\n'
pubfile=Path('updates/UpdateKey.cs')
if pubfile.exists() and pubfile.read_text()!=pinned:raise SystemExit('Release key mismatch')
if sys.argv[1]=='init':
    pubfile.write_text(pinned);sys.exit()
assert pubfile.read_text()==pinned
version=sys.argv[1]
out=Path(sys.argv[2])
files=[]
for name in ['使用说明.txt','common.py','contextual.py','download.py','live.py','targets.json','asr.sha256','turbo.sha256','Kumo.exe']:
    content=(Path('pkg')/name).read_bytes()
    files.append(dict(name=name,sha256=hashlib.sha256(content).hexdigest(),size=len(content),gzip=b64(gzip.compress(content,9,mtime=0))))
data=dict(product='Kumo.Windows.x64',version=version,minimum='2.1.0.0',notes=Path('updates/notes.txt').read_text().strip(),files=files)
def encode(obj):return json.dumps(obj,ensure_ascii=False,separators=(',',':')).encode('utf8')
payload=encode(data)
sig=key.sign(payload,padding.PKCS1v15(),hashes.SHA256())
out.write_bytes(encode(dict(payload=b64(payload),signature=b64(sig))))
print(version,out.stat().st_size,hashlib.sha256(out.read_bytes()).hexdigest())
