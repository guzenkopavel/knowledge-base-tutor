import numpy as np
from voice_input.runtime import PcmResampler, doctor

def test_stateful_resampling():
    source = (np.sin(np.arange(24000) * .05) * 12000).astype('<i2').tobytes()
    stream = PcmResampler(24000)
    output = b''.join(stream.feed(source[i:i+960]) for i in range(0,len(source),960)) + stream.feed(b'',last=True)
    assert len(output) == 32000
    assert max(abs(np.frombuffer(output,dtype='<i2'))) > 11000

def test_reject_invalid_pcm():
    import pytest
    with pytest.raises(ValueError): PcmResampler(24000).feed(b'x')

def test_offline_models(monkeypatch):
    import socket
    def blocked(*args,**kwargs):raise AssertionError('Offline doctor attempted network access')
    monkeypatch.setattr(socket.socket,'connect',blocked)
    result = doctor()
    assert result['ready'] is True
    assert result['model'] == 'smart-turn-v3.2-cpu'
