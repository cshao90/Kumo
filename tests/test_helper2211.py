import io,json,sys,unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock,patch

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import live


def frame(samples,**kwargs):
    pcm=np.asarray(samples,dtype='<f4').tobytes()
    return (json.dumps(dict(size=len(pcm),kwargs=kwargs))+'\n').encode('utf-8')+pcm


class PartialReads(io.BytesIO):
    def read(self,n):
        return super().read(min(n,3))


class AssistProtocol(unittest.TestCase):
    def exercise(self,stream=b'',mode='turbo',free=(1664,),responses=(),failure=None):
        self.model=Mock()
        self.model.transcribe.side_effect=responses
        self.libraries=Mock()
        self.order=[]
        def runtime(path):
            self.order.append('init')
            print('diagnostics must not leak into stdout')
            return self.libraries,'int8_float16'
        sizes=iter(free)
        def memory(path):
            self.order.append('free')
            return next(sizes)*1024**2
        def load(*args):
            self.order.append('load')
            if failure:raise failure
            return self.model
        source=stream if hasattr(stream,'read') else io.BytesIO(stream)
        sink=io.BytesIO()
        with (patch.object(live,'cuda_runtime',side_effect=runtime) as init,
              patch.object(live,'vram_available',side_effect=memory),
              patch.object(live,'load_speech',side_effect=load) as loader,
              patch.object(sys,'stdin',Obj(buffer=source)),patch.object(sys,'stdout',Obj(buffer=sink))):
            live.assist_main(Path('testdata'),mode)
        init.assert_called_once_with(live.gpu_directory(Path('testdata')))
        self.libraries.close.assert_called_once_with()
        if loader.called:
            loader.assert_called_once_with(Path('testdata/models'),mode,2,'cuda','int8_float16')
        data=sink.getvalue().decode('ascii')
        self.assertTrue(data.endswith('\n'))
        return [json.loads(line) for line in data.splitlines()]

    def test_startup_thresholds_and_eof(self):
        for mode,threshold in [('turbo',1664),('asr',1024)]:
            with self.subTest(mode=mode):
                self.assertEqual(self.exercise(mode=mode,free=[threshold-1]),[{'error':'vram'}])
                self.assertEqual(self.order,['init','free'])
                self.assertEqual(self.exercise(mode=mode,free=[threshold]),[{'ready':True}])
                self.assertEqual(self.order,['init','free','load'])

    def test_segment_protocol_and_partial_reads(self):
        f=np.float32
        fields=dict(no_speech_prob=f(.125),avg_logprob=f(-.25),compression_ratio=f(1.5))
        words=[Obj(start=f(0),end=f(.25),word='はい')]
        segments=[Obj(start=f(0),end=f(.25),text='はい',words=words,**fields),
                  Obj(start=f(.25),end=f(.5),text='うん',words=None,**fields)]
        info=Obj(duration_after_vad=f(.5),language='ja',language_probability=f(.75))
        samples=[1.25,-.5,.0625]
        kw=dict(language='ja',vad_filter=True,vad_parameters=dict(threshold=.5))
        data=self.exercise(PartialReads(frame(samples,**kw)),free=[1664,512],
                           responses=[(iter(segments),info)])
        self.assertEqual(self.order,['init','free','load','free'])
        call=self.model.transcribe.call_args
        self.assertEqual(call.kwargs,kw)
        np.testing.assert_array_equal(call.args[0],samples)
        self.assertEqual(call.args[0].dtype,np.dtype('<f4'))
        self.assertEqual(data,[{'ready':True},dict(
            segments=[dict(start=0,end=.25,text='はい',words=[dict(start=0,end=.25,word='はい')],**fields),
                      dict(start=.25,end=.5,text='うん',words=[],**fields)],
            info=dict(duration_after_vad=.5,language='ja',language_probability=.75))])

    def test_silent_generator_and_runtime_memory_loss(self):
        def unreadable():
            raise AssertionError('must not consume silent generator')
            yield
        info=Obj(duration_after_vad=0,language='ja')
        stream=frame([0],language=None)*3
        data=self.exercise(stream,free=[1664,512,511],responses=[(unreadable(),info)])
        self.assertEqual(data,[{'ready':True},dict(segments=[],info=dict(duration_after_vad=0,
                         language='ja',language_probability=0)),{'error':'vram'}])
        self.model.transcribe.assert_called_once()
        self.assertEqual(self.order,['init','free','load','free','free'])

    def test_malformed_frame_never_enters_native_code(self):
        for bad in [b'{\n',b'{"size":4,"kwargs":{}}\nabc',b'{"size":0,"kwargs":{}}\n',
                    b'{"size":7,"kwargs":{}}\n',b'{"size":2048004,"kwargs":{}}\n',
                    b'{"size":4,"kwargs":{"audio":null}}\nabcd']:
            with self.subTest(bad=bad):
                self.assertEqual(self.exercise(bad),[{'ready':True},{'error':'engine'}])
                self.model.transcribe.assert_not_called()

    def test_failures_are_redacted(self):
        self.assertEqual(self.exercise(failure=RuntimeError('CUDA out of memory: example private path')),
                         [{'error':'vram'}])
        def broken():
            raise RuntimeError('private dialogue must stay out of errors')
            yield
        self.assertEqual(self.exercise(frame([0]),free=[1664,600],
                         responses=[(broken(),Obj(duration_after_vad=1,language='ja'))]),
                         [{'ready':True},{'error':'engine'}])
