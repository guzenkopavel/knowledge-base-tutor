"""Boundaries for provider-controlled SSE framing."""
import unittest
import json
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from unittest.mock import patch

import requests
from services.memory.gateway_transit import UpstreamError, _chunk_valid, _events, invoke, open_stream


class Response:
    def __init__(self, chunks):
        self.chunks = chunks
        self.raw = self
        self._reader = iter(chunks)

    def read1(self, _size, decode_content=True):
        return next(self._reader, b'')

    def iter_content(self, chunk_size):
        return iter(self.chunks)


class GatewayStreamParserTest(unittest.TestCase):
    def test_operator_output_limit_is_sent_in_both_modes(self):
        class Body:
            def upstream_body(self):
                return {'messages': []}
        class BufferedResponse(Response):
            status_code = 200
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                pass
        valid = {'id':'id','object':'chat.completion','created':1,'model':'model',
                 'choices':[{'index':0,'message':{'role':'assistant','content':'hello'},'finish_reason':'stop'}]}
        with patch('services.memory.gateway_transit.requests.post',
                   return_value=BufferedResponse([json.dumps(valid).encode()])) as post:
            invoke('http://test', 'token', 'model', Body(), max_output_tokens=256)
            self.assertEqual(post.call_args.kwargs['json']['max_tokens'], 256)
        response = BufferedResponse([])
        response.headers = {'Content-Type':'text/event-stream'}
        with patch('services.memory.gateway_transit.requests.post', return_value=response) as post:
            self.assertIs(open_stream('http://test', 'token', 'model', Body(), max_output_tokens=128), response)
            self.assertEqual(post.call_args.kwargs['json']['max_tokens'], 128)

    def test_short_event_is_delivered_before_provider_continues(self):
        release = Event()
        class Provider(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Type','text/event-stream')
                self.send_header('Connection','close')
                self.end_headers()
                self.wfile.write(b'data: first\n\n')
                self.wfile.flush()
                release.wait(5)
            def log_message(self,*_args):
                pass
        server = ThreadingHTTPServer(('127.0.0.1',0),Provider)
        thread = Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            with requests.get(f'http://127.0.0.1:{server.server_port}/',stream=True,timeout=(2,1)) as response:
                self.assertEqual(next(_events(response)),b'first')
        finally:
            release.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_compressed_chunked_stream_delivers_complete_events(self):
        release = Event()
        class Provider(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Type','text/event-stream')
                self.send_header('Content-Encoding','gzip')
                self.send_header('Transfer-Encoding','chunked')
                self.send_header('Connection','close')
                self.end_headers()
                compressor = zlib.compressobj(wbits=16 + zlib.MAX_WBITS)
                def emit(data):
                    self.wfile.write(f'{len(data):x}\r\n'.encode()+data+b'\r\n')
                    self.wfile.flush()
                try:
                    emit(compressor.compress(b'data: first\n\n')+compressor.flush(zlib.Z_SYNC_FLUSH))
                    if release.wait(5):
                        emit(compressor.compress(b'data: second\n\n')+compressor.flush(zlib.Z_FINISH))
                        self.wfile.write(b'0\r\n\r\n')
                        self.wfile.flush()
                except (BrokenPipeError,ConnectionResetError):
                    pass
            def log_message(self,*_args):
                pass
        server = ThreadingHTTPServer(('127.0.0.1',0),Provider)
        thread = Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            with requests.get(f'http://127.0.0.1:{server.server_port}/',stream=True,timeout=(2,1)) as response:
                events = _events(response)
                self.assertEqual(next(events),b'first')
                release.set()
                self.assertEqual(list(events),[b'second'])
        finally:
            release.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_fragmented_events_comments_and_incomplete_tail(self):
        self.assertEqual(list(_events(Response([b': ping\r\n', b'da', b'ta: one\r', b'\n\r\n',
                                                b'data: two\n\n', b'data: partial']))), [b'one', b'two'])

    def test_duplicate_or_unrecognized_fields_are_rejected(self):
        for data in (b'data: one\ndata: two\n\n', b'event: message\ndata: one\n\n'):
            with self.subTest(data=data), self.assertRaises(ValueError):
                list(_events(Response([data])))

    def test_unterminated_line_cannot_grow_without_bound(self):
        with self.assertRaises(ValueError):
            list(_events(Response([b'x' * 256] * 257)))

    def test_provider_chunk_requires_single_text_choice(self):
        valid = {'object': 'chat.completion.chunk', 'choices': [{'index': 0, 'delta': {'content': 'a'}, 'finish_reason': None}]}
        self.assertTrue(_chunk_valid(valid))
        for delta in ({'tool_calls': []}, {'role': 'user'}, {'content': None}):
            self.assertFalse(_chunk_valid(valid | {'choices': [{'index': 0, 'delta': delta, 'finish_reason': None}]}))
        for reason in ('tool_calls', 'function_call'):
            self.assertFalse(_chunk_valid(valid | {'choices': [{'index': 0, 'delta': {}, 'finish_reason': reason}]}))

    def test_buffered_response_rejects_non_text_output(self):
        class Body:
            def upstream_body(self):
                return {'messages': []}
        class BufferedResponse(Response):
            status_code = 200
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                pass
        valid = {'id':'id','object':'chat.completion','created':1,'model':'model',
                 'choices':[{'index':0,'message':{'role':'assistant','content':'hello'},'finish_reason':'stop'}]}
        def call(value):
            response = BufferedResponse([json.dumps(value).encode()])
            with patch('services.memory.gateway_transit.requests.post', return_value=response):
                return invoke('http://test','token','model',Body())
        self.assertEqual(call(valid),valid)
        nullable = valid | {'choices':[valid['choices'][0] | {'message':valid['choices'][0]['message'] |
                     {'tool_calls':None,'refusal':None,'annotations':[]}}]}
        self.assertEqual(call(nullable),nullable)
        for extra in ({'tool_calls':[{'id':'call'}]}, {'function_call':{'name':'f'}},
                      {'reasoning':'hidden text'}, {'refusal':'cannot help'}, {'annotations':[{'text':'x'}]}):
            bad = valid | {'choices':[valid['choices'][0] | {'message':valid['choices'][0]['message'] | extra}]}
            with self.subTest(extra=extra), self.assertRaises(UpstreamError):
                call(bad)
        bad_reason = valid | {'choices':[valid['choices'][0] | {'finish_reason':'tool_calls'}]}
        with self.assertRaises(UpstreamError):
            call(bad_reason)

    def test_buffered_response_rejects_ambiguous_json(self):
        class Body:
            def upstream_body(self):
                return {'messages': []}
        class BufferedResponse(Response):
            status_code = 200
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                pass
        valid = (b'{"id":"id","object":"chat.completion","created":1,"model":"model",'
                 b'"choices":[{"index":0,"message":{"role":"assistant","content":"hello"},'
                 b'"finish_reason":"stop"}]}')
        for bad in (valid.replace(b'"role":"assistant"',b'"role":"assistant","role":"user"'),
                    valid[:-1] + b',"usage":NaN}', valid[:-1] + b',"usage":Infinity}',
                    valid[:-1] + b',"usage":1e999}'):
            with self.subTest(bad=bad), patch('services.memory.gateway_transit.requests.post',
                                              return_value=BufferedResponse([bad])):
                with self.assertRaises(UpstreamError):
                    invoke('http://test','token','model',Body())
