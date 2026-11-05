#!/usr/bin/env python3
"""Opt-in live cancellation check. Uses four backend streams; run only in a quiet window."""

import argparse
import concurrent.futures
import http.client
import json
import os
import re
import time
import urllib.parse
import urllib.request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend', default='http://127.0.0.1:8888')
    parser.add_argument('--proxy', default='http://127.0.0.1:8317')
    parser.add_argument('--backend-model', default='GLM-5.3-Flash-EXL3')
    parser.add_argument('--proxy-model', default='glm-5.3-flash-exl3')
    parser.add_argument('--check-admission', action='store_true', help='Also verify ten-total native admission and queued disconnects')
    args = parser.parse_args()
    key = os.environ.get('CPA_API_KEY')
    if not key:
        parser.error('Set CPA_API_KEY in the environment; it is never printed')
    backend = args.backend.rstrip('/')
    proxy = urllib.parse.urlsplit(args.proxy)
    if proxy.scheme not in ('http', 'https') or not proxy.hostname or proxy.query or proxy.fragment or proxy.username:
        parser.error('--proxy must be an http(s) base URL without credentials, query or fragment')

    def health():
        with urllib.request.urlopen(backend + '/health', timeout=5) as response:
            state = json.load(response)
        if state.get('status') == 'ok':
            with urllib.request.urlopen(backend + '/metrics', timeout=5) as response:
                metrics = response.read().decode()
            def gauge(name):
                match = re.search(r'^tensorfold:' + name + r' ([0-9]+)$', metrics, re.M)
                if not match:
                    raise RuntimeError('Native live metric missing: ' + name)
                return int(match.group(1))
            running, waiting = gauge('requests_running'), gauge('requests_waiting')
            # Native running excludes waiting; the legacy count includes it.
            state.update(native=True, requests_running=running + waiting,
                         streams={'decoding': running}, multi_prefill={})
        return state

    def wait_for(predicate, timeout):
        deadline = time.monotonic() + timeout
        while True:
            state = health()
            if predicate(state) or time.monotonic() >= deadline:
                return state
            time.sleep(0.1)

    def active(number):
        body = {'model': args.backend_model, 'messages': [{'role': 'user', 'content':
                f'Connection check {number}. List integers continuously.'}],
                'stream': True, 'max_tokens': 32768, 'ignore_eos': True}
        response = urllib.request.urlopen(urllib.request.Request(backend + '/v1/chat/completions',
                                          json.dumps(body).encode(), {'Content-Type': 'application/json'}), timeout=90)
        try:
            while True:
                line = response.readline()
                if not line or line.strip() == b'data: [DONE]':
                    raise RuntimeError('Synthetic stream ended before producing content')
                if line.startswith(b'data: '):
                    packet = json.loads(line[6:])
                    if any(choice.get('delta', {}).get('content') for choice in packet.get('choices', [])):
                        return response  # each held stream has actually entered decode
        except BaseException:
            response.close()
            raise

    if health()['requests_running']:
        print('SKIP: existing user traffic; no synthetic requests started')
        return 3
    streams = []
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(active, number) for number in range(4)]
            errors = []
            for future in concurrent.futures.as_completed(futures):
                try:
                    streams.append(future.result())
                except Exception as exc:
                    errors.append(exc)
            if errors:
                raise RuntimeError('Could not open four backend streams') from errors[0]
        state = wait_for(lambda h: h['streams']['decoding'] == 4, 15)
        if state['streams']['decoding'] != 4:
            raise RuntimeError('Four decoding lanes did not become active')
        if args.check_admission:
            if not state.get('native'):
                raise RuntimeError('--check-admission requires the native ten-total profile')
            target = urllib.parse.urlsplit(backend)
            connection_class = http.client.HTTPSConnection if target.scheme == 'https' else http.client.HTTPConnection
            queued = []
            body = json.dumps({'model': args.backend_model, 'messages': [{'role': 'user', 'content': 'Reply OK'}], 'max_tokens': 8})
            try:
                for _ in range(6):
                    connection = connection_class(target.hostname, target.port, timeout=10)
                    queued.append(connection)
                    connection.request('POST', target.path.rstrip('/') + '/v1/chat/completions', body, {'Content-Type': 'application/json'})
                state = wait_for(lambda h: h['requests_running'] == 10, 15)
                if state['requests_running'] != 10:
                    raise RuntimeError('Six requests did not queue beside four active streams')
                overflow = connection_class(target.hostname, target.port, timeout=10)
                try:
                    overflow.request('POST', target.path.rstrip('/') + '/v1/chat/completions', body, {'Content-Type': 'application/json'})
                    response = overflow.getresponse()
                    if response.status != 429:
                        raise RuntimeError(f'Expected 429 above ten total requests; got {response.status}')
                finally:
                    overflow.close()
            finally:
                for connection in queued:
                    connection.close()
            state = wait_for(lambda h: h['requests_running'] == 4, 15)
            if state['requests_running'] != 4:
                raise RuntimeError('Disconnected native queued requests were not removed')
            print('PASS native admission: four active + six waiting, overflow 429, queued disconnects removed', flush=True)
        for path, streaming in (('/v1/chat/completions', False), ('/v1/chat/completions', True), ('/v1/responses', True)):
            before = health()['multi_prefill'].copy()
            text = 'Cancellation verification: reply exactly OK'
            if path.endswith('responses'):
                body = {'model': args.proxy_model, 'input': text, 'max_output_tokens': 8, 'stream': True}
            else:
                body = {'model': args.proxy_model, 'messages': [{'role': 'user', 'content': text}],
                        'max_tokens': 8, 'stream': streaming}
            connection_class = http.client.HTTPSConnection if proxy.scheme == 'https' else http.client.HTTPConnection
            connection = connection_class(proxy.hostname, proxy.port, timeout=10)
            try:
                connection.request('POST', proxy.path.rstrip('/') + path, json.dumps(body),
                                   {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key})
                state = wait_for(lambda h: h['requests_running'] == 5, 12)
                if state['requests_running'] != 5:
                    raise RuntimeError(f'{path} never appeared in the backend queue; check route/auth/load')
            finally:
                connection.close()
            start = time.monotonic()
            state = wait_for(lambda h: h['requests_running'] == 4, 12)
            if state['requests_running'] != 4 or state['streams']['decoding'] != 4:
                raise RuntimeError(f'{path} cancellation did not remove queued work with four lanes still active')
            if state['multi_prefill'] != before:
                raise RuntimeError('Additional GPU prefill chunks ran; concurrent user traffic can invalidate this check')
            evidence = 'four active lanes retained' if state.get('native') else 'no added GPU prefill'
            print(f'PASS {path} stream={streaming}: upstream removed in {time.monotonic()-start:.2f}s; {evidence}', flush=True)
    finally:
        for response in streams:
            response.close()
        state = wait_for(lambda h: h['requests_running'] == 0, 30)
        print(f"Remaining backend requests after cleanup: {state['requests_running']}", flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
