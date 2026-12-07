"""Memory-free gateway transit with a durable generation fence."""
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

import requests

from services.memory.policies import lock_authorized_session
from services.memory.scope import ContactNotAuthorized, lock_current_identity
from services.memory.sessions import IdempotencyConflict, new_id


class AttemptUnknown(Exception):
    pass


class GatewayUnavailable(Exception):
    pass


class UpstreamError(Exception):
    pass


def _digest(body):
    key = os.environ.get('MEMORY_GATEWAY_HASH_KEY', '').encode()
    if len(key) < 32:
        raise GatewayUnavailable()
    encoded = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    return hmac.digest(key, encoded, hashlib.sha256)


def route(app, tenant, alias):
    try:
        routes = json.loads(Path(os.environ['MEMORY_GATEWAY_ROUTES_FILE']).read_text())
        item = routes[app][tenant][alias]
        if (not isinstance(item, dict) or not {'url', 'token', 'model'} <= set(item)
                or set(item) - {'url', 'token', 'model', 'memory_injection', 'max_output_tokens', 'disable_reasoning'}
                or type(item.get('memory_injection', False)) is not bool
                or type(item.get('disable_reasoning', False)) is not bool):
            raise ValueError()
        maximum = item.get('max_output_tokens')
        if maximum is not None and (type(maximum) is not int or not 1 <= maximum <= 32768):
            raise ValueError()
        url, token, model = item['url'], item['token'], item['model']
        if not isinstance(url, str):
            raise ValueError()
        parsed = urlsplit(url)
        if (parsed.scheme not in ('https', 'http') or not parsed.hostname or parsed.username or parsed.password
                or parsed.query or parsed.fragment or not isinstance(token, str) or not token
                or '\n' in token or '\r' in token or not isinstance(model, str) or not 1 <= len(model) <= 256):
            raise ValueError()
        return url, token, model, item.get('memory_injection', False), maximum, item.get('disable_reasoning', False)
    except (KeyError, TypeError, ValueError, OSError, json.JSONDecodeError):
        raise GatewayUnavailable() from None


def _session(connection, identity, session_id, memory=None, expected=None):
    lock_current_identity(connection, identity)
    session = lock_authorized_session(connection, identity, session_id)
    if expected is not None and tuple(session[:4]) != expected:
        raise ContactNotAuthorized()
    if memory is not None:
        policy = connection.execute('''SELECT policy_epoch FROM memory_pair_policies WHERE
          (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''',
          (identity.app_id,) + tuple(session[:3])).fetchone()
        if not policy or memory.policy_epoch != policy[0] or memory.branch_rev != session[3]:
            from services.memory.events import StaleContext
            raise StaleContext()
    return session


def begin(connection, identity, session_id, key, body):
    digest = _digest(body.model_dump(mode='json', exclude_unset=True))
    with connection.transaction():
        session = _session(connection, identity, session_id, body.memory)
        tenant = session[0]
        row = connection.execute('''SELECT request_hash FROM memory_gateway_attempts WHERE
          (app_id,tenant_id,principal,session_id,client_key)=(%s,%s,%s,%s,%s) FOR UPDATE''',
          (identity.app_id, tenant, identity.principal, session_id, key)).fetchone()
        if row:
            if not hmac.compare_digest(bytes(row[0]), digest):
                raise IdempotencyConflict()
            raise AttemptUnknown()
        request_id = new_id('gw')
        connection.execute('''INSERT INTO memory_gateway_attempts
          (app_id,tenant_id,principal,session_id,client_key,request_hash,request_id,state)
          VALUES (%s,%s,%s,%s,%s,%s,%s,'started')''',
          (identity.app_id, tenant, identity.principal, session_id, key, digest, request_id))
        return request_id, tuple(session[:4])


def existing(connection, identity, session_id, key, body):
    """Check an existing key before routing; begin repeats this under lock."""
    digest = _digest(body.model_dump(mode='json', exclude_unset=True))
    with connection.transaction():
        session = _session(connection, identity, session_id, body.memory)
        row = connection.execute('''SELECT request_hash FROM memory_gateway_attempts WHERE
          (app_id,tenant_id,principal,session_id,client_key)=(%s,%s,%s,%s,%s)''',
          (identity.app_id, session[0], identity.principal, session_id, key)).fetchone()
        if row:
            if not hmac.compare_digest(bytes(row[0]), digest):
                raise IdempotencyConflict()
            raise AttemptUnknown()
        return tuple(session[:4])


def check(connection, identity, session_id, scope, memory):
    if memory is not None and memory.client_packet_id:
        from services.memory.profile_projection_client import revalidate_packet
        if 'memory.context' not in identity.permissions:
            raise ContactNotAuthorized()
        revalidate_packet(connection, identity, session_id, memory.client_packet_id)
    with connection.transaction():
        _session(connection, identity, session_id, memory, scope)
        if memory is not None and memory.client_packet_id:
            # Keep the packet's local authority locked through the session check.
            from services.memory.profile_projection_client import _packet
            _packet(connection, identity, session_id, memory.client_packet_id)


