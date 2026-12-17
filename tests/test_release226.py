import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pkg'))
import contextual as mt
import download
from common import Performance

class GpuTranslation(unittest.TestCase):
    def translator(self):
        obj=object.__new__(mt.Translator)
        obj.cuda=(Path('cuda-server.exe'),Path('runtime'))
        obj.cuda_active=False
        obj.cancel=lambda:False
        obj.server=None
        obj.performance=Mock(translation_device='待翻译')
        obj.performance.set_translation_device.side_effect=lambda name,*_:setattr(obj.performance,'translation_device',name)
        return obj

    def test_start_reports_actual_layers_and_falls_back_only_on_gpu_failure(self):
        translator=self.translator()
        translator.launch=Mock(return_value=(37,37))
        translator.start()
        self.assertTrue(translator.cuda_active)
        translator.performance.set_translation_device.assert_called_with('GPU 翻译 37/37 层',True)
        translator=self.translator()
        translator.launch=Mock(side_effect=[RuntimeError('CUDA out of memory'),None])
        translator.start()
        self.assertIsNone(translator.cuda)
        self.assertFalse(translator.cuda_active)
        self.assertEqual(translator.launch.call_count,2)
        translator.performance.set_translation_device.assert_called_with('CPU 翻译（GPU 回退）')

    def test_partial_gpu_reply_only_retries_unfinished_line_on_cpu(self):
        translator=self.translator()
        translator.cuda_active=True
        calls=[]
        def infer(instruction,material,keys):
            calls.append((translator.cuda,keys))
            if len(calls)==1:
                raise mt.TranslationDisconnected('{"1":"我回来了","2":"欢')
            return {'2':'欢迎回来。'}
        translator.ask_once=infer
        result=translator.translate(['ただいま','おかえり'],'ja',[],'','')
        self.assertEqual(result,['我回来了','欢迎回来。'])
        self.assertEqual(calls[1],(None,['2']))

    def test_empty_gpu_reply_resends_original_context_once_on_cpu(self):
        translator=self.translator()
        translator.cuda_active=True
        translator.ask_once=Mock(side_effect=[mt.TranslationDisconnected(''),{'1':'好'}])
        self.assertEqual(translator.ask('test',{'source':'yes'},['1']),{'1':'好'})
        self.assertEqual(translator.ask_once.call_args_list[0],translator.ask_once.call_args_list[1])
        self.assertIsNone(translator.cuda)

    def test_seek_cancellation_keeps_gpu(self):
        translator=self.translator()
        translator.cuda_active=True
        translator.ask_once=Mock(side_effect=mt.Jumped())
        with self.assertRaises(mt.Jumped):
            translator.ask('test',{},['1'])
        self.assertIsNotNone(translator.cuda)

    def test_cuda_decoder_reuses_matching_runtime_or_installs_its_own(self):
        for shared_works in (True,False):
            with self.subTest(shared_works=shared_works),tempfile.TemporaryDirectory() as directory:
                base=Path(directory)
                root=download.translation_directory(base)
                shared=download.gpu_directory(base)
                engine=root/'engine'/'llama-server.exe'
                shared.mkdir(parents=True)
                (shared/'ready').touch()
                for name in download.GPU_REQUIRED:(shared/name).touch()
                def install(location,part,asset,state):
                    target=location/part
                    target.mkdir(parents=True)
                    names=download.LLAMA_ENGINE_FILES if part=='engine' else download.LLAMA_CUDA_DLLS
                    for name in names:(target/name).touch()
                with patch.object(download.sys,'platform','win32'),patch.object(download,'llama_package',side_effect=install) as pkg, \
                     patch.object(download,'probe_translation_cuda',side_effect=lambda exe,runtime:shared_works or runtime!=shared):
                    download.install_translation_cuda(base,base/'state')
                self.assertEqual(download.translation_cuda(base),(engine,shared if shared_works else root/'runtime'))
                self.assertEqual(pkg.call_count,1 if shared_works else 2)
                self.assertTrue(json.loads((base/'state').read_text())['done'])

    def test_full_gpu_translation_leaves_cpu_budget_with_recognition(self):
        cores=list(range(16))
        for paused,budget in [(False,14),(True,16)]:
            speech,mt_plan=Performance.plan(cores,paused,True,True,True,translation_gpu=True)
            self.assertEqual(speech,cores[:budget])
            self.assertEqual(mt_plan,speech[-2:])

if __name__=='__main__':unittest.main()
