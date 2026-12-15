"""Coverage-aware LocalAgreement; a rolling ASR tail is never a full thought."""
import re
from .limits import checked_text, UtteranceTooLong

def words(text):return re.findall(r"[\w'-]+",text.casefold())

class HypothesisAssembler:
    def __init__(self):self.reset()
    def reset(self):
        self.parts=[];self.previous=[];self.text='';self.revision=0;self.start=None;self.covered=True
    def invalidate(self):
        self.previous=[];self.revision+=1
    def observe(self,text,*,final,full,start,end):
        if self.start is None:self.start=start
        complete=checked_text(' '.join([*self.parts,text]).strip())
        full=bool(full and self.covered and start is not None and end is not None)
        current=words(complete);prefix=[]
        if full:
            for old,new in zip(self.previous,current):
                if old!=new:break
                prefix.append(new)
        if complete!=self.text:self.revision+=1
        self.text=complete;self.previous=current if full else []
        if final:
            self.parts.append(text);self.covered &= full
        stable=' '.join(prefix)
        try:checked_text(stable)
        except UtteranceTooLong:stable=''  # Optional speculation must not reject a valid full utterance.
        return dict(text=complete,revision=self.revision,full=full,stablePrefix=stable,
                    startMs=self.start,endMs=end)