def finish(connection, request_id, state):
    with connection.transaction():
        connection.execute('''UPDATE memory_gateway_attempts SET state=%s,updated_at=clock_timestamp()
          WHERE request_id=%s AND state='started' ''', (state, request_id))


def finish_authorized(connection, identity, session_id, scope, memory, request_id):
    if memory is not None and memory.client_packet_id:
        from services.memory.profile_projection_client import revalidate_packet
        revalidate_packet(connection, identity, session_id, memory.client_packet_id)
    with connection.transaction():
        _session(connection, identity, session_id, memory, scope)
        if memory is not None and memory.client_packet_id:
            from services.memory.profile_projection_client import _packet
            _packet(connection, identity, session_id, memory.client_packet_id)
        connection.execute('''UPDATE memory_gateway_attempts SET state='completed',updated_at=clock_timestamp()
          WHERE request_id=%s AND state='started' ''', (request_id,))


def invoke(url, token, model, body, messages=None, max_output_tokens=None, disable_reasoning=False):
    payload = body.upstream_body() | {'model': model}
    if max_output_tokens is not None:
        payload['max_tokens'] = max_output_tokens
    if disable_reasoning:
        payload['reasoning'] = {'enabled': False}
    if messages is not None:
        payload['messages'] = messages
    try:
        with requests.post(url, headers={'Authorization': 'Bearer ' + token}, json=payload,
                           timeout=(5, 90), allow_redirects=False, stream=True) as response:
            if response.status_code != 200:
                raise UpstreamError()
            chunks, size = [], 0
            for chunk in response.iter_content(65536):
                size += len(chunk)
                if size > 1048576:
                    raise UpstreamError()
                chunks.append(chunk)
        result = json.loads(b''.join(chunks), object_pairs_hook=_strict_object,
                            parse_constant=_invalid_constant, parse_float=_finite_float)
        choices = result['choices']
        if (not isinstance(result['id'], str) or not 1 <= len(result['id']) <= 256
                or result['object'] != 'chat.completion' or type(result['created']) is not int
                or not 0 <= result['created'] <= 2147483647
                or not isinstance(result['model'], str) or not 1 <= len(result['model']) <= 256
                or not isinstance(choices, list) or len(choices) != 1
                or type(choices[0]['index']) is not int or choices[0]['index'] != 0
                or choices[0]['message']['role'] != 'assistant'
                or not isinstance(choices[0]['message']['content'], str)
                or any(value is not None for key, value in choices[0]['message'].items()
                       if key not in ('role', 'content', 'annotations'))
                or choices[0]['message'].get('annotations') not in (None, [])
                or not isinstance(choices[0]['finish_reason'], str)
                or not 1 <= len(choices[0]['finish_reason']) <= 128
                or choices[0]['finish_reason'] in ('tool_calls', 'function_call')):
            raise ValueError()
        return result
    except (requests.RequestException, ValueError, KeyError, TypeError, IndexError):
        raise UpstreamError() from None


def open_stream(url, token, model, body, messages=None, max_output_tokens=None, disable_reasoning=False):
    try:
        payload = body.upstream_body() | {'model': model}
        if max_output_tokens is not None:
            payload['max_tokens'] = max_output_tokens
        if disable_reasoning:
            payload['reasoning'] = {'enabled': False}
        if messages is not None:
            payload['messages'] = messages
        response = requests.post(url, headers={'Authorization': 'Bearer ' + token},
            json=payload, timeout=(5, 90), allow_redirects=False, stream=True)
        if (response.status_code != 200 or
                response.headers.get('Content-Type', '').split(';', 1)[0].strip().lower() != 'text/event-stream'):
            response.close()
            raise UpstreamError()
        return response
    except requests.RequestException:
        raise UpstreamError() from None


def _strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key')
        result[key] = value
    return result


def _invalid_constant(_value):
    raise ValueError('invalid JSON constant')


