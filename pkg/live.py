"""Timed local subtitles. The MPC-HC clock is authoritative, including after seeks."""
import re,hashlib,json,math,os,sys,time,traceback
from pathlib import Path
import threading
import unicodedata
from functools import lru_cache
from contextlib import ExitStack
sys.path.insert(0,str(Path(__file__).resolve().parent))
from common import atomic,write_state,timestamp,Performance
from contextual import Translator,Jumped,target_name,TARGETS,RAW,shorten_loop,is_outro,canonical
from contextual import outro_kinds,repetition_count
from download import check,gpu_directory,gpu_ready,translation_cuda
SPAN=18
AHEAD=5
RATE=16000
RECALL='speech236'
# Tuned from WhisperJAV's native profiles for 18 s streaming slots. Use
# shorter padding, but avoid chopping continuous speech every 6 seconds.
SILERO_MAIN=dict(threshold=.50,min_speech_duration_ms=120,max_speech_duration_s=12.0,
                 min_silence_duration_ms=250,speech_pad_ms=240)
SILERO_RETRY=dict(threshold=.38,min_speech_duration_ms=90,max_speech_duration_s=10.0,
                  min_silence_duration_ms=220,speech_pad_ms=160)

def anime_regions(audio,offset,lo,hi,recovery):
    """Use Silero's sample positions for a recognizer without reliable timestamp heads."""
    import onnxruntime
    onnxruntime.disable_telemetry_events()
    from faster_whisper.vad import VadOptions,get_speech_timestamps
    # Align both sides of a cut to the same 32 ms Silero frame grid. Short
    # replies crossing the cut must pass the duration test as one utterance.
    origin=round(offset*RATE)
    begin,finish=round(lo*RATE),round(hi*RATE)
    # Half the maximum utterance plus one 32 ms frame on both sides.
    context=80*512
    left=max(0,begin//512*512-context-origin)
    right=min(len(audio),(finish+511)//512*512+context-origin)
    if right-left<.09*RATE or abs(audio[left:right]).max()<=.0005:return
    opts=VadOptions(**{**SILERO_RETRY,'max_speech_duration_s':5.,'speech_pad_ms':0})
    if recovery:
        # Require a longer voiced core after noise suppression.
        opts.min_speech_duration_ms=160
        opts.min_silence_duration_ms=160
    regions=get_speech_timestamps(audio[left:right],opts)
    for i,region in enumerate(regions):
        a=left+int(region['start'])
        b=min(right,left+int(region['end']))
        if b-a<.09*RATE or not begin<=origin+(a+b)/2<finish:continue
        first=left+int(regions[i-1]['end']) if i else left
        last=left+int(regions[i+1]['start']) if i+1<len(regions) else right
        yield a,b,first,last

def anime_windows(audio,offset,lo,hi):
    pad=round(SILERO_RETRY['speech_pad_ms']*RATE/1000)
    for a,b,first,last in anime_regions(audio,offset,lo,hi,False):
        clip=audio[max(first,a-pad):min(last,b+pad)]
        yield (lift_quiet_audio(clip),max(lo,round(offset+a/RATE,3)),
               min(hi,round(offset+b/RATE,3)))

def lift_quiet_audio(audio):
    peak=float(abs(audio).max()) if len(audio) else 0
    if .00025<peak<.035:
        return audio*min(8,.035/peak)
    return audio

def level_dialogue(audio):
    """Lift soft replies even when a loud voice shares the decode window.

    Measure short local peaks before Silero. Keep the gain of a loud block
    at unity all the way to its edges, fade inside quieter blocks and never
    boost digital silence. Only the ASR copy changes, never playback audio.
    """
    import numpy as np
    width=RATE//2
    if len(audio)<=width//4:return lift_quiet_audio(audio)
    # A click or a door slam must not mute the gain for an entire reply.
    # Inspect smaller regions only inside a much louder half-second block.
    sub=np.arange(0,len(audio),width//4)
    local=np.maximum.reduceat(np.abs(audio),sub)
    starts=sub[::4]
    peaks=np.maximum.reduceat(local,np.arange(0,len(local),4))
    parent=np.repeat(peaks,4)[:len(local)]
    masked=(parent>=.035)&(local>.00025)&(local<.008)&(16*local<parent)
    weak=(peaks>.00025)&(peaks<.035)
    if not (weak.any() or masked.any()):return audio
    gains=np.ones(len(peaks),dtype='f')
    gains[weak]=np.minimum(8.,.035/peaks[weak])
    result=audio.copy()
    for i in np.flatnonzero(masked):
        block=result[sub[i]:sub[i]+width//4]
        gain=min(8.,.035/local[i])
        fade=min(len(block)//2,RATE//64)
        block*=gain
        if fade:
            ramp=np.linspace(1/gain,1,fade,dtype='f')
            block[:fade]*=ramp
            block[-fade:]*=ramp[::-1]
    for i in np.flatnonzero(weak):
        block=result[starts[i]:starts[i]+width]
        gain=gains[i]
        fade=min(len(block)//2,RATE//16)
        block*=gain
        if fade and i and gains[i-1]<gain:
            block[:fade]*=np.linspace(gains[i-1]/gain,1,fade,dtype='f')
        if fade and i+1<len(gains) and gains[i+1]<gain:
            block[-fade:]*=np.linspace(1,gains[i+1]/gain,fade,dtype='f')
    return result

def background_present(audio):
    """Look for persistent background in 32 ms frames, ignoring DC offsets."""
    import numpy as np
    size=len(audio)//512
    if size<7:return False
    power=audio[:size*512].reshape(size,512).var(axis=1)
    active=(power>5e-7).astype('i')
    # A short noisy scene may occupy only a small part of an 18 s gap.
    return bool(np.any(np.convolve(active,np.ones(min(size,10),'i'),mode='valid')>=7))

def reduce_steady_hiss(x):
    """Attenuate strong stationary broadband noise on the recognition copy.

    Check 32 ms frames for a persistent high floor. Only apply the
    existing noise filter to short, unconfirmed events in strong hiss.
    """
    import numpy as np
    n=512
    if len(x)<20*n:return x
    win=np.hanning(n).astype('f')
    blocks=x[:len(x)//n*n].reshape(-1,n)
    spectrum=abs(np.fft.rfft(blocks*win,axis=1))**2
    # Require both high-frequency stability and a persistently high
    # broadband floor. Skip music, ordinary room tone, clicks and pauses.
    low,high=np.quantile(spectrum[:,144:].mean(axis=1),[.15,.85])
    floor,energy=np.quantile(spectrum.mean(axis=1),[.15,.85])
    if low<.0005 or high>1.6*low or low<.28*energy or floor<.28*energy:return x
    length=len(x)/RATE
    before=list(anime_regions(x,0,0,length,False))
    if not before:return x
    # Suppression can preserve timings yet change words. Keep the raw
    # waveform whenever there is a sustained or confident speech region.
    for a,b,_,_ in before:
        if b-a>=.32*RATE or voiced_seconds(a/RATE,b/RATE,x,0,.75)>=.128:return x
    # Only suppress isolated marginal detections when an independent
    # noise-reduced pass finds no voice. Never replace an accepted turn.
    filtered=dialogue_copy(x)
    if any(anime_regions(filtered,0,0,length,False)):return x
    return filtered

def dialogue_copy(x):
    """Attenuate steady noise, isolated tones and rumble for a second VAD pass.

    64 ms Hann frames with 75% overlap. Discard only transform padding, so
    every sample has exactly the same clock as the unprocessed track.
    """
    import numpy as np
    n=1024
    hop=n//4
    y=np.pad(x,(n,n))
    win=np.hanning(n).astype('f')
    frames=np.lib.stride_tricks.sliding_window_view(y,n)[::hop]
    bins=np.fft.rfft(frames*win,axis=1)
    magnitude=abs(bins)
    # Background floor and tonal residuals, retain broadband speech edges.
    floor=np.partition(magnitude,len(magnitude)//5,axis=0)[len(magnitude)//5]
    mask=np.clip(1-1.3*floor/np.maximum(magnitude,1e-7),.15,1.)
    padded=np.pad(magnitude,((0,0),(6,6)),mode='edge')
    local=np.lib.stride_tricks.sliding_window_view(padded,13,axis=1)
    level=np.maximum(local[:,:,:4].mean(axis=2),local[:,:,-4:].mean(axis=2))
    mask[:,:65]*=np.clip(3*level[:,:65]/np.maximum(magnitude[:,:65],1e-7),.05,1)
    mask[:,:10]*=.10
    band=np.fft.irfft(bins*mask,n=n,axis=1).astype('f')*win
    out=np.zeros(len(y),'f')
    for i in range(4):
        values=band[:,i*hop:(i+1)*hop].reshape(-1)
        out[i*hop:i*hop+len(values)]+=values
    return level_dialogue(out[n:-n]*(2./3.))

def unreliable_anime(segments):
    return any(s.no_speech_prob>.42 or s.avg_logprob<-.85
               or getattr(s,'compression_ratio',0)>=2.4 for s in segments)

def anime_retries(audio,offset,lo,hi,rows):
    """Only re-decode supported, uncovered speech. Do not cross another turn."""
    if len(audio)<.24*RATE:return
    # Clip to confirmed dialogue within this slot. At a slot boundary,
    # measure speech on the full utterance. Only trim the display times.
    cursor=lo
    gaps=[]
    for start,end,_ in [*rows,(hi,hi,'')]:
        left=offset if cursor==lo else cursor
        right=offset+len(audio)/RATE if start==hi else start
        first=max(0,round((left-offset)*RATE))
        last=min(len(audio),round((right-offset)*RATE))
        if start>cursor and last-first>=.24*RATE and background_present(audio[first:last]):
            gaps.append((first,last))
        cursor=max(cursor,end)
    if not gaps:return
    enhanced=dialogue_copy(audio)
    for a,b,first,last in anime_regions(enhanced,offset,lo,hi,True):
        for start,end in gaps:
            # A sustained voice crossing an accepted cue is not a new turn.
            if a<start-.04*RATE or b>end+.04*RATE:continue
            left,right=max(start,a),min(end,b)
            if right-left<.16*RATE:continue
            if voiced_seconds(offset+left/RATE,offset+right/RATE,enhanced,offset,.50)<.128:continue
            # Include soft consonants before a late onset. Leave neighbouring
            # replies, including other newly detected ones, out of the clip.
            clip=enhanced[max(first,start,left-round(.36*RATE)):min(last,end,right+round(.24*RATE))]
            x=max(lo,round(offset+left/RATE,3))
            y=min(hi,round(offset+right/RATE,3))
            if x<y:yield clip,x,y
            break

def speech_gaps(audio,offset,lo,hi,rows):
    """Find VAD-positive intervals not covered by timed dialogue."""
    if len(audio)<RATE*.18 or abs(audio).max()<=.0005:
        return []
    gaps=[]
    cursor=lo
    for start,end,_ in rows:
        if start-cursor>=.096:gaps.append((cursor,start))
        cursor=max(cursor,end)
    if hi-cursor>=.096:gaps.append((cursor,hi))
    if not gaps:return []
    import onnxruntime
    onnxruntime.disable_telemetry_events()
    from faster_whisper.vad import VadOptions,get_speech_timestamps
    # Clip padding to the uncovered area. A padded edge alone is not
    # sufficient evidence to transcribe a gap again.
    regions=get_speech_timestamps(audio,VadOptions(**{**SILERO_RETRY,'speech_pad_ms':0}))
    pad=SILERO_RETRY['speech_pad_ms']/1000
    hits=[]
    for region in regions:
        for left,right in gaps:
            start=offset+region['start']/RATE
            end=offset+region['end']/RATE
            # A discrete 3-frame response can fit between two fast turns.
            # For continuous speech still trim alignment spill on each side.
            if start<left or end>right:
                if right-left<.24:continue
                if left>lo:left+=.04
                if right<hi:right-=.04
                start,end=max(left,start),min(right,end)
            if end-start>=.096-1e-6:
                a=max(0,round((max(left,start-pad)-offset)*RATE))
                b=min(len(audio),round((min(right,end+pad)-offset)*RATE))
                if b>a:hits.append((a,b))
    # Join overlapping padding, but do not discard shorter replies.
    merged=[]
    for a,b in sorted(hits):
        if merged and a<=merged[-1][1]:
            merged[-1]=(merged[-1][0],max(b,merged[-1][1]))
        else:merged.append((a,b))
    return merged

def retry_windows(gaps):
    """Share one Whisper encode across nearby short misses, in sample time."""
    batch=[]
    for a,b in gaps:
        # Keep full utterances independent and avoid decoding long stretches
        # of already recognised dialogue merely to recover a brief reply.
        if batch and (b-a>2*RATE or a-batch[-1][1]>4*RATE or b-batch[0][0]>12*RATE):
            yield batch
            batch=[]
        if b-a>2*RATE:
            yield [(a,b)]
        else:
            batch.append((a,b))
    if batch:yield batch

def retry_rows(segments,window,audio,offset,lo,hi,lang):
    """Assign each word to its own gap, never to the intervening context."""
    left,right=window[0][0],window[-1][1]
    origin=offset+left/RATE
    for a,b in window:
        short=(b-a)<RATE*.52
        confident=[s for s in segments if s.no_speech_prob<=(.42 if short else .60)
                   and s.avg_logprob>=(-.78 if short else -1.0)
                   and getattr(s,'compression_ratio',0)<2.4
                   # Without word timestamps an entire segment from another
                   # speaker must not be squeezed into a short gap.
                   and (len(window)==1 or s.words or
                        (s.start>=(a-left)/RATE-.04 and s.end<=(b-left)/RATE+.04))]
        # phrases clips by word midpoint before grouping, so two replies
        # never become a single cue across an already covered interval.
        start,end=max(lo,offset+a/RATE),min(hi,offset+b/RATE)
        for row in phrases(confident,origin,start,end,audio[left:right],lang):
            if shorten_loop(row[2])==row[2]:yield row

def retry_fragment(row,items,audio,offset):
    """Reject a re-aligned prefix or suffix from a covered neighbouring cue.

    Check only partial matches packed against its edge. A separate spoken
    repetition with its own voice evidence remains a distinct timed answer.
    """
    a,b,text=row
    key=canonical(text)
    if not key or b-a>.45:return False
    for start,end,other in items:
        if not (0<=start-b<=.085 or 0<=a-end<=.085):continue
        adjacent=canonical(other)
        if len(key)>=len(adjacent):continue
        if ((0<=start-b<=.085 and adjacent.startswith(key)) or
                (0<=a-end<=.085 and adjacent.endswith(key))):
            return voiced_seconds(a,b,audio,offset,SILERO_RETRY['threshold'])<.096
    return False

def schedule(seconds,count,full,ahead=AHEAD):
    current=min(count-1,max(0,int(seconds//SPAN)))
    yield from range(current,count if full else min(count,current+ahead+1))
    if full:yield from range(current)

def landing(t,count,boundaries):
    n=min(count-1,max(0,int(t//SPAN)))
    if n in boundaries:
        lo,hi=boundaries[n]
        if t<lo and n>0:return n-1
        if t>=hi and n+1<count:return n+1
    return n

def choose_slot(state,count,cache,ahead=AHEAD):
    # A quiet cut can fall just after a nominal boundary. A seek to that gap
    # needs the preceding chunk, even if lookahead is already cached.
    t=state[0]
    current=min(count-1,max(0,int(t//SPAN)))
    if current>0 and current in cache and t<cache[current]['limits'][0] and current-1 not in cache:
        return current-1
    return next((n for n in schedule(t,count,state[1],ahead) if n not in cache),None)

def playback(clock,fallback):
    try:
        t,full,duration,epoch,*extra=clock.read_text(encoding='ascii').split()
        # The host distinguishes its own buffer pause from a user pause.
        # Older hosts send only five fields and have no explicit draft goal.
        goal=int(extra[1]) if len(extra)>1 and extra[1] in ('30','60','120') else 0
        return (max(0,float(t)),full=='1',float(duration),int(epoch)),bool(extra and extra[0]=='1'),goal
    except (OSError,ValueError):return fallback,False,0

def position(clock,fallback):
    return playback(clock,fallback)[0]

def focus_dialogue(mix,channels):
    """Recover a clearer voice locally, retaining the timed mix for other turns."""
    import numpy as np
    if not len(channels) or len(mix)<4096:return mix
    size=len(mix)//512
    def powers(x):
        return x[:size*512].reshape(-1,512).var(axis=1)
    base=powers(mix)
    original=mix
    # Rank channels by the local background floor, relative to their peaks.
    # Don't prefer a silent channel over audible dialogue, or erase an
    # off-centre speaker by using the centre channel for an entire scene.
    selected=[]
    for signal in channels:
        power=powers(signal)
        if power.max()<1.e-7:continue
        # Avoid another VAD pass on dual-mono and similar, clean channels.
        cancellation=(base<.01*power)&(power>1.e-6)
        if not ((base>16*power).sum()>=4 or cancellation.sum()>=4):continue
        voice=level_dialogue(signal)
        for a,b,_,_ in anime_regions(voice,0,0,len(mix)/RATE,True):
            start=a//512
            end=min(size,(b+511)//512)
            if end-start<5:continue
            lo=max(0,start-16);hi=min(size,end+16)
            def contrast(p):
                floor=np.quantile(p[lo:hi],.20)
                return np.quantile(p[start:end],.8)/max(floor,1e-8)
            score=contrast(power)
            cancelled=2*cancellation[start:end].sum()>=end-start
            if not cancelled and (score<16 or score<5*contrast(base)):continue
            if voiced_seconds(a/RATE,b/RATE,voice,0,.60)<.128:continue
            selected.append((score,a,b,signal))
    if not selected:return mix
    # Avoid replacing another speaker. Retain the normal mix around every
    # existing turn, including its consonants, even on a dual-language track.
    occupied=[(max(0,x-2560),min(len(mix),y+2560))
              for x,y,_,_ in anime_regions(level_dialogue(mix),0,0,len(mix)/RATE,False)]
    # Deduplicate voice cores before adding padding. In a quick exchange
    # the padding of one speaker can otherwise hide the second speaker.
    accepted=[]
    for _,a,b,signal in sorted(selected,key=lambda item:-item[0]):
        if any(a<y and b>x for x,y in occupied):continue
        if any(a<y and b>x for x,y,_ in accepted):continue
        accepted.append((a,b,signal))
    for a,b,signal in accepted:
        # Leave existing neighbours intact. Use a little room tone from
        # the same channel so Silero does not hear an abrupt noise change.
        left=max(0,a-5120);right=min(len(mix),b+5120)
        for x,y in occupied:
            if y<=a:left=max(left,y)
            if x>=b:right=min(right,x)
        for x,y,_ in accepted:
            if y<=a:left=max(left,(a+y)//2)
            if x>=b:right=min(right,(b+x)//2)
        if mix is original:mix=mix.copy()
        fade=min(512,(right-left)//2)
        ramp=np.linspace(0,1,fade,dtype='f')
        for sl,w in ((slice(left,left+fade),ramp),(slice(right-fade,right),ramp[::-1])):
            mix[sl]=mix[sl]*(1-w)+signal[sl]*w
        mix[left+fade:right-fade]=signal[left+fade:right-fade]
    return mix

def dialogue_channels(media,track):
    """Keep the original decoder for mono and unknown multichannel layouts."""
    streams=getattr(getattr(media,'streams',None),'audio',None)
    layout=getattr(streams[track],'layout',None) if streams else None
    if layout is not None:
        names=[channel.name for channel in layout.channels]
        if len(names)==2 and names in (['FL','FR'],['NONE','NONE']):
            return 'stereo',(0,1)
        if len(names)>2 and 'FC' in names and 'FL' in names and 'FR' in names:
            return layout.name,(names.index('FC'),)
    return None

def read_slot(media, track, slot, total, *, focus=None):
    """Decode only the requested interval with speech context on both sides."""
    import av
    import numpy as np
    audio = media.streams.audio[track]
    origin = (media.start_time or 0) / av.time_base
    lo, hi = slot * SPAN, min(total, (slot+1)*SPAN)
    if total-hi < 2.0:
        hi = total
    start, stop = max(0, lo - 4), min(total, hi + 7)
    result = np.zeros(round((stop-start)*RATE), dtype=np.float32)
    seek = origin + max(0, start - 0.25)
    try:
        media.seek(int(seek*av.time_base), backward=True)
    except av.FFmpegError:
        media.seek(int(seek/float(audio.time_base)), stream=audio, backward=True)
    converter = av.AudioResampler(format='flt', layout='mono', rate=RATE)
    # Both resamplers see the same input frames, including the delayed
    # output at EOF. A missing channel layout cannot disable the mono path.
    side=None
    if focus:
        try:
            # Packed samples avoid the PyAV 16 planar 7.1 conversion crash.
            side=av.AudioResampler(format='flt',layout=focus[0],rate=RATE)
            channels=np.zeros((len(focus[1]),len(result)),dtype='f')
        except (ValueError,av.FFmpegError):side=None
    def place(frames,dest,cursor,indices=None):
        for frame in frames:
            if frame.pts is not None:
                cursor=round((frame.time-origin-start)*RATE)
            if cursor>=len(result):break
            a,b=max(0,cursor),min(len(result),cursor+frame.samples)
            if b>a:
                data=frame.to_ndarray()
                if indices is None:dest[a:b]=data.reshape(-1)[a-cursor:b-cursor]
                else:
                    data=data.reshape(-1,len(frame.layout.channels)).T
                    for row,index in zip(dest,indices):
                        row[a:b]=data[index,a-cursor:b-cursor]
            cursor+=frame.samples
        return cursor
    cursor=other=round((seek-origin-start)*RATE)
    from itertools import chain
    for frame in chain(media.decode(audio),(None,)):
        cursor=place(converter.resample(frame),result,cursor)
        if side is not None:
            try:other=place(side.resample(frame),channels,other,focus[1])
            except (ValueError,IndexError,av.FFmpegError):side=None
        if cursor>=len(result) and (side is None or other>=len(result)):break
    def boundary(t):
        # Search the same absolute sample window from either adjacent slot.
        if t == 0 or t == total:
            return t
        center = round((t-start)*RATE)
        rms = np.square(result[center-RATE:center+RATE].reshape(20,-1)).mean(axis=1)
        # Prefer the nearest quiet 100 ms interval. Break ties deterministically.
        quiet = np.flatnonzero(rms <= max(.000002, float(rms.min())*1.4))
        best = min(quiet, key=lambda x:abs(int(x)-9.5))
        return round(t+(int(best)-9.5)*.1,3)
    # Slot ownership must be identical on each side of a cut even if
    # the two independently enhanced windows have different noise floors.
    lo,hi=boundary(lo),boundary(hi)
    if focus:return result,start,lo,hi,channels if side is not None else ()
    return result,start,lo,hi


def seek_split(audio,offset,lo,hi,seek):
    """Find a 240 ms pause 1.5–4 s before a deep seek. Never split a word."""
    if not lo+5<=seek<hi:return None
    import numpy as np
    for i in range(26):
        t=round(seek-1.5-.1*i,3)
        if t<lo+1:break
        center=round((t-offset)*RATE)
        pad=round(.12*RATE)
        if pad<=center<=len(audio)-pad and abs(audio[center-pad:center+pad]).max()<.0005:
            return t
    return None


def _voice_profile(samples):
    """Estimate pitch and relative harmonic energy on stable voiced frames."""
    import numpy as np
    size=640
    if len(samples)<size+320:return None
    frames=np.lib.stride_tricks.sliding_window_view(samples,size)[::160]
    frames=frames-frames.mean(axis=1,keepdims=True)
    energy=np.einsum('ij,ij->i',frames,frames)
    frames=frames[energy>max(.0006,float(energy.max())*.08)]
    if len(frames)<3:return None
    # 1024 samples cover the 40 ms window plus the longest pitch lag.
    power=abs(np.fft.rfft(frames,n=1024))**2
    corr=np.fft.irfft(power,axis=1)
    peaks=48+np.argmax(corr[:,48:216],axis=1)
    idx=np.arange(len(peaks))
    best=corr[idx,peaks]
    # Reject weak periodicity (e.g. competing voices) and slopes clipped
    # at the pitch search limits (e.g. low rumble).
    useful=(best>.62*corr[:,0]) & (best>corr[idx,peaks-1]) & (best>corr[idx,peaks+1])
    if useful.sum()<max(3,len(peaks)*.5):return None
    freqs=RATE/peaks[useful]
    median=float(np.median(freqs))
    stable=abs(freqs-median)<.14*median
    if stable.mean()<.75:return None
    # Follow the pitch when pooling harmonics. Gain or a pitch shift alone
    # should leave this shape nearly unchanged. Keep the within-word spread
    # so changing vowels require stronger evidence at the boundary.
    edges=np.rint(1024*median/RATE*np.array([1.5,2.5,4.5,8.5])).astype(int)
    bands=np.add.reduceat(power[useful][stable],np.r_[0,edges],axis=1)
    shape=np.sqrt(bands/bands.sum(axis=1,keepdims=True))
    center=np.median(shape,axis=0)
    spread=np.median(np.linalg.norm(shape-center,axis=1))
    return median,center,spread,len(shape)

def stable_pitch(samples):
    """Median fundamental frequency in clear, stable voiced frames only."""
    profile=_voice_profile(samples)
    return profile[0] if profile else None

def _pause_frames(left,right):
    """Count quiet 10 ms frames extending out from the word boundary."""
    import numpy as np
    n=RATE//100
    def levels(x):
        return np.square(x[:len(x)//n*n].reshape(-1,n)).mean(axis=1)
    before,after=levels(left[::-1]),levels(right)
    # Compare against the quieter side, so a soft reply following a shout
    # does not itself count as a pause.
    limit=.02*min(before.max(),after.max())
    def quiet(level):
        active=np.flatnonzero(level>limit)
        return int(active[0]) if len(active) else len(level)
    return quiet(before)+quiet(after)

def voice_change(audio,offset,start,end,a,b):
    """Local turn boundary only. No speaker identity or cross-cue history."""
    if audio is None or not 0<=a-end<.60:return False
    i,j=round((end-offset)*RATE),round((a-offset)*RATE)
    lo=max(0,round((start-offset)*RATE),i-round(.32*RATE))
    hi=min(len(audio),round((b-offset)*RATE),j+round(.32*RATE))
    if min(i-lo,hi-j)<round(.14*RATE):return False
    # Whisper can assign the silence to either word, or leave an apparent
    # timestamp gap over continuous speech. Check the waveform before FFT.
    mid=(i+j)//2
    pause=_pause_frames(audio[lo:mid],audio[mid:hi])*.01
    if not .06<=pause<.60 or pause<.5*(a-end):return False
    left=_voice_profile(audio[lo:i])
    if not left:return False
    right=_voice_profile(audio[j:hi])
    if not right:return False
    pitch1,shape1,spread1,count1=left
    pitch2,shape2,spread2,count2=right
    # Require at least seven stable frames on each side to reject brief accents.
    if min(count1,count2)<7:return False
    ratio=max(pitch1,pitch2)/min(pitch1,pitch2)
    # A sustained near-octave jump after a real pause remains strong on
    # its own. Smaller jumps need an independent change in timbre.
    if pause>=.10 and ratio>=1.82:return True
    if ratio<1.35:return False
    import numpy as np
    distance=np.linalg.norm(shape1-shape2)
    return bool(distance>(.50 if pause>=.10 else .62)+max(spread1,spread2))

# Adapted for Kumo's word-timestamp stream from WhisperJAV (MIT)
# https://github.com/meizhong986/WhisperJAV/tree/18d29a5c5a0bd01391ac41a3aaa1e48c47f9798c
# config/components/vad/faster_whisper_vad.py and modules/{japanese_postprocessor,
# assembly_text_cleaner,subtitle_pipeline/cleaners/nonlinguistic_utterance_filter}.py
# MIT License
#
# Copyright (c) 2023 meizhong986
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

JA_COMPOUND_PARTICLE_SEQUENCES=('ですよね', 'ますよね', 'でしたよね', 'ましたよね', 'ですよな', 'ますよな', 'ですよ', 'ますよ', 'ですね', 'ますね', 'ですな', 'ますな', 'だよね', 'だよな', 'だよ', 'だね', 'だな', 'よね', 'よな', 'わね', 'わよ', 'のよ', 'のね', 'のな', 'かな', 'っけ')
JA_MERGEABLE_ISOLATED_PARTICLES=('よ', 'ね', 'な', 'わ', 'の', 'さ', 'ぞ', 'ぜ', 'よね', 'よな', 'わね', 'わよ', 'のよ', 'のね')
JA_DEFINITE_ENDINGS=('です', 'ます', 'でした', 'ました', 'ません', 'ましょう', 'でしょう', 'ください', 'ございます')
JA_STRONG_PARTICLES=('よ', 'ぞ', 'ぜ', 'わよ', 'のよ', 'ぜよ')
JA_SOFT_PARTICLES=('ね', 'な', 'わ', 'の', 'かな', 'っけ', 'さ')

_HIRAGANA = r"぀-ゟ"
_KATAKANA = r"゠-ヿ"
_KANJI = r"一-鿿"
_CJK_EXT = r"㐀-䶿豈-﫿"

_JP_RE = re.compile(f"[{_HIRAGANA}{_KATAKANA}]")
_CJK_RE = re.compile(f"[{_KANJI}{_CJK_EXT}]")


# ── Sound-kana alphabet ────────────────────────────────────────────────
#
# Characters that sound-effect / vocalization lines are composed of.
# After confirming NO linguistic evidence, every kana in the line must
# belong to this set for the line to be classified as non-linguistic.

SOUND_KANA: set = set(
    # Vowels & small vowels (moaning / breathing core)
    "あぁいぃうぅえぇおぉ"
    "アァイィウゥエェオォ"
    # Nasal / geminate / prolongation
    "んンっッーゝゞ"
    # Breathing (はぁ, ふぅ, ひぃ)
    "はひふへほ"
    "ハヒフヘホ"
    # Kissing / sucking (ちゅ, ぢゅ, つ)
    "ちぢつづ"
    "チヂツヅ"
    # Slurping / sighing (ずず, すぅ)
    "すず"
    "スズ"
    # Swallowing (ごくっ, くちゅ)
    "くぐこご"
    "クグコゴ"
    # Licking (ぺろ, れろ, べろ)
    "ぺべれめ"
    "ペベレメ"
    # Popping / puffing (ちゅぱ, ぷはぁ)
    "ぷぱぶば"
    "プパブバ"
    # Nasal closure (んむ, んぬ)
    "むぬ"
    "ムヌ"
    # Rolling / liquid (ちゅる, れろ)
    "ろる"
    "ロル"
    # Voiced fricative (じゅる)
    "じ"
    "ジ"
    # Small ya/yu/yo (ちゅ, じゃ)
    "ゃゅょ"
    "ャュョ"
)


# ── Punctuation (stripped before the sound-kana check) ──────────────────

PUNCTUATION_CHARS: set = set(
    " \t　"
    "、。，．,.!?！？"
    "…‥・~〜"
    "「」『』【】()（）<>〈〉《》"
    "\"'“”‘’«»"
    "─—–-"
    ":;：；"
    "♪♡♥★☆●○◎"
    "*＊"
)


# ── Language evidence patterns ──────────────────────────────────────────

_MULTI_CHAR_PARTICLES = [
    "から", "まで", "より", "ほど", "くらい", "ぐらい",
    "だけ", "しか", "ばかり", "なんて", "なんか", "って",
    "では", "には", "とは", "とも", "への", "での",
]

_SINGLE_CHAR_PARTICLES = list("をがでとものにへ")

_VERB_ENDINGS = [
    "ます", "ません", "ました", "ましょう",
    "です", "でした", "でしょう",
    "ない", "なかった", "なくて",
    "たい", "たくない", "たがる",
    "ちゃう", "じゃう", "てしまう", "でしまう",
    "てる", "でる", "ている", "でいる",
    "ちゃった", "じゃった",
    "なきゃ", "なくちゃ", "なければ",
    "られる", "させる", "される",
    "だろう", "だった",
    "ている", "ておく", "てあげる", "てくれる", "てもらう",
]

_QUESTION_MARKERS = [
    "の？", "のか", "ですか", "ますか", "ましたか",
    "だっけ", "っけ", "かな", "かしら",
]

_COMMON_WORDS = [
    "お願い", "すみません", "ごめん", "ありがとう", "どうぞ",
    "はい", "いいえ", "こんにちは", "こんばんは", "おはよう",
    "あれ", "これ", "それ", "どれ",
    "ここ", "そこ", "あそこ", "どこ",
    "こう", "そう", "ああ", "どう",
    "なん", "なに", "だれ", "いつ", "なぜ", "どうして",
    "私", "わたし", "あたし", "あなた", "おまえ", "お前",
    "君", "きみ", "彼", "彼女", "みんな", "皆",
    "僕", "ぼく", "俺", "おれ", "あいつ", "こいつ",
    "先生", "せんせい", "先輩", "せんぱい",
    "お兄", "お姉", "おにい", "おねえ",
    "いい", "よい", "悪い", "わるい",
    "やばい", "すごい", "凄い",
    "可愛い", "かわいい", "綺麗", "きれい",
    "美しい", "うつくしい", "素晴らしい",
    "ひどい", "おかしい", "嬉しい", "うれしい",
    "痛い", "いたい", "熱い", "あつい",
    "冷たい", "つめたい", "温かい", "あたたかい",
    "気持ちいい", "きもちいい",
    "大きい", "おおきい", "小さい", "ちいさい",
    "欲しい", "ほしい", "怖い", "こわい",
    "好き", "嫌い", "きらい", "大丈夫",
    "ずるい", "ふるい", "ぬるい", "えぐい",
    # False-positive guards: all-SOUND_KANA verbs (dictionary form)
    "ふる", "ぬる", "ぬぐ", "つぐ", "ふく", "つく", "むく",
    "くぐる", "ふれる", "つれる", "くれる", "ぐれる",
    "ふるえる", "ふくれる", "くずれる", "つぶれる",
    "うごめく", "くずす", "ふくむ", "ふるう", "つぶす",
    # False-positive guards: all-SOUND_KANA nouns
    "ちち", "うち", "おく", "こえ", "ふじ", "おふろ", "ふくろ",
    "ちず", "こぶ", "こめ", "おこめ", "くず", "ふち", "つち",
    "いぬ", "ちえ", "ぬい", "えこ", "すじ", "うず",
    "こじ", "ふぐ", "めす", "つえ", "ふるえ",
    # False-positive guards: all-SOUND_KANA adverbs
    "すぐ", "ぐっ", "じっ",
    # False-positive guards: all-SOUND_KANA mimetics used in dialogue
    "めちゃめちゃ", "ごちゃごちゃ", "ぐちゃぐちゃ", "ごろごろ", "ぐるぐる",
    "ぶつぶつ", "ぷちぷち", "じめじめ", "ぬめぬめ",
    "ぷるぷる", "ぶるぶる",
    "おちんちん", "ちんちん", "おまんこ", "まんこ",
    "おっぱい", "乳首", "クリトリス",
    "精液", "中", "奥", "膣",
    "行く", "いく", "来る", "くる", "帰る", "かえる",
    "見る", "みる", "聞く", "きく", "言う", "いう",
    "思う", "おもう", "知る", "しる", "分かる", "わかる",
    "できる", "ある", "いる",
    "入れる", "いれる", "出す", "だす",
    "舐める", "なめる", "吸う", "すう",
    "触る", "さわる", "動く", "うごく",
    "やる", "する", "なる",
    "止める", "やめる", "やめて",
    "見て", "来て", "して", "出して", "入れて",
    "待って", "まって",
    "もっと", "ちょっと", "すごく", "とても",
    "まだ", "もう", "ずっと", "やっぱり",
    "そして", "でも", "けど", "だから",
    "本当", "ほんとう", "ほんと",
    "ダメ", "だめ", "駄目",
    "嫌", "イヤ",
    "うそ", "嘘",
    "バカ", "ばか", "馬鹿",
    "変態", "へんたい",
    "何", "なに",
]

_DIALOGUE_INTERJECTIONS = [
    "えっ", "あっ", "おっ", "わっ", "やっ",
    "おい", "ねえ", "ちょっと", "まあ",
    "さあ", "うん", "ううん", "いや", "へえ",
    "よし", "よっし", "やった", "しまった",
    "なるほど",
]

_ALL_EVIDENCE = (
    _MULTI_CHAR_PARTICLES + _VERB_ENDINGS + _QUESTION_MARKERS
    + _COMMON_WORDS + _DIALOGUE_INTERJECTIONS
)
_EVIDENCE_RE = re.compile(
    "|".join(re.escape(w) for w in sorted(set(_ALL_EVIDENCE), key=len, reverse=True))
)

_SINGLE_PARTICLE_RE = re.compile(
    "[" + "".join(_SINGLE_CHAR_PARTICLES) + "]"
)

_SENTENCE_END_PARTICLE_RE = re.compile(r"[よねさわ](?=$|[、。！？…\s])")


# ── Helper functions ────────────────────────────────────────────────────

def _contains_japanese(text: str) -> bool:
    return bool(_JP_RE.search(text))


def _contains_kanji(text: str) -> bool:
    return bool(_CJK_RE.search(text))


def _has_ha_particle(text: str) -> bool:
    """Return True if は appears as a grammatical particle, not breathing."""
    ha_sound_followers = set("ぁあぃいぅうぇえぉおーっはひふへほ")
    for m in re.finditer("は", text):
        pos = m.end()
        if pos >= len(text):
            if pos >= 2:
                prev = text[pos - 2]
                if prev not in SOUND_KANA and prev not in PUNCTUATION_CHARS:
                    return True
            continue
        next_ch = text[pos]
        if next_ch in ha_sound_followers or next_ch in PUNCTUATION_CHARS:
            continue
        return True
    return False


def _has_evidence_of_language(text: str) -> bool:
    """Return True if the text shows any sign of real dialogue."""
    if _contains_kanji(text):
        return True
    if _EVIDENCE_RE.search(text):
        return True
    if _has_ha_particle(text):
        return True
    if _SINGLE_PARTICLE_RE.search(text):
        return True
    if re.search(r"[?？]", text):
        return True
    if _SENTENCE_END_PARTICLE_RE.search(text):
        return True
    kata_chars = [c for c in text if "ァ" <= c <= "ヶ"]
    if len(set(kata_chars)) >= 2:
        return True
    return False


def _is_japanese_sound_line(text: str) -> bool:
    """Return True if the line is purely sound-effect kana."""
    if not _contains_japanese(text):
        return False
    if _has_evidence_of_language(text):
        return False
    for ch in text:
        if ch in PUNCTUATION_CHARS:
            continue
        if ch in SOUND_KANA:
            continue
        return False
    return True


def fix_pattern_repeats(text: str, thresh: int = 10, max_len: int = 20) -> str:
    """
    Recursive pattern repetition collapse (language-agnostic).

    Scans for any substring of length 1..max_len that repeats >= thresh times
    consecutively, collapses to a single occurrence, then recursively processes
    the remainder.

    Ported from Qwen3-ASR Toolkit's algorithmic sanitizer.

    Args:
        text: Input text to clean.
        thresh: Minimum consecutive repetitions to trigger collapse.
        max_len: Maximum pattern length to scan (characters).

    Returns:
        Cleaned text with excessive repetitions collapsed.
    """
    if not text:
        return text

    result_parts: list = []
    pos = 0
    length = len(text)

    while pos < length:
        best_pattern_len = 0
        best_repeat_count = 0

        # Scan for longest pattern with most repeats at current position
        for plen in range(1, min(max_len, length - pos) + 1):
            pattern = text[pos:pos + plen]
            count = 1
            check_pos = pos + plen
            while check_pos + plen <= length and text[check_pos:check_pos + plen] == pattern:
                count += 1
                check_pos += plen

            if count >= thresh and count > best_repeat_count:
                best_pattern_len = plen
                best_repeat_count = count

        if best_repeat_count >= thresh:
            # Collapse: keep single occurrence, skip the rest
            result_parts.append(text[pos:pos + best_pattern_len])
            pos += best_pattern_len * best_repeat_count
        else:
            result_parts.append(text[pos])
            pos += 1

    return "".join(result_parts)

# Kumo stream adapters. A short reply is a cue, even when it is too
# small for a file-based subtitle regrouping pass.
JA_REPLIES=frozenset(('うん','はい','いいえ','ううん','あ','え','ええ','ん','あっ','えっ','いや','そう','おやすみ','おやすみなさい',
                     'はーい','はぁい','はあい','おーい','いーえ','こっちー',
                     'こっち','こっちは','こっちこっち','じゃ','じゃあ','じゃぁ','いえ','いえいえ',
                     'すっごい','すっごく','すご','めっちゃ','めちゃくちゃ','いち','ろく','じゅう',
                     'こい','いこ','くれ','ここ','いい','もういい','いいよ','ちがう','ちょい'))
JA_MARKER=re.compile(r'(?:[(\[【♪]\s*(?:音楽|拍手|笑|BGM)\s*[)\]】♪]|字幕由Amara[.]org社区提供)',re.I)

def japanese_break(left,right,gap):
    if left.endswith(('。','？','！','…','．','.','?','!','」','』')):return True
    if gap>=.60:return True
    if gap<.30 and (right.startswith(('よ','ね','か','が','けど','ので','から','と','し、','のに','って','でしょう'))
                    or any(left.endswith(seq[:n]) and right.startswith(seq[n:])
                           for seq in JA_COMPOUND_PARTICLE_SEQUENCES for n in range(1,len(seq)))):
        return False
    return (left.endswith(JA_DEFINITE_ENDINGS)
            or (gap>=.25 and left.endswith(JA_STRONG_PARTICLES))
            or (gap>=.40 and left.endswith(JA_SOFT_PARTICLES))
            or (len(left)+len(right)>35 and gap>=.10))

def japanese_clean(text):
    text=' '.join(text.split())
    key=''.join(ch for ch in text if ch not in PUNCTUATION_CHARS)
    if not key or JA_MARKER.fullmatch(unicodedata.normalize('NFKC',text)):return ''
    if key in JA_REPLIES:return text
    if '〜' in text or '～' in text:
        elongated=text.replace('〜','ー').replace('～','ー')
        if ''.join(c for c in elongated if c not in PUNCTUATION_CHARS) in JA_REPLIES:return text
    if _is_japanese_sound_line(text):return ''
    text=shorten_loop(text)
    # Apply the assembly cleaner's phrase, sentence and character stages
    # within a cue. Never deduplicate separately timed answers or numbers.
    text=re.sub(r'([^\W\d_]{2,8}?)\1{2,}',r'\1\1',text)
    seen={};kept=[]
    for sentence in re.split(r'(?<=[。！？!?])',text):
        k=sentence.strip()
        if not k:continue
        seen[k]=seen.get(k,0)+1
        if seen[k]<=2:kept.append(sentence)
    text=''.join(kept)
    if not any(c.isdigit() for c in text):text=fix_pattern_repeats(text)
    text=re.sub(r'([^\W\d_])\1{2,}',r'\1\1',text)
    return re.sub(r'([〜ー])\1{2,}',r'\1\1',text).strip()

def voiced_seconds(a,b,audio,offset,threshold,minimum=0):
    # Re-score suspect cues only, excluding adjacent speech and VAD padding.
    import numpy as np
    lo=max(0,round((a-offset)*RATE))
    hi=min(len(audio),round((b-offset)*RATE))
    if hi<=lo or hi-lo<minimum*RATE or abs(audio[lo:hi]).max()<=.0005:return 0.
    from faster_whisper.vad import get_vad_model
    context=max(0,lo-16*512)
    clip=audio[context:hi]
    frames=get_vad_model()(np.pad(clip,(0,(-len(clip))%512)).astype('float32',copy=False))
    active=frames[(lo-context)//512:]
    return np.count_nonzero(active>=threshold)*.032

def outro_supported(line,a,b,audio,offset):
    minimum=.65 if len(canonical(line))<10 else 1.0
    if b-a<minimum:return False
    if audio is None:return True
    return voiced_seconds(a,b,audio,offset,.55,minimum)>=max(.45*minimum,.40*(b-a))

def same_outro(line,reheard):
    if isinstance(reheard,bool):return reheard
    if not reheard or not is_outro(reheard):return False
    kinds=outro_kinds(line)
    return kinds==outro_kinds(reheard) if kinds else canonical(line)==canonical(reheard)

def pure_loop(line):
    # Match complete loops only. Preserve short answers, numbers and any
    # unique words on either side, even if no second decode succeeded.
    count=repetition_count(line)
    return count>=4 and (count>=7 or len(canonical(line))>count)

def speech_evidence(segments,audio,origin):
    """Silero rechecks only uncertain recognitions, never every word.

    Word alignments exclude neighbouring padded speech. Removing a phantom
    here allows the regular gap pass to recover the actual dialogue.
    """
    for seg in segments:
        no_speech=getattr(seg,'no_speech_prob',None)
        logp=getattr(seg,'avg_logprob',None)
        if (no_speech is not None and logp is not None and no_speech>.58 and logp<-.82
                and len(canonical(seg.text))>=5 and audio is not None):
            words=getattr(seg,'words',None)
            a=origin+(words[0].start if words else seg.start)
            b=origin+(words[-1].end if words else seg.end)
            if b-a>=.34 and voiced_seconds(a,b,audio,origin,SILERO_RETRY['threshold'])<.096:
                continue
        yield seg

def _outro_tail(text):
    # Keep the real dialogue when a single ASR segment ends with a
    # standalone sign-off. Quoted or embedded mentions are not sign-offs.
    for sep in re.finditer(r'[。！？!?]\s*',text):
        head,tail=text[:sep.end()].strip(),text[sep.end():].strip()
        if (tail and is_outro(tail) and canonical(head) and not is_outro(head)
                and not re.search('[「『“]|(?:画面|字幕|台詞|セリフ|書いて|書かれ)',head)):
            return head,tail

def filter_outros(rows,audio,offset,confirm=None):
    # Consider split formulas across up to three adjacent word groups.
    # Never combine timestamps or remove an unrelated neighbouring cue.
    kept=[]
    i=0
    while i<len(rows):
        a,b,text=rows[i]
        suffix=_outro_tail(text) if confirm is not None else None
        if suffix:
            head,tail=suffix
            heard=confirm(a,b) if outro_supported(tail,a,b,audio,offset) else ''
            heard_tail=_outro_tail(heard) if isinstance(heard,str) else None
            if not same_outro(tail,heard_tail[1] if heard_tail else heard):
                text=head
            kept.append([a,b,text])
            i+=1
            continue
        if (audio is not None and pure_loop(text) and
            voiced_seconds(a,b,audio,offset,SILERO_RETRY['threshold'])<SILERO_RETRY['min_speech_duration_ms']/1000):
            i+=1
            continue
        # A six-mora farewell in a 180 ms gap is a common decoder
        # insertion. Keep ordinary short replies and natural farewells.
        if b-a<.36 and canonical(text) in ('それではまた','それではまた次回','またお会いしましょう'):
            i+=1
            continue
        j=i
        while not is_outro(text) and j+1<min(i+3,len(rows)):
            x,y,part=rows[j+1]
            if x-b>.22 or y-a>6:break
            text+=part
            b=y
            j+=1
        if is_outro(text):
            if outro_supported(text,a,b,audio,offset) and (confirm is None or same_outro(text,confirm(a,b))):
                kept.extend(rows[i:j+1])
            i=j+1
        else:
            kept.append(rows[i])
            i+=1
    return kept

def merge_anime_retries(primary,extra):
    if not extra:return primary
    # A split sign-off can surface only when separate retries are joined.
    # Reject its new fragments without deleting any confirmed first pass.
    combined=sorted(primary+extra,key=lambda r:r[0])
    allowed={tuple(row) for row in filter_outros(combined,None,0,lambda a,b:False)}
    confirmed={tuple(row) for row in primary}
    return [row for row in combined if tuple(row) in allowed or tuple(row) in confirmed]

def clean_rows(rows,lang,audio,offset,*,filtered=False):
    if not filtered:rows=filter_outros(rows,audio,offset)
    kept=[]
    for a,b,raw in rows:
        line=japanese_clean(raw) if lang=='ja' else shorten_loop(raw)
        if not line:continue
        if lang!='ja':
            kept.append([a,b,line])
            continue
        if kept and line.rstrip('。！？?!') in JA_MERGEABLE_ISOLATED_PARTICLES:
            x,y,prev=kept[-1]
            if (0<=a-y<.30 and b-x<=6 and not prev.endswith(('。','！','？','!','?','」','』'))
                and not voice_change(audio,offset,x,y,a,b)):
                kept[-1]=[x,b,prev+line]
                continue
        kept.append([a,b,line])
    return kept


def audible_start(audio,offset,prev,a,b):
    # Correct a leading word which starts deep in a silent gap.
    if audio is None or a-prev<.24 or b-a<.28:return a
    import numpy as np
    n=RATE//50
    left=max(0,round((a-offset)*RATE));right=min(len(audio),round((b-offset)*RATE))
    bins=(right-left)//n
    if bins<12:return a
    power=np.square(audio[left:left+n*bins].reshape(bins,n)).mean(axis=1)
    peak=power.max()
    if peak<1e-6:return a
    hot=np.flatnonzero(power>min(2e-6,peak*.01))
    if not len(hot) or hot[0]<7:return a
    onset=round(a+int(hot[0])*.02-.06,3)
    return onset if onset-prev>=.60 and b-onset>.05 else a


def _turn_end(spans,index,hi):
    # A reply can begin with a very short token. Borrow only contiguous
    # audio for the voice check. Word ownership and cue times stay intact.
    start,end,text=spans[index]
    for x,y,part in spans[index+1:index+3]:
        if (end-start>=.20 or end<=start or text.rstrip().endswith(('。','？','！','?','!','.','、',','))
            or not 0<=x-end<=.02 or not x<y<=hi):break
        end,text=y,part
    return min(hi,end)

def phrases(segments, offset, lo, hi, audio=None,lang=None):
    # Only one interval owns a word heard in both chunks.
    previous = lo
    for s in segments:
        words = s.words or []
        spans = [(offset+w.start, offset+w.end, w.word) for w in words]
        if not spans:
            spans = [(offset+s.start,offset+s.end,s.text)]
        groups = []
        for index,(a,b,word) in enumerate(spans):
            if not lo <= (a+b)/2 < hi:
                continue
            split=not groups
            if groups:
                start,end,words_so_far=groups[-1]
                if lang=='ja' and a-end<.60 and b<=hi:a=audible_start(audio,offset,end,a,b)
                finished=words_so_far.rstrip()
                split=((japanese_break(finished,word.strip(),round(a-end,4)) if lang=='ja' else a-end>.48)
                       or b-start>6.0
                       or finished.endswith(('？','?','！','!','。'))
                       or (a-end>=.16 and word.strip().startswith(('はい','うん','いや','いいえ','そうです','えっ')))
                       or (audio is not None and voice_change(audio,offset,max(lo,start),end,a,
                                                               _turn_end(spans,index,hi)))
                       or (end-start>=.8 and finished.endswith(('。','！','？','.','?','!')))
                       or (end-start>=2.0 and finished.endswith((',', '，','、'))))
            if split:
                groups.append([a,b,word])
            else:
                groups[-1][1] = b
                groups[-1][2] += word
        for a,b,text in groups:
            a,b = max(previous,a), min(hi,b)
            if b-a >= .01 and text.strip():
                yield [round(float(a),3),round(float(b),3),text.strip()]
                previous = b


def low_memory():
    if 'KUMO_LOW_MEMORY' in os.environ:return os.environ['KUMO_LOW_MEMORY']=='1'
    if os.name!='nt':return False
    import ctypes
    info=(ctypes.c_uint64*8)()
    info[0]=ctypes.sizeof(info)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(info)):return False
    return info[1]<11*1024**3 or info[2]<5*1024**3

def allocation(fast,compact,cores=None):
    # These are pool capacities, not two simultaneous reservations. The
    # Windows scheduler updates affinity on each stage transition and clock
    # tick. Allow either stage to borrow the other stage's idle processors.
    if cores is None:cores=len(Performance.allowed())
    cores=max(1,cores)
    capacity=cores if fast else min(6,cores)
    return capacity,capacity,fast and not compact and cores>=6

def speech_workers(fast,compact,cores,remaining,gpu=False,free=0,mode='turbo'):
    # At most two running native requests. Never queue a film's worth of
    # features or replicate a large model independently in Python.
    if not fast or compact or remaining<2:return 1
    if gpu:
        required=(4096 if mode in ('turbo','anime') else 2304)*1024**2
        return 2 if cores>=4 and free>=required else 1
    return 2 if cores>=8 else 1

def load_models(folder,mode,cancel,asr_threads,mt_threads,speech_only=False,workers=1,mt='hy'):
    translation=dict(mt=mt) if mt!='hy' and not speech_only else {}
    check(folder,mode,speech_only,**translation)
    options=dict(workers=workers) if workers>1 else {}
    speech=load_speech(folder,mode,asr_threads,**options)
    return speech,None if speech_only else Translator(folder,mt_threads,cancel,**translation)

def load_speech(folder,mode,threads,device='cpu',compute='int8',workers=1):
    import onnxruntime
    onnxruntime.disable_telemetry_events()
    from faster_whisper import WhisperModel
    # CTranslate2 uses intra_threads per worker. Divide the pool capacity
    # across simultaneous requests. Affinity tracks the live playback budget.
    def create(width):
        return WhisperModel(str(folder/mode),device=device,compute_type=compute,
                            cpu_threads=max(1,threads//width),num_workers=width,
                            local_files_only=True)
    if workers>1:
        try:return create(workers)
        except (RuntimeError,OSError,MemoryError):pass
    return create(1)

def cuda_runtime(folder):
    import ctypes
    # Do not pass a process-wide SetDllDirectory override to llama.cpp.
    # Keep the ASR path available for cuDNN's delayed module loads only.
    libraries=ExitStack()
    libraries.enter_context(os.add_dll_directory(str(folder)))
    old_path=os.environ.get('PATH','')
    libraries.callback(os.environ.__setitem__,'PATH',old_path)
    os.environ['PATH']=str(folder)+os.pathsep+old_path
    try:
        # Load the validated runtime before importing the CTranslate2 wheel.
        ctypes.WinDLL(str(folder/'cublas64_12.dll'))
        ctypes.WinDLL(str(folder/'cudnn64_9.dll'))
        import ctranslate2
        if ctranslate2.get_cuda_device_count()<1:
            raise RuntimeError('没有可用的 NVIDIA CUDA 设备')
        types=ctranslate2.get_supported_compute_types('cuda')
        for compute in ('int8_float16','int8_float32'):
            if compute in types:return libraries,compute
        raise RuntimeError('显卡不支持所需的 CUDA 计算类型')
    except BaseException:
        libraries.close()
        raise

def vram_available(folder):
    import ctypes
    # Probe device 0 in this process before committing VRAM to two models.
    runtime=ctypes.WinDLL(str(folder/'cudart64_12.dll'))
    free,total=ctypes.c_size_t(),ctypes.c_size_t()
    if runtime.cudaMemGetInfo(ctypes.byref(free),ctypes.byref(total))!=0:return 0
    return free.value

def dual_ready(base,mode,free=None):
    try:
        # Q4 model, ASR weights, KV/scratch buffers and compositor headroom.
        if free is None:free=vram_available(gpu_directory(base))
        return free >= (8704 if mode in ('turbo','anime') else 7680)*1024**2
    except (OSError,AttributeError):return False

def should_use_cuda(base,device):
    return device in ('auto','gpu-asr','gpu-both') and sys.platform=='win32' and gpu_ready(base)

def srt(rows,field):
    return ''.join(f'{i}\n{timestamp(a)} --> {timestamp(b)}\n{line[field]}\n\n'
                   for i,line in enumerate(rows,1) for a,b in [line[:2]])

def valid_slot(rows,limits,lang,width):
    # Both the read-ahead index and the final SRT trust these timestamps.
    # JSON permits booleans, NaN and infinities that cannot be used as times.
    def valid_times(pair):
        return all(type(t) in (int,float) and math.isfinite(t) for t in pair) and 0<=pair[0]<pair[1]
    if not isinstance(limits,list) or len(limits)!=2 or not valid_times(limits):return False
    if not isinstance(rows,list):return False
    if (rows or lang is not None) and (not isinstance(lang,str) or not lang.strip()):return False
    previous=limits[0]-.001
    for row in rows:
        if not isinstance(row,list) or len(row)!=width or not valid_times(row[:2]):return False
        if row[0]<previous or row[1]>limits[1]+.001:return False
        if not all(isinstance(line,str) and line.strip() for line in row[2:]):return False
        if width==4 and RAW in row[3]:return False
        previous=row[0]
    return True

def valid_bounds(n,limits,total):
    lo,hi=limits
    end=(n+1)*SPAN
    if total-end<2:end=total
    return (abs(lo-n*SPAN)<=(.951 if n else .001) and
            abs(hi-end)<=(.951 if end!=total else .001))

def speech_record(path,total=None):
    try:
        data=json.loads(path.read_text('utf-8'))
        if not isinstance(data,list) or len(data)!=6 or data[5]!=RECALL:return None
        rows,before,after,lang,limits,_=data
        if not isinstance(before,str) or not isinstance(after,str):return None
        if not valid_slot(rows,limits,lang,3):return None
        if total and not valid_bounds(int(path.stem),limits,total):return None
        return data
    except (OSError,ValueError,OverflowError):return None

def chinese_display(src,text,lang,target,terms='',previous=''):
    """Conservative final terminology check shared by the overlay and export.

    Do not feed these changes back into either model or the ASR cache.
    A user glossary, an explicit relationship or a mixed title takes priority.
    """
    if lang!='ja' or target not in ('zh','zh-Hant') or RAW in text or terms.strip():
        return text
    traditional=target=='zh-Hant'
    if re.search(r'[？?]$',src) and not re.search(r'[「」『』“”]|なんて|って言',src+text):
        # Keep names and particles such as 啦 in quoted speech. Only an
        # actual past-tense question warrants a perfective before 吗.
        if re.search(r'(?:た|だ)(?:の|か)?[？?]$',src):
            text=re.sub(r'(?<=[上到好完来來去走懂对對着著住过過开開通下清行])啦(?=[吗嗎][？?]$)','了',text)
        if 'もう' in src and re.search('(?:就要|快要|已经|已經|马上要|馬上要)[一-鿿]{1,6}啦[吗嗎][？?]$',text):
            text=re.sub(r'啦(?=[吗嗎][？?]$)','了',text)
        if re.search(r'(?:だ|です|た)(?:よ)?ね[？?]$',src):
            text=re.sub(r'(?<=的吧)[吗嗎](?=[？?]$)','',text)
        # "Was I not supposed to ...?" asks after the fact. An explicit
        # prior belief or reproach in the Japanese must survive.
        if (re.fullmatch(r'[^、。！？，,?]{1,18}(?:ちゃ|じゃ|ては|では)いけなかった(?:の)?[？?]',src)
                and not re.search('元々|もともと|やっぱ|最初|本来|そもそも|当然|絶対|はず|だろ',src)):
            text=re.sub(r'^本[来來]就(不[该該][^，。！？,?他她你我您]{1,9}?)的吧[？?]$',r'是不是\1？',text)
    # Recover a relayed instruction only when the preceding question
    # asked for a message. The addressee is not a new named speaker.
    if (previous and re.search(r'(?:何か|何て|なんて|何と|なんと).{0,7}(?:言|いっ|話|伝)',previous)
            and re.search(r'[？?]$',previous)
            and re.search(r'自分で.{1,13}[てで]って(?:さ|よ)?[。.!！]?$',src)
            and not re.search(r'持ってって|連れてって|やめ|って言って|[「」]',src)
            and re.fullmatch(r'[^，。！？“”：:他她我你您说說叫让讓请請]{0,9}自己[^，。！？“”：:他她我你您说說叫让讓请請]{1,12}[。！!]?',text)):
        text=('說：「' if traditional else '说：“')+text+('」' if traditional else '”')
    if (('後輩' in src or '先輩' in src)
            and not re.search(r'彼女|彼氏|男|女|少年|少女|学校|大学|高校|同窓|同級|学生|学[弟妹兄姉]|サークル|部活',src)):
        if '後輩' in src:
            text=re.sub(r'[学學][弟妹]','後輩' if traditional else '后辈',text)
        if '先輩' in src:
            text=re.sub(r'[学學][长長姐姊]','前輩' if traditional else '前辈',text)
    if '部長' in src and not re.search(r'社長|会長|本部長|部長代理|副部長',src):
        text=re.sub(r'社[长長]','部長' if traditional else '部长',text)
    if (re.search(r'割り?勘',src) and not re.search(r'各自|別々|自分の分|個別',src)
            and re.fullmatch(r'(?:那|就|那就|咱们|我们|我們)?各[付出]各的(?:吧|了)?[。！!？?]?',text)):
        text=re.sub('各[付出]各的','平攤' if traditional else '平摊',text)
    return text

def saved_rows(file):
    # Only use the exact content/track/target-specific completed export.
    if not file.is_file() or file.stat().st_size>12*1024*1024:return []
    rows=[]
    def seconds(t):
        h,m,s,ms=map(int,re.split('[:,]',t))
        return h*3600+m*60+s+ms/1000
    try:
        for block in file.read_text('utf-8-sig').strip().split('\n\n'):
            index,timing,line=block.split('\n',2)
            a,b=map(seconds,timing.split(' --> '))
            if RAW in line.strip() or not line.strip() or not index.isdigit() or a<0 or b<=a or (rows and rows[-1][0]>a):return []
            rows.append([a,b,line.strip()])
    except (OSError,ValueError):return []
    return rows

def ranges(cache,total,extra=()):
    result=[]
    intervals=list(extra)
    for n in cache:
        a,b=n*SPAN,min(total,(n+1)*SPAN)
        if total-b<2:b=total
        # Use the actual pause boundaries wherever known, not nominal slots.
        if 'limits' in cache[n]:a,b=cache[n]['limits']
        intervals.append((a,b))
    for a,b in sorted(intervals):
        if result and a<=result[-1][1]+.002:result[-1][1]=max(b,result[-1][1])
        else:result.append([a,b])
    return result

def nearby_turns(rows,edge,step):
    """Walk out from a cue, stopping at a long silence or five turns."""
    prior=step<0
    result=[]
    for row in (reversed(rows) if prior else rows):
        a,b=row[:2]
        if (edge-b if prior else a-edge)>4:break
        result.append(row)
        edge=a if prior else b
        if len(result)==5:break
    return result[::-1] if prior else result

class ReviewQueue:
    """Review only committed slots. Every batch is checkpointed with its own rows."""
    size=8
    def __init__(self,enabled,policy):
        self.enabled,self.policy=enabled,policy
        self.pending={}
        self.total=self.done=self.fallback=self.changed=0
        self.semantic_lines=0
        self.seconds=0.
        self.running=False
        self.retry=None
        self.note='等待初译' if enabled else '无需审校'

    def register(self,n,part):
        rows=part['rows']
        if not self.enabled or not rows or part['lang'] in ('zh','zh-Hant'):return
        count=(len(rows)+self.size-1)//self.size
        states=part.get('proof')
        if (not isinstance(states,list) or len(states)!=count or
            not all(s in ('pending','reviewed','fallback','unsupported') for s in states)):
            states=['pending']*count
        part['proof']=states
        changed=part.get('proof_changes',0)
        if type(changed) is not int or not 0<=changed<=len(rows) or 'reviewed' not in states:
            changed=0
        part['proof_changes']=changed
        self.changed+=changed
        independent=part.get('semantic_lines',0)
        if type(independent) is not int or not 0<=independent<=len(rows) or all(s=='pending' for s in states):
            independent=0
        if independent or 'semantic_lines' in part:part['semantic_lines']=independent
        self.semantic_lines+=independent
        self.total+=count
        for i,s in enumerate(states):
            if s=='pending':
                self.pending.setdefault(n,set()).add(i)
            else:
                self.done+=1
                self.fallback+=int(s!='reviewed')

    def fields(self,cache,visible,total):
        checked=ranges({n:p for n,p in cache.items() if n not in self.pending},total) if self.enabled else visible
        return dict(reviewed_ranges=checked,review_total=self.total,review_done=self.done,
                    review_fallback=self.fallback,review_seconds=self.seconds,review_note=self.summary())

    def summary(self):
        if not self.done:return self.note
        if self.semantic_lines:
            return f'独立复译 {self.semantic_lines} 句 · 改动 {self.changed} 句 · {self.note}'
        return f'改动 {self.changed} 句 · {self.note}'

    def complete(self):
        if not self.enabled:return
        if not self.total:self.note='没有需要审校的译文'
        elif self.fallback:self.note=f'审校结束，{self.fallback} 批保留初译'
        else:self.note='审校完成'

    def restore(self,folder,dest):
        # Final SRTs are written only after every batch is settled. A user
        # may have cleared the cache but kept the exported subtitles.
        if not self.enabled:return
        self.note='已载入本地字幕'
        try:
            meta=json.loads((folder/'review.meta').read_text('utf-8'))
            if meta['stamp']!=dest.stat().st_mtime_ns:return
            total,fallback=meta['total'],meta['fallback']
            if type(total) is not int or type(fallback) is not int or not 0<=fallback<=total:return
            self.total=self.done=total
            self.fallback=fallback
            changed=meta.get('changed',0)
            if type(changed) is int and 0<=changed<=total*self.size:self.changed=changed
            independent=meta.get('semantic_lines',0)
            if type(independent) is int and 0<=independent<=total*self.size:self.semantic_lines=independent
            self.complete()
        except (OSError,ValueError,TypeError,KeyError):pass

    def choose(self,state,paused,focus,count,ahead,ready,total,complete,goal=0):
        if not self.pending:return None
        t,whole,_,_=state
        # A new landing always gets its first pass first, even while paused.
        playable=ranges(ready,total)
        end=next((b for a,b in playable if a<=t<b),0)
        if not complete and not end:return None
        if self.policy=='flow' and goal and end<total and end-t<goal:
            self.running=False
            self.note='优先补足播放缓冲'
            return None
        if self.policy=='flow' and not (complete or paused or end>=total):
            if end-t<60 and (not self.running or end-t<=30):
                self.running=False
                self.note='优先预译，缓冲充足后审校'
                return None
            self.running=True
        # A cached island beyond the first hole must not delay filling that
        # hole. Backfill behind the player once the rest of the film is ready.
        n=focus if focus in self.pending else next(
            (i for i in schedule(t,count,whole or complete,ahead) if i in self.pending and
             (complete or end>=total or (ready[i]['limits'][0]<end and ready[i]['limits'][1]>t))),None)
        if n is None:return None
        candidates=self.pending[n]
        # A deep seek may land several batches into one slot.
        rows=ready[n]['rows']
        pivot=next((i//self.size for i,row in enumerate(rows) if row[1]>t),0)
        batch=pivot if pivot in candidates else min(candidates)
        return n,batch,end

    def batch(self,cache,n,index,adjacent=None):
        rows=cache[n]['rows']
        first=index*self.size
        last=first+self.size
        previous=rows[max(0,first-5):first]
        following=rows[last:last+5]
        if adjacent is not None:
            if len(previous)<5:previous=adjacent(-1)+previous
            if len(following)<5:following+=adjacent(1)
            previous=nearby_turns(previous,rows[first][0],-1)
            following=nearby_turns(following,rows[min(last,len(rows))-1][1],1)
        else:
            previous=cache.get(n-1,{}).get('rows',[])[-5:]+previous
            following+=cache.get(n+1,{}).get('rows',[])[:5]
        # The proofreader must never modify a published list in place.
        return tuple([r[:] for r in group] for group in (rows[first:last],previous[-5:],following[:5]))

    def finish(self,part,n,index,status,values):
        self.retry=None
        if status=='reviewed':
            for i,text in enumerate(values,index*self.size):
                if part['rows'][i][3]!=text:
                    self.changed+=1
                    part['proof_changes']+=1
                    part['rows'][i][3]=text
        else:self.fallback+=1
        part['proof'][index]=status
        self.pending[n].remove(index)
        if not self.pending[n]:del self.pending[n]
        self.done+=1
        self.note={'reviewed':'已审校','fallback':'本批保留初译','unsupported':'当前模型不支持审校，保留初译'}[status]

class SpeechGate:
    """Drain both lazy native generators before replacing a failed model."""
    def __init__(self,perf):
        self.cv=threading.Condition()
        self.busy=0
        self.resetting=False
        self.perf=perf
        self.failed=None

    def call(self,transcribe,recover):
        while True:
            with self.cv:
                self.cv.wait_for(lambda:not self.resetting and self.busy<self.perf.asr_workers)
                if self.failed is not None:raise self.failed
                self.busy+=1
            owner=False
            try:
                return transcribe()
            except (RuntimeError,OSError,MemoryError):
                with self.cv:
                    if not self.perf.gpu:raise
                    if not self.resetting:
                        self.resetting=True
                        owner=True
            finally:
                with self.cv:
                    self.busy-=1
                    self.cv.notify_all()
            if owner:
                with self.cv:
                    self.cv.wait_for(lambda:self.busy==0)
                    try:recover()
                    except BaseException as exc:
                        self.failed=exc
                        raise
                    finally:
                        self.resetting=False
                        self.cv.notify_all()

class GpuHelper:
    """One local pipe, one call at a time. Isolate the CUDA runtime and
    release VRAM automatically even if a native library terminates early."""
    def __init__(self,base,mode):
        self.base,self.mode=base,mode
        self.process=None

    def start(self):
        import subprocess
        python=Path(sys.executable)
        if python.name.lower()=='pythonw.exe':python=python.with_name('python.exe')
        self.process=subprocess.Popen([str(python),'-I','-B','-X','utf8',str(Path(__file__).resolve()),
            '--gpu-helper',str(self.base),self.mode],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),
            env=dict(os.environ,OMP_NUM_THREADS='2',OPENBLAS_NUM_THREADS='1'))
        if self._exchange().get('ready') is not True:raise OSError('辅助进程未就绪')

    def _exchange(self,payload=None,kwargs=None):
        p=self.process
        def timeout():
            try:p.kill()
            except OSError:pass
        watchdog=threading.Timer(45 if payload is None else 25,timeout)
        watchdog.daemon=True
        watchdog.start()
        try:
            if payload is not None:
                header=json.dumps(dict(size=len(payload),kwargs=kwargs),allow_nan=False)
                p.stdin.write(header.encode('ascii')+b'\n')
                p.stdin.write(payload)
                p.stdin.flush()
            line=p.stdout.readline(2**20)
            if not line.endswith(b'\n'):raise OSError('辅助进程中断')
            data=json.loads(line)
            if data.get('error')=='vram':raise MemoryError()
            if data.get('error'):raise OSError('辅助引擎失败')
            return data
        finally:watchdog.cancel()

    def transcribe(self,audio,**kwargs):
        from types import SimpleNamespace
        data=self._exchange(audio.astype('<f4',copy=False).tobytes(),kwargs)
        segments=[]
        for s in data['segments']:
            s['words']=[SimpleNamespace(**word) for word in s['words']]
            segments.append(SimpleNamespace(**s))
        return segments,SimpleNamespace(**data['info'])

    def interrupt(self):
        p=self.process
        if p is not None and p.poll() is None:
            try:p.kill()
            except OSError:pass

    def close(self):
        p=self.process
        if p is not None:
            self.interrupt()
            p.wait()
            p.stdin.close()
            p.stdout.close()
            self.process=None


class AssistFailure(Exception):
    """Only the GPU helper failed. The CPU can retry the entire slot."""


class SpeechPump:
    """Claim at most one segment per native Whisper worker. Read the player
    clock on every claim. Keep the ASR backlog on disk, never in a queue."""
    def __init__(self,clock,state,count,ahead,known,recognize,perf,boundaries=None,helper=None):
        self.clock,self.state,self.count,self.ahead=clock,state,count,ahead
        self.known,self.recognize,self.perf=known,recognize,perf
        self.boundaries=boundaries if boundaries is not None else {}
        self.cv=threading.Condition()
        self.stop=False
        self.request=None
        self.failure=None
        self.preview=None
        self.decode_errors={}
        self.claimed=set()
        self.started=set()
        self.local=threading.local()
        self.threads=[threading.Thread(target=self.run,name=f'Kumo ASR {i+1}',daemon=True)
                      for i in range(getattr(perf,'asr_workers',1))]
        self.thread=self.threads[0]
        self.helper=helper
        self.helping=None
        if helper is not None:
            self.threads.append(threading.Thread(target=self.run,args=(helper,),name='Kumo GPU assist',daemon=True))

    def __enter__(self):
        for thread in self.threads:thread.start()
        return self

    def __exit__(self,*args):
        with self.cv:
            self.stop=True
            self.cv.notify_all()
        if self.helper is not None and hasattr(self.helper,'interrupt'):self.helper.interrupt()
        for thread in self.threads:thread.join()

    def decoded(self,n):
        with self.cv:
            self.started.add(n)
            self.cv.notify_all()

    def offer(self,n,epoch,data):
        # At most one current seek preview, never a complete cache record.
        with self.cv:
            self.preview=(n,epoch,data)
            self.cv.notify_all()

    def run(self,helper=None):
        try:
            self.dispatch(helper)
        except BaseException as exc:
            if helper is not None:
                self.perf.assist_note='GPU 辅助不可用，CPU 继续识别'
            else:
                with self.cv:
                    self.failure=exc
                    self.cv.notify_all()
        finally:
            if helper is not None:
                self.perf.assist_active=False
                helper.close()

    def dispatch(self,helper):
        from av.error import InvalidDataError,EOFError as MediaEOF
        self.local.helper=helper
        warm=False
        while True:
            with self.cv:
                if self.stop or self.failure is not None:return
                complete=len(self.known)+len(self.decode_errors)==self.count
                # Auxiliary work always yields the next dispatch to translation.
                # Do not claim a slot during GPU model startup or while waiting.
                if helper is not None:
                    if complete:
                        self.perf.assist_note='语音识别完成'
                        return
                    if not self.perf.can_assist():
                        if warm and not self.perf.translation_full_gpu:
                            self.perf.assist_note='翻译设备已变更，停止辅助'
                            return
                        if self.perf.translation_device.startswith('CPU 翻译'):
                            self.perf.assist_note='CPU 翻译中，暂停辅助'
                        elif self.perf.translation_device.startswith('GPU 翻译') and not self.perf.translation_full_gpu:
                            self.perf.assist_note='部分层在 CPU，暂停辅助'
                        elif self.perf.active['translation']:
                            self.perf.assist_note='GPU 正在优先翻译'
                        else:self.perf.assist_note='等待全层 GPU 翻译就绪'
                        self.cv.wait(.12)
                        continue
                self.state=position(self.clock,self.state)
                seconds,whole,_,epoch=self.state
                focus=landing(seconds,self.count,self.boundaries)
                def pending(i):
                    return i not in self.known and i not in self.decode_errors and i not in self.claimed
                n=None
                cpu_claims=len(self.claimed)-(self.helping is not None)
                if helper is not None or cpu_claims<getattr(self.perf,'asr_workers',1):
                    if pending(focus):
                        n=focus
                    elif focus in self.claimed and focus not in self.started:
                        # Resolve any quiet boundary adjustment before prefetch.
                        pass
                    elif self.request and self.request[1]==epoch and pending(self.request[0]):
                        n=self.request[0]
                    else:
                        n=next((i for i in schedule(seconds,self.count,whole,self.ahead) if pending(i)),None)
                if n is None:
                    if helper is not None:self.perf.assist_note='等待可协助的片段'
                    self.cv.wait(None if complete else .12)
                    continue
                if helper is None or warm:
                    self.local.state=self.state
                    self.local.used=False
                    self.claimed.add(n)
                    if helper is not None:
                        self.helping=n
                        self.perf.assist_active=True
                        self.perf.assist_note='GPU 辅助识别中'
            if helper is not None and not warm:
                self.perf.assist_note='正在加载 GPU 辅助识别'
                try:helper.start()
                except MemoryError:
                    self.perf.assist_note='显存不足，GPU 仅翻译'
                    return
                warm=True
                continue
            try:
                self.recognize(n,[],None)
            except Jumped:
                pass
            except AssistFailure as exc:
                self.perf.assist_note=('显存不足，GPU 仅翻译' if isinstance(exc.__cause__,MemoryError)
                                       else 'GPU 辅助中断，CPU 继续识别')
                return
            except (InvalidDataError,MediaEOF) as exc:
                with self.cv:self.decode_errors[n]=str(exc)[:120]
            else:
                with self.cv:
                    self.known.add(n)
                    self.perf.asr_done=len(self.known)
                    if helper is not None and self.local.used:self.perf.assist_done+=1
            finally:
                with self.cv:
                    if self.preview and self.preview[0]==n:self.preview=None
                    self.claimed.discard(n)
                    self.started.discard(n)
                    if helper is not None:
                        self.helping=None
                        self.perf.assist_active=False
                    self.cv.notify_all()

    def read(self,n,state,path,ready=None):
        with self.cv:
            self.request=(n,state[3])
            try:
                # The on-disk result is authoritative. If the user cleared a
                # cache between sessions, rebuild only the missing entry.
                if n in self.known:
                    data=speech_record(path,getattr(self.perf,"total",None))
                    if data is not None:return data
                    self.known.discard(n)
                self.cv.notify_all()
                while n not in self.known:
                    if self.failure is not None:raise self.failure
                    if position(self.clock,state)[3]!=state[3]:return None
                    focus=landing(state[0],self.count,self.boundaries)
                    if ready is not None and n!=focus and focus not in ready:return None
                    if self.preview and self.preview[:2]==self.request:
                        data=self.preview[2]
                        self.preview=None
                        return data
                    if n in self.decode_errors:
                        raise RuntimeError(f'第 {n+1} 段音频解码失败 · {self.decode_errors[n]}')
                    self.cv.wait(.15)
                result=speech_record(path,getattr(self.perf,"total",None))
                if result is None:raise OSError('识别缓存写入后无法读取')
                return result
            finally:
                self.request=None


def play(video,track,status,source,base,mode,target='zh',performance='fast',device='auto',mt='hy',
         style='natural',review='on',policy='flow'):
    if mode not in ('asr','turbo','anime'):raise ValueError('请选择支持的识别模型')
    if mt not in ('hy','sakura'):raise ValueError('请选择支持的翻译模型')
    if style not in ('natural','faithful') or review not in ('on','off','semantic','prefer') or policy not in ('flow','quality'):
        raise ValueError('请检查译文风格和审校选项')
    if mode=='anime':
        if source not in ('ja','auto'):raise ValueError('Anime Whisper 仅支持日语识别')
        source='ja'
    if target=='original':
        # Original subtitles never require a translation model or its runtime.
        mt='hy'
    elif mt=='sakura':
        if source not in ('ja','auto') or target not in ('zh','zh-Hant'):
            raise ValueError('Sakura 仅支持日语译为简体中文或繁体中文')
        source='ja'
    translation=dict(mt=mt) if mt!='hy' else {}
    language_label=target_name(target)
    import av
    video=video.resolve(strict=True)
    stat=video.stat()
    glossary=base/'terms.txt'
    terms=glossary.read_text('utf-8-sig')[:400] if glossary.exists() else ''
    speech_tag=f'{video}|{stat.st_size}|{stat.st_mtime_ns}|{track}|{source}|{mode}'
    source_key=hashlib.sha256(speech_tag.encode()).hexdigest()[:16]
    # A plausible but incomplete transcript can hide a missing reply. Bind
    # translated slots and SRT names to the recognizer generation too. Older
    # SRT exports (including manual edits) stay untouched.
    revision='hy3-2212' if source in ('ja','auto') and target in ('zh','zh-Hant') else 'hy3-229'
    if mt=='sakura':revision='sakura-2212'
    if target=='original':revision=RECALL
    chinese=target in ('zh','zh-Hant')
    if review in ('semantic','prefer') and source not in ('ja','auto'):
        review='on'
    if chinese:
        proof_version='proof4' if source in ('ja','auto') else 'proof1'
        revision+=f'|{proof_version}|{style}|{review}'
    proofs=ReviewQueue(chinese and review!='off',policy)
    # Independent renders include neighbouring source lines. Keep the
    # reservation short and checkpoint each group separately after a seek.
    if review in ('semantic','prefer'):proofs.size=4
    tag=f'{speech_tag}|{RECALL}|{revision}|{terms}'
    key=hashlib.sha256((tag if target=='zh' else tag+'|'+target).encode()).hexdigest()[:16]
    suffix=target if target in TARGETS else 'lang-'+hashlib.sha256(target.encode()).hexdigest()[:8]
    dest=base/'Subtitles'/f'{video.stem[:40]}.{key}.{suffix}.srt'
    original=dest.parent/f'{video.stem[:40]}.{source_key}.{RECALL}.original.srt'
    if target=='original':dest=original
    speech=dest.parent/'.cache'/('speech-'+source_key)
    folder=dest.parent/'.cache'/key
    clock=status.with_suffix('.pos')
    state=position(clock,(0,True,0,0))
    cache={}
    write_state(status,'读取音轨')
    fast=performance=='fast'
    compact=low_memory()
    asr_threads,mt_threads,parallel=allocation(fast,compact)
    cpu_parallel=parallel
    # gpu-asr is a fixed split. Never probe or use the CUDA translator
    # in this mode, including when only a cached transcript is available.
    gpu_translation=None
    if device in ('auto','gpu-both','gpu-mt','gpu-assist') and target!='original' and sys.platform=='win32':
        gpu_translation=translation_cuda(base)
    if fast and gpu_translation is not None and not compact:
        parallel=True
    # Even a limited, energy-saving window must fit the 120 s playback
    # buffer when paused just before a slot boundary (quiet cut ±0.95 s).
    ahead=34 if fast else max(AHEAD,math.ceil((120+1)/SPAN))
    with Performance(clock,status.with_suffix('.perf'),fast) as perf, av.open(str(video),container_options={'protocol_whitelist':'file'}) as media, ExitStack() as tasks:
        if not 0<=track<len(media.streams.audio):raise ValueError('请选择视频内的音轨')
        total=(media.duration or 0)/av.time_base or state[2]
        if total<=0 or not math.isfinite(total):raise ValueError('无法读取视频时长')
        count=max(1,math.floor((total-2)/SPAN)+1)
        perf.asr_total=count
        perf.assist_mode=device=='gpu-assist'
        if perf.assist_mode:
            if target=='original':perf.assist_note='仅原文模式使用 CPU 识别'
            elif not fast:perf.assist_note='请开启高性能预读'
            elif compact:perf.assist_note='内存不足，暂停 GPU 辅助'
            elif gpu_translation is None:perf.assist_note='等待安装 GPU 翻译组件'
            elif not gpu_ready(base):perf.assist_note='等待安装 GPU 识别组件'
            else:perf.assist_note='等待全层 GPU 翻译就绪'
        if target=='original':perf.translation_device='仅原文'
        saved=saved_rows(dest)
        if saved:
            if perf.assist_mode:perf.assist_note='字幕已缓存，无需辅助'
            perf.device="读取本地字幕"
            perf.translation_device="已就绪"
            perf.asr_done=count
            proofs.restore(folder,dest)
            write_state(status,'已载入本地字幕 · '+language_label,progress=100,done=True,
                        rows=saved,ranges=[[0,total]],file=str(dest),parallel=False,ahead=0,
                        reviewed_ranges=[[0,total]],review_total=proofs.total,review_done=proofs.done,
                        review_fallback=proofs.fallback,review_seconds=0.,review_note=proofs.summary())
            return
        for directory in (speech,folder):
            directory.mkdir(parents=True,exist_ok=True)
            try:os.utime(directory,None)
            except OSError:pass
        for file in folder.glob('*.json'):
            try:
                n=int(file.stem)
                part=json.loads(file.read_text('utf-8'))
                if (0<=n<count and isinstance(part,dict)
                    and valid_slot(part.get('rows'),part.get('limits'),part.get('lang'),4)
                    and valid_bounds(n,part['limits'],total)):
                    cache[n]=part
            except (OSError,ValueError,OverflowError):pass
        # Build a lightweight index, including silent and already translated
        # slots. Do not instantiate either model for a complete cache.
        for n,part in cache.items():proofs.register(n,part)
        known=set(cache)
        boundaries={n:part['limits'] for n,part in cache.items()}
        for file in speech.glob('*.asr'):
            if file.stem.isdigit() and len(file.stem)<10:
                n=int(file.stem)
                if 0<=n<count and n not in known:
                    record=speech_record(file,total)
                    if record is not None:
                        known.add(n)
                        boundaries[n]=record[4]
        perf.asr_done=len(known)
        if perf.assist_mode and len(known)==count:perf.assist_note='已复用原文，无需辅助'
        perf.total=total
        partial={}
        # A suffix can already be playable while its prefix awaits backfill.
        # Keep it in memory only, never in a finished SRT or slot on disk.
        tails={}
        initial_epoch=state[3]
        focus_epoch=None
        @lru_cache(maxsize=8192)
        def display(src,text,lang,previous):
            return chinese_display(src,text,lang,target,terms,previous)
        def rendered(parts):
            prior=None
            for i in sorted(parts):
                part=parts[i]
                lang=part.get('lang')
                for a,b,raw,text in part['rows']:
                    previous=''
                    if (prior and lang=='ja' and '自分で' in raw and prior[0] in (i,i-1)
                            and prior[1]==lang and -2<=a-prior[2]<=4):
                        previous=prior[3]
                    yield a,b,raw,display(raw,text,lang,previous)
                    prior=(i,lang,b,raw)
        def publish(msg,done=False):
            visible={**cache,**tails,**partial}
            # Seeking back within a partly translated slot can yield two
            # disjoint playable spans. Keep the ready suffix visible without
            # declaring the untranslated middle buffered.
            extra=[]
            for n in partial.keys() & tails.keys():
                visible[n]={**partial[n],'rows':partial[n]['rows']+tails[n]['rows']}
                extra.append(tuple(tails[n]['limits']))
            perf.completed=sum(max(0,r[1]-r[0]) for r in ranges(cache,total))
            playable=ranges(visible,total,extra)
            write_state(status,msg,progress=round(len(cache)*100/count),done=done,
                        parallel=parallel,ahead=math.ceil(total) if state[1] else ahead*SPAN,rows=[[a,b,zh] for a,b,raw,zh in rendered(visible)],ranges=playable,
                        **proofs.fields(cache,playable,total),
                        file=str(dest) if done and dest.is_file() else '')
        parked=False
        loaded=None
        asr=None
        cuda_libraries=None
        gpu_marker=status.with_suffix('.gpu')
        translator=None
        idle=False
        pump=None
        decoder=threading.Lock()
        gate=SpeechGate(perf)
        compute=None


        def prepare_models():
            nonlocal asr,translator,loaded,parallel,cuda_libraries,gpu_translation,compute
            publish('加载 Anime Whisper 和 Silero VAD v6' if mode=='anime' else '加载 Whisper 和 Silero VAD v6')
            if translator is not None:
                if getattr(translator,'performance',None) is perf and translator.cuda is None:
                    gpu_translation=None
                translator.close()
            if should_use_cuda(base,device):
                # Reserve Whisper first. An 8 GiB card can hold the recognizer
                # even when it cannot fit every layer of the translator.
                check(base/'models',mode,target=='original',**translation)
                atomic(gpu_marker,'1')
                try:
                    cuda_libraries,compute=cuda_runtime(gpu_directory(base))
                    tasks.callback(cuda_libraries.close)
                    try:free=vram_available(gpu_directory(base))
                    except (OSError,AttributeError):free=0
                    workers=speech_workers(fast,compact,len(perf.cpus),count-len(known),True,free,mode)
                    if gpu_translation is not None:
                        perf.shared_vram=not dual_ready(base,mode,free)
                    options=dict(workers=workers) if workers>1 else {}
                    asr=load_speech(base/'models',mode,2*workers,'cuda',compute,**options)
                    perf.gpu=True
                    perf.device='GPU 识别'
                    if device=='gpu-asr':perf.gpu_note='GPU 识别已启用' if target=='original' else 'GPU 识别已启用，翻译使用 CPU'
                    parallel=fast and not compact and len(perf.cpus)>=2
                except (RuntimeError,OSError,ImportError,MemoryError):
                    fallback()
                if target!='original':translator=Translator(base/'models',mt_threads,cancelled,**translation)
            else:
                if device in ('gpu-asr','gpu-both','auto') and sys.platform=='win32':
                    perf.gpu_note='当前使用 CPU 识别'
                workers=speech_workers(fast,compact,asr_threads,count-len(known))
                options=dict(workers=workers) if workers>1 else {}
                asr,translator=load_models(base/'models',mode,cancelled,asr_threads,mt_threads,target=='original',**options,**translation)
                perf.device='CPU 识别'
            # Read the actual width: allocation may have retried with one.
            width=getattr(getattr(asr,'model',None),'num_workers',1)
            perf.asr_workers=2 if parallel and isinstance(width,int) and width>=2 else 1
            loaded=True

        def fallback():
            nonlocal asr,cuda_libraries,parallel
            perf.gpu=False
            perf.asr_workers=1
            perf.shared_vram=False
            perf.device='CPU 识别（GPU 回退）'
            if not perf.gpu_note.endswith('已切换 CPU'):
                perf.gpu_note='GPU 识别失败，已改用 CPU 识别，请检查驱动和显存'
            gpu_marker.unlink(missing_ok=True)
            if cuda_libraries is not None:
                cuda_libraries.close()
                cuda_libraries=None
            if pump is None:parallel=cpu_parallel
            # A startup failure can still use both CPU workers. During an
            # in-flight recovery keep the gate at one to reduce memory use.
            options={}
            if pump is None and speech_workers(fast,compact,asr_threads,count-len(known))>1:
                options['workers']=2
            asr=load_speech(base/'models',mode,asr_threads,**options)

        def check_seek(n,started):
            # Never interrupt a native decoder in flight. Check before each
            # further pass, including gap retries on a now obsolete slot.
            latest=position(clock,started)
            if latest[3]!=started[3] and min(count-1,int(latest[0]//SPAN))!=n:
                raise Jumped()

        def infer(audio,opts,previous,detected=None):
            helper=pump.local.helper if pump is not None else None
            if mode=='anime':
                # Distilled Anime Whisper uses neither segment timestamp
                # tokens nor CT2 word alignment. Keep even verification calls
                # on the same prompt-free Japanese decoding settings.
                opts=dict(opts,without_timestamps=True,word_timestamps=False,
                          repetition_penalty=1.,no_repeat_ngram_size=0)
            def retry_language(info):
                return (info.duration_after_vad and source=='auto' and not detected and previous
                        and info.language_probability<.55 and previous!=info.language)
            def pass_once(language):
                def run(model):
                    segments,info=model.transcribe(audio,language=language,**opts)
                    if language is None and retry_language(info):return [],info
                    return list(segments) if info.duration_after_vad else [],info
                if helper is not None:
                    if perf.can_assist():
                        try:
                            result=run(helper)
                            pump.local.used=True
                            return result
                        except Exception as err:
                            raise AssistFailure() from err
                    if not pump.local.used:raise Jumped()
                    # Translation resumed. Keep the first pass and delegate
                    # language checks and gaps to the bounded CPU pool.
                return gate.call(lambda:run(asr),recover_gpu)
            segments,info=pass_once(detected if source=='auto' else source)
            if retry_language(info):return pass_once(previous)
            return segments,info

        def recover_gpu():
            nonlocal asr
            try:asr.model.unload_model()
            except (RuntimeError,OSError):pass
            if perf.asr_workers>1:
                perf.asr_workers=1
                try:
                    asr=load_speech(base/'models',mode,2,'cuda',compute)
                    if not perf.gpu_note.endswith('已切换 CPU'):
                        perf.gpu_note='GPU 双片段识别中断，改为单片段识别'
                    return
                except (RuntimeError,OSError,MemoryError):pass
            fallback()

        def recognize_inner(slot,history,previous):
            job=speech/f'{slot}.asr'
            # The preceding transcription may already exist without its translation.
            if not history and slot>0:
                try:
                    prev=speech_record(speech/f'{slot-1}.asr',total)
                    history=prev[0][-8:]
                    previous=prev[3]
                except (ValueError,IndexError,TypeError,OSError):pass
            data=speech_record(job,total)
            if data is not None:
                return *data[:4],tuple(data[4])
            started=pump.local.state if pump is not None else state
            # The container owns a single seek cursor. Release it as soon as
            # the short PCM window is private. Native ASR is outside the lock.
            with decoder:
                check_seek(slot,started)
                plan=dialogue_channels(media,track) if mode=='anime' else None
                if plan:
                    audio,offset,lo,hi,channels=read_slot(media,track,slot,total,focus=plan)
                else:
                    audio,offset,lo,hi=read_slot(media,track,slot,total)
            if plan:audio=focus_dialogue(audio,channels)
            if mode=='anime':audio=reduce_steady_hiss(audio)
            seek=started[0]
            boundaries[slot]=(lo,hi)
            focus=landing(seek,count,boundaries)
            # Determine the real pause boundary before calling Whisper.
            # A seek just after 18.0 s may still belong to the previous slot.
            if (slot==min(count-1,int(seek//SPAN)) and focus!=slot and focus not in known
                and (pump is None or (focus not in pump.decode_errors and focus not in pump.claimed))):
                if pump is not None:
                    with pump.cv:pump.cv.notify_all()
                raise Jumped()
            if pump is not None:pump.decoded(slot)
            # On a deep seek, start at the last quiet gap just before the
            # landing point. Continuous dialogue keeps its full context.
            split=seek_split(audio,offset,lo,hi,seek) if pump is not None else None
            spans=None
            if mode=='anime' and pump is not None and split is None and lo+5<=seek<hi:
                # Music or room tone can mask every acoustic pause. Reuse
                # one Silero pass for both sides of the last dialogue gap.
                spans=list(anime_windows(level_dialogue(audio),offset,lo,hi))
                for (_,_,end),(_,start,_) in zip(spans,spans[1:]):
                    if end>seek:break
                    if start>end:split=min(seek,round((end+start)/2,3))
            def window(samples,origin,left,right):
                check_seek(slot,started)
                return recognize_window(samples,origin,left,right,previous,slot,started,spans)
            if split is None:
                result=window(audio,offset,lo,hi)
            else:
                cut=round((split-offset)*RATE)
                suffix=window(audio[cut:],split,split,hi)
                pump.offer(slot,started[3],suffix)
                prefix=window(audio[:cut],offset,lo,split)
                result=(prefix[0]+suffix[0],prefix[1],suffix[2],suffix[3] or prefix[3],(lo,hi))
            atomic(job,json.dumps([*result,RECALL],ensure_ascii=False))
            return result

        def recognize_window(audio,offset,lo,hi,previous,slot,started,spans):
            audio=level_dialogue(audio)
            items=[];before=after='';lang=None
            # VAD can confirm speech, but not the words. Double-check only
            # plausible outro formulas using the isolated audio without the
            # surrounding slot. The normal gap pass can recover a rejected cue.
            confirmations={}
            def confirm_outro(a,b):
                if (a,b) not in confirmations:
                    left=max(0,round((a-offset-.08)*RATE))
                    right=min(len(audio),round((b-offset+.08)*RATE))
                    verify=dict(beam_size=1,word_timestamps=False,vad_filter=False,
                                condition_on_previous_text=False,temperature=0)
                    check_seek(slot,started)
                    pieces,_=infer(audio[left:right],verify,None,lang)
                    confirmations[a,b]=''.join(piece.text for piece in pieces
                        if piece.no_speech_prob<=.42 and piece.avg_logprob>=-.85)
                return confirmations[a,b]
            if mode=='anime':
                lang='ja'
                opts=dict(beam_size=4,vad_filter=False,temperature=0,condition_on_previous_text=False)
                if spans is None:spans=anime_windows(audio,offset,lo,hi)
                for clip,a,b in spans:
                    if not lo<=a<hi:continue
                    check_seek(slot,started)
                    segments,_=infer(clip,opts,None,lang)
                    text=''.join(s.text for s in segments).strip()
                    if (text and all(getattr(s,'no_speech_prob',0)>.58 and getattr(s,'avg_logprob',0)<-.82 for s in segments)
                            and len(canonical(text))>=5 and b-a>=.34
                            and voiced_seconds(a,b,audio,offset,SILERO_RETRY['threshold'])<.096):
                        continue
                    if text:items.append([a,b,text])
                items=filter_outros(items,audio,offset,confirm_outro)
                items=[r for r in items if japanese_clean(r[2])]
                # Run on the same local model with no prior-text prompt.
                # Never replace a confirmed cue or promote a new sign-off.
                recovered=[]
                for clip,a,b in anime_retries(audio,offset,lo,hi,items):
                    check_seek(slot,started)
                    segments,_=infer(clip,opts,None,lang)
                    text=''.join(s.text for s in segments).strip()
                    if (not text or not segments or is_outro(text) or _outro_tail(text)
                            or pure_loop(text) or shorten_loop(text)!=text
                            or unreliable_anime(segments)):
                        continue
                    if japanese_clean(text):recovered.append([a,b,text])
                items=merge_anime_retries(items,recovered)
                items=clean_rows(items,lang,audio,offset,filtered=True)
                return items,before,after,lang if items else None,(lo,hi)
            retry_spans=[]
            if len(audio) and abs(audio).max()>.0005:
                # Keep context in the translator. Whisper can echo a prior
                # prompt during pauses, especially over music and breath.
                opts=dict(beam_size=4,word_timestamps=True,vad_filter=True,temperature=0,
                          vad_parameters=SILERO_MAIN.copy(),
                          repetition_penalty=1.05,condition_on_previous_text=False)
                segments,info=infer(audio,opts,previous)
                if info.duration_after_vad:
                    lang=info.language
                    if lang=='ja':
                        segments=list(speech_evidence(segments,audio,offset))
                    for row in phrases(segments,offset,lo,hi,audio,lang):
                        if shorten_loop(row[2])!=row[2]:retry_spans.append(row)
                        else:items.append(row)
                    def context(left,right):
                        nearby=list(phrases(segments,offset,left,right,audio,lang))
                        return shorten_loop(' '.join(x[2] for x in clean_rows(nearby,lang,audio,offset)))
                    before=context(offset,lo)
                    after=context(hi,total)
            # Reject unsupported stock lines before finding gaps, so a
            # hallucination cannot occupy a real reply's time interval.
            items=filter_outros(items,audio,offset,confirm_outro)
            # A sound marker removed at export must not occupy the interval
            # while looking for missing speech. Defer particle merging until
            # the replies have been restored in chronological order.
            if lang=='ja':items=[r for r in items if japanese_clean(r[2])]
            gaps=speech_gaps(audio,offset,lo,hi,items)
            opts=dict(beam_size=4,word_timestamps=True,vad_filter=False,temperature=0,
                      condition_on_previous_text=False,hallucination_silence_threshold=1.0,
                      repetition_penalty=1.10,no_repeat_ngram_size=5)
            for window in retry_windows(gaps):
                left,right=window[0][0],window[-1][1]
                # Keep original timing and neighbouring audio intact. Quiet
                # replies still get the same gain as a single-gap retry.
                clip=audio[left:right].copy()
                for a,b in window:
                    clip[a-left:b-left]=lift_quiet_audio(audio[a:b])
                check_seek(slot,started)
                segments,info=infer(clip,opts,None,lang or previous)
                extra=list(retry_rows(segments,window,audio,offset,lo,hi,lang or info.language))
                extra=filter_outros(extra,audio,offset,confirm_outro)
                extra=[r for r in extra if not retry_fragment(r,items,audio,offset)]
                if extra:
                    lang=lang or info.language
                    items.extend(extra)
            # A failed retry must not erase unique words before/after a loop.
            for a,b,text in retry_spans:
                if not any(x<b and y>a for x,y,_ in items):
                    items.extend(filter_outros([[a,b,text]],audio,offset,confirm_outro))
            items.sort(key=lambda row:row[0])
            items=clean_rows(items,lang,audio,offset,filtered=True)
            return items,before,after,lang,(lo,hi)
        def recognize(slot,history,previous):
            data=speech_record(speech/f'{slot}.asr',total)
            if data is not None:return recognize_inner(slot,history,previous)
            with perf.stage('speech',total-slot*SPAN if slot==count-1 else SPAN):
                return recognize_inner(slot,history,previous)
        def cancelled():
            return position(clock,state)[3]!=state[3]

        translation_checked=False
        def translator_for(needed):
            nonlocal translator,parked,translation_checked
            if needed and loaded is None and not translation_checked:
                check(base/'models',mode,translation_only=True,**translation)
                translation_checked=True
            if translator is None:
                translator=Translator(base/'models',mt_threads,cancelled,**translation)
            if getattr(translator,'performance',None) is not perf:
                translator.cuda=gpu_translation
            translator.performance=perf
            translator.style=style
            if needed and compact and loaded is not None and not parked:
                import gc
                asr.model.unload_model()
                gc.collect()
                parked=True
            return translator

        def persist(n,part):
            if not any(RAW in row[3] for row in part['rows']):
                atomic(folder/f'{n}.json',json.dumps(part,ensure_ascii=False))

        def japanese_neighbor(n,limits,step,overlap=None):
            # Never wait for a translation or an ASR job, especially on a
            # seek. Use one source for this edge so repeated turns survive.
            other=n+step
            if not 0<=other<count:return []
            prior=step<0
            edge=limits[0 if prior else 1]
            side=1 if prior else 0
            peer=cache.get(other)
            if peer is None:
                data=speech_record(speech/f'{other}.asr',total)
                if data is not None:
                    peer=dict(rows=data[0],limits=data[4],lang=data[3])
                elif other in tails and abs(tails[other]['limits'][side]-edge)<=.002:
                    peer=tails[other]
            if peer is not None:
                if peer['lang']!='ja' or abs(peer['limits'][side]-edge)>.002:return []
                group=peer['rows'][-5:] if prior else peer['rows'][:5]
                return [row if len(row)==4 else [*row,''] for row in group]
            if overlap is None:
                data=speech_record(speech/f'{n}.asr',total)
                if not data or data[3]!='ja' or tuple(data[4])!=tuple(limits):return []
                overlap=data[1 if prior else 2]
            # Old records only have text for the overlap. These boundary
            # markers are prompt-only and never become playable subtitles.
            lines=overlap.splitlines()
            return [[edge,edge,line,''] for line in (lines[-5:] if prior else lines[:5]) if line.strip()]

        def lookahead(n,lang,upcoming,overlap):
            # Never ask the pump for a future slot here. A committed ASR
            # record describes the same speech as the right-hand overlap,
            # so use one or the other, preserving genuine repeated replies.
            lines=[row[2] for row in upcoming[:5]]
            if len(lines)<5 and n+1<count:
                part=cache.get(n+1)
                if part is not None:
                    next_rows,next_lang=part['rows'],part['lang']
                else:
                    data=speech_record(speech/f'{n+1}.asr',total)
                    next_rows,next_lang=(data[0],data[3]) if data else ([],None)
                if next_rows and next_lang==lang:
                    lines.extend(row[2] for row in next_rows[:5-len(lines)])
                    return '\n'.join(lines)
            return '\n'.join((lines+overlap.splitlines())[:5])

        def review_batch(n,index,end):
            part=cache[n]
            def adjacent(step):
                return japanese_neighbor(n,part['limits'],step)
            rows,previous,following=proofs.batch(cache,n,index,adjacent if part['lang']=='ja' else None)
            expected=len(rows)
            def interrupt():
                latest,paused,goal=playback(clock,state)
                if latest[3]!=state[3]:return True
                if (proofs.policy=='flow' and len(cache)<count and end<total and
                        (end-latest[0]<goal or (not paused and end-latest[0]<=30))):
                    proofs.running=False
                    return True
                return False
            if interrupt():return
            semantic=review in ('semantic','prefer') and part['lang']=='ja'
            label=('复译优先' if review=='prefer' else '语义审校') if semantic else '审校'
            proofs.note=f'正在{label}第 {proofs.done+1} 批'
            publish(proofs.note)
            started=time.monotonic()
            outcome='fallback'
            values=[]
            independent=0
            try:
                if not any(RAW in row[3] for row in rows):
                    engine=translator_for(True)
                    method=getattr(engine,('prefer_review' if review=='prefer' else 'semantic_review') if semantic else 'proofread',None)
                    if method is None:outcome='unsupported'
                    else:
                        with perf.review_stage():
                            values,outcome=method(rows,part['lang'],previous,following,terms,target,interrupt)
                        stats=getattr(engine,'semantic_stats',None) if semantic else None
                        if isinstance(stats,dict):
                            checked=stats.get('independent')
                            if type(checked) is int and 0<=checked<=expected:independent=checked
                        if (outcome not in ('reviewed','fallback','unsupported') or
                            not isinstance(values,list) or len(values)!=expected or
                            not all(isinstance(x,str) and x.strip() and RAW not in x for x in values)):
                            outcome='fallback'
            except Jumped:
                # Never commit on a seek. If an engine repeatedly cancels
                # without an actual jump, release quality playback on draft.
                proofs.running=False
                token=(n,index,state[3])
                if interrupt() or proofs.retry!=token:
                    proofs.retry=token
                    return
                outcome='fallback'
            except Exception:
                # Review is optional. A malformed answer or unavailable model
                # must not erase the playable first pass or stall quality mode.
                outcome='fallback'
            finally:proofs.seconds+=time.monotonic()-started
            if interrupt():return
            proofs.finish(part,n,index,outcome,values)
            if independent:
                part['semantic_lines']=part.get('semantic_lines',0)+independent
                proofs.semantic_lines+=independent
            persist(n,part)
            publish(proofs.note)

        def translate(cues,history,before,after):
            if not cues:return []
            if cancelled():raise Jumped()
            lines=[x[2] for x in cues]
            if target=='original':
                return [list(x)+[' '.join(x[2].split())] for x in cues]
            def request():
                # A long gap can occur inside one 18-second decode. Neither
                # the dialogue history nor the lookahead may cross this cut.
                cuts=[0]
                if lang=='ja' and chinese:
                    cuts.extend(i for i in range(1,len(cues)) if cues[i][0]-cues[i-1][1]>4)
                cuts.append(len(cues))
                result=[]
                for left,right in zip(cuts,cuts[1:]):
                    if cancelled():raise Jumped()
                    values=translator.translate(lines[left:right],lang,history if not left else [],
                        before if not left else '',after if right==len(cues) else '',terms,publish,target)
                    if len(values)!=right-left:raise ValueError('字幕条数不匹配')
                    result.extend(values)
                if cancelled():raise Jumped()
                if len(result)!=len(cues):raise ValueError('字幕条数不匹配')
                return result
            if needs_translation:
                with perf.stage('translation',sum(b-a for a,b,_ in cues)):
                    result=request()
            else:result=request()
            return [list(x)+[y] for x,y in zip(cues,result)]

        while True:
            state,paused,goal=playback(clock,state)
            if focus_epoch!=state[3]:
                focus_epoch=state[3]
                proofs.running=False
            complete=len(cache)==count
            if complete and not proofs.pending:
                proofs.complete()
                rows=list(rendered(cache))
                if rows:
                    # Rendering an alternate review must not overwrite an
                    # existing transcript, which may have been edited.
                    if target=='original' or not original.exists():atomic(original,srt(rows,2))
                    if target!='original':atomic(dest,srt(rows,3))
                    if proofs.enabled:
                        try:
                            atomic(folder/'review.meta',json.dumps(dict(stamp=dest.stat().st_mtime_ns,
                                   total=proofs.total,fallback=proofs.fallback,changed=proofs.changed,
                                   semantic_lines=proofs.semantic_lines)))
                        except OSError:pass  # Statistics are optional once the SRT is safe.
                    misses=sum(RAW in x[3] for x in rows)
                    publish((f'已保存 · {misses} 句暂用原文，重新加载可重试' if misses else '已保存字幕 · '+language_label),True)
                else:publish('未识别到对白，请检查音轨',True)
                return
            current=landing(state[0],count,boundaries)
            ready={**cache,**tails}
            slot=choose_slot(state,count,ready,ahead)
            # Quiet boundaries may fall just to either side of a nominal
            # slot. Resolve them before spending time on a different cue.
            if current not in ready or (current in tails and state[0]<tails[current]['limits'][0]):
                slot=current
            if proofs.enabled and policy=='quality' and current in tails:
                # Review requires a complete slot. Prioritize this prefix now
                # so a seek preview cannot leave quality playback waiting.
                slot=current
            elif proofs.pending:
                selected=proofs.choose(state,paused,current,count,ahead,ready,total,complete,goal)
                if selected is not None:
                    review_batch(*selected)
                    continue
            if slot is None and tails:
                slot=next((n for n in schedule(state[0],count,state[1],ahead) if n in tails),None)
            if slot is None:
                if not idle:publish('当前片段已就绪，正在等待播放')
                idle=True
                time.sleep(.2)
                continue
            idle=False
            partial.clear()
            job=speech/f'{slot}.asr'
            cached_speech=speech_record(job,total)
            has_record=cached_speech is not None
            if job.exists() and not has_record:publish('识别缓存不完整，正在重新识别本段')
            # A warm first slot must not stall the ASR worker behind the
            # first translation when later slots still need recognition.
            if loaded is None and (not has_record or (fast and not compact and
                    any(i not in known for i in schedule(state[0],count,state[1],ahead)))):
                prepare_models()
                if parallel:
                    helper=None
                    if perf.assist_mode and gpu_translation is not None and gpu_ready(base):
                        helper=GpuHelper(base,mode)
                    pump=SpeechPump(clock,state,count,ahead,known,recognize,perf,boundaries,helper)
                    tasks.enter_context(pump)
                continue
            if has_record:
                if loaded is None:perf.device='复用识别缓存'
                publish('复用已识别的对白 · '+language_label)
            else:publish(f'语音识别 · 第 {slot+1} / {count} 段')
            history=cache.get(slot-1,{}).get('rows',[])[-8:]
            previous=cache.get(slot-1,{}).get('lang')
            rows=[]
            if has_record:
                data=cached_speech
            elif pump is not None:
                data=pump.read(slot,state,job,ready)
                if data is None:continue
            else:
                if parked:
                    translator.close()
                    try:asr.model.load_model()
                    except (RuntimeError,OSError):
                        if not perf.gpu:raise
                        fallback()
                    parked=False
                try:data=recognize(slot,history,previous)
                except Jumped:continue
                known.add(slot)
                perf.asr_done=len(known)
            items,before,after,lang,(lo,hi)=data[:5]
            # A cold model can spend several seconds in ASR. Prefer the
            # current line, not the clock position before that call. If
            # playback crossed a slot its transcript is already on disk.
            latest=position(clock,state)
            if latest[3]!=state[3]:continue
            state=latest
            preview=len(data)==5 and pump is not None
            if not preview:boundaries[slot]=(lo,hi)
            focus=landing(state[0],count,boundaries)
            if slot!=focus and focus not in ready:continue
            tail=tails.get(slot)
            later=[]
            if tail:
                # Only reuse an exact suffix. A seek may have interrupted a
                # split decode, producing different cuts on the second pass.
                k=len(items)-len(tail['rows'])
                first=tail['limits'][0]
                if (preview or k<0 or [x[:3] for x in tail['rows']]!=items[k:]
                    or (k and items[k-1][1]>first)):
                    del tails[slot]
                    tail=None
                else:
                    later=tail['rows']
                    items=items[:k]
            if items:
                needs_translation=target not in ('original',lang) and not (lang=='zh' and target=='zh-Hant')
                if target!='original':translator_for(needs_translation)
                try:
                    now=state[0]
                    active=needs_translation and lo<=now<(first if tail else hi) and slot==focus
                    pivot=next((i for i,x in enumerate(items) if x[1]>now),len(items)) if active else 0
                    urgent=pivot>0 or preview or (focus_epoch!=initial_epoch and active)
                    end=min(len(items),pivot+(1 if urgent else 2)) if active else len(items)
                    def draft(left,right):
                        if left==right:return []
                        upcoming=items[right:]+later
                        if lang!='ja' or not chinese:
                            prior=' '.join([before]+[x[2] for x in items[:pivot]]) if left==pivot else ''
                            return translate(items[left:right],history+rows,prior,lookahead(slot,lang,upcoming,after))
                        # The urgent cue and the rest of the seek suffix
                        # share the same preceding original turns. Never
                        # bridge an unrecognised prefix to the previous slot.
                        past=[[*r,''] for r in items[max(0,pivot-5):pivot]]+rows
                        if len(past)<5 and not preview:
                            past=japanese_neighbor(slot,(lo,hi),-1,before)+past
                        if len(upcoming)<5:
                            upcoming+=japanese_neighbor(slot,(lo,hi),1,after)
                        past=[r[:] for r in nearby_turns(past,items[left][0],-1)]
                        future=nearby_turns(upcoming,items[right-1][1],1)
                        return translate(items[left:right],past,'','\n'.join(r[2] for r in future))
                    rows=draft(pivot,end)
                    start=lo if not pivot else max(lo,items[pivot-1][1])
                    if end<len(items):
                        partial[slot]={'limits':[start,items[end][0]],'rows':rows,'lang':lang}
                        publish('落点字幕已就绪，正在预译后续对白' if urgent else '前两句已就绪，正在预译后续对白')
                        rows+=draft(end,len(items))
                    if pivot or preview:
                        if tail:rows.extend(tail['rows'])
                        tails[slot]={'limits':[start,hi],'rows':rows,'lang':lang}
                        partial.clear()
                        publish('已优先处理跳转位置，继续向后预译')
                        continue
                except Jumped:
                    partial.clear()
                    continue
            partial.clear()
            if preview:
                tails[slot]={'limits':[lo,hi],'rows':rows,'lang':lang}
                publish('已检查跳转位置，继续向后预译')
                continue
            if tail:
                rows.extend(tail['rows'])
                del tails[slot]
            part={'limits':[lo,hi],'rows':rows,'lang':lang}
            proofs.register(slot,part)
            persist(slot,part)
            cache[slot]=part
            publish(f'已完成 {len(cache)} / {count} 段')

def assist_main(base:Path,mode:str):
    """One CUDA recognizer per helper. Reserve stdout for the pipe protocol."""
    from contextlib import redirect_stdout
    source,sink=sys.stdin.buffer,sys.stdout.buffer

    def send(message):
        line=json.dumps(message,ensure_ascii=True,separators=(',',':'),allow_nan=False)
        sink.write(line.encode('ascii')+b'\n')
        sink.flush()

    def segment(s):
        return dict(start=float(s.start),end=float(s.end),text=str(s.text),
                    words=[dict(start=float(w.start),end=float(w.end),word=str(w.word))
                           for w in (getattr(s,'words',None) or ())],
                    no_speech_prob=float(s.no_speech_prob),avg_logprob=float(s.avg_logprob),
                    compression_ratio=float(s.compression_ratio))

    try:
        with open(os.devnull,'w') as quiet,redirect_stdout(quiet),ExitStack() as resources:
            import numpy as np
            folder=gpu_directory(base)
            libraries,compute=cuda_runtime(folder)
            resources.callback(libraries.close)
            if vram_available(folder)<(1664 if mode in ('turbo','anime') else 1024)*1024**2:
                send({'error':'vram'})
                return
            model=load_speech(base/'models',mode,2,'cuda',compute)
            send({'ready':True})
            while True:
                header=source.readline(65536)
                if not header:return
                if not header.endswith(b'\n'):raise ValueError()
                request=json.loads(header.decode('utf-8'))
                size,kwargs=request['size'],request['kwargs']
                if (type(size) is not int or not 0<size<=32*RATE*4 or size%4
                        or not isinstance(kwargs,dict) or 'audio' in kwargs):
                    raise ValueError()
                # An unbuffered pipe may deliver the PCM in multiple reads.
                payload=bytearray()
                while len(payload)<size:
                    chunk=source.read(size-len(payload))
                    if not chunk:raise EOFError()
                    payload.extend(chunk)
                if vram_available(folder)<512*1024**2:
                    send({'error':'vram'})
                    return
                parts,info=model.transcribe(np.frombuffer(payload,dtype='<f4'),**kwargs)
                duration=float(info.duration_after_vad)
                send(dict(segments=[segment(s) for s in parts] if duration else [],
                          info=dict(duration_after_vad=duration,language=info.language,
                                    language_probability=float(getattr(info,'language_probability',0) or 0))))
    except BrokenPipeError:
        return
    except Exception as error:
        # Only expose a stable failure category, never paths or dialogue.
        oom=isinstance(error,MemoryError) or any(s in str(error).lower() for s in
                ('out of memory','cuda_error_out_of_memory','cublas_status_alloc_failed','cudnn_status_alloc_failed'))
        try:send({'error':'vram' if oom else 'engine'})
        except OSError:pass


if __name__=='__main__':
    if len(sys.argv)==4 and sys.argv[1]=='--gpu-helper':
        assist_main(Path(sys.argv[2]),sys.argv[3])
        sys.exit(0)
    path,track,status,lang,base,mode,*targets=sys.argv[1:]
    status=Path(status)
    try:
        if os.name=='nt':
            os.environ.update(KMP_AFFINITY='disabled',KMP_TOPOLOGY_METHOD='flat',OPENBLAS_NUM_THREADS='1',
                              KMP_BLOCKTIME='0',OMP_WAIT_POLICY='PASSIVE')
            import ctypes
            if len(targets)>1 and targets[1]=='balanced':
                ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(),0x4000)
        play(Path(path),int(track),status,lang,Path(base),mode,*(targets or ["zh"]))
    except Exception as e:
        atomic(status.with_suffix('.log'),traceback.format_exc())
        write_state(status,'字幕失败 · '+str(e).split('\n')[0][:100],error=True)
        sys.exit(1)
