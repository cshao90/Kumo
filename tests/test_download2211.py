"""Exercise both translation packages without accessing the network or large weights."""
import hashlib,io,json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import download as dl


def digest(data):
    return hashlib.sha256(data).hexdigest()


class ModelSelection(unittest.TestCase):
    def test_manifest_matrix(self):
        for mode in ('asr','turbo','anime'):
            hy=list(dl.files(mode))
            sakura=list(dl.files(mode+'+sakura'))
            self.assertEqual(sakura,list(dl.files(mode,mt='sakura')))
            self.assertEqual(hy[:-1],sakura[:-1])
            self.assertIn(mode+'/model.bin',[name for name,_,_ in hy])
            self.assertEqual(hy[-1],(dl.MT_FILE,dl.MT_URL,dl.MT_HASH))
            self.assertEqual(sakura[-1],('sakura.gguf',dl.SAKURA_URL,dl.SAKURA_HASH))
            for name,url,sha in hy+sakura:
                self.assertRegex(url,r'/resolve/[0-9a-f]{40}/')
                self.assertRegex(sha,r'^[0-9a-f]{64}$')
        self.assertEqual(dl.SIZES['anime/model.bin'],767556793)
        self.assertEqual(dl.SIZES['sakura.gguf'],4250298208)
        self.assertEqual(set(dl.ANIME_HASHES),{'config.json','preprocessor_config.json',
                                               'tokenizer.json','vocabulary.json','model.bin'})

    def test_invalid_selection(self):
        for mode in ('../turbo','x','asr+','anime+oops','anime+sakura+sakura'):
            with self.assertRaises(ValueError):list(dl.files(mode))
        with self.assertRaises(ValueError):list(dl.files('anime',mt='unknown'))


class SmallModelFixture(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.folder=self.base/'models'
        self.local=self.base/'import'
        self.status=self.base/'state.json'
        self.marker=self.folder/'anime.ready'
        self.payloads={'anime/model.bin':b'speech',dl.SAKURA_FILE:b'sakura-012345',dl.MT_FILE:b'hy'}
        for name,data in self.payloads.items():
            path=self.local/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(data)
        self.enterContext(patch.object(dl,'ANIME_HASHES',{'model.bin':digest(b'speech')}))
        self.enterContext(patch.object(dl,'MT_HASH',digest(b'hy')))
        self.enterContext(patch.object(dl,'SAKURA_HASH',digest(self.payloads[dl.SAKURA_FILE])))
        self.enterContext(patch.dict(dl.SIZES,{k:len(v) for k,v in self.payloads.items()}))

    def test_original_uses_only_recognizer(self):
        (self.local/dl.MT_FILE).unlink()
        (self.local/dl.SAKURA_FILE).unlink()
        dl.install(self.base,'anime+original',self.status,self.local)
        self.assertEqual(set(json.loads(self.marker.read_text())),{'anime/model.bin'})
        dl.check(self.folder,'anime',speech_only=True)
        self.assertFalse(any(self.folder.glob('*.gguf')))
        with self.assertRaises(FileNotFoundError):dl.check(self.folder,'anime+sakura')

    def test_import_official_filename_and_switch(self):
        official=dl.SAKURA_URL.rsplit('/',1)[1]
        (self.local/dl.SAKURA_FILE).rename(self.local/official)
        with patch.object(dl,'fetch',side_effect=AssertionError('unexpected network')):
            dl.install(self.base,'anime+sakura',self.status,self.local)
            self.assertTrue(json.loads(self.status.read_text('utf-8'))['done'])
            self.assertEqual(set(json.loads(self.marker.read_text())),{'anime/model.bin','sakura.gguf'})
            self.assertFalse((self.folder/dl.MT_FILE).exists())
            with self.assertRaises(FileNotFoundError):dl.check(self.folder,'anime')
            (self.local/'anime/model.bin').unlink()
            dl.install(self.base,'anime',self.status,self.local)
        with patch.object(dl,'verified',side_effect=AssertionError('unnecessary rehash')):
            dl.check(self.folder,'anime')
            dl.check(self.folder,'anime+sakura')
            dl.check(self.folder,'anime',mt='sakura')
        self.assertEqual(set(json.loads(self.marker.read_text())),set(self.payloads))
        (self.folder/dl.SAKURA_FILE).write_bytes(b'broken')
        dl.check(self.folder,'anime')
        dl.check(self.folder,'anime+sakura',True)
        with self.assertRaises(ValueError):dl.check(self.folder,'anime+sakura')

    def test_cached_transcript_requires_only_selected_gguf(self):
        self.folder.mkdir()
        path=self.folder/dl.SAKURA_FILE
        path.write_bytes(self.payloads[dl.SAKURA_FILE])
        dl.check_translation(self.folder,'anime','sakura')
        dl.check(self.folder,'anime+sakura',translation_only=True)
        self.assertFalse(self.marker.exists())
        with self.assertRaises(FileNotFoundError):dl.check_translation(self.folder,'anime')
        path.write_bytes(b'broken')
        with self.assertRaises(ValueError):dl.check_translation(self.folder,'anime+sakura')

    def test_incomplete_import_does_not_mark_ready(self):
        (self.local/dl.SAKURA_FILE).write_bytes(b'incorrect')
        with self.assertRaises(ValueError):dl.install(self.base,'anime+sakura',self.status,self.local)
        self.assertFalse(self.marker.exists())
        self.assertFalse((self.folder/dl.SAKURA_FILE).exists())
        self.assertTrue((self.folder/'anime/model.bin').exists())

    def test_resume_each_weight_and_verify_exact_bytes(self):
        fetch=dl.fetch
        completed=[]
        def network(target,url,sha,size,report):
            name=target.relative_to(self.folder).as_posix()
            data=self.payloads[name]
            self.assertEqual(size,len(data))
            self.assertEqual(sha,digest(data))
            partial=target.with_name(target.name+'.part')
            partial.parent.mkdir(parents=True,exist_ok=True)
            partial.write_bytes(data[:2])
            starts=[]
            def opener(req,timeout):
                self.assertEqual(req.full_url,url)
                start,end=map(int,req.get_header('Range')[6:].split('-'))
                starts.append(start)
                reply=io.BytesIO(data[start:end+1])
                reply.status=206
                reply.headers={'Content-Range':f'bytes {start}-{end}/{size}'}
                return reply
            fetch(target,url,sha,size,report,opener=opener,sleep=lambda _:None)
            self.assertEqual(starts,list(range(2,size,3)))
            self.assertEqual(target.read_bytes(),data)
            self.assertFalse(partial.exists())
            completed.append(name)
        with patch.object(dl,'CHUNK',3),patch.object(dl,'fetch',side_effect=network):
            dl.install(self.base,'anime+sakura',self.status)
        self.assertEqual(completed,['anime/model.bin',dl.SAKURA_FILE])
        dl.check(self.folder,'anime+sakura')

    def test_inconsistent_range_never_appends_to_partial(self):
        path=self.base/'sakura.gguf'
        partial=self.base/'sakura.gguf.part'
        partial.write_bytes(b'ab')
        def bad_range(req,timeout):
            reply=io.BytesIO(b'cd')
            reply.status=206
            reply.headers={'Content-Range':'bytes 2-2/4','Content-Length':'2'}
            return reply
        with self.assertRaises(OSError):
            dl.fetch(path,'https://example.invalid/file',digest(b'abcd'),4,lambda *a:None,
                     opener=bad_range,sleep=lambda _:None)
        self.assertEqual(partial.read_bytes(),b'ab')
        self.assertFalse(path.exists())
