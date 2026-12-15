"""Offline acoustic models. No microphone audio is persisted."""
import os
os.environ['PIPECAT_SMART_TURN_LOG_DATA'] = '0'
import time
import numpy as np
import soxr

def create_analyzers():
    from pipecat.audio.vad.silero import SileroVADAnalyzer
    from pipecat.audio.vad.vad_analyzer import VADParams
    from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
    from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
    return (SileroVADAnalyzer(sample_rate=16000, params=VADParams(confidence=.7,start_secs=.2,stop_secs=.2)),
            LocalSmartTurnAnalyzerV3(sample_rate=16000,cpu_count=1,params=SmartTurnParams(stop_secs=3,pre_speech_ms=500,max_duration_secs=8)))

class PcmResampler:
    def __init__(self,input_rate):
        if input_rate != 24000: raise ValueError('Expected 24 kHz mono PCM')
        self.stream = soxr.ResampleStream(input_rate,16000,1,dtype='float32')
    def feed(self,data,last=False):
        if len(data)%2 or len(data)>131072: raise ValueError('Invalid PCM size')
        samples = np.frombuffer(data,dtype='<i2').astype(np.float32)/32768
        result = self.stream.resample_chunk(samples,last=last)
        return (np.clip(result,-1,32767/32768)*32768).astype('<i2').tobytes()

def doctor():
    started=time.perf_counter()
    vad,turn=create_analyzers()
    # Exercise real ONNX inference, not just successful imports.
    prediction=turn._predict_endpoint(np.zeros(16000,dtype=np.float32))
    return {'ready':True,'model':'smart-turn-v3.2-cpu','loadMs':round((time.perf_counter()-started)*1000),'prediction':str(prediction)}
