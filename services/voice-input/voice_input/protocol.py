from typing import Literal, Annotated, Union
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, AfterValidator
from .limits import MAX_UTTERANCE_CHARS, checked_text
UtteranceText=Annotated[str,AfterValidator(checked_text)]

class Command(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    v: Literal[1]
class StartCommand(Command):
    type: Literal['start']
    callId: str = Field(min_length=1,max_length=100)
    sampleRate: Literal[24000]
    acousticCues: bool = False
    liveLaughter: bool = False
    diarization: bool = False
    keyterms: list[Annotated[str,Field(max_length=100)]] = Field(max_length=50)
class MuteCommand(Command):
    type: Literal['mute']
    muted: bool
class EndCommand(Command):
    type: Literal['end']
class AlignStart(Command):
    type: Literal['align']
    callId: str=Field(min_length=1,max_length=100)
    turnId: int=Field(ge=0)
    segmentId: int=Field(ge=-1)
    revision: int=Field(ge=0)
    sampleRate: Literal[16000]
    playedSamples: int=Field(ge=0)
    bytes: int=Field(gt=0,le=384000)
    text: str=Field(min_length=1,max_length=2000)
commands=TypeAdapter(Annotated[Union[StartCommand,MuteCommand,EndCommand],Field(discriminator='type')])
class InputAudioCommand(Command):
    type: Literal['input_audio']
    startSample: int=Field(ge=0,le=9007199254740991)
    pcm: str=Field(max_length=43692)
commands_v2=TypeAdapter(Annotated[Union[StartCommand,MuteCommand,EndCommand,InputAudioCommand],Field(discriminator='type')])
class StartV3(StartCommand):
    earlyReview: Literal['off','shadow','active']='off'
commands_v3=TypeAdapter(Annotated[Union[StartV3,MuteCommand,EndCommand,InputAudioCommand],Field(discriminator='type')])
def parse_command(raw,version=1):
    if not isinstance(raw,str) or len(raw)>(65536 if version>=2 else 16384): raise ValueError('Invalid command')
    if version>=2:
        import json
        data=json.loads(raw)
        if data.get('v')!=version:raise ValueError('Version mismatch')
        return (commands_v3 if version==3 else commands_v2).validate_python({**data,'v':1})
    return commands.validate_json(raw)
def validate_pcm(data):
    if not isinstance(data,bytes) or len(data)%2 or len(data)>131072: raise ValueError('Invalid PCM')
    return data

# Keep outbound data finite and bounded as well as incoming commands.
class VoiceBase(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    v: Literal[1]
    callId: str=Field(min_length=1,max_length=100)
    seq: int=Field(gt=0)
    audioMs: float=Field(ge=0)
class SpeakerSpan(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    speakerId: int=Field(ge=0,le=255)
    startMs: float=Field(ge=0)
    endMs: float=Field(ge=0)
class SpeakerEvidence(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    inputEpoch: int=Field(ge=0)
    speakers: list[Annotated[int,Field(ge=0,le=255)]]=Field(max_length=16)
    spans: list[SpeakerSpan]=Field(max_length=256)
    complete: bool
    overlap: bool
    confidence: float|None=Field(ge=0,le=1)
class Ready(VoiceBase):
    type: Literal['ready']
    model: Literal['smart-turn-v3.2-cpu']
class Vad(VoiceBase):
    acousticCue: Literal['laughter'] | None = None
    type: Literal['vad']
    utteranceId: int=Field(ge=0)
    phase: Literal['start','activity','stop']
class Transcript(VoiceBase):
    type: Literal['transcript']
    utteranceId: int=Field(ge=0)
    text: UtteranceText=Field(max_length=MAX_UTTERANCE_CHARS)
    stable: bool
    confidence: float|None=Field(ge=0,le=1)
    startMs: float|None=Field(ge=0)
    endMs: float|None=Field(ge=0)
class Endpoint(VoiceBase):
    speakerEvidence: SpeakerEvidence | None = None
    acousticCue: Literal['laughter'] | None = None
    type: Literal['endpoint']
    utteranceId: int=Field(ge=0)
    text: UtteranceText=Field(max_length=MAX_UTTERANCE_CHARS)
    reason: Literal['smart_turn','watchdog']
class Empty(VoiceBase):
    cueStartMs: float | None = Field(default=None, ge=0)
    acousticCue: Literal['laughter'] | None = None
    type: Literal['empty_turn']
    utteranceId: int=Field(ge=0)
class Metric(VoiceBase):
    type: Literal['metric']
    name: Literal['smart_turn_ms','input_clipping']
    value: float
class Error(VoiceBase):
    type: Literal['error']
    code: Literal['stt','model','protocol','overload']
    message: str=Field(max_length=2000)
VoiceEnvelope=TypeAdapter(Annotated[Union[Ready,Vad,Transcript,Endpoint,Empty,Metric,Error],Field(discriminator='type')])

class Hypothesis(VoiceBase):
    v: Literal[2]
    type: Literal['hypothesis']
    inputEpoch: int=Field(ge=0)
    utteranceId: int=Field(ge=0)
    revision: int=Field(ge=0)
    text: UtteranceText=Field(max_length=MAX_UTTERANCE_CHARS)
    full: bool
    stablePrefix: UtteranceText=Field(max_length=MAX_UTTERANCE_CHARS)
    startMs: float|None=Field(ge=0)
    endMs: float|None=Field(ge=0)
