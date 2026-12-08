#!/usr/bin/env python3
"""Exercise the Mia engine and record the power governor state transitions."""

from __future__ import annotations

import argparse
import json
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_status(path: str) -> dict | None:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def send_request(api: str, prompt: str, max_tokens: int, timeout: float, result: dict) -> None:
    body = json.dumps(
        {
            "model": "GLM-5.3-Flash-EXL3",
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "stream": False,
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        api.rstrip("/") + "/v1/chat/completions",
        body,
        {"Content-Type": "application/json"},
    )
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.load(response)
            result.update(
                {
                    "ok": True,
                    "http_status": response.status,
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                    "choices": len(payload.get("choices", [])),
                }
            )
    except Exception as exc:
        result.update(
            {
                "ok": False,
                "elapsed_seconds": round(time.monotonic() - started, 3),
                "error": str(exc),
            }
        )
    finally:
        result["finished_at"] = utc_now()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8888")
    parser.add_argument("--status-file", default="/run/mia-power-governor/status.json")
    parser.add_argument("--rows", type=int, default=2500)
    parser.add_argument("--max-tokens", type=int, default=256)
    parser.add_argument("--request-timeout", type=float, default=240)
    parser.add_argument("--observe-timeout", type=float, default=240)
    args = parser.parse_args()

    rows = "\n".join(
        f"event=noop source=queue shard={number % 16} payload=abcdefghijklmnopqrstuvwxyz0123456789"
        for number in range(args.rows)
    )
    prompt = (
        rows
        + "\nAfter reading this synthetic log, produce a numbered list of 100 short technical facts "
        "about distributed systems. Continue until the output limit is reached."
    )
    request_result: dict = {}
    worker = threading.Thread(
        target=send_request,
        args=(args.api, prompt, args.max_tokens, args.request_timeout, request_result),
        daemon=True,
    )
    started = time.monotonic()
    worker.start()

    transitions = []
    previous_state = None
    deadline = started + args.observe_timeout
    while time.monotonic() < deadline:
        status = read_status(args.status_file)
        if status:
            state = status.get("state")
            if state != previous_state:
                transitions.append(
                    {
                        "time": utc_now(),
                        "state": state,
                        "observed": status.get("observed"),
                    }
                )
                print(f"{transitions[-1]['time']} state={state}", flush=True)
                previous_state = state
        if not worker.is_alive() and previous_state == "idle":
            break
        time.sleep(1)

    worker.join(timeout=max(1, args.request_timeout - (time.monotonic() - started)))
    report = {
        "time": utc_now(),
        "prompt_rows": args.rows,
        "max_tokens": args.max_tokens,
        "request": request_result,
        "transitions": transitions,
        "observed_seconds": round(time.monotonic() - started, 3),
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if request_result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
