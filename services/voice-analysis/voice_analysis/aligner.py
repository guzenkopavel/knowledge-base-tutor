"""Align only locally retained assistant PCM against its known text."""
import hashlib,json,re
from pathlib import Path
import numpy as np

MODEL = 'Systran/faster-whisper-base'
REVISION = 'ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66'

def verify_model(path):
    root=Path(path);manifest=json.loads((root/'manifest.json').read_text())
    files={'model.bin','config.json','tokenizer.json','vocabulary.txt','README.md'}
    if manifest.get('model')!=MODEL or manifest.get('revision')!=REVISION or set(manifest.get('files',{}))!=files:
        raise ValueError('Prepare the pinned local alignment model')
    for name in files:
        if hashlib.sha256((root/name).read_bytes()).hexdigest()!=manifest['files'][name]:raise ValueError('Alignment model checksum mismatch')

def tokens(text):
    return re.findall(r"[\w]+(?:['’-][\w]+)*", text.casefold(), re.UNICODE)

def heard_prefix(text, words, cursor_ms):
    """Never infer words from duration or accept ASR substitutions as facts."""
    expected=tokens(text);accepted=0;boundary=0.;uncertain=False
    for word in words:
        found=tokens(word['word'])
        if not found:continue
        if expected[accepted:accepted+len(found)]!=found or word['probability']<.65:
            uncertain=True;break
        if word['end']*1000>cursor_ms-60:
            uncertain=True;break
        accepted+=len(found);boundary=word['end']*1000
    # Preserve canonical spelling/case/punctuation; ASR is evidence, not the text source.
    spans=list(re.finditer(r"[\w]+(?:['’-][\w]+)*",text,re.UNICODE))
    end=spans[accepted-1].end() if accepted else 0
    return dict(prefix=text[:end],boundaryMs=round(boundary),uncertain=text[end:].strip(),
                method='whisper-base-forced-cpu-int8',matchedWords=accepted,
                status='aligned' if accepted else 'uncertain')

class Aligner:
    def __init__(self,path):
        from faster_whisper import WhisperModel
        verify_model(path)
        self.model=WhisperModel(str(path),device='cpu',compute_type='int8',cpu_threads=2,num_workers=1,local_files_only=True)

    def align(self,pcm,rate,text,cursor):
        if rate!=16000 or len(pcm)%2 or not 0<len(pcm)<=12*rate*2:raise ValueError('Invalid alignment audio')
        samples=np.frombuffer(pcm,dtype='<i2').astype(np.float32)/32768
        if not 0<=cursor<=len(samples):raise ValueError('Cursor outside audio')
        # Forced alignment uses the already known text, with no autoregressive
        # transcription pass. Keep the low acoustic confidence boundary explicit.
        from faster_whisper.tokenizer import Tokenizer
        language='ru' if re.search('[а-яё]',text,re.I) else 'en'
        tokenizer=Tokenizer(self.model.hf_tokenizer,self.model.model.is_multilingual,task='transcribe',language=language)
        features=self.model.feature_extractor(samples)
        encoded=self.model.encode(features)
        alignment=self.model.find_alignment(tokenizer,[tokenizer.encode(' '+text)],encoded,min(3000,len(samples)//160))[0]
        words=[dict(word=w['word'],start=float(w['start']),end=float(w['end']),probability=float(w['probability'])) for w in alignment]
        return {**heard_prefix(text,words,cursor/rate*1000),'words':words}
