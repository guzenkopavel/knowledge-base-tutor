import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock, patch

from services.memory.compact import boundary, shown_prefix, summarize
from services.memory.working_state import render, WorkingStateUnavailable


class CompactModelTest(unittest.TestCase):
    def test_redirect_does_not_forward_conversation(self):
        received = []
        class Target(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append(self.rfile.read(int(self.headers['Content-Length'])))
                self.send_response(204); self.end_headers()
            def log_message(self, *args): pass
        target = ThreadingHTTPServer(('127.0.0.1', 0), Target)
        class Redirect(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                self.send_response(307)
                self.send_header('Location', f'http://127.0.0.1:{target.server_port}/stolen')
                self.send_header('Content-Length', '0'); self.end_headers()
            def log_message(self, *args): pass
        redirect = ThreadingHTTPServer(('127.0.0.1', 0), Redirect)
        threads = [Thread(target=s.serve_forever, daemon=True) for s in (target, redirect)]
        for thread in threads: thread.start()
        try:
            with patch.dict('os.environ', {'COMPACT_LLM_URL': f'http://127.0.0.1:{redirect.server_port}/',
                                           'COMPACT_LLM_API_KEY': 'private-key'}):
                with self.assertRaises(WorkingStateUnavailable):
                    summarize(SimpleNamespace(config={'compact_model': 'model'}),
                              [(1, {'data': {'text': 'private conversation'}}, 'source', 1)])
            self.assertEqual(received, [])
        finally:
            for server in (redirect, target): server.shutdown(); server.server_close()
            for thread in threads: thread.join()

    def test_summary_sees_only_acknowledged_generated_prefix(self):
        generated = {'data': {'kind':'message','stage':'generated','text':'Привет, секрет'}, 'meta': {}}
        user = {'data': {'kind':'message','stage':'final_input','text':'Здравствуйте'}, 'meta': {}}
        ack = {'data': {'kind':'delivery','target':{'id':'gen','rev':1},'confirmed':'shown','prefix_chars':6}, 'meta': {}}
        rows = [(1,user,'user',1),(2,generated,'gen',1),(3,ack,'ack',1)]
        self.assertEqual([r[2] for r in shown_prefix(rows[:2])], ['user'])
        safe = shown_prefix(rows)
        self.assertEqual(safe[1][1]['data']['text'], 'Привет')
        self.assertEqual(generated['data']['text'], 'Привет, секрет')

    def test_boundary_does_not_compact_an_open_tool_after_result_revocation(self):
        def row(seq, turn, data):
            return (seq, {'meta': {'turn_id': turn}, 'data': data}, f'src{seq}', 1)
        rows = [row(1, 't1', {'kind': 'message'}),
                row(2, 't1', {'kind': 'tool_call', 'call_id': 'c1'}),
                row(3, 't1', {'kind': 'turn_end'})]
        self.assertEqual(boundary(rows, 3, 0), 0)
        rows.insert(2, row(3, 't1', {'kind': 'tool_result', 'call_id': 'c1'}))
        rows[-1] = row(4, 't1', {'kind': 'turn_end'})
        self.assertEqual(boundary(rows, 4, 0), 4)
        self.assertEqual(boundary(rows, 4, 1), 0)

    def test_compacted_prefix_preserves_new_open_call_in_literal_tail(self):
        rows = [(1, {'meta': {'turn_id': 't1'}, 'data': {'kind': 'turn_end'}}, 'end1', 1),
                (2, {'meta': {'turn_id': 't2'}, 'data': {'kind': 'tool_call',
                    'call_id': 'call2', 'name': 'lookup', 'arguments': '{}'}}, 'call2-source', 1)]
        summary = {'from_seq': 1, 'through_seq': 1, 'points': []}
        result = render(('tenant', 'user', 'persona', 1, 2), (True, 1, True), 2, rows, 8192, summary)
        self.assertEqual([row['seq'] for row in result['tail']], [2])
        self.assertEqual(result['open_calls'][0]['source']['id'], 'call2-source')

    @patch.dict('os.environ', {'COMPACT_LLM_URL': 'http://example.test/v1/chat/completions',
                               'COMPACT_LLM_API_KEY': 'test-key'})
    @patch('services.memory.compact.requests.post')
    def test_validates_model_citations_and_uses_application_model(self, post):
        response = Mock()
        response.status_code = 200
        post.return_value = response
        identity = SimpleNamespace(config={'compact_model': 'model-a'})
        prefix = [(1, {'data': {'text': 'Встреча в субботу'}}, 'src1', 1)]
        response.json.return_value = {'choices': [{'message': {'content':
            '{"points":[{"text":"Встреча в субботу","seqs":[1]}]}'}}]}
        result = summarize(identity, prefix)
        self.assertEqual(result[0]['sources'], [{'authority': 'service', 'id': 'src1', 'rev': 1}])
        self.assertEqual(post.call_args.kwargs['json']['model'], 'model-a')
        response.json.return_value = {'choices': [{'message': {'content':
            '{"points":[{"text":"Встреча в субботу","seqs":[2]}]}'}}]}
        with self.assertRaises(WorkingStateUnavailable):
            summarize(identity, prefix)


if __name__ == '__main__':
    unittest.main()
