"""Optional, payload-free observation of Hindsight responses in the pilot."""
import os

_path = os.environ.get("COURSES_HINDSIGHT_OBSERVE_FILE")
if _path:
    import time
    from urllib.parse import urlsplit
    import requests

    _port = int(os.environ.get("COURSES_HINDSIGHT_OBSERVE_PORT", "19941"))
    if not 1024 <= _port <= 65535:
        raise ValueError("Invalid Hindsight observation port")

    _trace = os.environ.get("COURSES_HINDSIGHT_OBSERVE_TRACE") == "1"
    import re
    if _trace:
        from services.common.course_timing import code

    _send = requests.sessions.Session.send

    def _selected(request):
        try:
            url = urlsplit(request.url)
            return (request.method == "POST" and url.scheme == "http"
                    and url.hostname == "127.0.0.1" and url.port == _port
                    and url.path.startswith("/v1/default/banks/")
                    and url.path.endswith("/memories/recall"))
        except (ValueError, TypeError, AttributeError):
            return False

    def _record(value):
        try:
            tag = code() if _trace else None
            suffix = " " + (tag if tag and re.fullmatch(r"[0-9a-f]{32}", tag) else "-") if _trace else ""
            line = f"{time.monotonic_ns()} {value}{suffix}\n".encode("ascii")
            fd = os.open(_path, os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0))
            try:
                os.write(fd, line)
            finally:
                os.close(fd)
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def _flow(request, value):
        path = os.environ.get("COURSES_HINDSIGHT_FLOW_FILE")
        if not path:
            return
        try:
            import hashlib, hmac
            u = urlsplit(request.url)
            if u.scheme != "http" or u.hostname != "127.0.0.1" or u.port != _port:
                return
            match = re.fullmatch(r"/v1/default/banks/([^/]+)(/memories(?:/recall)?)?",u.path)
            if not match:
                return
            operation = {("PUT",None):"put",("POST","/memories"):"submit",
                         ("POST","/memories/recall"):"recall"}.get((request.method,match[2]))
            if not operation:
                return
            salt = os.environ["COURSE_PILOT_TRACE_SALT"].encode()
            if len(salt) < 32:
                return
            tag = hmac.new(salt,match[1].encode(),hashlib.sha256).hexdigest()[:32]
            line = f"{time.monotonic_ns()} {operation} {value} {tag}\n".encode("ascii")
            fd = os.open(path,os.O_WRONLY|os.O_APPEND|getattr(os,"O_NOFOLLOW",0))
            try:
                os.write(fd,line)
            finally:
                os.close(fd)
        except (KeyError,OSError,ValueError,TypeError,AttributeError):
            pass

    def _observed_send(self, request, **kwargs):
        selected = _selected(request)
        try:
            response = _send(self, request, **kwargs)
        except BaseException as exc:
            timeout = getattr(requests, "Timeout", ())
            connection = getattr(requests, "ConnectionError", ())
            category = ("timeout" if isinstance(exc, timeout) else
                        "connection" if isinstance(exc, connection) else "error")
            _flow(request,category)
            if selected and os.environ.get("COURSES_HINDSIGHT_OBSERVE_ERRORS") == "1":
                _record(category)
            raise
        _flow(request,response.status_code)
        if selected:
            _record(response.status_code)
        return response

    requests.sessions.Session.send = _observed_send
