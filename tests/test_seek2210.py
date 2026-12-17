"""Adversarial clock changes with the real worker, timing and disk cache."""
import json, sys, tempfile, threading, unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch
import av
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'pkg'))
import live


class SeekTests(unittest.TestCase):
    def exercise(self,start,jump=None,split=False,boundary=18.,serial=False):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            video=base/'movie.wav'
            video.touch()
            status=base/'job.json'
            clock=base/'job.pos'
            clock.write_text(f'{start} 1 36 1 1')
            calls,seen,states=[],[],[]
            events=threading.Event()
            cuts=[0,boundary,36]
            source=[1,5,8,13,16,18.2,23,26,29,32]
            def audio(media,track,n,total):
                lo,hi=cuts[n:n+2]
                data=np.full(round((hi-lo)*live.RATE),.0 if split else .04,'f')
                for i,t in enumerate(source):
                    if lo<=t<hi:
                        a=round((t-lo)*live.RATE)
                        data[a:a+3200]=(i+1)*.08
                return data,lo,lo,hi
            def asr(a,**kwargs):
                rows=[]
                for i in np.flatnonzero(np.diff(a)>.02):
                    t=(i+1)/live.RATE
                    idx=round(a[i+1]/.08)-1
                    rows.append(Obj(words=[],start=t,end=t+.2,text=f'line{source[idx]}'))
                seen.append([r.text for r in rows])
                if split and len(seen)==2:
                    self.assertTrue(events.wait(3),'preview not translated before prefix')
                return rows,Obj(language='en',duration_after_vad=1)
            def mt(lines,lang,history,before,after,*args):
                calls.append((lines,before,after))
                events.set()
                if jump and jump(len(calls),lines):
                    live.atomic(clock,f'{jump.dest} 1 36 2 1')
                    return ['stale']*len(lines)
                return lines
            def publish(path,msg,**kw):
                if 'rows' in kw:
                    states.append(json.loads(json.dumps(kw)))
            media=Obj(duration=36*av.time_base,streams=Obj(audio=[0]))
            model=Mock()
            model.transcribe.side_effect=asr
            trans=Mock()
            trans.translate.side_effect=mt
            with (patch.object(av,'open',return_value=nullcontext(media)),
                  patch.object(live,'read_slot',side_effect=audio),
                  patch.object(live,'low_memory',return_value=False),
                  patch.object(live,'load_models',return_value=(model,trans)),
                  patch.object(live,'write_state',side_effect=publish),
                  patch.object(live,'speech_gaps',return_value=[]),
                  patch.object(live,'allocation',return_value=(4,4,not serial)),
                  patch.object(live.Performance,'bind')):
                live.play(video,0,status,'en',base,'turbo','zh','fast','cpu')
            expected=[[t,round(t+.2,3),f'line{t}'] for t in source]
            self.assertEqual(states[-1]['rows'],expected)
            self.assertEqual(live.saved_rows(Path(states[-1]['file'])),expected)
            self.assertEqual(states[-1]['ranges'],[[0,36]])
            self.assertTrue(states[-1]['done'])
            self.assertFalse(any('stale' in str(s['rows']) for s in states))
            return seen,calls,states

    def test_cancel_same_slot_retains_context_and_does_not_publish_old_translation(self):
        def jump(i,lines):return i==1
        jump.dest=8.1
        for serial in (False,True):
            seen,calls,states=self.exercise(0,jump,serial=serial)
            self.assertEqual(calls[1][0],['line8'])
            self.assertIn('line5',calls[1][1])
            self.assertIn('line13',calls[1][2])
            self.assertEqual(len(seen),2)
            first=next(s for s in states if s['rows'])
            self.assertEqual(first['rows'],[[8,8.2,'line8']])
            self.assertGreater(first['ranges'][0][0],5)

    def test_backward_into_already_translated_suffix(self):
        def jump(i,lines):
            if lines[0]!='line18.2' or getattr(jump,'done',False):return False
            jump.done=True
            return True
        jump.dest=5.1
        _,calls,_=self.exercise(13.1,jump)
        self.assertEqual(calls[0][0],['line13'])
        i=next(i for i,c in enumerate(calls) if c[0][0]=='line18.2')
        self.assertEqual(calls[i+1][0],['line5'])
        self.assertEqual(sum('line13' in c[0] for c in calls),1)

    def test_first_pass_reaches_only_landing_side_of_silence(self):
        seen,calls,_=self.exercise(13.1,split=True)
        self.assertEqual(seen[0],['line13','line16'])
        self.assertEqual(calls[0][0],['line13'])
        self.assertEqual(calls[2][0][0],'line18.2')

    def test_pause_boundary_may_still_belong_to_previous_slot(self):
        seen,calls,_=self.exercise(18.25,boundary=18.75)
        self.assertIn('line18.2',seen[0])
        self.assertEqual(calls[0][0],['line18.2'])

    def test_swapped_records_are_invalid(self):
        self.assertFalse(live.valid_bounds(0,[18,36],36))
        self.assertFalse(live.valid_bounds(1,[0,18],36))
        self.assertTrue(live.valid_bounds(1,[17.05,37.9],37.9))
        self.assertTrue(live.valid_bounds(0,[0,18.95],36))
