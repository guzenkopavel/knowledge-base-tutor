"""Re-read the earlier Memory fixture after the Profile transfer exercise."""
import json
from pathlib import Path
import requests

state = json.loads(Path('/tmp/companion-shared-cutover-memory.json').read_text(encoding='utf-8'))
url = 'http://127.0.0.1:8000/v1' + state['path'] + '/recall'
headers = {'Authorization': 'Bearer ' + state['app']}


def recall(lookup, **extra):
    response = requests.post(url, headers=headers, timeout=40,
                             json={'purpose': 'direct_answer', 'lookup': lookup} | extra)
    response.raise_for_status()
    return response.json()['hits']


assert not recall({'by_refs': [state['removed']]})
assert not recall({'by_refs': [state['foreign']]})
current = recall({'by_refs': [state['corrected']]})
assert [hit['text'] for hit in current] == ['Я занимаюсь гончарным делом'], current
previous = recall({'query': 'керамикой'}, view={'mode': 'known', 'known_at': state['cutoff']})
assert [hit['text'] for hit in previous if hit['evidence']['ref']['id'] == state['original']['id']] == [
    'Я занимаюсь керамикой'], previous
semantic = recall({'query': 'Какой струнный инструмент я изучаю?'})
found = {hit['evidence']['ref']['id'] for hit in semantic}
assert state['survivor']['id'] in found and state['foreign']['id'] not in found, semantic
print('Memory HTTP after Profile transfer: correction, historical view, forgotten and foreign sources: OK')
