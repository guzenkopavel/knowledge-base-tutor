class CaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    // Both channels share one continuous conversion to the wire clock. Some
    // devices ignore the requested AudioContext rate and run at 44.1/48 kHz.
    this.frameSize = 480;
    this.inputSamples = 0;
    this.nextSample = 0;
    this.step = sampleRate / 24000;
    this.previousMic = 0;
    this.previousReference = 0;
    this.buffer = new Float32Array(this.frameSize);
    this.offset = 0;
    this.reference = new Float32Array(this.frameSize);
    this.captureSamples = 0;
    this.referenceEnabled = false;
    this.muted = false;
    this.speechFrames = 0;
    this.silenceFrames = 0;
    this.port.onmessage = event => {
      if (event.data?.type === 'mute') { this.muted = Boolean(event.data.muted); if(this.muted)this.previousMic=0; }
      if (event.data?.type === 'reference') this.referenceEnabled = Boolean(event.data.enabled);
    };
  }

  process(inputs) {
    const input = inputs[0]?.[0] ?? new Float32Array(128);
    const reference=inputs[1]?.[0];
    let energy = 0;
    for (let index = 0; index < input.length; index += 1) {
      const sample = this.muted ? 0 : input[index];
      const ref=reference?.[index]??0;
      const at=this.inputSamples++;
      if(at===0){this.previousMic=sample;this.previousReference=ref;}
      while(this.nextSample<=at){
        const fraction=this.nextSample-at+1;
        this.buffer[this.offset]=this.previousMic+(sample-this.previousMic)*fraction;
        this.reference[this.offset]=this.previousReference+(ref-this.previousReference)*fraction;
        this.offset++;
        this.nextSample+=this.step;
        if(this.offset===this.frameSize)this.flush();
      }
      this.previousMic=sample;this.previousReference=ref;
      energy += sample * sample;
    }
    const rms = Math.sqrt(energy / input.length);
    if (!this.muted && rms > 0.025) {
      this.speechFrames += 1;
      this.silenceFrames = 0;
      if (this.speechFrames === Math.ceil(sampleRate * 0.12 / input.length)) this.port.postMessage({ type: 'speech' });
    } else if (this.speechFrames > 0) {
      this.silenceFrames += 1;
      if (this.silenceFrames > Math.ceil(sampleRate * 0.3 / input.length)) this.speechFrames = 0;
    }
    return true;
  }

  flush() {
    const pcm = new Int16Array(this.frameSize);
    for (let index = 0; index < this.frameSize; index += 1) {
      const sample = Math.max(-1, Math.min(1, this.buffer[index]));
      pcm[index] = sample < 0 ? sample * 32768 : sample * 32767;
    }
    this.buffer.fill(0);
    this.offset = 0;
    let reference;
    if(this.referenceEnabled){reference=new Int16Array(this.frameSize);for(let i=0;i<reference.length;i++)reference[i]=Math.round(Math.max(-1,Math.min(1,this.reference[i]))*32767);}
    this.port.postMessage({ type: 'pcm', pcm,startSample:this.captureSamples,...(reference?{reference}:{}) });
    this.captureSamples+=this.frameSize;
    this.reference.fill(0);
  }
}

registerProcessor('capture-processor', CaptureProcessor);
