"""Timed local subtitles. The MPC-HC clock is authoritative, including after seeks."""
import re,hashlib,json,math,os,sys,time,traceback
from pathlib import Path
import threading
import unicodedata
from functools import lru_cache
from contextlib import ExitStack
sys.path.insert(0,str(Path(__file__).resolve().parent))
from common import atomic,write_state,timestamp,Performance,export_metadata
from contextual import Translator,Jumped,target_name,TARGETS,RAW,shorten_loop,is_outro,canonical
from contextual import outro_kinds,repetition_count,sakura_clauses,_JA_PERSON
from download import check,gpu_directory,gpu_ready,translation_cuda
SPAN=18
AHEAD=5
RATE=16000
RECALL='speech236'
ANIME_REVISION='anime238'
JP_TIMING_REVISION='jp238'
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
        left,right=max(first,a-pad),min(last,b+pad)
        # After a long gap the recurrent detector can wake up on the
        # second syllable of a noun. Preserve the weak onset in the
        # recognizer input, keeping the detected display times intact.
        if a-first>=2*RATE and b-a>=.50*RATE and last-b>=.45*RATE:
            left=a-round(.42*RATE)
            right=b+round(.30*RATE)
        clip=audio[left:right]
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
    return any(getattr(s,'no_speech_prob',0.)>.42 or getattr(s,'avg_logprob',0.)<-.85
               or getattr(s,'compression_ratio',0)>=2.4 for s in segments)

def uncertain_sound(segment):
    """Weak repeated vowel noises, not ordinary replies or spoken words."""
    if getattr(segment,'avg_logprob',0.)>-.80:return False
    text=canonical(getattr(segment,'text',''))
    return bool(re.fullmatch(r'([あぁアァうぅウゥ])(?:[っッ]?\1)+[っッ]?|[くぐふはクグフハ][っッ]',text))

