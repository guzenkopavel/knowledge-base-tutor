"""Exercise the real Hindsight HTTP receipt without a working external model."""
from uuid import uuid4
import json
import sys
import time

from services.memory.engine_queue import _opaque
from services.memory.hindsight import Hindsight

engine = Hindsight('http://hindsight:8888')
state_file = '/tmp/companion-hindsight-transport.json'
if sys.argv[1] == 'create':
    bank = _opaque('bank-', ['transport-test','tenant','user','persona','','main'])
    document = _opaque('doc-', ['transport-test','source',1])
    operation = str(uuid4())
    engine.submit(bank,document,operation,'Синтетический текст для проверки транспорта.')
    with open(state_file,'w') as output:
        json.dump({'bank':bank,'operation':operation},output)
else:
    with open(state_file) as source:
        state = json.load(source)
    bank,operation = state['bank'],state['operation']
    for attempt in range(60):
        try:
            status = engine.operation(bank,operation)
            if status != 'not_found':
                break
        except Exception:
            pass
        time.sleep(1)
    else:
        raise RuntimeError('Hindsight operation did not recover')
status = engine.operation(bank,operation)
assert status in ('pending','queued','processing','running','completed','failed'), status
print('Hindsight transport:',sys.argv[1],'- async operation receipt accepted')
