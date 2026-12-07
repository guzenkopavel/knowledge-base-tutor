"""Synthetic-only gateway relay: report upstream status and response shape, never text or keys."""
import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        if not hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + self.server.relay_token):
            self.send_error(403)
            return
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 1_000_000:
                self.send_error(413)
                return
            data = self.rfile.read(size)
            request = Request('https://openrouter.ai/api/v1/chat/completions', data=data,
                              headers={'Authorization': 'Bearer ' + self.server.upstream_key,
                                       'Content-Type': 'application/json'})
            with urlopen(request, timeout=80) as response:
                body = response.read(1_000_001)
                if len(body) > 1_000_000:
                    self.send_error(502)
                    return
                parsed = json.loads(body)
                choices = parsed.get('choices') or []
                message = choices[0].get('message', {}) if choices and isinstance(choices[0], dict) else {}
                print(json.dumps({'upstream_status': response.status,
                                  'message_fields': sorted(message),
                                  'nonnull_fields': sorted(k for k, v in message.items() if v is not None),
                                  'content_type': type(message.get('content')).__name__}), flush=True)
                self.send_response(response.status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        except HTTPError as error:
            print(json.dumps({'upstream_status': error.code}), flush=True)
            self.send_error(502)
        except (OSError, URLError, ValueError, TypeError, KeyError) as error:
            print(json.dumps({'relay_error_type': type(error).__name__}), flush=True)
            self.send_error(502)


def main():
    path = Path(os.environ.get('JOURIO_ENV_FILE', '/Users/pavel/Desktop/projects/jourio/backend/.env.local'))
    key = os.environ.get('OPENROUTER_API_KEY') or next(
        line.split('=', 1)[1].strip().strip('"').strip("'") for line in path.read_text().splitlines()
        if line.startswith('OPENROUTER_API_KEY='))
    server = ThreadingHTTPServer(('0.0.0.0', int(os.environ['MODEL_RELAY_PORT'])), Handler)
    server.upstream_key = key
    server.relay_token = os.environ['MODEL_RELAY_TOKEN']
    print('relay ready', flush=True)
    server.serve_forever()


if __name__ == '__main__':
    main()
