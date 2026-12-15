from voice_input.diarization import speaker_evidence, combine_evidence
from voice_input.grok_stt import GrokTranscriptAssembler

def segment(text, speaker, start=0, confidence=.95):
    words=[dict(text=w,start=start+i*.2,end=start+(i+1)*.2,speaker=speaker,speaker_confidence=confidence)
           for i,w in enumerate(text.split())]
    return dict(text=text,words=words,start=start,duration=len(words)*.2,is_final=True,speech_final=True)

def test_missing_or_invalid_word_labels_never_prove_one_speaker():
    e=segment('Привет мир',0)
    del e['words'][1]['speaker']
    assert not speaker_evidence(e)['complete']
    e['words'][1]['speaker']=True
    assert not speaker_evidence(e)['complete']
    e=segment('Привет мир',0);e['words'].pop()
    assert not speaker_evidence(e)['complete']

def test_speaker_confidence_and_overlap_are_not_invented_or_collapsed():
    e=segment('Голос привет',2,confidence=.88)
    a=speaker_evidence(e)
    assert a['speakers']==[2] and a['complete'] and a['confidence']==.88
    assert a['spans'][0]['startMs']==0 and a['spans'][0]['endMs']==400
    b=speaker_evidence(segment('Hello',3,.1))
    joined=combine_evidence([a,b])
    assert joined['speakers']==[2,3] and joined['overlap']
    e=segment('Hello',2);del e['words'][0]['speaker_confidence']
    assert speaker_evidence(e)['confidence'] is None

def test_stitched_final_replaces_chunk_labels_and_keeps_real_repeated_words():
    a=GrokTranscriptAssembler(diarize=True)
    first=segment('Голос привет',0);first['speech_final']=False
    a.frame(first)
    tail=segment('привет',1,.4);tail['speech_final']=False
    partial=a.frame(tail)
    assert partial.result['speakerEvidence']['speakers']==[0,1]
    final=segment('Голос привет привет',1)
    frame=a.frame(final)
    assert frame.text=='Голос привет привет'
    assert frame.result['speakerEvidence']['speakers']==[1]
    assert a.frame(final) is None

def test_silent_grok_chunk_finals_cannot_poison_next_speakers_coverage():
    a=GrokTranscriptAssembler(diarize=True)
    silent=dict(text='',words=[],start=0,duration=2,is_final=True,speech_final=False)
    assert a.frame(silent) is None
    silent={**silent,'start':2}
    assert a.frame(silent) is None
    final=segment('Да расскажи',1,5)
    frame=a.frame(final)
    assert frame.result['speakerEvidence']['complete']
    assert frame.result['speakerEvidence']['confidence']==.95
    assert frame.result['speakerEvidence']['speakers']==[1]