def _finite_float(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError('JSON number outside supported range')
    return result


def _chunk_valid(value):
    if not isinstance(value, dict) or value.get('object') != 'chat.completion.chunk':
        return False
    choices = value.get('choices')
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        return False
    choice = choices[0]
    delta = choice.get('delta')
    if (type(choice.get('index')) is not int or choice['index'] != 0 or not isinstance(delta, dict)
            or set(delta) - {'role', 'content'} or 'role' in delta and delta['role'] != 'assistant'
            or 'content' in delta and not isinstance(delta['content'], str)):
        return False
    reason = choice.get('finish_reason')
    return reason is None or (isinstance(reason, str) and 1 <= len(reason) <= 128
                              and reason not in ('tool_calls', 'function_call'))


def _events(response):
    """Read complete, bounded SSE events without buffering an unlimited line."""
    buffer, data, total = bytearray(), None, 0
    # urllib3.read1 returns available bytes without waiting to fill the whole
    # buffer. iter_content(256) can otherwise hold a short SSE event until
    # the provider produces another event or closes the connection.
    while chunk := response.raw.read1(256, decode_content=True):
        total += len(chunk)
        if total > 1048576:
            raise ValueError('stream too large')
        buffer.extend(chunk)
        while b'\n' in buffer:
            line, _, remainder = buffer.partition(b'\n')
            buffer = bytearray(remainder)
            line = line.removesuffix(b'\r')
            if len(line) > 65536:
                raise ValueError('line too large')
            if not line:
                if data is not None:
                    yield data
                    data = None
            elif line.startswith(b':'):
                continue
            elif line.startswith(b'data:') and data is None:
                data = bytes(line[5:]).strip()
            else:
                raise ValueError('unsupported event')
        if len(buffer) > 65536:
            raise ValueError('line too large')


def stream(response, connect, identity, session_id, scope, memory, request_id, routing, alias, body=None, receipts=(),
           defer_output=False):
    """Check current authority before each complete SSE event and final marker."""
    complete, saw_finish = False, False
    output = [] if body is not None and body.capture_output() else None
    output_size = 0
    deferred = [] if defer_output else None
    deferred_size = 0
    try:
        for data in _events(response):
            if data == b'[DONE]':
                if not saw_finish:
                    return
                with connect() as connection:
                    if route(identity.app_id, scope[0], alias) != routing:
                        return
                    if body is not None:
                        from services.memory.gateway_capture import revalidate_inputs
                        revalidate_inputs(connection, identity, session_id, body, receipts)
                    captured = None
                    if output is not None:
                        check(connection, identity, session_id, scope, memory)
                        with connection.transaction():
                            if memory.client_packet_id:
                                from services.memory.profile_projection_client import _packet
                                _packet(connection, identity, session_id, memory.client_packet_id)
                            from services.memory.gateway_capture import advance_packet, assert_packet_advance_safe, capture_output
                            captured = capture_output(connection, identity, session_id, body, request_id, ''.join(output))
                            if memory.client_packet_id:
                                assert_packet_advance_safe(connection, memory.client_packet_id, [captured])
                                memory = memory.model_copy(update={'client_packet_id':advance_packet(connection, memory.client_packet_id)})
                    if captured:
                        from services.memory.commit_clock import persist_source_commit_time
                        with connection.transaction():
                            persist_source_commit_time(connection, captured['source']['id'], captured['source']['rev'])
                    if route(identity.app_id, scope[0], alias) != routing:
                        return
                    if body is not None:
                        revalidate_inputs(connection, identity, session_id, body, receipts)
                        from services.memory.gateway_capture import revalidate_output
                        revalidate_output(connection, identity, session_id, body, captured)
                    if deferred is not None:
                        for frame in deferred:
                            if route(identity.app_id, scope[0], alias) != routing:
                                return
                            check(connection, identity, session_id, scope, memory)
                            revalidate_inputs(connection, identity, session_id, body, receipts)
                            revalidate_output(connection, identity, session_id, body, captured)
                            yield frame
                    finish_authorized(connection, identity, session_id, scope, memory, request_id)
                complete = True
                yield b'data: [DONE]\n\n'
                return
            if saw_finish:
                return
            value = json.loads(data, object_pairs_hook=_strict_object, parse_constant=_invalid_constant,
                               parse_float=_finite_float)
            if not _chunk_valid(value):
                return
            if output is not None:
                part = value['choices'][0]['delta'].get('content', '')
                output_size += len(part)
                if output_size > 16000:
                    return
                output.append(part)
            with connect() as connection:
                if route(identity.app_id, scope[0], alias) != routing:
                    return
                check(connection, identity, session_id, scope, memory)
                if body is not None:
                    from services.memory.gateway_capture import revalidate_inputs, revalidate_pending_output
                    revalidate_inputs(connection, identity, session_id, body, receipts)
                    if deferred is None:
                        revalidate_pending_output(connection, identity, session_id, body)
            saw_finish = value['choices'][0].get('finish_reason') is not None
            frame = b'data: ' + data + b'\n\n'
            if deferred is not None:
                deferred_size += len(frame)
                if deferred_size > 1024 * 1024:
                    return
                deferred.append(frame)
            else:
                yield frame
    except Exception:
        # After HTTP headers a failure is signalled only by closing the stream.
        # Do not log provider bytes, generated text or credentials.
        return
    finally:
        response.close()
        if not complete:
            try:
                with connect() as connection:
                    finish(connection, request_id, 'failed')
            except Exception:
                pass


async def cancellable_stream(iterator, response, connect, request_id):
    """Release upstream and fence an interrupted attempt even on ASGI cancellation."""
    from starlette.concurrency import iterate_in_threadpool

    try:
        async for item in iterate_in_threadpool(iterator):
            yield item
    finally:
        # A provider read can still be in progress in Starlette's worker thread.
        # Never block the event loop waiting for that read or a provider timeout.
        def cleanup():
            try:
                with connect() as connection:
                    finish(connection, request_id, 'failed')
            except Exception:
                pass
            response.close()
            try:
                iterator.close()
            except ValueError:
                pass  # The worker owns the generator until its read returns.
        Thread(target=cleanup, daemon=True).start()
