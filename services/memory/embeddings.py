"""Bounded OpenAI-compatible embedding request; no content is logged."""
import json
import urllib.request

from services.memory.vector_store import _vector


class _RejectRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Embeddings:
    def __init__(self, endpoint, api_key, timeout=30):
        if not endpoint.startswith(('https://','http://')) or not api_key:
            raise ValueError('invalid embedding configuration')
        self.endpoint, self.api_key, self.timeout = endpoint, api_key, timeout

    def embed(self, text, model, dimensions):
        body = json.dumps({'model':model,'input':text,'dimensions':dimensions}).encode()
        request = urllib.request.Request(self.endpoint, data=body, headers={
            'Content-Type':'application/json','Authorization':'Bearer '+self.api_key})
        with urllib.request.build_opener(_RejectRedirect).open(request,timeout=self.timeout) as response:
            raw=response.read(1024*1024+1)
        if len(raw)>1024*1024:
            raise ValueError('embedding response too large')
        reply=json.loads(raw)
        if not isinstance(reply,dict) or not isinstance(reply.get('data'),list) or len(reply['data'])!=1:
            raise ValueError('invalid embedding response')
        vector=reply['data'][0].get('embedding')
        _vector(vector)
        if len(vector)!=dimensions:
            raise ValueError('embedding dimension mismatch')
        return vector

    def embed_many(self, texts, model, dimensions):
        """Embed a bounded batch and reject missing, repeated or invalid indices."""
        if not isinstance(texts,list) or not 1 <= len(texts) <= 129 or any(
                not isinstance(text,str) or not text or len(text)>16000 for text in texts):
            raise ValueError('invalid embedding batch')
        body=json.dumps({'model':model,'input':texts,'dimensions':dimensions}).encode()
        request=urllib.request.Request(self.endpoint,data=body,headers={
            'Content-Type':'application/json','Authorization':'Bearer '+self.api_key})
        with urllib.request.build_opener(_RejectRedirect).open(request,timeout=self.timeout) as response:
            raw=response.read(16*1024*1024+1)
        if len(raw)>16*1024*1024:
            raise ValueError('embedding response too large')
        reply=json.loads(raw)
        data=reply.get('data') if isinstance(reply,dict) else None
        if not isinstance(data,list) or len(data)!=len(texts):
            raise ValueError('invalid embedding response')
        vectors=[None]*len(texts)
        for item in data:
            if not isinstance(item,dict) or type(item.get('index')) is not int:
                raise ValueError('invalid embedding index')
            index=item['index']
            if not 0<=index<len(vectors) or vectors[index] is not None:
                raise ValueError('invalid embedding index')
            vector=item.get('embedding')
            _vector(vector)
            if len(vector)!=dimensions:
                raise ValueError('embedding dimension mismatch')
            vectors[index]=vector
        return vectors