def quiet_reply_copy(audio):
    """Limit gain changes near transients. Never raise digital silence."""
    import numpy as np
    if len(audio)<RATE//4:return audio
    width=RATE//20
    peaks=np.maximum.reduceat(np.abs(audio),np.arange(0,len(audio),width))
    local=np.lib.stride_tricks.sliding_window_view(np.pad(peaks,(2,2)),5).max(axis=1)
    gains=np.where(local>.0005,np.clip(.35/np.maximum(.001,local),1.,18.),1.)
    envelope=np.interp(np.arange(len(audio)),np.arange(len(gains))*width+width//2,gains)
    return (audio*envelope).astype('f')

def covered_anime_sound(start,end,events,*,denoised):
    """Avoid spending another full encoder pass on one short noise burst.

    Noise suppression gets a second chance on real words and long speech.
    A new onset or a substantially longer stretch of voice always wins.
    """
    for a,b,noise in events:
        if denoised and (not noise or b-a>.90):continue
        if start<a-.07 or end>b+.07 or b-a>2.:continue
        overlap=min(end,b)-max(start,a)
        # Two Silero hops of padding can be most of a short sound. Never
        # treat a new neighbouring burst as the same event.
        if overlap>=.84*(end-start) or (noise and overlap>=max(.16,end-start-.064)-1e-6):return True
    return False

def anime_mimic(text,segments,duration):
    """Slow, low-confidence repeated sound syllables with no lexical cue."""
    if duration<2. or not segments or any(getattr(s,'avg_logprob',0)>-.5 for s in segments):return False
    key=canonical(text)
    # A nasal mora inside an onomatopoeia can look like a particle.
    # Require a long repeated pattern, pauses and no lexical evidence.
    if (duration>=3. and len(key)<=2.*duration and re.fullmatch(r'([ぁ-ん]{2})\1{3,}',key)
            and all(ch in SOUND_KANA or ch=='も' for ch in key)
            and text.count('…')>=2 and not re.search('[?!！？]',text)
            and key[:2] not in JA_REPLIES and not _EVIDENCE_RE.search(text)):return True
    if len(key)>1.65*duration or re.search(r'[?？]',text):return False
    # In a contracted sound such as に + small ゃ, the に is part of
    # the same syllable. Do not count it as a grammatical particle.
    if re.fullmatch(r'([ぁ-ん]に[ゃゅょ])\1{1,3}',key):return True
    if _has_evidence_of_language(text):return False
    return bool(re.fullmatch(r'([ぁ-ん]{2,4})\1{1,3}',key) and key[:len(key)//2] not in JA_REPLIES)

def anime_quiet_replies(audio,offset,lo,hi,rows):
    """Restart Silero on short holes between confirmed dialogue.

    The recurrent detector sometimes tracks a loud voice and completely
    misses a quiet reply. Only decode a sustained new voice away from the
    edges of a known cue. A scene of music alone cannot enable this pass.
    """
    if not rows:return
    import numpy as np
    from faster_whisper.vad import get_vad_model
    cursor=lo
    previous=None
    for row in [*rows,(hi,hi,'')]:
        start,end,text=row
        left=cursor
        cursor=max(cursor,end)
        prior=previous
        previous=row
        if not .72<=start-left<=4.5:continue
        if not any(r and len(canonical(r[2]))>=3 and r[1]-r[0]>=.48 for r in (prior,row)):continue
        a=max(0,round((left-offset)*RATE))
        b=min(len(audio),round((start-offset)*RATE))
        clip=audio[a:b]
        if len(clip)<.70*RATE or not background_present(clip):continue
        boosted=quiet_reply_copy(clip)
        scores=get_vad_model()(np.pad(boosted,(0,(-len(boosted))%512)))
        voiced=np.flatnonzero(scores>=.55)
        minimum,peak=9,.70
        if len(voiced)<minimum:
            # Starting the detector in silence sometimes misses a whisper.
            # Let only Silero see up to one second of the preceding turn.
            # None of that audio is decoded as part of the new reply.
            context=min(32,a//512)
            if not prior or context<16:continue
            warm=quiet_reply_copy(audio[a-context*512:b])
            scores=get_vad_model()(np.pad(warm,(0,(-len(warm))%512)))[context:]
            voiced=np.flatnonzero(scores>=.55)
            minimum,peak=12,.80
        if len(voiced)<minimum:continue
        parts=np.split(voiced,np.flatnonzero(np.diff(voiced)>6)+1)
        for index,part in enumerate(parts):
            if len(part)<minimum or scores[part].max()<peak:continue
            first,last=int(part[0])*512,min(len(clip),int(part[-1]+1)*512)
            if prior and first<.09*RATE:continue
            if text and len(clip)-last<.064*RATE and last-first<.48*RATE:continue
            # A second speaker may start before the main pass detected
            # them. Never claim the edge of that neighbour or the next slot.
            x=left+first/RATE
            y=min(start,left+last/RATE)
            if y-x<.24:continue
            prev_end=int(parts[index-1][-1]+1)*512 if index else 0
            next_start=int(parts[index+1][0])*512 if index+1<len(parts) else len(clip)
            isolated=(.32*RATE<=last-first<=.80*RATE and
                      first-prev_end>=.38*RATE and next_start-last>=.32*RATE)
            if isolated:
                # Preserve weak onsets and normalize just this copy, when
                # both flanks are clear of every other detected voice.
                band=clip[max(prev_end,first-round(.70*RATE)):min(next_start,last+round(.55*RATE))]
                band=quiet_reply_copy(band)
            else:
                band=clip[max(prev_end,first-round(.32*RATE)):min(next_start,last+round(.24*RATE))]
            yield band,round(x,3),round(y,3)

ACKNOWLEDGEMENTS=frozenset(('はい','ええ','いや','いえ','いいえ','うん','そう','ううん','いえいえ','はあい','なるほど','ちがう'))

def _bracket_reply(whole,previous,following):
    """Extract a short acknowledgement, never a new claim or actor.

    Both flanks must match the independent decodes. At file start there
    is only a right flank, so require a longer, unique match there.
    """
    def key(text):
        return canonical(text).translate(str.maketrans('ぁぃぅぇぉ','あいうえお'))
    seq,left,right=map(key,(whole,previous,following))
    if (len(right)<(5 if left else 9) or not seq.startswith(left)
            or left and (len(left)<5 or seq.count(left)!=1)):return ''
    if (not left and len(right)>=10 and right[-1] in 'なよね' and seq.endswith(right[:-1])):
        # A trailing particle can disappear when the full sentence is
        # replayed. It is not part of the answer or the required prefix.
        right=right[:-1]
    if not seq.endswith(right) or seq.count(right)!=1:return ''
    answer=seq[len(left):-len(right)]
    if not 2<=len(answer)<=6 or answer in left or answer in right:return ''
    if answer not in ACKNOWLEDGEMENTS:
        mid=len(answer)//2
        if mid<2 or answer[:mid]!=answer[mid:] or answer[:mid] not in ACKNOWLEDGEMENTS:return ''
    if (previous and answer.startswith(left[-2:])) or answer.endswith(right[:2]):return ''
    if re.search(r'[?？]',whole) or japanese_clean(answer)!=answer:return ''
    return answer

def anime_bound_reply(audio,offset,lo,hi,rows,holes,decode):
    """A single natural-context retry for a VAD-supported empty answer.

    Use only original samples and no text prompt. Neither anchor's words
    or display times can be changed by this pass.
    """
    for a,b in holes:
        if not .35<=b-a<=1.8 or any(x<b and a<y for x,y,_ in rows):continue
        lead=next((r for r in reversed(rows) if r[1]<=a),None)
        tail=next((r for r in rows if b<=r[0]),None)
        if not tail or tail[0]-b>1.25 or tail[1]-tail[0]<1.:continue
        before=lead[2] if lead else ''
        if lead:
            if a-lead[1]>1.25 or a-lead[0]>4 or len(canonical(before))<5:continue
        elif lo>0 or a>.4 or b-a<.65:continue
        if len(canonical(tail[2]))<(5 if lead else 9):continue
        # Avoid assigning one answer to either of two plausible onsets.
        if sum(1 for x,y in holes if x>=(lead[1] if lead else lo) and y<=tail[0])!=1:continue
        left=max(lo,(lead[0] if lead else a)-.32)
        right=min(hi,tail[1]+.20)
        if right-left>9:continue
        clip=audio[max(0,round((left-offset)*RATE)):round((right-offset)*RATE)]
        parts=decode(lift_quiet_audio(clip))
        if len(parts)!=1 or parts[0].avg_logprob<-.4 or parts[0].no_speech_prob>.25:break
        whole=parts[0].text.strip()
        if is_outro(whole) or outro_kinds(whole) or shorten_loop(whole)!=whole:break
        answer=_bracket_reply(whole,before,tail[2])
        if answer:return merge_anime_retries(rows,[[a,b,answer]])
        break
    return rows

def anime_clipped_words(audio,offset,rows,decode):
    """Recheck impossibly fast lexical cues in the gaps between two turns.

    A late onset and an early offset can reduce an entire soft question
    to a few frames. Require voice on *both* sides and a matching core
    in an independent reading. The boosted signal is for Silero only.
    """
    import numpy as np
    for i in range(1,len(rows)-1):
        a,b,text=rows[i]
        key=canonical(text)
        if b-a>.32 or len(key)<max(3,12*(b-a)) or key in JA_REPLIES:continue
        left=max(rows[i-1][1],a-2.)
        right=min(rows[i+1][0],b+1.)
        if a-left<.65 or right-b<.55:continue
        clip=audio[max(0,round((left-offset)*RATE)):round((right-offset)*RATE)]
        if len(clip)<RATE or not background_present(clip):continue
        from faster_whisper.vad import get_vad_model
        probe=quiet_reply_copy(clip)
        scores=get_vad_model()(np.pad(probe,(0,(-len(probe))%512)))
        start,end=round((a-left)/.032),round((b-left)/.032)
        voiced=np.flatnonzero(scores>=.50)
        head=voiced[voiced<start-4]
        tail=voiced[voiced>=end+4]
        if len(head)<3 or len(tail)<5 or scores[head].max()<.68 or scores[tail].max()<.70:continue
        if not np.any((voiced>=start-4)&(voiced<end+4)):continue
        first=round(max(left,left+.032*int(head[0])-.05),3)
        last=round(min(right,left+.032*int(tail[-1])+.11),3)
        # Voice alone does not indicate a continuation. A strong change
        # of speaker on either side vetoes this repair before decoding.
        if voice_change(audio,offset,first,a,a,b) or voice_change(audio,offset,a,b,b,last):continue
        # One extra call per slot at most. No alignment or preceding prompt.
        parts=decode(lift_quiet_audio(clip))
        if len(parts)!=1 or parts[0].avg_logprob<-.55 or parts[0].no_speech_prob>.3:break
        alt=parts[0].text.strip()
        other=canonical(alt)
        if (other.count(key)!=1 or is_outro(alt) or outro_kinds(alt) or shorten_loop(alt)!=alt
                or japanese_clean(alt)!=alt or re.search(r'[。？?!！].',alt)
                or bool(re.search(r'[？?]',text))!=bool(re.search(r'[？?]',alt))):break
        before,after=other.split(key)
        if not (0<len(before)<=6 and 0<len(after)<=5):break
        if re.search(r'ない|なかった|ません|嫌|いや|だめ|ダメ|私|僕|俺|君|彼|あなた|お前|[0-9一二三四五六七八九十]',before+after):break
        if any(len(w)>=2 and w in canonical(r[2]) for w,r in ((before,rows[i-1]),(after,rows[i+1]))):break
        replacement=[first,last,alt]
        merged=merge_anime_retries(rows[:i]+rows[i+1:],[replacement])
        if replacement in merged:return merged
        break
    return rows

def anime_link(audio,offset,rows,confidence,decode):
    """Check a weak linking word from both sides of a long pause.

    Amplifying every peak can mask a word under a transient. Use the
    original levelled signal here. Both readings must independently keep
    their entire neighbouring utterance and agree on just one link.
    """
    import numpy as np
    from faster_whisper.vad import get_vad_model
    for i in range(1,len(rows)):
        x,a,left=rows[i-1]
        b,y,right=rows[i]
        if not 1.6<=b-a<=4. or y-x>7.:continue
        if any(confidence.get(tuple(row)) is None or confidence[tuple(row)]<-.35 for row in rows[i-1:i+1]):continue
        start,end=canonical(left),canonical(right)
        if (len(start)<6 or len(end)<4 or len(left)+len(right)>38
                or re.search(r'[?!？！「」『』]',left+right)):continue
        gap=audio[max(0,round((a-offset)*RATE)):round((b-offset)*RATE)]
        if not background_present(gap):continue
        probs=get_vad_model()(np.pad(gap,(0,(-len(gap))%512)))
        peaks=np.flatnonzero(probs>=.30)
        if len(peaks)<5:continue
        candidates=[]
        for hit in np.split(peaks,np.flatnonzero(np.diff(peaks)>3)+1):
            if len(hit)<5 or probs[hit].max()<.60:continue
            u=round(a+int(hit[0])*.032,3)
            v=round(a+(int(hit[-1])+1)*.032,3)
            if u-a>=.36 and b-v>=.38 and .16<=round(v-u,3)<=.70:
                candidates.append((u,v))
        if len(candidates)!=1:continue
        u,v=candidates[0]
        def hear(first,last):
            clip=audio[max(0,round((first-offset)*RATE)):round((last-offset)*RATE)]
            parts=decode(lift_quiet_audio(clip))
            if len(parts)!=1 or parts[0].avg_logprob<-.30 or parts[0].no_speech_prob>.20:return ''
            text=parts[0].text.strip()
            if re.search(r'[?？!！「」『』]',text) or is_outro(text) or outro_kinds(text):return ''
            return canonical(text)
        # Reject a missing subject or changed negative even when the last
        # few words match. Never introduce a new actor or a verb.
        before=hear(max(x-.40,rows[i-2][1] if i>1 else offset),v+.10)
        if not before.startswith(start):break
        link=before[len(start):]
        if (link not in ('けど','けれど','だけど','でも','しかし','だから','そして','それで','なのに','ところが')
                or start.endswith(link) or end.startswith(link)):break
        after=hear(u-.32,min(y+.24,rows[i+1][0] if i+1<len(rows) else y+.24))
        if after!=link+end:break
        return rows[:i]+[[round(u-.08,3),round(v+.16,3),link]]+rows[i:]
    return rows

def anime_echo(audio,offset,rows,confidence,decode):
    """Check an uncertain repeated loanword against the two original turns.

    Only spelling may change. The first speaker, both times and every
    surrounding word of the second speaker must remain as heard.
    """
    from difflib import SequenceMatcher
    for i in range(1,len(rows)):
        x,y,prior=rows[i-1]
        a,b,line=rows[i]
        strong=confidence.get((x,y,prior))
        weak=confidence.get((a,b,line))
        if strong is None or weak is None or not (-.35<=strong and -.80<=weak<=-.40 and strong-weak>=.15):continue
        if not (0<=a-y<=.44 and 1.<=y-x and 1.<=b-a and b-x<=7.5):continue
        word=re.search(r'(?<![ァ-ヶー])([ァ-ヶー]{5,14})(?:みたいな?|みたいに|とかね?|って|という|だよ|です|なんです)[。、…]?$',prior)
        echo=re.fullmatch(r'([ァ-ヶー]{5,14})([、,，…].+)',line)
        if not word or not echo:continue
        first,second=word[1],echo[1]
        if (first==second or first[-2:]!=second[-2:] or abs(len(first)-len(second))>1
                or SequenceMatcher(None,first,second).ratio()<.63):continue
        # Names, corrections, quotations and lists are particularly prone
        # to false agreement. Do not normalize these.
        if (re.search(r'[「」『』・0-9０-９]|さん|さま|様|先生|違[うい]|じゃな|ではな|なくて|いや|訂正',prior+line)
                or re.search(r'[ァ-ヶー]{3}',prior[:word.start()]+echo[2])
                or len(canonical(echo[2]))<5):continue
        if voiced_seconds(a,min(b,a+.85),audio,offset,.42)<.16:continue
        left=max(0,round((x-offset-.20)*RATE))
        right=round((b-offset+.20)*RATE)
        # At most one joint pass. No term or preceding text is prompted.
        parts=decode(lift_quiet_audio(audio[left:right]))
        if (len(parts)!=1 or parts[0].avg_logprob<max(-.32,weak+.15) or parts[0].no_speech_prob>.15):break
        whole=parts[0].text.strip()
        if whole.count(first)!=2 or not re.search(r'[。？！?!、…]'+re.escape(first)+r'[。、,，…]',whole):break
        def key(s):
            return canonical(s).translate(str.maketrans('ぁぃぅぇぉ','あいうえお'))
        fixed=first+echo[2]
        anchors=[key(prior)]
        if anchors[0].endswith('みたいな'):anchors.append(anchors[0][:-1])
        if key(whole) not in [v+key(fixed) for v in anchors]:break
        return rows[:i]+[[a,b,fixed]]+rows[i+1:]
    return rows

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
    return _merge_speech_spans(hits)

def _merge_speech_spans(hits):
    # Join overlapping padding, but do not discard shorter replies.
    merged=[]
    for a,b in sorted(hits):
        if merged and a<=merged[-1][1]:
            merged[-1]=(merged[-1][0],max(b,merged[-1][1]))
        else:merged.append((a,b))
    return merged

def japanese_gaps(audio,offset,lo,hi,rows,gaps):
    """Recover soft turns missed by the long-running Silero state.

    Re-run only the detector with local gain. Add a non-overlapping voice
    core to the ordinary retry list before grouping it. The decoder still
    hears original speech in chronological order and on its native clock.
    """
    additions=[]
    for _,start,end in anime_quiet_replies(audio,offset,lo,hi,rows):
        if end-start<.32:continue
        a,b=round((start-offset)*RATE),round((end-offset)*RATE)
        if any(min(b,y)-max(a,x)>.15*(b-a) for x,y in gaps):continue
        left=max([lo]+[y for x,y,_ in rows if y<=start])
        right=min([hi]+[x for x,y,_ in rows if x>=end])
        # A rounded detector peak must not reach into the next speaker.
        if any(x<end and y>start for x,y,_ in rows):continue
        u=max(0,round((max(left,start-.32)-offset)*RATE))
        v=min(len(audio),round((min(right,end+.24)-offset)*RATE))
        if v>u:additions.append((u,v))
    return _merge_speech_spans(gaps+additions) if additions else gaps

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

def dialogue_windows(gaps):
    """Share a Japanese gap decode while retaining the intervening audio.

    The regular slots are 18 seconds. Never turn the gap list into a
    compressed waveform or join the trailing and leading edges of a seek.
    Every original island is still checked separately at its own time.
    """
    batch=[]
    for a,b in gaps:
        # A brief reply across several seconds of *already transcribed*
        # conversation is often dropped by the longer decode. Keep a
        # complete answer of its own apart from that distant utterance.
        separate=(batch and .36*RATE<=b-a<=RATE and a-batch[-1][1]>3*RATE
                  and batch[-1][1]-batch[-1][0]>=1.5*RATE)
        if batch and (separate or a-batch[-1][1]>4*RATE or b-batch[0][0]>20*RATE):
            yield batch
            batch=[]
        batch.append((a,b))
    if batch:yield batch

def _lexical_words(segment):
    # Some alignments contain only the time bounds of a phrase. Use the
    # original segment text in that case. Never concatenate a partial list.
    words=getattr(segment,'words',None) or ()
    return words if all(isinstance(getattr(w,'word',None),str) for w in words) else ()

def _implausible_retry_token(segment,length):
    """A long single-token phrase sometimes extends beyond all input.

    This checks the full decoded waveform, not the individual VAD island
    within it. A clipped but genuine phrase can span several islands.
    """
    words=_lexical_words(segment)
    if not words or len(words)!=1:return False
    w=words[0]
    probability=getattr(w,'probability',None)
    if probability is None or probability>=.35 or w.end<=length+.08:return False
    key=canonical(w.word)
    return (len(key)>=7 and len(key)>18*length and
            bool(re.fullmatch(r'[ぁ-んァ-ヶー]+',key)))

def collapsed_alignment(segment,origin,audio,offset):
    """Reject a guessed multi-syllable phrase attached to an unvoiced edge.

    The encoder can report almost zero no-speech probability on breath.
    Do not use that probability alone. Check the early token scores, the
    number of missing time spans, syllable rate and a fresh local VAD.
    """
    score=getattr(segment,'avg_logprob',None)
    if audio is None or score is None or score>-.80:return False
    words=[w for w in _lexical_words(segment) if canonical(w.word)]
    if len(words)<3 or sum(w.end<=w.start+.005 for w in words)<2:return False
    weak=[getattr(w,'probability',None) for w in words[:2]]
    if not any(p is not None and p<.18 for p in weak):return False
    key=canonical(''.join(w.word for w in words))
    if len(key)<5 or not re.fullmatch(r'[ぁ-んァ-ヶー]+',key):return False
    a,b=origin+words[0].start,origin+words[-1].end
    if b-a>.85 or len(key)<9*(b-a):return False
    return voiced_seconds(a,b,audio,offset,.28)<.064

def speculative_verb(segment):
    # An inflection can have near-certain probability even if the decoder
    # guessed the entire action. Never insert a very low-confidence stem
    # as a new Japanese turn on the strength of its suffix alone.
    words=_lexical_words(segment)
    if not words or len(words)!=2 or getattr(segment,'avg_logprob',0.)>-.55:return False
    first,last=words
    p=getattr(first,'probability',None)
    if p is None or p>=.01 or first.end-first.start<.48:return False
    if last.end-first.start<.9 or not re.fullmatch(r'[一-龯][ぁ-ん]{0,2}',canonical(first.word)):return False
    return canonical(last.word) in ('る','った','た','ます','て','う','ろ','い','き','く','す','たい')

def retry_rows(segments,window,audio,offset,lo,hi,lang):
    """Assign each word to its own gap, never to the intervening context."""
    left,right=window[0][0],window[-1][1]
    origin=offset+left/RATE
    if lang=='ja':
        segments=[s for s in segments if not (speculative_verb(s) or collapsed_alignment(s,origin,audio,offset))]
    for a,b in window:
        short=(b-a)<RATE*.52
        confident=[s for s in segments if s.no_speech_prob<=(.42 if short else .60)
                   and s.avg_logprob>=(-.78 if short else -1.0)
                   and getattr(s,'compression_ratio',0)<2.4
                   and not (lang=='ja' and (uncertain_sound(s) or _implausible_retry_token(s,(right-left)/RATE)))
                   # Without word timestamps an entire segment from another
                   # speaker must not be squeezed into a short gap.
                   and (len(window)==1 or _lexical_words(s) or
                        (s.start>=(a-left)/RATE-.04 and s.end<=(b-left)/RATE+.04))]
        # phrases clips by word midpoint before grouping, so two replies
        # never become a single cue across an already covered interval.
        start,end=max(lo,offset+a/RATE),min(hi,offset+b/RATE)
        for row in phrases(confident,origin,start,end,audio[left:right],lang):
            if shorten_loop(row[2])==row[2]:yield row

def _confirmed_boundary(part,following,known,origin,start,end,finish,audio,offset):
    """A missing phrase can make the next line start much too early.

    Reclaim its leading time only when both decodes agree on the full
    following line and its ending. Never shorten a different speaker's
    words to fit a guess from the retry.
    """
    words=_lexical_words(following)
    if not words or following.avg_logprob<-.65 or following.no_speech_prob>.30:
        return
    key=canonical(''.join(w.word for w in words))
    if len(key)<5 or len(words)<3 or len(part.words)<3:return
    if not -.001<=origin+words[0].start-end<=.12:return
    if any(w.start>w.end or w.end-w.start>1.65 for w in words):return
    if any(w.start-v.end>.42 for v,w in zip(words,words[1:])):return
    if any(sum(getattr(w,'probability',0) or 0 for w in seq)<len(seq)*.70
           for seq in (part.words,words)):return
    overlap=[i for i,(x,y,_) in enumerate(known) if x<end-.001 and y>start+.001]
    if len(overlap)!=1:return
    i=overlap[0]
    x,y,text=known[i]
    if (not start+.09<=x or not .25<=end-x<=1.55 or y-end<.5 or y>finish+.001
        or abs(y-origin-words[-1].end)>.17 or canonical(text)!=key):return
    if audio is None or voiced_seconds(x,end,audio,offset,.45)<.16:return
    return i

def intact_replies(extra,segments,window,known,audio,offset,lo,hi):
    """Keep a supported Japanese phrase if VAD only found a word inside it.

    A batched retry includes the audio between several speech islands. The
    islands can belong to the same sentence. Only extend a timed word that
    passed retry_rows. An overlapping line must be independently confirmed
    at a corrected boundary. Never extend past another speaker or slot.
    """
    if len(window)<2 or not extra:return extra
    first,last=window[0][0],window[-1][1]
    origin=offset+first/RATE
    finish=min(hi,offset+last/RATE)
    out=extra[:]
    for index,part in enumerate(segments):
        words=_lexical_words(part)
        if (not words or len(words)<2 or part.avg_logprob<-.72 or part.no_speech_prob>.38
            or getattr(part,'compression_ratio',0)>=2.4):continue
        # A long time jump between words is not a recoverable clipped phrase.
        if any(w.end<w.start or w.end-w.start>1.65 for w in words):continue
        if any(b.start-a.end>.50 for a,b in zip(words,words[1:])):continue
        a,b=origin+words[0].start,origin+words[-1].end
        if a<max(lo,origin)-.001 or b>finish+.001 or not .28<=b-a<=4.5:continue
        full=''.join(w.word for w in words).strip()
        key=canonical(full)
        if (not 3<=len(key)<=32 or not japanese_clean(full) or is_outro(full)
            or _outro_tail(full) or shorten_loop(full)!=full or pure_loop(full)):continue
        hits=[r for r in out if r[0]<b-.001 and r[1]>a+.001]
        if not hits or any(x<a-.001 or y>b+.001 or not canonical(t)
                           or canonical(t) not in key for x,y,t in hits):continue
        if ''.join(canonical(r[2]) for r in hits)==key:continue
        repaired=list(phrases([part],origin,max(lo,origin),finish,audio[first:last],'ja'))
        if not repaired or ''.join(canonical(r[2]) for r in repaired)!=key:continue
        if any(x<b-.001 and y>a+.001 for x,y,_ in known):
            if index+1>=len(segments) or len(repaired)!=1:continue
            pos=_confirmed_boundary(part,segments[index+1],known,origin,a,b,finish,audio,offset)
            if pos is None:continue
            known[pos]=[repaired[-1][1],known[pos][1],known[pos][2]]
        out=[r for r in out if r not in hits]+repaired
    return sorted(out,key=lambda r:r[0])

def clean_japanese_retry(rows,segments,known,origin):
    """Keep spoken answers, reject cut word ends and unvoiced decoder loops."""
    if not rows:return rows
    raw=[getattr(s,'text','') or ''.join(w.word for w in _lexical_words(s)) for s in segments]
    sounds=list(filter(None,map(canonical,raw)))
    if (not known and len(sounds)>=4 and len(set(sounds))==1
        and sounds[0] in ('ん','ン','あ','ア','う','ウ','ぁ','ぅ')
        and not any(re.search('[？?!！]',line) for line in raw)):
        # One padded decode may emit an entire series of identical vowels,
        # including zero-length tokens. Don't turn it into many replies.
        return []
    retained=[]
    for a,b,text in rows:
        key=canonical(text)
        if key in JA_REPLIES or not key:
            retained.append([a,b,text])
            continue
        for part in segments:
            words=_lexical_words(part)
            if not words or origin+words[-1].end<=a or origin+words[0].start>=b:continue
            whole=canonical(''.join(w.word for w in words))
            if not whole or key==whole:continue
            # Japanese word alignment can split a single conjugated verb
            # across tokens. Its final kana alone isn't another speaker.
            if (b-a<=.65 and len(key)==1 and whole.endswith(key)
                and origin+words[0].start<a-.01 and re.fullmatch('[るりれたてだでいくきけとつっしぞをが]',key)):
                text=''
                break
            repeats=repetition_count(whole)
            if repeats>=3 and whole.endswith(key):
                length=len(whole)//repeats
                if length>=2 and len(key)>length and len(key)%length:
                    # Keep the complete repetitions after a clipped syllable.
                    trim=len(key)%length
                    if canonical(text[trim:])==key[trim:]:text=text[trim:]
                    break
        if text:retained.append([a,b,text])
    return retained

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
    if gap<.30 and left.endswith('ません') and right.startswith(('でした','でし')):return False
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

def _decoder_loop(segment):
    """Catch pathological generation before alignment splits it into cues.

    Require both an unusually compressible segment and an impossible rate
    of identical words. A deliberate chant, repeated answer or number on
    its own is insufficient.
    """
    if getattr(segment,'compression_ratio',0)<3.5:return False
    key=canonical(getattr(segment,'text',''))
    duration=max(0.,getattr(segment,'end',0)-getattr(segment,'start',0))
    return len(key)>max(32,18*duration) and not key.isdecimal() and bool(
        re.search(r'(.{1,12}?)\1{7,}',key))

def _japanese_segments(segments):
    """Filter local decoder stalls without removing dialogue on either side."""
    segments=list(segments)
    if (len(segments)>=6 and all(getattr(part,'avg_logprob',0.)<-.45 for part in segments)
            and len({getattr(part,'text','').strip() for part in segments})==1
            and getattr(segments[0],'text','').strip() in ('ん','ン','あ','ア','う','ウ','ぁ','ぅ')
            and all(hasattr(part,'start') and hasattr(part,'end') for part in segments)
            and segments[-1].end-segments[0].start<.60*len(segments)):
        return []
    kept=[]
    run=[]
    def flush():
        if not run:return
        seconds=run[-1].end-run[0].start
        if len(run)<4 or seconds>.36*len(run):kept.extend(run)
        run.clear()
    for part in segments:
        if _decoder_loop(part):
            flush()
            continue
        text=getattr(part,'text','').strip()
        # A weak, single-frame echo of the preceding interjection is
        # shorter than the detector's minimum possible reply. Do not
        # merge or discard separately timed, fully supported answers.
        words=getattr(part,'words',None)
        if kept and words and len(words)==1 and canonical(text) in ('ん','ン','あ','ア','え','エ'):
            w=words[0]
            p=getattr(w,'probability',None)
            if (p is not None and p<.12 and 0<w.end-w.start<=.04
                and canonical(getattr(kept[-1],'text',''))==canonical(text)
                and 0<=w.start-getattr(kept[-1],'end',-100.)<.9):
                continue
        if (text not in ('ん','ン','あ','ア','う','ウ','ぁ','ぅ')
              or getattr(part,'avg_logprob',0.)>-.60
              or not hasattr(part,'start') or not hasattr(part,'end')):
            flush()
            kept.append(part)
            continue
        if run and (run[-1].text.strip()!=text or part.start-run[-1].end>.12):flush()
        run.append(part)
    flush()
    return kept

def speech_evidence(segments,audio,origin):
    """Silero rechecks only uncertain recognitions, never every word.

    Word alignments exclude neighbouring padded speech. Removing a phantom
    here allows the regular gap pass to recover the actual dialogue.
    """
    for seg in _japanese_segments(segments):
        if uncertain_sound(seg) or collapsed_alignment(seg,origin,audio,origin):continue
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


# SenseVoiceSmall by Alibaba FunASR. Offline CPU cross-check for Japanese
# only, using the optional, independently verified k2-fsa ONNX release.
@lru_cache(maxsize=1)
def _sense_filter():
    import numpy as np
    # 80 triangular Kaldi mel bands, 20 Hz to Nyquist (16 kHz input).
    scale=np.linspace(np.log1p(20/700),np.log1p(8000/700),82)
    hz=np.arange(256)*RATE/512
    f=np.log1p(hz/700)[:,None]
    return np.maximum(0.,1.-np.abs((f-scale[1:-1])/(scale[1]-scale[0]))).astype('f')

def _sense_features(audio):
    import numpy as np
    # The exported graph expects seven stacked 25 ms frames every 60 ms.
    frames=np.lib.stride_tricks.sliding_window_view(audio,400)[::160]*np.float32(32768.)
    frames-=frames.mean(axis=1,keepdims=True)
    x=frames.copy()
    x[:,1:]-=.97*frames[:,:-1]
    x[:,0]*=.03
    x*=np.hamming(400).astype('f')
    power=np.abs(np.fft.rfft(x,512,axis=1)[:,:-1])**2
    band=power.astype('f')@_sense_filter()
    bands=np.log(np.maximum(np.finfo('f').eps,band))
    pad=np.pad(bands,((3,3),(0,0)),mode='edge')
    stacked=np.lib.stride_tricks.sliding_window_view(pad,7,axis=0)[::6]
    return stacked.transpose(0,2,1).reshape(-1,560)

def _weak_kana(segments,origin,lo,hi):
    """Candidate locations only. Never drop a turn just for low confidence."""
    for seg in segments:
        words=_lexical_words(seg)
        if len(words)<6 or getattr(seg,'avg_logprob',0)>-.5:continue
        key=canonical(seg.text)
        if (not re.fullmatch(r'[ぁ-ん]{7,18}',key) or re.search(r'[!?！？「」]|ない|なかった|ません|です|ます|いや|だめ|あなた|わたし|おれ|ぼく',seg.text)):continue
        a,b=origin+words[0].start,origin+words[-1].end
        if not (lo<=a<b<=hi and .65<=b-a<=2.75):continue
        p=[getattr(w,'probability',None) for w in words]
        if None in p or min(p)>.08 or sum(p)>.43*len(p) or sum(v<.25 for v in p)<2:continue
        yield round(a,3),round(b,3),key

def _partial_clause(weak,segments,origin):
    # A longer retry may disagree with a low-confidence string of kana.
    # Keep only a complete clause head before the confidence collapses.
    # Two additional acoustic checks must still confirm the exact words.
    for seg in segments:
        words=_lexical_words(seg)
        if len(words)<5 or seg.avg_logprob<-.8 or seg.no_speech_prob>.35:continue
        x,y=origin+words[0].start,origin+words[-1].end
        match=[r for r in weak if abs(r[0]-x)<.2 and abs(r[1]-y)<.25]
        if len(match)!=1:continue
        probs=[getattr(w,'probability',None) for w in words]
        if None in probs:continue
        for j in range(3,min(8,len(words)-1)):
            head=''.join(w.word for w in words[:j]).strip()
            if not re.fullmatch(r'[一-龯]{1,2}[ぁ-ん]{1,5}(?:ないと|たら|なら|けど|から|ても|ので|のに)',head):continue
            if re.search(r'[私僕俺君彼誰何嫌無不]|[一二三四五六七八九十]',head):continue
            if min(probs[1:j])<.60 or max(probs[1:j])<.86:continue
            if sum(probs[j:])>.38*(len(words)-j) or max(probs[j:])>.68:continue
            if head.endswith('ないと') and re.match('いけ|なら|だめ|ダメ|困る',''.join(w.word for w in words[j:])):continue
            end=origin+words[j-1].end
            if .32<=end-x<=1.55 and y-end>=.38:
                yield (*match[0],head,end)
                break

def _clause_peak(words,head,end):
    key=''.join(w for _,w,_ in words)
    if key.count(head)!=1 or key.split(head,1)[0] not in ('','あ','ねえ','ほら','もう','あの'):return
    start=key.index(head)
    # A token need not be a single kana. Count only complete token matches.
    j=0
    while j<len(words) and start>0:
        start-=len(words[j][1])
        j+=1
    if start:return
    k=j
    while k<len(words) and len(''.join(w for _,w,_ in words[j:k]))<len(head):k+=1
    group=words[j:k]
    if len(group)<4 or ''.join(w for _,w,_ in group)!=head:return
    scores=[p for _,_,p in group]
    if (min(scores)<.32 or sum(scores)<.58*len(scores) or min(scores[:2])<.82
            or abs(group[-1][0]-end)>.16 or any(not 0<t[0]-s[0]<=.24 for s,t in zip(group,group[1:]))):return
    return group[0][0],group[-1][0]


class SenseVoiceSmall:
    def __init__(self,folder,threads):
        import numpy as np
        import onnxruntime as ort
        ort.disable_telemetry_events()
        options=ort.SessionOptions()
        options.intra_op_num_threads=max(1,min(threads,2))
        options.inter_op_num_threads=1
        options.add_session_config_entry('session.intra_op.allow_spinning','0')
        self.model=ort.InferenceSession(str(folder/'model.int8.onnx'),options,providers=['CPUExecutionProvider'])
        info=self.model.get_modelmeta().custom_metadata_map
        self.mean=np.fromstring(info['neg_mean'],sep=',',dtype=np.float32)
        self.norm=np.fromstring(info['inv_stddev'],sep=',',dtype=np.float32)
        if self.mean.size!=560 or self.norm.size!=560:raise ValueError('请检查日语增强模型')
        self.tokens=['']*int(info['vocab_size'])
        for line in (folder/'tokens.txt').read_text('utf-8').splitlines():
            token,index=line.rsplit(' ',1)
            self.tokens[int(index)]=token.replace('▁',' ')

    def decode(self,audio):
        import numpy as np
        block=_sense_features(audio)
        inputs=dict(x=((block+self.mean)*self.norm)[None,:,:],x_length=np.array([len(block)],np.int32),
                    language=np.array([11],np.int32),text_norm=np.array([15],np.int32))
        values=self.model.run(None,inputs)[0][0]
        best=values.argmax(axis=-1)
        # Retain CTC peaks and their original timestamps. A blank between
        # two identical tokens distinguishes a repetition from a single peak.
        indices=np.flatnonzero((best>0) & (best!=np.r_[-1,best[:-1]]))
        matrix=values[indices]
        conf=1./np.exp(matrix-matrix.max(axis=1)[:,None]).sum(axis=1)
        tokens=[];tags=[]
        for i,p in zip(indices,conf):
            token=self.tokens[int(best[i])]
            if i<4:
                tags.append(token)
            elif not (token.startswith('<|') and token.endswith('|>')):
                tokens.append((round((int(i)-4)*.06,3),token,round(float(p),4)))
        return tokens,tags

    def listen(self,audio,offset,lo,hi):
        a=max(0,round((lo-offset-2)*RATE))
        b=min(len(audio),round((hi-offset+2)*RATE))
        if b-a<400:return []
        tokens,tags=self.decode(audio[a:b])
        return [tokens,tags,offset+a/RATE,offset+b/RATE]

    def recover(self,audio,offset,lo,hi,rows,check=lambda:None,clues=(),observation=None):
        a=max(0,round((lo-offset-2)*RATE))
        b=min(len(audio),round((hi-offset+2)*RATE))
        if b-a<400:return rows
        if observation and len(observation)==4 and observation[2:]==[offset+a/RATE,offset+b/RATE]:
            tokens,tags=observation[:2]
        else:
            tokens,tags=self.decode(audio[a:b])
            if observation is not None:observation[:]=[tokens,tags,offset+a/RATE,offset+b/RATE]
        if '<|ja|>' not in tags:return rows
        # Music can contain speech. Require a separate positive Whisper
        # result for those slots. Breath and sound effects cannot fill gaps.
        if '<|Speech|>' not in tags and not (rows and '<|BGM|>' in tags):return rows
        evidence=_ctc_spans(tokens,offset+a/RATE,lo,hi)
        result=ctc_recover(rows,evidence,audio,offset)
        if '<|Speech|>' not in tags:return result
        if clues:
            result=self._shared_clause(audio,offset,lo,hi,result,clues,check)
        return self._recheck(audio,offset,result,rows,check)

    def _shared_clause(self,audio,offset,lo,hi,rows,clues,check):
        # Only replace a single unreliable reading, never concatenate
        # different speaker turns. Ellipsis marks an unconfirmed ending.
        if len(set(clues))!=1:return rows
        x,y,key,head,end=clues[0]
        i=next((i for i,(a,b,t) in enumerate(rows) if abs(a-x)<.02 and abs(b-y)<.02
                and canonical(t)==key),None)
        if i is None or voiced_seconds(x,end,audio,offset,.38)<.24:return rows
        seen=set()
        peaks=[]
        for margin in (0.,1.2):
            a=max(0,round((lo-offset-margin)*RATE))
            b=min(len(audio),round((hi-offset+margin)*RATE))
            if b-a<400 or (a,b) in seen:return rows
            seen.add((a,b))
            check()
            values,tags=self.decode(audio[a:b])
            if '<|Speech|>' not in tags or '<|ja|>' not in tags:return rows
            words=[(round(offset+a/RATE+t,3),canonical(v),p) for t,v,p in values
                   if x-.04<=offset+a/RATE+t<y and canonical(v)]
            mark=_clause_peak(words,head,end)
            if not mark:return rows
            peaks.append(mark)
        if any(abs(f-s)>.12 for f,s in zip(*peaks)):return rows
        return rows[:i]+[[rows[i][0],rows[i][1],head+'…']]+rows[i+1:]

    def _short_reading(self,audio,offset,start,stop,lead,trail,gain):
        # Align the two edges to the 60 ms CTC grid independently of the
        # longer decoder's word boundaries. Never feed text to this pass.
        import math
        a=max(0,round((math.floor((start-lead)/.06)*.06-offset)*RATE))
        b=min(len(audio),round((math.ceil((stop+trail)/.06)*.06-offset)*RATE))
        if b-a<400:return []
        x=audio[a:b]
        tokens,tags=self.decode(quiet_reply_copy(x) if gain else x)
        if '<|Speech|>' not in tags or '<|ja|>' not in tags:return []
        return [(round(offset+a/RATE+t,3),canonical(w),p) for t,w,p in tokens
                if start-.03<=offset+a/RATE+t<stop and canonical(w)]

    def _recheck(self,audio,offset,rows,primary,check):
        """Bound the extra work to one acoustically supported event per slot.

        Three readings must agree on the complete response and its timing.
        They use different audio boundaries and gain, not independent models.
        """
        if not primary:return rows
        for i,(a,b,text) in enumerate(rows):
            key=canonical(text)
            if ([a,b,text] not in primary and .45<=b-a<=1.8
                and re.fullmatch(r'(?:もう少し|もっと|少し|ちょっと|もうちょっと|ちゃんと|ずっと)[こそど]',key)):
                # Test a clipped deictic. Only a final long vowel is eligible,
                # and every read must contain it inside the original timing.
                scores=[]
                for left,right,gain in ((.15,.70,True),(2.4,2.4,False),(3.,3.,True)):
                    check()
                    words=self._short_reading(audio,offset,a,b,left,right,gain)
                    if (not words or ''.join(w for _,w,_ in words)!=key+'う' or words[-1][1]!='う'
                            or min(p for _,_,p in words[:-1])<.60 or words[-1][2]<.42):return rows
                    scores.append(words[-1])
                if max(w[2] for w in scores)<.60 or max(w[0] for w in scores)-min(w[0] for w in scores)>.12:return rows
                if voiced_seconds(a,b,audio,offset,.28)<.16:return rows
                return rows[:i]+[[a,b,key+'う']]+rows[i+1:]
            if not i or len(key)<4:continue
            prev=rows[i-1]
            left=prev[1]
            repeated=(len(key)>=5 and text.endswith(('？','?')) and 1.<=b-a<=4.
                and any(0<a-end<8 and key==canonical(line) for start,end,line in rows[:i]))
            if repeated:
                # A quick answer can be assigned to the start of the second
                # question. Require its original onset plus the same lexical
                # stem of the question after it on every pass.
                if a-left<.24 or voiced_seconds(a,a+.46,audio,offset,.28)<.128:continue
                bounds=(a,b)
                views=((.18,.18,False),(.24,.60,True),(.12,.20,False))
            else:
                if not (.7<=a-left<=2.1 and len(canonical(prev[2]))>=4 and
                        prev[1]-prev[0]>=.55 and b-a>=.55 and not prev[2].endswith(('、',','))):continue
                if voiced_seconds(left,a,audio,offset,.28)<max(.32,(a-left)*.5):continue
                bounds=(left,a)
                views=((0.,0.,False),(.10,.05,False),(.22,.19,True))
            results=[]
            for lead,trail,gain in views:
                check()
                words=self._short_reading(audio,offset,*bounds,lead,trail,gain)
                # A peak on the preceding turn's terminal particle can
                # move one CTC hop into the gap. Require that exact ending
                # and a new onset. No arbitrary leading tokens are trimmed.
                if (not repeated and len(words)>2 and words[0][0]-left<=.06
                    and words[0][1] in ('ぜ','よ','ね','ぞ','さ','わ')
                    and canonical(prev[2]).endswith(words[0][1]) and words[1][0]-words[0][0]>.24):
                    words=words[1:]
                answer=_checked_answer(words,key if repeated else '')
                if not answer:return rows
                results.append(answer)
            agreed=_agree_answer(results,repeated)
            if not agreed:return rows
            start,end,reply=agreed
            if any(reply in canonical(t) for t in (prev[2],text)):return rows
            if repeated:
                if (not a-.03<=start<=a+.34 or not .30<=end-a<=.74 or b-end<.6
                        or voiced_seconds(a,end,audio,offset,.28)<.128):return rows
                replacement=[[a,end,reply],[end,b,text]]
                return rows[:i]+replacement+rows[i+1:]
            start=round(max(left,start-.20),3)
            end=round(min(a,end+.22),3)
            if not .36<=end-start<=1.15 or voiced_seconds(start,end,audio,offset,.45)<.16:return rows
            return rows[:i]+[[start,end,reply]]+rows[i:]
        return rows

def _checked_answer(words,question):
    if not words:return
    if question:
        j=next((k for k in range(1,min(5,len(words))) if ''.join(w for _,w,_ in words[k:]).startswith(question[:5])),None)
        if j is None:return
        anchor=words[j:j+5]
        if (sum(p for _,_,p in anchor)<.82*len(anchor)
                or not .05<=words[j][0]-words[j-1][0]<=.28):return
        end=words[j][0]
        words=words[:j]
    else:end=words[-1][0]
    answer=''.join(w for _,w,_ in words)
    if answer not in ('はい','うん','ええ','いや','いえ','いいえ','ううん','そう'):return
    if len(words)<2 or words[-1][0]-words[0][0]>.50 or min(p for _,_,p in words)<.50:return
    return words[0][0],end,answer,sum(p for _,_,p in words)/len(words)

def _agree_answer(readings,repeated):
    if len(readings)!=3 or len({r[2] for r in readings})!=1:return
    start,end,words,scores=zip(*readings)
    if max(start)-min(start)>.12 or max(end)-min(end)>.12:return
    if min(scores)<.57 or max(scores)<.70 or sum(scores)<(1.95 if repeated else 2.07):return
    return sorted(start)[1],sorted(end)[1],words[0]


def _ctc_spans(tokens,origin,lo,hi):
    # A CTC peak locates a syllable, not the start or end of a whole word.
    # Group before clipping so a cut cannot turn a partial word into a reply.
    groups=[]
    for start,token,prob in tokens:
        at=round(origin+start,3)
        word=token.strip()
        if not word:continue
        if not canonical(word):
            if groups and at-groups[-1][-1][0]<=.36:
                groups[-1][-1][1]+=word
            continue
        split=not groups
        if groups:
            prior=groups[-1]
            value=''.join(w[1] for w in prior)
            pause=round(at-prior[-1][0],3)
            split=(pause>.42 or at-prior[0][0]>=5.4 or
                   pause>=.30 and (prior[-1][2]<.68 or len(canonical(value))>=2 and not value.endswith(('っ','ッ','ー'))) or
                   value.endswith(('？','！','。','?','!')) or
                   pause>=.14 and value.endswith(('ます','でした','しよう','ません','でしょ','だろう','ですよね'))
                       and word not in ('か','ね','よ','な','け','が','の','で','ん') or
                   pause>=.09 and value in ('いや','うん','はい','いいえ','ううん') and word in ('ど','な','何','誰','そ','私','俺'))
        if split:groups.append([])
        groups[-1].append([at,word,prob])
    rows=[]
    for i,s in enumerate(groups):
        if s[0][0]<lo or s[-1][0]>=hi:continue
        a=max(lo,s[0][0]-.12)
        b=min(hi,s[-1][0]+.25)
        if i:a=max(a,(groups[i-1][-1][0]+s[0][0])/2)
        if i+1<len(groups):b=min(b,(s[-1][0]+groups[i+1][0][0])/2)
        raw=''.join(e[1] for e in s)
        key=canonical(raw)
        if len(key)<2 or b-a<.18 or is_outro(raw) or outro_kinds(raw):continue
        if (japanese_clean(raw)!=raw or shorten_loop(raw)!=raw or repetition_count(raw)>=3 or
            re.fullmatch(r'[あぁうぅえぇんっアァウゥエェンッー]+',key)):continue
        score=sum(e[2] for e in s)/len(s)
        if score<(.80 if len(key)<=2 else .69):continue
        # Avoid promoting a half-heard, trailing mora into a complete
        # standalone word. An uncertain particle after a clear stem is OK.
        if score<.8 and s[-1][2]<.55 and s[-1][1] not in ('も','か','に','が','は','を','ね','よ'):continue
        if any(p<.70 and re.search(r'私|僕|俺|君|彼|あんた|貴方|\d',t) for _,t,p in s):continue
        # The margin is for readability. Keep the actual lexical peaks so
        # trimming at a neighbouring subtitle cannot move words into a gap.
        rows.append([round(a,3),round(b,3),raw,round(score,4),s[0][0],s[-1][0]])
    return rows

def _ctc_expansion(hits,key,p):
    from difflib import SequenceMatcher
    src=''.join(canonical(r[2]) for r in hits)
    if not src or key in src:return False
    # A swallowed vowel can turn a colloquial negative into agreement.
    # Require an otherwise exact second reading of the entire utterance
    # and do not fuse separate speakers or override a real question.
    if (len(hits)==1 and p>=.85 and len(src)>=6 and not re.search('[！？!?。]',hits[0][2])
            and re.search(r'(?:わけ|訳|はず|筈|じゃ|でき|出来|知ら|しら|いけ|なら)ね[ぇえー]だろ',key)):
        # In this construction the trailing う in だろう is optional.
        # Do not normalize a neighbouring verb or any other vowel.
        short=re.sub(r'ね[ぇえー]だろう?',r'ねだろ',key,count=1)
        if short==re.sub(r'ねだろう',r'ねだろ',src,count=1):return True
    if len(key)<len(src)+2:return False
    # Never sacrifice a standalone answer, a number, a name, a negation
    # or a pronoun in exchange for a more fluent but different sentence.
    if any(canonical(r[2]) in JA_REPLIES-{'ん','あ','え'} for r in hits):return False
    if any(part not in key for part in re.findall(
        r'ない|なかった|ません|無理|違う|嫌|いや|だめ|ダメ|[私僕俺君彼]|あなた|お前|\d+|[一二三四五六七八九十]+|[一-龯ァ-ヶ]{2,}',src)):return False
    if len(hits)>1 and any(re.search(r'[。!?！？]',r[2]) and len(canonical(r[2]))>1 for r in hits[:-1]):return False
    if any(mark not in src for mark in re.findall(
            r'私|僕|俺|あなた|君|彼女?|お前|\d+|ない|なかった|ません|嫌|だめ|ダメ',key)):return False
    if len(src)<=2 and re.fullmatch('[なぞよさねんわかだあえっ]+',src):
        return p>=.86 and len(key)>=4
    if p<.79 or len(src)<2:return False
    if len(hits)==1:
        if re.search(r'[。！？!?]',hits[0][2]):return False
        # The alternative has to finish an incomplete phrase. A valid
        # completed verb is not an invitation to add a subject or object.
        return (key.startswith(src) and bool(re.search(
            r'(?:[がをはとの]|まで|から|ので|れば|たり|たら|ながら|ように)$',src)))
    if src in key:return True
    return len(hits)>=2 and len(src)>=6 and p>=.84 and SequenceMatcher(None,src,key).ratio()>=.72

def _earlier_conjunction(a,b,key,p,next_span,known,audio,offset):
    """Correct a late start without changing even one transcribed word."""
    if (p<.94 or not next_span or next_span[3]<.85 or audio is None
            or key not in ('けど','だけど','けれど','でも','しかし','だから','そして','それで','ところが')):return
    stem=canonical(next_span[2])
    if len(stem)<3 or not 0<=next_span[0]-b<=1.:return
    following=next((r for r in known if r[1]>a),None)
    if not following:return
    x,y,text=following
    if not (0<=x-b<=.45 and .24<=x-a<=1.10 and x<=next_span[0]<y and y-a<=6.5):return
    if not canonical(text).startswith(key+stem):return
    if voice_change(audio,offset,a,b,x,y) or voiced_seconds(a,b,audio,offset,.28)<.064:return
    return following

def ctc_recover(primary,rows,audio,offset):
    known=primary[:]
    # Discard both sides of an unsupported split closing message before
    # the first fragment could occupy a real gap.
    verified={tuple(r) for r in filter_outros([r[:3] for r in rows],None,0,lambda a,b:False)}
    for i,(a,b,alt,p,*peaks) in enumerate(rows):
        if (a,b,alt) not in verified:continue
        key=canonical(alt)
        hits=[r for r in known if min(b,r[1])-max(a,r[0])>.38*min(b-a,r[1]-r[0])]
        if hits:
            if hits[-1][1]>b+.50 or hits[0][0]<a-.55 or not _ctc_expansion(hits,key,p):continue
            if len(hits)>1 and any(v[0]-u[1]>.32 or
                    (audio is not None and voice_change(audio,offset,u[0],u[1],v[0],v[1]))
                    for u,v in zip(hits,hits[1:])):continue
            if re.search('[?？]',hits[-1][2]) and not re.search('[？?！!。]$',alt) and len(canonical(hits[-1][2]))>1:
                alt+='？'
        else:
            # A brief conjunction can end before the cue which already
            # contains it. Require *two* independently matched peaks.
            after=rows[i+1] if i+1<len(rows) and tuple(rows[i+1][:3]) in verified else None
            matched=_earlier_conjunction(a,b,key,p,after,known,audio,offset)
            if matched:
                known[known.index(matched)]=[a,matched[1],matched[2]]
                continue
            if any(key in canonical(t) and start-b<.52 and a-end<.52 for start,end,t in known):continue
            if any(canonical(t) in key and start-b<.28 and a-end<.28 for start,end,t in known if len(canonical(t))>=2):continue
        rest=[r for r in known if r not in hits]
        x=max([a]+[t for s,t,_ in rest if t>a and s<=a])
        y=min([b]+[s for s,t,_ in rest if s<b and t>=b])
        if y-x<.18 or any(s<y and t>x for s,t,_ in rest):continue
        if peaks and not x<=peaks[0]<=peaks[-1]<y:continue
        # Never borrow a neighbouring voice to confirm an insertion.
        left=max([x-.16]+[end for _,end,_ in rest if end<=x])
        right=min([y+.16]+[start for start,_,_ in rest if start>=y])
        if voiced_seconds(left,right,audio,offset,.28)<(.064 if p>=.94 and primary else .16):continue
        # A sign-off can be split over two peaks or cross a Whisper turn.
        # Test the combined sequence without deleting existing evidence.
        new=[x,y,alt]
        candidate=merge_anime_retries(rest,[new])
        if new in candidate:known=candidate
    return known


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

def _bound_japanese(groups):
    """Repair a split within a single decoder segment, never between turns.

    The first token following a VAD splice can be aligned to the tail of
    the previous speech island. Only move a short, stranded prefix where
    the following kana make a fixed compound. Don't display the whole cue
    over a stretch of silence just to rescue its initial syllable.
    """
    compounds=('もしかしたら','もしかすると','ひょっとしたら','ひょっとすると',
               'かもしれない','かもしれません','なければならない','なければいけない',
               'どうして','どんな','どちら','どこ','どれ','どっち','どなた')
    merged=[]
    for a,b,text in groups:
        if merged:
            x,y,left=merged[-1]
            if (0<=a-y<.30 and b-x<=6 and left.endswith('ません')
                and re.fullmatch('でした(?:ね|よ|よね)?[。…！!]*',text.strip())):
                merged[-1]=[x,b,left+text]
                continue
            prefix=left.strip()
            # A final-particle rule can separate an interrogative after
            # its first kana. Only repair a contiguous question within
            # the same decoder segment, with its own punctuation.
            if (0<=a-y<=.025 and y-x<=.44 and b-x<1.2 and prefix in ('な','なん')
                and re.fullmatch('(?:なに|なぜ|なんで|なんの|なんだ)[？?]+',prefix+text.strip())):
                merged[-1]=[x,b,left+text]
                continue
            if (0<=a-y<=.34 and y-x<=.12 and b-x<=6
                and re.fullmatch(r'[あえぁぇアエ][、,]',prefix)
                and re.match('はい|いや|そう|あの|すみません|うん',text)):
                merged[-1]=[x,b,left+text]
                continue
            if (0<len(prefix)<=2 and y-x<=.55 and 0<=a-y<=3.2
                and any(len(prefix)<len(word) and (prefix+text.lstrip()).startswith(word)
                        for word in compounds)):
                merged[-1]=[x if a-y<.60 and b-x<=6 else a,b,left+text]
                continue
        merged.append([a,b,text])
    return merged

def _unclipped_signoff(spans,lo,hi):
    """Check for a stock sign-off before a time cut can hide its ending.

    Whole formulas still go through audio confirmation. A detached part of
    a formula cannot be confirmed in this window and must not be translated.
    """
    if len(spans)<2:return spans
    def broken(parts):
        return (any(b-a<.01 and canonical(w) for a,b,w in parts)
                or any(v[0]-u[1]>.22 for u,v in zip(parts,parts[1:])))
    if spans[0][0]>=lo and spans[-1][1]<=hi and not broken(spans):return spans
    def formula(parts):
        if any(not lo<=(a+b)/2<hi and canonical(w) for a,b,w in parts):return []
        if not broken(parts):return parts
        # Group the formula before the display-duration filter drops an
        # unaligned word. Use only real timed words for the confirmation
        # interval. Never credit a silent ending as additional speech.
        timed=[(x,y) for x,y,w in parts if y-x>=.01 and canonical(w)]
        if not timed or timed[-1][1]-timed[0][0]>6:return []
        return [(timed[0][0],timed[-1][1],''.join(w for _,_,w in parts))]
    text=''.join(w for _,_,w in spans)
    if is_outro(text):return formula(spans)
    suffix=_outro_tail(text)
    if not suffix:return spans
    head=canonical(suffix[0])
    prefix=''
    for i,(_,_,word) in enumerate(spans):
        prefix+=canonical(word)
        if prefix==head and i+1<len(spans):
            tail=spans[i+1:]
            if is_outro(''.join(w for _,_,w in tail)):
                return spans[:i+1]+formula(tail)
    return spans

def phrases(segments, offset, lo, hi, audio=None,lang=None):
    # Only one interval owns a word heard in both chunks.
    previous = lo
    for s in segments:
        spans = [(offset+w.start, offset+w.end, w.word) for w in _lexical_words(s)]
        if not spans and getattr(s,'words',None):
            spans = [(offset+s.words[0].start,offset+s.words[-1].end,s.text)]
        elif not spans:
            spans = [(offset+s.start,offset+s.end,s.text)]
        if lang=='ja':spans=_unclipped_signoff(spans,lo,hi)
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
        if lang=='ja' and len(groups)>1:groups=_bound_japanese(groups)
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
        required=(4096 if mode in ('turbo','anime','duo') else 2304)*1024**2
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
        return WhisperModel(str(folder/('turbo' if mode=='duo' else mode)),device=device,compute_type=compute,
                            cpu_threads=max(1,threads//width),num_workers=width,
                            local_files_only=True)
    if workers>1:
        try:return create(workers)
        except (RuntimeError,OSError,MemoryError):pass
    return create(1)

def post_pause_dialogue(audio,offset,lo,hi):
    """Keep natural spacing when dialogue resumes after a long quiet lead.

    Splicing the voiced fragments removes lightly spoken conjunctions and
    short answers between them. Limit this alternative to a single short
    scene anchored by multiple independent intervals of detected speech.
    """
    if hi-lo<5:return
    from faster_whisper.vad import VadOptions,get_speech_timestamps
    a=round((lo-offset)*RATE)
    b=round((hi-offset)*RATE)
    options=VadOptions(threshold=.38,min_speech_duration_ms=105,
                       max_speech_duration_s=28.,min_silence_duration_ms=520,speech_pad_ms=0)
    regions=[(v['start'],v['end']) for v in get_speech_timestamps(audio,options)
             if v['start']<b and v['end']>a]
    if len(regions)<2 or regions[0][0]-a<2.*RATE:return
    if sum(min(b,y)-max(a,x) for x,y in regions)<2.*RATE:return
    # Ignore padding from the preceding scene. The middle retains its
    # original clock. The regular gap pass can still see the entire audio.
    left=regions[0][0]-round(.48*RATE)
    right=min(len(audio),b+round(.65*RATE),regions[-1][1]+round(.72*RATE))
    if .5*RATE<=right-left<=20*RATE:return left,right


def decode_speech(model,audio,**options):
    """Use one encoder pass per already-bounded Japanese gap window.

    Sequential Whisper can re-encode a mostly silent tail once for every
    uncertain word alignment. The batched interface aligns all words in
    this one short window in a single pass. It shares the loaded weights
    and has its own alignment state for each concurrent worker. Keep the
    regular decoder for language detection. A VAD-bounded post-pause
    scene also needs just one pass, including the short silences inside.
    """
    if (options.get('language')=='ja' and not options.get('vad_filter',True)
        and options.get('word_timestamps') and (options.get('hallucination_silence_threshold') or options.get('batch_size')==1)
        and 0<len(audio)<=20*RATE):
        from faster_whisper import BatchedInferencePipeline,WhisperModel
        # GPU assistance uses an IPC proxy. The receiving process invokes
        # this function again with the real model, using the same settings.
        if isinstance(model,WhisperModel):
            if options.pop('hallucination_silence_threshold',None):
                options.update(batch_size=1,without_timestamps=False,
                               max_new_tokens=max(36,16+len(audio)//1000))
            return BatchedInferencePipeline(model).transcribe(audio,**options)
    return model.transcribe(audio,**options)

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
        return free >= (8704 if mode in ('turbo','anime','duo') else 7680)*1024**2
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
        if not isinstance(data,list) or len(data) not in (6,7,8) or data[5]!=RECALL:return None
        rows,before,after,lang,limits,_=data[:6]
        if not isinstance(before,str) or not isinstance(after,str):return None
        if not valid_slot(rows,limits,lang,3):return None
        if total and not valid_bounds(int(path.stem),limits,total):return None
        # Optional overlap times are only evidence for a translation. An
        # invalid hint cannot turn into a cue or invalidate good speech.
        if len(data)==8:
            # Additional acoustic evidence contains bounded event types and times,
            # never a second source of text. Ignore corrupt hints on restore.
            events=data[7]
            if (not isinstance(events,list) or len(events)>256 or
                not all(isinstance(r,list) and len(r)==3 and
                        r[0] in ('turn','overlap','change','fill','loop','reread','disputed','rate','boundary','word','onset','join','weak','quick','aside','unheard') and
                        all(type(v) in (int,float) and math.isfinite(v) for v in r[1:]) and
                        limits[0]-.001<=r[1]<=r[2]<=limits[1]+.001 for r in events)):
                data=data[:7]
        if len(data)==7 or (len(data)==8 and data[6]!=[]):
            marks=data[6]
            end=min(total or limits[1]+SPAN,limits[1]+SPAN)
            if (lang!='ja' or not isinstance(marks,list) or not 2<=len(marks)<=5
                or len(marks)!=len(after.splitlines())
                or not valid_slot(marks,[limits[1],end],lang,2)):return data[:6]
        return data
    except (OSError,ValueError,OverflowError):return None

def implicit_question(src,text):
    """Find one optional person in an unquoted question, never a possessive."""
    if (RAW in text or not re.search(r'[？?]',src) or _JA_PERSON.search(canonical(src))
            or re.search(r'自分|こちら|そちら|さん|先生|ちゃん|くん|[「」『』“”"：:]',src+text)
            or len(re.findall('[我你妳您她他]',text))!=1):
        return None
    m=re.search(r'(?:^|[。？！!?，,])(?:(?:不|没|沒|没有|沒有)[让讓]([我你])'
                r'(?=(?:去|走|来|來|进|進|看|听|聽|说|說|吃|喝|用|试|試|问|問))'
                r'|([我你])(?=(?:可以|能不能|可不可以|要不要|想不想)))'
                r'[一-鿿]{1,12}[?？]',text)
    if m:return m.start(1 if m[1] else 2)

def settle_question(src,draft,second):
    # Compare only a single, complete question. A separate sentence in
    # the same cue can vary in wording, but it must not be rewritten.
    if not isinstance(second,str) or RAW in second or re.search(r'[「」『』“”"：:]',second):return draft
    i=implicit_question(src,draft)
    if i is None:return draft
    def question(text):
        if len(re.findall('[?？]',text))!=1:return None
        end=re.search('[?？]',text).end()
        start=1+max(text.rfind(mark,0,end) for mark in '。!！')
        prefix=text[:start]
        # A preceding assertion or a new turn can change the speaker.
        # Only short affirmative interjections can vary in wording.
        if re.fullmatch(r'(?:嗯+|好[的啊呀]?|是[的呢啊呀]?|[对對][的啊呀]?)[。!！]',prefix):
            prefix=True
        return prefix,text[start:end]
    other='你' if draft[i]=='我' else '我'
    alternative=question(draft[:i]+other+draft[i+1:])
    if alternative and alternative==question(second):
        return draft[:i]+draft[i+1:]
    return draft

def chinese_display(src,text,lang,target,terms='',previous='',*,from_speech=False):
    """Conservative final terminology check shared by the overlay and export.

    Do not feed these changes back into either model or the ASR cache.
    A user glossary, an explicit relationship or a mixed title takes priority.
    """
    if lang!='ja' or target not in ('zh','zh-Hant') or RAW in text or terms.strip():
        return text
    traditional=target=='zh-Hant'
    if from_speech:
        from discourse import spoken_annotation
        text=spoken_annotation(src,text,traditional)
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

def touch_cache(directory):
    # Expiry first checks the directory. Check audio can still depend on
    # speech and review data on an SRT hit. Never recreate a cleared cache.
    import stat
    try:
        meta=directory.lstat()
        if stat.S_ISDIR(meta.st_mode) and not getattr(meta,'st_file_attributes',0)&0x400:
            os.utime(directory,None)
    except OSError:pass

def export_allowed(file,folder):
    """Only replace a known automatic export with untranslated rows.

    A parse failure is not permission to replace an edited subtitle.
    Check at commit, since a long job can outlive user edits.
    """
    import stat
    try:info=file.lstat()
    except FileNotFoundError:return True
    except OSError:return False
    if not stat.S_ISREG(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400:return False
    if not 0<info.st_size<=12*1024*1024:return False
    try:
        path=folder/'review.meta'
        if path.stat().st_size>4*1024*1024:return False
        note=json.loads(path.read_text('utf-8'))
        if not isinstance(note,dict) or note.get('stamp')!=info.st_mtime_ns:return False
        data=file.read_bytes()
        return RAW.encode() in data and note.get('retry_hash')==hashlib.sha256(data).hexdigest()
    except (OSError,ValueError,OverflowError,RecursionError):return False

def saved_rows(file):
    # Only use the exact content/track/target-specific completed export.
    rows=[]
    def seconds(t):
        stamp=re.fullmatch(r'([0-9]{1,5}):([0-5][0-9]):([0-5][0-9])[,.]([0-9]{3})',t.strip())
        if not stamp:raise ValueError('Invalid subtitle time')
        h,m,s,ms=map(int,stamp.groups())
        return h*3600+m*60+s+ms/1000
    try:
        if not file.is_file() or file.stat().st_size>12*1024*1024:return []
        with file.open('rb') as f:
            codec='utf-16' if f.read(2) in (b'\xff\xfe',b'\xfe\xff') else 'utf-8-sig'
        for block in re.split(r'\n(?:[^\S\n]*\n)+',file.read_text(codec).strip()):
            index,timing,line=block.split('\n',2)
            a,b=map(seconds,timing.split('-->'))
            # Editors can leave whitespace on a blank separator. An absent
            # separator must not turn the rest of the film into one cue.
            if '-->' in line and re.search(r'(?m)^[ \t]*[0-9]+:[0-9]+:[0-9]+(?:[.,][0-9]+)?[ \t]*-->',line):return []
            if RAW in line or not line.strip() or not index.strip().isdigit() or a<0 or b<=a or (rows and rows[-1][0]>a):return []
            rows.append([a,b,line.strip()])
    except (OSError,ValueError,OverflowError):return []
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

def split_word_timing(rows,edge,overlap,trailing):
    """Record times only for a possible cut through a two-kanji word."""
    if not rows or not overlap:return []
    start,end,left=rows[-1]
    pieces=overlap.splitlines()
    if (not 2<=len(pieces)<=5 or len(left)!=1 or end-start>.5 or abs(end-edge)>.002
        or not re.fullmatch('[一-鿿]{2}',left+pieces[0])):return []
    use=trailing[:len(pieces)]
    if [row[2] for row in use]!=pieces:return []
    return [[x,y] for x,y,_ in use]

def echoed_action(rows,edge,overlap,times,following):
    """Use a repeated invitation to read a word split at a slot edge.

    Require a contiguous pair of timed characters. The next spoken turn
    must agree in both timing and text with the overlap. Old records do
    not carry this evidence, so keep their original reading.
    """
    if len(rows)<2 or not following or not overlap:return rows
    pieces=overlap.splitlines()
    if (not 2<=len(pieces)<=5 or not valid_slot(times,[edge,edge+SPAN],'ja',2)
        or len(times)!=len(pieces)):return rows
    a,b,left=rows[-1]
    x,y=times[0]
    if (len(left)!=1 or round(b-a,3)>.5 or abs(b-edge)>.002 or round(x-b,3)>.20
        or round(y-x,3)>.56 or round(y-a,3)>.9 or y>times[1][0]):return rows
    pair=left+pieces[0]
    if not re.fullmatch('[一-鿿]{2}',pair) or left==pieces[0]:return rows
    start,end,spoken=following[0][:3]
    if not (.65<=round(start-edge,3)<=4 and end>start and start>y):return rows
    # Individual words in the overlap may have been grouped into one
    # cue in the next slot. Compare the full aligned turn, not a prefix.
    k=1
    while k<len(times) and times[k][0]<end-.04:k+=1
    if k<=1 or round(abs(times[k-1][1]-end),3)>.40:return rows
    anchor=canonical(''.join(pieces[1:k]))
    if len(anchor)<2 or canonical(spoken)!=anchor:return rows
    if round(abs(times[1][0]-start),3)>.40:
        # A short interjection at a VAD splice can be timestamped on
        # the preceding voice. It must still match the other transcript
        # in full, with a separately aligned, longer clause after it.
        if (k<3 or times[1][1]>start or len(canonical(pieces[1]))>2
            or not pieces[1].endswith(('、',',','，'))
            or round(abs(times[2][0]-start),3)>.40
            or len(canonical(''.join(pieces[2:k])))<4):return rows
    invite=r'(?<![一-鿿])'+pair+r'(?:を)?(?:しよう|しよっか|しましょう|しませんか)(?:か|よ|ね)?[。？！!?…]*$'
    for _,stop,line in reversed(rows[-4:-1]):
        if not 0<=round(a-stop,3)<=3.2:break
        if re.search(invite,line):return rows[:-1]+[[a,b,pair]]
    return rows

def overlap_context(before,after,items,lo,hi,lang):
    """Apply the same dialogue break to fresh overlap and committed turns.

    An overlap only retains text on disk. Use its real word times now,
    measured from the final cues after retries, not a nominal slot edge.
    """
    if lang=='ja':
        before=nearby_turns(before,items[0][0] if items else lo,-1)
        after=nearby_turns(after,items[-1][1] if items else hi,1)
    sep='\n' if lang=='ja' else ' '
    def text(rows):return shorten_loop(sep.join(r[2] for r in rows))
    return text(before),text(after)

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

    def restore(self,folder,dest,*,metadata=None):
        # Final SRTs are written only after every batch is settled. A user
        # may have cleared the cache but kept the exported subtitles.
        if not self.enabled:return
        self.note='已载入本地字幕'
        try:
            meta=export_metadata(folder,dest) if metadata is None else metadata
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
        if not complete and self.policy=='flow' and goal and end<total and end-t<goal:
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
        self.previewed=None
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

    def offer_current(self,n,epoch,data):
        # Do not evict an urgent seek suffix or queue speculative work.
        with self.cv:
            if (self.stop or self.request!=(n,epoch) or self.preview is not None
                    or self.previewed==(n,epoch) or n in self.known or self.failure is not None):return False
            self.previewed=(n,epoch)
            self.preview=(n,epoch,data)
            self.cv.notify_all()
            return True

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
         style='natural',review='on',policy='flow',*,lab_root=None,adaptive=False,prefer_jp_text=False,require_jp_text=False,
         standard_duo=False,optional_models=None):
    if mode not in ('asr','turbo','anime','duo'):raise ValueError('请选择支持的识别模型')
    if mt not in ('hy','sakura'):raise ValueError('请选择支持的翻译模型')
    if style not in ('natural','faithful') or review not in ('on','off','semantic','prefer') or policy not in ('flow','quality'):
        raise ValueError('请检查译文风格和审校选项')
    if mode=='duo':
        if source not in ('ja','auto'):raise ValueError('日语增强仅支持日语识别')
        source='ja'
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
    output=base if lab_root is None else lab_root
    lab=lab_root is not None and mode=='duo'
    glossary=output/'terms.txt'
    terms=glossary.read_text('utf-8-sig')[:400] if glossary.exists() else ''
    speech_tag=f'{video}|{stat.st_size}|{stat.st_mtime_ns}|{track}|{source}|{mode}'
    if mode=='anime':speech_tag+='|'+ANIME_REVISION
    elif source in ('ja','auto'):speech_tag+='|'+JP_TIMING_REVISION
    clock=status.with_suffix('.pos')
    state=position(clock,(0,True,0,0))
    text_track=None
    label_flag={}
    if require_jp_text and not (lab and prefer_jp_text):
        raise ValueError('请检查日语增强模型')
    if lab and prefer_jp_text:
        from timed_jp import choose
        write_state(status,'读取音轨',jp_text='checking')
        with av.open(str(video),container_options={'protocol_whitelist':'file'}) as probe:
            duration=(probe.duration or 0)/av.time_base or state[2]
        if duration>0:
            def scan_text(consumed):
                write_state(status,'读取音轨',jp_text='scanning',jp_read=consumed//(1024*1024))
            text_track=choose(video,duration,av,cache=output/'Subtitles'/'.cache',notify=scan_text)
        if require_jp_text and text_track is None:
            write_state(status,'未找到可用日文字幕，请下载语音模型',error=True,jp_text='missing')
            return
        label_flag={'jp_text':text_track.kind if text_track else 'audio'}
    # A legacy Turbo + SenseVoice selection may use an existing Japanese
    # track without the extra acoustic weights. If a track is missing, the
    # original path, including its 2.3.8 cache keys, must remain available.
    if standard_duo and text_track is None:lab=False
    if lab:
        import evidence
        speech_tag+='|'+evidence.REVISION
        if adaptive and text_track is None:speech_tag+='|'+evidence.ADAPTIVE_REVISION
    if text_track:
        # Never reuse a translation of different source text.
        # All speech profiles share the same timed transcript. Earlier
        # adaptive builds included an irrelevant audio-only revision.
        old_timed_tag=speech_tag+'|'+evidence.ADAPTIVE_REVISION+'|'+text_track.stamp
        speech_tag+='|'+text_track.stamp
    source_key=hashlib.sha256(speech_tag.encode()).hexdigest()[:16]
    # All explicitly Japanese profiles can display the cached transcript.
    # Only the additional acoustic passes produce listening flags. In
    # particular, falling back from text to base Duo must keep Check audio.
    if source=='ja':label_flag['listen_key']=source_key
    # A plausible but incomplete transcript can hide a missing reply. Bind
    # translated slots and SRT names to the recognizer generation too. Older
    # SRT exports (including manual edits) stay untouched.
    revision='hy3-2212' if source in ('ja','auto') and target in ('zh','zh-Hant') else 'hy3-229'
    if mt=='sakura':revision='sakura-lab-stable1' if lab and style=='natural' else 'sakura-238'
    if target=='original':revision=RECALL
    chinese=target in ('zh','zh-Hant')
    joint_reading=mt=='sakura' and chinese and style=='natural'
    if review in ('semantic','prefer') and source not in ('ja','auto'):
        review='on'
    if chinese:
        proof_version='proof4' if source in ('ja','auto') else 'proof1'
        revision+=f'|{proof_version}|{style}|{review}'
    proofs=ReviewQueue(chinese and review!='off',policy)
    fresh_sakura=bool(lab and joint_reading and proofs.enabled and policy=='quality')
    if fresh_sakura:revision+='|fresh-prompt1'
    previous_revision=revision
    if text_track is not None and target!='original':revision+='|timed-head2'
    # Independent renders include neighbouring source lines. Keep the
    # reservation short and checkpoint each group separately after a seek.
    if review in ('semantic','prefer'):proofs.size=4
    def translation_key(version,tag_base=speech_tag):
        tag=f'{tag_base}|{RECALL}|{version}|{terms}'
        return hashlib.sha256((tag if target=='zh' else tag+'|'+target).encode()).hexdigest()[:16]
    key=translation_key(revision)
    suffix=target if target in TARGETS else 'lang-'+hashlib.sha256(target.encode()).hexdigest()[:8]
    dest=output/'Subtitles'/f'{video.stem[:40]}.{key}.{suffix}.srt'
    original=dest.parent/f'{video.stem[:40]}.{source_key}.{RECALL}.original.srt'
    if text_track and not os.path.lexists(original):
        previous_id=hashlib.sha256(old_timed_tag.encode()).hexdigest()[:16]
        old_original=dest.parent/f'{video.stem[:40]}.{previous_id}.{RECALL}.original.srt'
        # A translated export must not hide a previously edited original by
        # creating a second, higher-priority copy under the new shared key.
        if saved_rows(old_original):original=old_original
    if target=='original':dest=original
    speech=dest.parent/'.cache'/('speech-'+source_key)
    folder=dest.parent/'.cache'/key
    cache={}
    write_state(status,'读取音轨',**label_flag)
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
        if text_track is None and not 0<=track<len(media.streams.audio):raise ValueError('请选择视频内的音轨')
        # Reuse the same validated duration for track selection and rendering.
        total=duration if text_track else ((media.duration or 0)/av.time_base or state[2])
        if total<=0 or not math.isfinite(total):raise ValueError('无法读取视频时长')
        if lab_root is not None:label_flag['subtitle_duration']=total
        count=max(1,math.floor((total-2)/SPAN)+1)
        timeline=text_track.intervals(SPAN,count,total,RECALL) if text_track else None
        def read_packet(path,limit):
            if timeline is None:
                return speech_record(path,limit)
            return timeline.packet(int(path.stem))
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
        # Opening batches need a separate work cache. A finished export of
        # this exact timed source may contain edits to both text and times.
        # Prefer the current file, even on a partial or unreadable export.
        if timeline is not None and target!='original' and not saved and not os.path.lexists(dest):
            keys=[translation_key(previous_revision),translation_key(revision,old_timed_tag),
                  translation_key(previous_revision,old_timed_tag)]
            for old_key in keys:
                old_file=dest.with_name(f'{video.stem[:40]}.{old_key}.{suffix}.srt')
                prior_rows=saved_rows(old_file)
                if prior_rows:
                    saved,dest=prior_rows,old_file
                    folder=folder.with_name(old_key)
                    break
        unreadable_export=False
        if timeline is not None and target=='original' and not saved:
            # The entire verified source is ready. A long film does not need
            # hundreds of simulated ASR/MT jobs to display it or to seek.
            dest.parent.mkdir(parents=True,exist_ok=True)
            unreadable_export=not export_allowed(dest,folder)
            if not unreadable_export:atomic(dest,srt(timeline.rows,2))
            saved=[list(row) for row in timeline.rows]
        if saved:
            for directory in (speech,folder):touch_cache(directory)
            if perf.assist_mode:perf.assist_note='字幕已缓存，无需辅助'
            perf.device="读取本地字幕"
            perf.translation_device="已就绪"
            perf.asr_done=count
            metadata=export_metadata(folder,dest)
            proofs.restore(folder,dest,metadata=metadata)
            if lab:
                marks=evidence.saved_points(folder,dest,total,metadata=metadata)
                if not marks and timeline is None and target=='original':
                    marks=evidence.original_points(speech,saved,total,count,speech_record)
            if timeline is not None:
                trusted=bool(metadata.get('srt_hash')) if target!='original' else (
                    len(saved)==len(timeline.rows) and all(a[2]==b[2] for a,b in zip(saved,timeline.rows)))
                label_flag['jp_lines']=timeline.sources(saved,trusted_order=trusted)
            message='已读取原稿，保留无法读取的原有字幕文件' if unreadable_export else '已载入本地字幕 · '+language_label
            write_state(status,message,progress=100,done=True,
                        rows=saved,ranges=[[0,total]],file='' if unreadable_export else str(dest),parallel=False,ahead=0,
                        reviewed_ranges=[[0,total]],review_total=proofs.total,review_done=proofs.done,
                        review_fallback=proofs.fallback,review_seconds=0.,review_note=proofs.summary(),
                        **({'listen':marks} if lab else {}),**label_flag)
            return
        for directory in (speech,folder):
            directory.mkdir(parents=True,exist_ok=True)
            touch_cache(directory)
        for file in folder.glob('*.json'):
            try:
                n=int(file.stem)
                part=json.loads(file.read_text('utf-8'))
                if (0<=n<count and isinstance(part,dict)
                    and valid_slot(part.get('rows'),part.get('limits'),part.get('lang'),4)
                    and valid_bounds(n,part['limits'],total)):
                    if lab:part['listen']=evidence.safe_points(part.get('listen'),*part['limits'])
                    cache[n]=part
            except (OSError,ValueError,OverflowError):pass
        # Build a lightweight index, including silent and already translated
        # slots. Do not instantiate either model for a complete cache.
        for n,part in cache.items():proofs.register(n,part)
        known=set(range(count)) if timeline is not None else set(cache)
        boundaries={n:part['limits'] for n,part in cache.items()}
        for file in speech.glob('*.asr'):
            if file.stem.isdigit() and len(file.stem)<10:
                n=int(file.stem)
                if 0<=n<count and n not in known:
                    record=read_packet(file,total)
                    if record is not None:
                        known.add(n)
                        boundaries[n]=record[4]
        perf.asr_done=len(known)
        if perf.assist_mode and len(known)==count:perf.assist_note='已复用原文，无需辅助'
        perf.total=total
        partial={}
        # A confirmed first cue is visible only while the rest of the same
        # slot is in flight. Never count it as completed or feed it back.
        opening=None
        # A suffix can already be playable while its prefix awaits backfill.
        # Keep it in memory only, never in a finished SRT or slot on disk.
        tails={}
        # In-memory only. A first draft must never wait for another decode.
        # Keep just the batch offset for rare, unresolved boundary questions.
        late_questions={}
        # A jump can interrupt the rest of a slot just after the initial
        # pair became visible. Reuse it only for an identical backfill.
        interrupted_pair=None
        # A seek preview and the full group can make the exact same
        # request after a silence split. Retain at most eight completed
        # requests from uncommitted, explicitly timed Japanese slots.
        timed_drafts={}
        initial_epoch=state[3]
        focus_epoch=None
        @lru_cache(maxsize=8192)
        def display(src,text,lang,previous):
            if lab and joint_reading and lang=='ja' and not terms.strip() and RAW not in text:
                from discourse import protect_reaction
                text=protect_reaction(src,text,spoken=text_track is None)
            return chinese_display(src,text,lang,target,terms,previous,
                                   from_speech=lab and text_track is None)
        def rendered(parts):
            prior=None
            for i in sorted(parts):
                part=parts[i]
                lang=part.get('lang')
                blocked=[(x,y) for x,y,k in part.get('listen',()) if k in (1,2,8)] if lab else ()
                for a,b,raw,text in part['rows']:
                    previous=''
                    weak=bool(blocked) and any(a<y and b>x for x,y in blocked)
                    if weak or (prior and any(prior[2]<=x<a for x,y in blocked)):prior=None
                    if (prior and lang=='ja' and '自分で' in raw and prior[0] in (i,i-1)
                            and prior[1]==lang and -2<=a-prior[2]<=4):
                        previous=prior[3]
                    end=timeline.finish(a,b,raw) if timeline is not None else b
                    yield a,end,raw,display(raw,text,lang,previous)
                    prior=None if weak else (i,lang,b,raw)
        def publish(msg,done=False):
            visible={**cache,**tails,**partial}
            if opening and not done:
                n,epoch,early=opening
                if (n not in visible and epoch==state[3] and early['limits'][1]>state[0]
                        and landing(state[0],count,boundaries)==n):
                    visible[n]=early
                    # The pump can commit its .asr between two UI updates.
                    # It is still the provisional translation on screen until
                    # a draft, tail or final translation actually supersedes it.
                    msg='临时字幕 · 正在复听'
            # Seeking back within a partly translated slot can yield two
            # disjoint playable spans. Keep the ready suffix visible without
            # declaring the untranslated middle buffered.
            extra=[]
            for n in partial.keys() & tails.keys():
                visible[n]={**partial[n],'rows':partial[n]['rows']+tails[n]['rows']}
                if lab:visible[n]['listen']=evidence.collect({0:partial[n],1:tails[n]})
                extra.append(tuple(tails[n]['limits']))
            perf.completed=sum(max(0,r[1]-r[0]) for r in ranges(cache,total))
            playable=ranges(visible,total,extra)
            review_state=proofs.fields(cache,playable,total)
            if timeline is not None:
                playable=timeline.coverage(playable,cache)
                review_state['reviewed_ranges']=(timeline.coverage(review_state['reviewed_ranges'],cache,proofs.pending)
                                                 if proofs.enabled else playable)
                rendered_lines=list(rendered(visible))
                label_flag['jp_lines']=[raw for a,b,raw,zh in rendered_lines]
            else:rendered_lines=rendered(visible)
            write_state(status,msg,progress=round(len(cache)*100/count),done=done,
                        parallel=parallel,ahead=math.ceil(total) if state[1] else ahead*SPAN,rows=[[a,b,zh] for a,b,raw,zh in rendered_lines],ranges=playable,
                        **review_state,
                        **({'listen':evidence.collect(visible)} if lab else {}),
                        file=str(dest) if done and not unreadable_export and dest.is_file() else '',**label_flag)
        parked=False
        loaded=None
        asr=None
        cuda_libraries=None
        gpu_marker=status.with_suffix('.gpu')
        translator=None
        def release_translator():
            nonlocal translator
            if translator is None:return
            # Always retire the last instance on normal completion, a model
            # error or a seek cancellation before the worker exits.
            release=getattr(translator,'dispose',None)
            if callable(release):release()
            else:
                close=getattr(translator,'close',None)
                if callable(close):close()
            translator=None
        tasks.callback(release_translator)
        idle=False
        pump=None
        decoder=threading.Lock()
        gate=SpeechGate(perf)
        # Share one CPU session between both Whisper workers, including
        # the IPC GPU assistant. The GPU model continues to be Turbo only.
        sense_lock=threading.Lock()
        sense=None
        observer=None
        if lab:
            observer=evidence.Pipeline(optional_models or lab_root/'models',int(fast and not compact and asr_threads>=6),adaptive)
            tasks.callback(observer.close)
        compute=None


        def prepare_models():
            nonlocal asr,translator,loaded,parallel,cuda_libraries,gpu_translation,compute
            publish('加载 Turbo 和 SenseVoiceSmall' if mode=='duo' else
                    '加载 Anime Whisper 和 Silero VAD v6' if mode=='anime' else '加载 Whisper 和 Silero VAD v6')
            if translator is not None:
                if getattr(translator,'performance',None) is perf and translator.cuda is None:
                    gpu_translation=None
                release_translator()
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
                    segments,info=decode_speech(model,audio,language=language,**opts)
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
                    prev=read_packet(speech/f'{slot-1}.asr',total)
                    history=prev[0][-8:]
                    previous=prev[3]
                except (ValueError,IndexError,TypeError,OSError):pass
            data=read_packet(job,total)
            if data is not None:
                return data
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
            # Per call, not per worker. A seek preview must never supply
            # the time evidence for the prefix or a different slot.
            marks=[];events=[]
            def window(samples,origin,left,right):
                nonlocal sense
                check_seek(slot,started)
                source_pcm=samples if observer else None
                samples=level_dialogue(samples)
                future=None
                first=[]
                if observer:
                    def current():check_seek(slot,started)
                    view=None
                    if adaptive:
                        def listen():
                            nonlocal sense
                            with sense_lock:
                                current()
                                if sense is None:sense=SenseVoiceSmall(base/'models'/'sense',asr_threads)
                                current()
                                return sense.listen(samples,origin,left,right)
                        view,first,reading=observer.screen(samples,origin,left,right,current,listen,japanese_clean)
                        current()
                        if reading and reading.accepted:
                            cues=reading.rows
                            if (valid_slot(cues,[left,right],'ja',3) and
                                    filter_outros(cues,None,0,lambda a,b:False)==cues):
                                events.append(('quick',left,right))
                                return cues,'','','ja',(left,right)
                        if view is not None:
                            # A coherent low-voiced passage can be decoded
                            # before an ordinary VAD has removed whole words.
                            from lowvoice import route
                            def local_decode(clip):
                                nonlocal sense
                                with sense_lock:
                                    current()
                                    if sense is None:sense=SenseVoiceSmall(base/'models'/'sense',asr_threads)
                                    current()
                                    return sense.decode(clip)
                            def local_quick():
                                observer.prepare_quick(current)
                                return observer.quick
                            soft=route(view,left,right,samples,source_pcm,level_dialogue,
                                       observer.independent,local_decode,local_quick,current,japanese_clean)
                            current()
                            if (soft and valid_slot(soft,[left,right],'ja',3) and
                                    filter_outros(soft,None,0,lambda a,b:False)==soft):
                                events.append(('quick',left,right))
                                return soft,'','','ja',(left,right)
                        if (reading and not reading.accepted and pump is not None and policy=='flow'):
                            cursor,paused,_=playback(clock,started)
                            if (not paused and cursor[3]==started[3] and left<=cursor[0]<right and
                                    landing(cursor[0],count,boundaries)==slot):
                                from routing import preview
                                cue=preview(reading,view,first,cursor[0],japanese_clean)
                                if cue:pump.offer_current(slot,started[3],cue)
                    future=observer.launch(samples,origin,left,right,current,view)
                try:
                    return recognize_window(samples,origin,left,right,previous,slot,started,spans,
                                            marks if right==hi else None,future,events,source_pcm,first)
                finally:
                    if future is not None:future.cancel()
            if split is None:
                result=window(audio,offset,lo,hi)
            else:
                cut=round((split-offset)*RATE)
                suffix=window(audio[cut:],split,split,hi)
                if observer is not None and adaptive:
                    # The seek cut may leave a lone whispered phrase on
                    # either side. Both lost the multi-utterance evidence
                    # needed to check them together. Only the complete,
                    # normally levelled interval can be committed to disk.
                    if suffix[0]:
                        pump.offer(slot,started[3],evidence.Preview(suffix,events))
                    check_seek(slot,started)
                    marks.clear()
                    events.clear()
                    result=window(audio,offset,lo,hi)
                else:
                    preview_data=evidence.Preview(suffix,events) if observer else suffix
                    pump.offer(slot,started[3],preview_data)
                    prefix=window(audio[:cut],offset,lo,split)
                    result=(prefix[0]+suffix[0],prefix[1],suffix[2],suffix[3] or prefix[3],(lo,hi))
            record=[*result,RECALL]
            if observer:
                check_seek(slot,started)
                record.extend([marks,events])
            elif marks:record.append(marks)
            atomic(job,json.dumps(record,ensure_ascii=False))
            return record

        def recognize_window(audio,offset,lo,hi,previous,slot,started,spans,marks,future,events,source_pcm,first):
            nonlocal sense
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
                attempted=[];confidence={}
                for clip,a,b in spans:
                    if not lo<=a<hi:continue
                    check_seek(slot,started)
                    segments,_=infer(clip,opts,None,lang)
                    text=''.join(s.text for s in segments).strip()
                    noise=(segments and all(uncertain_sound(s) for s in segments)) or anime_mimic(text,segments,b-a)
                    attempted.append((a,b,noise or not japanese_clean(text)))
                    if noise:continue
                    if (text and all(getattr(s,'no_speech_prob',0)>.58 and getattr(s,'avg_logprob',0)<-.82 for s in segments)
                            and len(canonical(text))>=5 and b-a>=.34
                            and voiced_seconds(a,b,audio,offset,SILERO_RETRY['threshold'])<.096):
                        continue
                    if (text and re.fullmatch(r'[くぐふはうんクグフハウン][っッ][…⋯.。!！]*',text)
                        and unreliable_anime(segments)):
                        continue
                    if text:
                        if len(segments)==1:confidence[a,b,text]=getattr(segments[0],'avg_logprob',None)
                        items.append([a,b,text])
                items=filter_outros(items,audio,offset,confirm_outro)
                items=[r for r in items if japanese_clean(r[2])]
                # Run on the same local model with no prior-text prompt.
                # Never replace a confirmed cue or promote a new sign-off.
                recovered=[]
                for clip,a,b in anime_retries(audio,offset,lo,hi,items):
                    if covered_anime_sound(a,b,attempted,denoised=True):continue
                    check_seek(slot,started)
                    segments,_=infer(clip,opts,None,lang)
                    text=''.join(s.text for s in segments).strip()
                    if (not text or not segments or is_outro(text) or _outro_tail(text)
                            or pure_loop(text) or shorten_loop(text)!=text
                            or unreliable_anime(segments) or anime_mimic(text,segments,b-a)):
                        continue
                    if japanese_clean(text):recovered.append([a,b,text])
                items=merge_anime_retries(items,recovered)
                replies=[]
                holes=[]
                for clip,a,b in anime_quiet_replies(audio,offset,lo,hi,items):
                    holes.append((a,b))
                    if covered_anime_sound(a,b,attempted,denoised=False):continue
                    check_seek(slot,started)
                    segments,_=infer(clip,opts,None,lang)
                    if not segments or unreliable_anime(segments):continue
                    text=''.join(s.text for s in segments).strip()
                    if (not japanese_clean(text) or is_outro(text) or _outro_tail(text)
                        or pure_loop(text) or shorten_loop(text)!=text or anime_mimic(text,segments,b-a)):continue
                    replies.append([a,b,text])
                items=merge_anime_retries(items,replies)
                def read_phrase(clip):
                    check_seek(slot,started)
                    return infer(clip,opts,None,lang)[0]
                items=anime_bound_reply(audio,offset,lo,hi,items,holes,read_phrase)
                items=anime_clipped_words(audio,offset,items,read_phrase)
                items=anime_link(audio,offset,items,confidence,read_phrase)
                items=anime_echo(audio,offset,items,confidence,read_phrase)
                items=clean_rows(items,lang,audio,offset,filtered=True)
                return items,before,after,lang if items else None,(lo,hi)
            retry_spans=[]
            weak=[];clues=[]
            leading=[];trailing=[];edge_words=()
            if len(audio) and abs(audio).max()>.0005:
                # Keep context in the translator. Whisper can echo a prior
                # prompt during pauses, especially over music and breath.
                opts=dict(beam_size=4,word_timestamps=True,vad_filter=True,temperature=0,
                          vad_parameters=SILERO_MAIN.copy(),
                          repetition_penalty=1.05,condition_on_previous_text=False)
                span=post_pause_dialogue(audio,offset,lo,hi) if source=='ja' and mode in ('turbo','duo') else None
                clip,origin=audio,offset
                if span:
                    left,right=span
                    clip,origin=audio[left:right],offset+left/RATE
                    normal=opts.copy()
                    opts.pop('vad_parameters')
                    opts.update(vad_filter=False,batch_size=1,without_timestamps=False)
                    check_seek(slot,started)
                segments,info=infer(clip,opts,previous)
                if span and any(_decoder_loop(s) for s in segments):
                    # Revert to the regular VAD segmentation for this slot.
                    check_seek(slot,started)
                    clip,origin=audio,offset
                    segments,info=infer(audio,normal,previous)
                if info.duration_after_vad:
                    lang=info.language
                    if lang=='ja':
                        segments=list(speech_evidence(segments,clip,origin))
                        if observer:edge_words=tuple(evidence.cut_words(segments,origin,lo,hi,inside=True))
                        if mode=='duo':weak=list(_weak_kana(segments,origin,lo,hi))
                    for row in phrases(segments,origin,lo,hi,clip,lang):
                        if shorten_loop(row[2])!=row[2]:retry_spans.append(row)
                        else:items.append(row)
                    def context(left,right):
                        nearby=list(phrases(segments,origin,left,right,clip,lang))
                        return clean_rows(nearby,lang,audio,offset)
                    leading=context(offset,lo)
                    trailing=context(hi,total)
            # Reject unsupported stock lines before finding gaps, so a
            # hallucination cannot occupy a real reply's time interval.
            items=filter_outros(items,audio,offset,confirm_outro)
            # A sound marker removed at export must not occupy the interval
            # while looking for missing speech. Defer particle merging until
            # the replies have been restored in chronological order.
            if lang=='ja':items=[r for r in items if japanese_clean(r[2])]
            gaps=speech_gaps(audio,offset,lo,hi,items)
            if mode in ('turbo','duo') and lang=='ja' and items:
                gaps=japanese_gaps(audio,offset,lo,hi,items,gaps)
            opts=dict(beam_size=4,word_timestamps=True,vad_filter=False,temperature=0,
                      condition_on_previous_text=False,hallucination_silence_threshold=1.0,
                      repetition_penalty=1.10,no_repeat_ngram_size=5)
            recheck=dialogue_windows if (lang or previous or source)=='ja' else retry_windows
            for window in recheck(gaps):
                left,right=window[0][0],window[-1][1]
                # Keep original timing and neighbouring audio intact. Quiet
                # replies still get the same gain as a single-gap retry.
                clip=audio[left:right].copy()
                for a,b in window:
                    clip[a-left:b-left]=lift_quiet_audio(audio[a:b])
                check_seek(slot,started)
                segments,info=infer(clip,opts,None,lang or previous)
                original_parts=segments
                if (lang or info.language)=='ja':segments=_japanese_segments(segments)
                if weak:clues.extend(_partial_clause(weak,segments,offset+left/RATE))
                extra=list(retry_rows(segments,window,audio,offset,lo,hi,lang or info.language))
                if (lang or info.language)=='ja':
                    extra=intact_replies(extra,segments,window,items,audio,offset,lo,hi)
                    extra=clean_japanese_retry(extra,original_parts,items,offset+left/RATE)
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
            if mode=='duo' and (items or gaps or observer):
                def valid_epoch():check_seek(slot,started)
                if not (items or gaps):first=[]
                primary={tuple(v) for v in items} if observer else ()
                with sense_lock:
                    valid_epoch()
                    if sense is None:
                        sense=SenseVoiceSmall(base/'models'/'sense',asr_threads)
                    valid_epoch()
                    if items or gaps:
                        record_first={'observation':first} if observer else {}
                        items=sense.recover(audio,offset,lo,hi,items,valid_epoch,clues,**record_first)
                if observer:
                    prior=items
                    def early(view):
                        if pump is None or policy!='flow' or not primary:return
                        cursor,paused,_=playback(clock,started)
                        if (paused or cursor[3]!=started[3] or not lo<=cursor[0]<hi
                                or landing(cursor[0],count,boundaries)!=slot):return
                        cue=evidence.prompt_preview(prior,view,cursor[0],japanese_clean)
                        if cue and tuple(cue[0][0]) in primary:
                            pump.offer_current(slot,started[3],cue)
                    # ORT's run method is safe on concurrent requests. Do
                    # not block a second worker behind the acoustic checks.
                    items,edits=observer.finish(future,audio,offset,lo,hi,items,sense,first,
                                                valid_epoch,japanese_clean,source_pcm,level_dialogue,edge_words,early)
                    if items!=prior:
                        verified={tuple(v) for v in prior}
                        safe={tuple(v) for v in filter_outros(items,None,0,lambda a,b:False)}
                        items=[v for v in items if tuple(v) in verified or tuple(v) in safe]
                    events.extend(edits)
                if items:lang='ja'
                valid_epoch()
            before,after=overlap_context(leading,trailing,items,lo,hi,lang)
            if lang=='ja' and marks is not None and after:
                marks.extend(split_word_timing(items,hi,after,trailing))
            return items,before,after,lang,(lo,hi)
        def recognize(slot,history,previous):
            data=read_packet(speech/f'{slot}.asr',total)
            if data is not None:return recognize_inner(slot,history,previous)
            with perf.stage('speech',total-slot*SPAN if slot==count-1 else SPAN):
                return recognize_inner(slot,history,previous)
        review_cancel=None
        def cancelled():
            if review_cancel is not None:return review_cancel()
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
            if mt=='sakura':
                translator.action_check=review!='off'
                translator.fresh_sakura=fresh_sakura
                translator.spoken_reactions=lab and timeline is None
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
            # A draft only needs Japanese, never a provisional translation.
            # Reconstruct the same upstream Japanese clauses that normal
            # forward playback sees. The downstream edge uses unjoined ASR.
            anchored=lab and joint_reading and overlap is not None
            if anchored or peer is None:
                data=read_packet(speech/f'{other}.asr',total)
                if data is not None:
                    observed=data[0]
                    if timeline is None and anchored and prior and data[3]=='ja':
                        if len(data)>=7 and data[6]:
                            following=japanese_neighbor(other,data[4],1,'')
                            observed=echoed_action(observed,data[4][1],data[2],data[6],following)
                        flags=evidence.hints(data)
                        observed=evidence.clauses(observed,flags,sakura_clauses) if flags else sakura_clauses(observed)
                    peer=dict(rows=observed,limits=data[4],lang=data[3])
                elif not anchored and other in tails and abs(tails[other]['limits'][side]-edge)<=.002:
                    peer=tails[other]
            if peer is not None:
                if peer['lang']!='ja' or abs(peer['limits'][side]-edge)>.002:return []
                group=peer['rows'][-5:] if prior else peer['rows'][:5]
                if lab:
                    hints=read_packet(speech/f'{other}.asr',total)
                    guards=evidence.context_guards(peer,hints)
                    group=evidence.trusted_context(group,guards,step,edge)
                return [row if len(row)==4 else [*row,''] for row in group]
            if overlap is None:
                data=read_packet(speech/f'{n}.asr',total)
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
                    data=read_packet(speech/f'{n+1}.asr',total)
                    next_rows,next_lang=(data[0],data[3]) if data else ([],None)
                if next_rows and next_lang==lang:
                    lines.extend(row[2] for row in next_rows[:5-len(lines)])
                    return '\n'.join(lines)
            return '\n'.join((lines+overlap.splitlines())[:5])

        def revisit_questions(engine,rows,previous,following,offset,interrupt):
            """Read only the disputed ending with a newly available next turn."""
            nonlocal review_cancel
            candidates=[i for i in range(max(offset,len(rows)-2),len(rows))
                        if following[0][0]-rows[i][1]<=4 and implicit_question(*rows[i][2:]) is not None]
            if not candidates:return {}
            offset=candidates[0]
            group=rows[offset:]
            future='\n'.join(r[2] for r in following)
            prior=nearby_turns(previous+rows[:offset],group[0][0],-1)
            review_cancel=interrupt
            try:
                trial=engine.translate([r[2] for r in group],'ja',prior,'',future,terms,None,target)
            except Jumped:raise
            except Exception:
                # Optional context must never prevent the normal review.
                return {}
            finally:review_cancel=None
            if not isinstance(trial,list) or len(trial)!=len(group):return {}
            disputed={}
            for i in candidates:
                row=rows[i]
                revised=settle_question(row[2],row[3],trial[i-offset])
                if revised!=row[3]:
                    disputed[i]=row[3]
                    row[3]=revised
            return disputed

        def review_batch(n,index,end):
            part=cache[n]
            def adjacent(step):
                return japanese_neighbor(n,part['limits'],step)
            rows,previous,following=proofs.batch(cache,n,index,adjacent if part['lang']=='ja' else None)
            guards=()
            if lab and part['lang']=='ja':
                annotations=read_packet(speech/f'{n}.asr',total)
                guards=evidence.context_guards(part,annotations)
                if guards:
                    previous=evidence.trusted_context(previous,guards,-1,rows[0][0] if rows else None)
                    following=evidence.trusted_context(following,guards,1,rows[-1][1] if rows else None)
            expected=len(rows)
            review_time=state[0]
            def interrupt():
                nonlocal review_time
                latest,paused,goal=playback(clock,state)
                review_time=latest[0]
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
            disputed={}
            try:
                if not any(RAW in row[3] for row in rows):
                    engine=translator_for(True)
                    method=getattr(engine,('prefer_review' if review=='prefer' else 'semantic_review') if semantic else 'proofread',None)
                    if (method is not None and lab and joint_reading and review=='on'
                            and part['lang']=='ja' and not terms.strip()):
                        import intent
                        basic=method
                        budget=[2]
                        def checked(block,lang,past,next_turns,glossary,language,stop):
                            nonlocal review_cancel
                            selected,result=basic(block,lang,past,next_turns,glossary,language,stop)
                            if result!='reviewed':return selected,result
                            review_cancel=stop
                            try:
                                result_text=intent.reread(block,selected,past,next_turns,engine,language,stop,budget)
                                return result_text,result
                            finally:review_cancel=None
                        method=checked
                    if method is None:outcome='unsupported'
                    else:
                        with perf.review_stage():
                            start=late_questions.get(n)
                            isolated=lab and (any(evidence.uncertain(r,guards) for r in rows)
                                or any(evidence.uncertain_gap(guards,p[1],r[0]) for p,r in zip(rows,rows[1:])))
                            if not isolated and start is not None and following and start//proofs.size==index:
                                disputed=revisit_questions(engine,rows,previous,following,start%proofs.size,interrupt)
                                if interrupt():return
                            if isolated:
                                values,outcome=evidence.isolated_review(method,rows,part['lang'],previous,
                                        following,terms,target,interrupt,guards)
                            else:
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
            if outcome=='reviewed' and disputed:
                for i,draft in disputed.items():
                    if rows[i][0]<=review_time<rows[i][1]:values[i]=draft
            proofs.finish(part,n,index,outcome,values)
            if n in late_questions and late_questions[n]//proofs.size==index:del late_questions[n]
            if independent:
                part['semantic_lines']=part.get('semantic_lines',0)+independent
                proofs.semantic_lines+=independent
            persist(n,part)
            publish(proofs.note)

        def translate(cues,history,before,after,guards=()):
            if not cues:return []
            if cancelled():raise Jumped()
            lines=[x[2] for x in cues]
            if target=='original':
                return [list(x)+[' '.join(x[2].split())] for x in cues]
            remember=timeline is not None and needs_translation and lang=='ja' and chinese and not guards
            def request():
                # A long gap can occur inside one 18-second decode. Neither
                # the dialogue history nor the lookahead may cross this cut.
                cuts=[0]
                if guards and lang=='ja' and chinese:
                    cuts.extend(i for i,j in evidence.partitions(cues,guards) if i)
                elif lang=='ja' and chinese:
                    cuts.extend(i for i in range(1,len(cues)) if cues[i][0]-cues[i-1][1]>4)
                cuts.append(len(cues))
                result=[]
                for left,right in zip(cuts,cuts[1:]):
                    if cancelled():raise Jumped()
                    use_left=not left and not (guards and evidence.uncertain(cues[left],guards))
                    use_right=right==len(cues) and not (guards and evidence.uncertain(cues[right-1],guards))
                    plan={}
                    if lab and joint_reading and lang=='ja':
                        plan=dict(timing=cues[left:right],events=guards)
                    past=history if use_left else []
                    lead,trail=before if use_left else '',after if use_right else ''
                    def ask():
                        return translator.translate(lines[left:right],lang,past,lead,trail,terms,publish,target,**plan)
                    if remember:
                        # Settings and model are fixed for this play call.
                        # Never match just on words. Speaker turns, times and
                        # both sides of the context must agree. Reviews are
                        # independent and never consult this short-lived map.
                        token=(slot,tuple(map(tuple,cues[left:right])),tuple(map(tuple,past)),lead,trail)
                        values=timed_drafts.get(token)
                        if values is None:
                            with perf.stage('translation',sum(b-a for a,b,_ in cues[left:right])):
                                values=ask()
                                if cancelled():raise Jumped()
                            if (len(values)==right-left and all(isinstance(v,str) and v.strip() and RAW not in v for v in values)):
                                if len(timed_drafts)>=8:timed_drafts.pop(next(iter(timed_drafts)))
                                timed_drafts[token]=tuple(values)
                    else:
                        values=ask()
                    if len(values)!=right-left:raise ValueError('字幕条数不匹配')
                    result.extend(values)
                if cancelled():raise Jumped()
                if len(result)!=len(cues):raise ValueError('字幕条数不匹配')
                return result
            if needs_translation and not remember:
                with perf.stage('translation',sum(b-a for a,b,_ in cues)):
                    result=request()
            else:result=request()
            return [list(x)+[y] for x,y in zip(cues,result)]

        while True:
            state,paused,goal=playback(clock,state)
            if focus_epoch!=state[3]:
                opening=None
                focus_epoch=state[3]
                proofs.running=False
            complete=len(cache)==count
            if complete and not proofs.pending:
                proofs.complete()
                rows=list(rendered(cache))
                if rows:
                    # Rendering an alternate review must not overwrite an
                    # existing transcript, which may have been edited.
                    unreadable_export=not export_allowed(dest,folder)
                    write_original=not unreadable_export if target=='original' else not os.path.lexists(original)
                    if write_original:
                        # The translated timeline can group a suspended
                        # topic with its verb. Keep the original export on
                        # the recognizer's untouched time intervals.
                        originals=rows
                        if timeline is not None:
                            originals=timeline.rows
                        elif joint_reading:
                            originals=[]
                            for n,part in sorted(cache.items()):
                                src=read_packet(speech/f'{n}.asr',total)
                                if not src or list(src[4])!=list(part['limits']):
                                    # A joined phrase in a translated slot cannot
                                    # stand in for missing original timestamps.
                                    originals=None
                                    break
                                originals.extend(src[0])
                        if originals is not None:atomic(original,srt(originals,2))
                    if unreadable_export:
                        publish('字幕已生成，保留旧文件，本次未覆盖',True)
                        return
                    if target!='original':atomic(dest,srt(rows,3))
                    misses=sum(RAW in x[3] for x in rows)
                    if proofs.enabled or lab or misses:
                        try:
                            meta=dict(stamp=dest.stat().st_mtime_ns,total=proofs.total,
                                      fallback=proofs.fallback,changed=proofs.changed,
                                      semantic_lines=proofs.semantic_lines)
                            if lab:meta['listen']=evidence.collect(cache)
                            if lab or misses:meta['srt_hash']=hashlib.sha256(dest.read_bytes()).hexdigest()
                            if misses:meta['retry_hash']=meta['srt_hash']
                            atomic(folder/'review.meta',json.dumps(meta))
                        except OSError:pass  # Statistics are optional once the SRT is safe.
                    publish((f'已保存 · {misses} 句暂用原文，重新加载可重试' if misses else '已保存字幕 · '+language_label),True)
                else:publish('未识别到对白，请检查音轨',True)
                return
            current=landing(state[0],count,boundaries)
            ready={**cache,**tails}
            if timeline is not None:current=timeline.needed(state[0],current,ready,proofs.pending)
            slot=choose_slot(state,count,ready,ahead)
            # Quiet boundaries may fall just to either side of a nominal
            # slot. Resolve them before spending time on a different cue.
            if current not in ready or (current in tails and state[0]<tails[current]['limits'][0]):
                slot=current
            if proofs.enabled and policy=='quality' and current in tails:
                # Review requires a complete slot. Prioritize this prefix now
                # so a seek preview cannot leave quality playback waiting.
                slot=current
            elif proofs.pending and (timeline is None or current in ready):
                selected=proofs.choose(state,paused,current,count,ahead,ready,total,complete,goal)
                if selected is not None:
                    n,batch,_=selected
                    # Let the ordinary next draft run first if it will supply
                    # missing context. Never force a decode or stall a seek.
                    if not (n in late_questions and late_questions[n]//proofs.size==batch
                            and slot==n+1 and slot not in known):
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
            cached_speech=read_packet(job,total)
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
            late_start=None
            pair_context=None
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
            if lab and isinstance(data,evidence.FirstCue):
                # Never enter tails, late review, history or persistent state.
                # A full record or a new epoch invalidates this transient view.
                latest,paused,_=playback(clock,state)
                if (paused or state[3]!=latest[3] or latest[0]>=hi or slot in known
                        or slot in tails or landing(latest[0],count,boundaries)!=slot):continue
                state=latest
                try:
                    needs_translation=target not in ('original',lang)
                    if target!='original':translator_for(needs_translation)
                    glimpse=translate(items,[],before,after)
                except Jumped:continue
                latest,paused,_=playback(clock,state)
                if (not paused and state[3]==latest[3] and latest[0]<hi
                        and landing(latest[0],count,boundaries)==slot
                        and glimpse and all(RAW not in v[3] for v in glimpse)):
                    state=latest
                    opening=(slot,state[3],dict(limits=[lo,hi],rows=glimpse,lang=lang))
                    publish('临时字幕 · 正在复听')
                continue
            inspect_events=evidence.hints(data) if lab else ()
            annotations=evidence.for_translation(inspect_events) if lab else ()
            if timeline is None and joint_reading and lang=='ja':
                if len(data)>=7 and data[6]:
                    neighbor=japanese_neighbor(slot,(lo,hi),1,'')
                    items=echoed_action(items,hi,after,data[6],neighbor)
                if annotations:
                    items=evidence.clauses(items,annotations,sakura_clauses)
                else:items=sakura_clauses(items)
            # A cold model can spend several seconds in ASR. Prefer the
            # current line, not the clock position before that call. If
            # playback crossed a slot its transcript is already on disk.
            latest=position(clock,state)
            if latest[3]!=state[3]:continue
            state=latest
            preview=len(data)==5 and pump is not None
            if not preview:boundaries[slot]=(lo,hi)
            focus=landing(state[0],count,boundaries)
            if timeline is not None:focus=timeline.needed(state[0],focus,ready)
            if slot!=focus and focus not in ready:continue
            # The position decides which temporary translation to show, not
            # the grouping to commit. A partial ASR result may stay visible,
            # but cannot provide a suffix for a complete Japanese transcript.
            # A timed caption can still be visible after its slot has
            # ended. Commit its whole source slot for either translator,
            # including under limited lookahead, so review can finish.
            fixed=not preview and (timeline is not None or (lab and joint_reading and lang=='ja'))
            staged=tails.get(slot) if fixed else None
            tail=None if fixed else tails.get(slot)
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
                    if timeline is not None and needs_translation and slot==focus and now>=hi and not tail:
                        # Prefer the line visible across a window edge. Its
                        # cached end is clipped to hi, but it is still on air.
                        carried=next((i for i,x in enumerate(items) if x[0]<=now<timeline.finish(*x)),None)
                        if carried is not None:active,pivot=True,carried
                    urgent=pivot>0 or preview or (focus_epoch!=initial_epoch and active)
                    end=min(len(items),pivot+(1 if urgent else 2)) if active else len(items)
                    resume=(interrupted_pair is not None and not (active or preview or tail)
                            and interrupted_pair[:4]==(slot,lo,hi,items))
                    if resume:end=2
                    if timeline is not None:pivot,end,start=timeline.preview_limits(items,pivot,end,lo)
                    elif lab:pivot,end,start=evidence.draft_limits(items,pivot,end,lo,annotations)
                    else:start=lo if not pivot else max(lo,items[pivot-1][1])
                    def early_part(stop,rows):
                        if lab:return evidence.live_part(start,stop,rows,lang,annotations)
                        return {'limits':[start,stop],'rows':rows,'lang':lang}
                    def draft(left,right):
                        nonlocal late_start,pair_context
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
                        missing_neighbor=not upcoming and slot+1<count and slot+1 not in known
                        if len(upcoming)<5:
                            upcoming+=japanese_neighbor(slot,(lo,hi),1,after)
                        past=[r[:] for r in nearby_turns(past,items[left][0],-1)]
                        future=nearby_turns(upcoming,items[right-1][1],1)
                        if annotations:
                            past=evidence.trusted_context(past,annotations,-1,items[left][0])
                            future=evidence.trusted_context(future,annotations,1,items[right-1][1])
                        context='\n'.join(r[2] for r in future)
                        if joint_reading and left==0 and right==2 and right<len(items):
                            pair_context=(tuple(tuple(r) for r in past),context)
                            if resume and interrupted_pair[4]==pair_context:return interrupted_pair[5]
                        result=translate(items[left:right],past,'',context,annotations)
                        # Only revisit an uninterrupted, unreviewed group
                        # missing its right neighbour. Keep the first draft
                        # visible and limit extra work to a single short batch.
                        if (missing_neighbor and joint_reading and review=='on' and policy=='flow' and not terms.strip()
                                and not (pivot or preview or tail or future or after or urgent)
                                and right==len(items) and hi-items[-1][1]<=4):
                            # A long initial group can span several review
                            # batches. Only the final one owns this boundary.
                            edge=max(left,right-2,((right-1)//proofs.size)*proofs.size)
                            if any(hi-r[1]<=4 and implicit_question(*r[2:]) is not None
                                   for r in result[edge-left:]):
                                late_start=edge
                        return result
                    keep_preview=False
                    if fixed:
                        # Use the opening two cues only at the very beginning.
                        # Preserve a simultaneous reply and its principal cue.
                        split=slot==0 and (joint_reading or active)
                        if timeline is not None and split:
                            # The first timed preview already includes any
                            # turn that overlaps its last line. Save the same
                            # group so a cold open does not decode it twice.
                            _,head,_=timeline.preview_limits(items,0,min(2,len(items)),lo)
                        else:
                            _,head,_=evidence.draft_limits(items,0,min(2,len(items)) if split else len(items),lo,annotations)
                        keep_preview=staged is not None and staged['limits'][0]<=now<staged['limits'][1]
                        if active and not keep_preview and (pivot or end!=head):
                            # Only the landed line gets preliminary work. Do
                            # not put it in rows, history, the SRT or reviews.
                            temp=draft(pivot,end)
                            if cancelled():raise Jumped()
                            stop=items[end][0] if end<len(items) else hi
                            if stop>start:
                                tails.pop(slot,None)
                                partial[slot]=early_part(stop,temp)
                                publish('落点字幕已就绪，正在预译后续对白')
                                keep_preview=True
                            late_start=pair_context=None
                        pivot,end,start,urgent=0,head,lo,False
                    rows=draft(pivot,end)
                    if end<len(items):
                        # Keep canonical translation batches independent of
                        # seeking. A cut through a pair cannot be advertised
                        # as ready while the second half is still in flight.
                        split_pair=timeline is not None and any(r[1]>items[end][0] for r in items[:end])
                        if not keep_preview and not split_pair:
                            if fixed:tails.pop(slot,None)
                            partial[slot]=early_part(items[end][0],rows)
                            publish('落点字幕已就绪，正在预译后续对白' if urgent else '前两句已就绪，正在预译后续对白')
                        rows+=draft(end,len(items))
                    if pivot or preview:
                        if tail:rows.extend(tail['rows'])
                        tails[slot]=early_part(hi,rows)
                        partial.clear()
                        publish('已优先处理跳转位置，继续向后预译')
                        continue
                except Jumped:
                    if (pair_context is not None and slot in partial and not (urgent or tail)
                            and len(rows)==2 and not any(RAW in r[3] for r in rows)):
                        interrupted_pair=(slot,lo,hi,items,pair_context,rows)
                    partial.clear()
                    continue
            partial.clear()
            if preview:
                tails[slot]={'limits':[lo,hi],'rows':rows,'lang':lang}
                publish('已检查跳转位置，继续向后预译')
                continue
            if fixed:tails.pop(slot,None)
            if tail:
                rows.extend(tail['rows'])
                del tails[slot]
            part={'limits':[lo,hi],'rows':rows,'lang':lang}
            if lab:part['listen']=evidence.checkpoints(inspect_events)
            if interrupted_pair is not None and interrupted_pair[0]==slot:interrupted_pair=None
            for token in tuple(timed_drafts):
                if token[0]==slot:del timed_drafts[token]
            if late_start is not None:late_questions[slot]=late_start
            proofs.register(slot,part)
            persist(slot,part)
            cache[slot]=part
            publish(f'已完成 {len(cache)} / {count} 段')

def _assist_segment(s):
    # Send word confidence as well as timing. Discarding it would disable
    # the two-pass boundary check only on GPU-assisted slots.
    words=[]
    for w in getattr(s,'words',None) or ():
        word=dict(start=float(w.start),end=float(w.end),word=getattr(w,'word',None))
        confidence=getattr(w,'probability',None)
        if confidence is not None and 0<=float(confidence)<=1:word['probability']=float(confidence)
        words.append(word)
    return dict(start=float(s.start),end=float(s.end),text=str(s.text),words=words,
                no_speech_prob=float(s.no_speech_prob),avg_logprob=float(s.avg_logprob),
                compression_ratio=float(s.compression_ratio))

def assist_main(base:Path,mode:str):
    """One CUDA recognizer per helper. Reserve stdout for the pipe protocol."""
    from contextlib import redirect_stdout
    source,sink=sys.stdin.buffer,sys.stdout.buffer

    def send(message):
        line=json.dumps(message,ensure_ascii=True,separators=(',',':'),allow_nan=False)
        sink.write(line.encode('ascii')+b'\n')
        sink.flush()

    try:
        with open(os.devnull,'w') as quiet,redirect_stdout(quiet),ExitStack() as resources:
            import numpy as np
            folder=gpu_directory(base)
            libraries,compute=cuda_runtime(folder)
            resources.callback(libraries.close)
            if vram_available(folder)<(1664 if mode in ('turbo','anime','duo') else 1024)*1024**2:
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
                parts,info=decode_speech(model,np.frombuffer(payload,dtype='<f4'),**kwargs)
                duration=float(info.duration_after_vad)
                send(dict(segments=[_assist_segment(s) for s in parts] if duration else [],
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


def player_options(base,mode):
    # The host always selects the data directory. Sharing a verified copy
    # of the additional models does not change the glossary or output root.
    choice=os.environ.get('KUMO_JP_PASS','standard')
    if mode!='duo':return dict(lab_root=base)
    extra=choice in ('cross','haas')
    prefer=os.environ.get('KUMO_JP_TEXT')=='1'
    params=dict(lab_root=base,adaptive=choice=='haas',standard_duo=not extra,
                prefer_jp_text=prefer,require_jp_text=prefer and os.environ.get('KUMO_REQUIRE_TEXT')=='1')
    if extra and os.environ.get('KUMO_REUSE_SPEECH')=='1':
        params['optional_models']=base.parent/'KumoSubtitleLab'/'models'
    return params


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
        params=player_options(Path(base),mode)
        play(Path(path),int(track),status,lang,Path(base),mode,*(targets or ["zh"]),**params)
    except Exception as e:
        atomic(status.with_suffix('.log'),traceback.format_exc())
        write_state(status,'字幕失败 · '+str(e).split('\n')[0][:100],error=True)
        sys.exit(1)
