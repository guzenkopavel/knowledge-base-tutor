"""Offline smoke only; not Russian quality or speaker-separation admission.

Run in the voice-analysis venv with the acoustic group installed. Arguments:
local model root (vap/ and pvad/), 24 kHz mono synthetic enrollment WAV, JSON.
No human enrollment, external call or automatic weight download.
"""
import json,time,sys,hashlib,resource,wave
from pathlib import Path

root=Path(sys.argv[1]).expanduser().resolve();wav=Path(sys.argv[2]);output=Path(sys.argv[3]);report={}
try:
 import torch
 torch.set_num_threads(2);sys.path.insert(0,str(root/'vap'))
 from vap.model import VapGPT,VapConfig
 p=root/'vap/example/VAP_3mmz3t0u_50Hz_ad20s_134-epoch9-val_2.56.pt'
 report['vap']={'checkpointSha256':hashlib.sha256(p.read_bytes()).hexdigest()}
 at=time.monotonic();m=VapGPT(VapConfig(load_pretrained=0))
 m.load_state_dict(torch.load(p,map_location='cpu',weights_only=True),strict=True);m.eval()
 with torch.inference_mode():out=m.probs(torch.zeros(1,2,16000*4))
 report['vap'].update(status='smoke',ms=round((time.monotonic()-at)*1000),shapes={k:list(v.shape) for k,v in out.items()})
except Exception as exc:report.setdefault('vap',{}).update(status='unavailable',reason=type(exc).__name__+': '+str(exc)[:800])
try:
 import torch,onnxruntime as ort,numpy as np
 from scipy.signal import resample_poly
 from speechbrain.inference.speaker import EncoderClassifier
 at=time.monotonic();p=root/'pvad/spkrec-ecapa-voxceleb'
 emb=EncoderClassifier.from_hparams(source=str(p),savedir=str(p),run_opts={'device':'cpu'})
 with wave.open(str(wav)) as f:
  assert f.getframerate()==24000 and f.getsampwidth()==2 and f.getnchannels()==1
  raw=f.readframes(f.getnframes())
 audio=resample_poly(np.frombuffer(raw,'<i2').astype(np.float32)/32768,2,3)
 with torch.inference_mode():
  speaker=emb.encode_batch(torch.from_numpy(audio[:80000]).unsqueeze(0))[0][0];speaker=speaker/speaker.norm(p=2)
 options=ort.SessionOptions();options.intra_op_num_threads=2
 session=ort.InferenceSession(str(root/'pvad/pvad.onnx'),sess_options=options,providers=['CPUExecutionProvider'])
 mel=np.zeros((1,80,15),np.float32);gru=np.zeros((2,1,256),np.float32);probs=[]
 for start in range(0,len(audio)-160,160):
  out=session.run(None,{'input_audio':audio[start:start+160][None,:],'spkemb':speaker.numpy()[None,:],'mel_buffer':mel,'gru_buffer':gru})
  probs.append(float(out[1][0][0]));mel,gru=out[2],out[3]
 report['pvad']={'status':'smoke','ms':round((time.monotonic()-at)*1000),'frames':len(probs),'max':max(probs),'mean':float(np.mean(probs)),'scope':'explicit synthetic corpus enrollment only; no human voiceprint'}
except Exception as exc:report['pvad']={'status':'unavailable','reason':type(exc).__name__+': '+str(exc)[:800]}
report['rssMaxBytes']=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
output.write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report))
