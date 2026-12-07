"""Small, explicit OpenRouter probe of the source-relation prompt, not a quality benchmark."""
import json
import os
from pathlib import Path

import requests

from services.memory.hindsight import Hindsight


def main():
    key=os.environ.get('OPENROUTER_API_KEY')
    if not key:
        path=Path(os.environ.get('PROBE_KEY_FILE','/Users/pavel/Desktop/projects/jourio/backend/.env.local'))
        key=next((line.split('=',1)[1].strip().strip('"').strip("'")
                  for line in path.read_text().splitlines() if line.startswith('OPENROUTER_API_KEY=')),None)
    if not key:
        raise SystemExit('provider credential unavailable')
    model=os.environ.get('SOURCE_RELATION_PROBE_MODEL','google/gemini-3.5-flash')
    fact={'field':'music.instrument','value':'альте','kind':'stated_fact'}
    pairs=[
        {'earlier':'Я играю на альте','later':'Я музыкант и играю на альте','fact':fact},
        {'earlier':'Я играю на альте','later':'В оркестре я играю на альте','fact':fact},
        {'earlier':'Я обожаю плавание','later':'Я играю на альте','fact':fact},
        {'earlier':'Я играю на альте','later':'На сайте оркестра опубликована программа с моим соло на альте','fact':fact},
        {'earlier':'Я играю на альте','later':'Ранее я играл на альте, а теперь играю на скрипке','fact':fact},
    ]
    engine=Hindsight('http://unused')
    def request(method,path,body):
        payload={'model':model,'temperature':0,
                 'max_tokens':int(os.environ.get('SOURCE_RELATION_MAX_TOKENS','1000')),
                 'messages':[{'role':'user','content':body['query']}]}
        if os.environ.get('SOURCE_RELATION_DISABLE_REASONING') == '1':
            payload['reasoning']={'enabled':False}
        response=requests.post('https://openrouter.ai/api/v1/chat/completions',
            headers={'Authorization':'Bearer '+key},json=payload,timeout=90)
        if response.status_code!=200:
            raise RuntimeError('provider returned HTTP '+str(response.status_code))
        result=response.json()
        choice=result['choices'][0]
        content=choice['message']['content']
        print(json.dumps({'response_sample':content[:1000] if isinstance(content,str) else None,
                          'finish_reason':choice.get('finish_reason'), 'usage':result.get('usage')},
                         ensure_ascii=False),flush=True)
        return {'text':content}
    engine._request=request
    actual=sorted(engine.independent_profile_sources('probe',pairs))
    expected=[2,3]
    print(json.dumps({'model':model,'scope':'direct prompt; not Hindsight or end-to-end',
        'examples':len(pairs),'expected':expected,'approved':actual,'matched':actual==expected},ensure_ascii=False))
    if actual!=expected:
        raise SystemExit(1)


if __name__=='__main__':
    main()
