import hashlib,json
import pytest
from voice_analysis.protocol import header,receive
from voice_analysis.aligner import heard_prefix,verify_model,MODEL,REVISION

H=dict(v=1,type='align',callId='a',turnId=2,segmentId=0,revision=1,sampleRate=16000,playedSamples=2,bytes=4,text='Снег белый. Потом растает.')
def test_closed_header_rejects_bad_versions_sizes_and_fields():
    assert header(json.dumps(H))==H
    for patch in [dict(v=True),dict(v=2),dict(bytes=384002),dict(bytes=3),dict(playedSamples=3),dict(revision=False),dict(extra=1)]:
        with pytest.raises(ValueError):header(json.dumps({**H,**patch}))

async def test_pcm_stream_cannot_lie_about_length_or_truncate():
    class Socket:
        def __init__(self,*parts):self.parts=iter(parts)
        async def recv(self):return next(self.parts)
    end=json.dumps(dict(v=1,type='end'))
    h,pcm=await receive(Socket(json.dumps(H),bytes(2),bytes(2),end))
    assert pcm==bytes(4) and h==H
    for parts in [(bytes(2),end),(bytes(6),end),(b'1',end)]:
        with pytest.raises(ValueError):await receive(Socket(json.dumps(H),*parts))

def test_partial_word_and_uncertain_boundary_never_become_heard_text():
    text='Снег белый. Потом растает.'
    words=[dict(word='Снег',start=0,end=.4,probability=.9),dict(word='белый.',start=.4,end=.9,probability=.9),dict(word='Потом',start=.9,end=1.4,probability=.2)]
    assert heard_prefix(text,words,700)['prefix']=='Снег'
    r=heard_prefix(text,words,2000)
    assert r['prefix']=='Снег белый' and r['uncertain']=='. Потом растает.'
    assert heard_prefix(text,[dict(word='Не снег',start=0,end=.4,probability=1)],1000)['status']=='uncertain'

def test_prepared_model_manifest_is_repeatable_and_rejects_tampering(tmp_path):
    names=['model.bin','config.json','tokenizer.json','vocabulary.txt','README.md']
    for name in names:(tmp_path/name).write_bytes(name.encode())
    manifest={'model':MODEL,'revision':REVISION,'files':{name:hashlib.sha256((tmp_path/name).read_bytes()).hexdigest() for name in names}}
    (tmp_path/'manifest.json').write_text(json.dumps(manifest));verify_model(tmp_path);verify_model(tmp_path)
    (tmp_path/'model.bin').write_bytes(b'changed')
    with pytest.raises(ValueError,match='checksum'):verify_model(tmp_path)
