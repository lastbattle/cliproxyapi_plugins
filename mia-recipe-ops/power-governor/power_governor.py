#!/usr/bin/env python3
"""Adaptive CPU, GPU, and PCIe power profiles for the Mia TensorFold engine."""

from __future__ import annotations

import argparse
import csv
import glob
import json
import logging
import os
import re
import shlex
import signal
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


API_URL = "http://127.0.0.1:8888"
WORKER = os.environ.get("MIA_POWER_WORKER", "")
SSH_USER = os.environ.get("MIA_POWER_SSH_USER", "")
DEFAULT_STATUS_FILE = "/run/mia-power-governor/status.json"
DEFAULT_TEST_REPORT = "/var/log/mia-power-governor/test-states.json"
ASPM_FILE = "/sys/module/pcie_aspm/parameters/policy"
CPU_GOVERNOR_GLOB = "/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_governor"
CPU_CURRENT_GLOB = "/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq"
CPU_MAX_GLOB = "/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_max_freq"
REMOTE_HELPER = "/usr/local/sbin/mia-power-governor"


PROFILES = {
    "idle": {
        "cpu_governor": "schedutil",
        "cpu_max_khz": 1_378_000,
        "gpu_min_mhz": 800,
        "gpu_max_mhz": 800,
        "aspm": "powersave",
    },
    "serving": {
        "cpu_governor": "schedutil",
        "cpu_max_khz": 2_808_000,
        "gpu_min_mhz": 0,
        "gpu_max_mhz": 2200,
        "aspm": "performance",
    },
    "prefill": {
        "cpu_governor": "performance",
        "cpu_max_khz": 2_808_000,
        "gpu_min_mhz": 0,
        "gpu_max_mhz": 2200,
        "aspm": "performance",
    },
}


LOG = logging.getLogger("mia-power-governor")


class ControllerError(RuntimeError):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_text(path: str) -> str:
    return Path(path).read_text(encoding="utf-8").strip()


def read_int(path: str) -> int:
    return int(read_text(path))


def run(command: list[str], timeout: float = 30) -> str:
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise ControllerError(f"{shlex.join(command)} failed: {detail}")
    return result.stdout.strip()


def require_root() -> None:
    if os.geteuid() != 0:
        raise ControllerError("power changes require root; run this command with sudo or as a system service")


def fetch_json(url: str, timeout: float = 4) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_text(url: str, timeout: float = 4) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return response.read().decode("utf-8")


def parse_metrics(text: str) -> dict[str, float]:
    values: dict[str, float] = {}
    metric_pattern = re.compile(r"^([A-Za-z0-9_:]+)(?:\{[^}]*\})? ([0-9.eE+-]+)$")
    for line in text.splitlines():
        match = metric_pattern.match(line.strip())
        if match:
            values[match.group(1)] = float(match.group(2))
    return values


def metrics_value(metrics: dict[str, float], name: str) -> float:
    return metrics.get(name, 0.0)


def read_aspm() -> str:
    value = read_text(ASPM_FILE)
    selected = re.search(r"\[([^\]]+)\]", value)
    return selected.group(1) if selected else "default"


def cpu_snapshot() -> dict:
    governor_files = sorted(glob.glob(CPU_GOVERNOR_GLOB))
    current_files = sorted(glob.glob(CPU_CURRENT_GLOB))
    max_files = sorted(glob.glob(CPU_MAX_GLOB))
    governors = sorted({read_text(path) for path in governor_files})
    current = [read_int(path) for path in current_files]
    policy_max = [read_int(path) for path in max_files]
    return {
        "governors": governors,
        "current_khz_min": min(current),
        "current_khz_max": max(current),
        "current_khz_mean": round(sum(current) / len(current)),
        "policy_max_khz_min": min(policy_max),
        "policy_max_khz_max": max(policy_max),
    }


def gpu_snapshot() -> dict:
    output = run(
        [
            "nvidia-smi",
            "--query-gpu=pstate,clocks.current.graphics,clocks.max.graphics,power.draw,utilization.gpu",
            "--format=csv,noheader,nounits",
        ],
        timeout=10,
    )
    row = next(csv.reader(output.splitlines()))
    return {
        "pstate": row[0].strip(),
        "graphics_mhz": row[1].strip(),
        "max_graphics_mhz": row[2].strip(),
        "power_w": row[3].strip(),
        "utilization_percent": row[4].strip(),
    }


def snapshot() -> dict:
    return {
        "time": utc_now(),
        "cpu": cpu_snapshot(),
        "gpu": gpu_snapshot(),
        "aspm": read_aspm(),
    }


def write_json_file(path: str, payload: dict) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=destination.name + ".", dir=destination.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.chmod(temporary, 0o644)
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def classify_state(
    health: dict,
    metrics: dict[str, float],
    current_state: str | None,
    last_active: float | None,
    now: float,
    hold_seconds: float,
    idle_after_seconds: float,
) -> tuple[str, dict]:
    engine_parked = metrics_value(metrics, "tensorfold:engine_parked") > 0
    warming = bool(health.get("warming", False))
    running = metrics_value(metrics, "tensorfold:requests_running")
    waiting = metrics_value(metrics, "tensorfold:requests_waiting")
    admitted = metrics_value(metrics, "tensorfold:admission_inflight")
    filling = metrics_value(metrics, "tensorfold:filling_prompt_tokens_left")
    generating = metrics_value(metrics, "tensorfold:generation_tokens_running")
    live = health.get("live", {})
    connections = float(live.get("connections", 0))
    prefill_rate = float(live.get("prefill_tokens_per_second", 0))
    decode_rate = float(live.get("decode_tokens_per_second", 0))

    observed = {
        "warming": warming,
        "engine_parked": engine_parked,
        "requests_running": running,
        "requests_waiting": waiting,
        "admission_inflight": admitted,
        "filling_prompt_tokens_left": filling,
        "generation_tokens_running": generating,
        "connections": connections,
        "prefill_tokens_per_second": prefill_rate,
        "decode_tokens_per_second": decode_rate,
    }

    if engine_parked:
        return "idle", observed
    if warming:
        return "prefill", observed

    active = running > 0 or waiting > 0 or admitted > 0 or connections > 0
    if active:
        if generating > 0 or decode_rate > 0:
            return "serving", observed
        if filling > 0 or prefill_rate > 0 or waiting > 0 or admitted > 0:
            return "prefill", observed
        return "serving", observed

    quiet_for = 0.0 if last_active is None else max(0.0, now - last_active)
    if current_state in {"serving", "prefill"} and quiet_for < hold_seconds:
        return "serving", observed
    if current_state in {"serving", "prefill"} and quiet_for < idle_after_seconds:
        return "serving", observed
    return "idle", observed


class PowerController:
    def __init__(self, api_url: str, worker: str | None, ssh_user: str | None, poll_seconds: float,
                 hold_seconds: float, idle_after_seconds: float, status_file: str) -> None:
        self.api_url = api_url.rstrip("/")
        self.worker = worker
        self.ssh_user = ssh_user
        self.poll_seconds = poll_seconds
        self.hold_seconds = hold_seconds
        self.idle_after_seconds = idle_after_seconds
        self.status_file = status_file
        self.current_state: str | None = None
        self.last_active: float | None = None
        self.last_apply: dict | None = None
        self.gpu_supported = True

    def engine_state(self) -> tuple[dict, dict[str, float]]:
        health = fetch_json(self.api_url + "/health")
        metrics = parse_metrics(fetch_text(self.api_url + "/metrics"))
        return health, metrics

    def apply_local(self, state: str) -> dict:
        require_root()
        profile = PROFILES[state]
        run(
            [
                "cpupower",
                "frequency-set",
                "-g",
                profile["cpu_governor"],
                "-u",
                str(profile["cpu_max_khz"]),
            ],
            timeout=30,
        )

        gpu_error = None
        if self.gpu_supported:
            try:
                run(
                    [
                        "nvidia-smi",
                        "-lgc",
                        f"{profile['gpu_min_mhz']},{profile['gpu_max_mhz']}",
                    ],
                    timeout=10,
                )
            except ControllerError as exc:
                self.gpu_supported = False
                gpu_error = str(exc)
                LOG.warning("GPU clock locking is unavailable; continuing with CPU and PCIe profiles: %s", exc)

        Path(ASPM_FILE).write_text(profile["aspm"] + "\n", encoding="ascii")
        result = {
            "state": state,
            "profile": profile,
            "gpu_control": "applied" if self.gpu_supported else "unsupported",
            "time": utc_now(),
        }
        if gpu_error:
            result["gpu_error"] = gpu_error
        return result

    def remote_command(self, command: str) -> str:
        if not self.worker:
            return ""
        remote = shlex.join(["sudo", "-n", REMOTE_HELPER] + shlex.split(command))
        ssh = [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=5",
            "--",
            self.worker,
            remote,
        ]
        if self.ssh_user:
            ssh = ["sudo", "-u", self.ssh_user] + ssh
        return run(ssh, timeout=30)

    def apply_worker(self, state: str) -> dict | None:
        if not self.worker:
            return None
        try:
            output = self.remote_command(f"apply --state {state}")
            return json.loads(output)
        except (ControllerError, json.JSONDecodeError) as exc:
            LOG.warning("worker power profile failed for %s: %s", state, exc)
            return {"state": state, "error": str(exc)}

    def snapshot_worker(self) -> dict | None:
        if not self.worker:
            return None
        try:
            return json.loads(self.remote_command("snapshot"))
        except (ControllerError, json.JSONDecodeError) as exc:
            LOG.warning("worker power snapshot failed: %s", exc)
            return {"error": str(exc)}

    def apply_both(self, state: str) -> dict:
        local = self.apply_local(state)
        worker = self.apply_worker(state)
        self.current_state = state
        self.last_apply = {"local": local, "worker": worker}
        return {"local": local, "worker": worker}

    def restore_local(self) -> dict:
        require_root()
        run(["cpupower", "frequency-set", "-g", "performance", "-u", "2808000"], timeout=30)
        run(["nvidia-smi", "-rgc"], timeout=10)
        Path(ASPM_FILE).write_text("default\n", encoding="ascii")
        return {"restored": True, "time": utc_now()}

    def restore(self) -> dict:
        local = self.restore_local()
        worker = None
        if self.worker:
            try:
                worker = json.loads(self.remote_command("restore"))
            except (ControllerError, json.JSONDecodeError) as exc:
                LOG.warning("worker restore failed: %s", exc)
                worker = {"error": str(exc)}
        self.current_state = None
        return {"local": local, "worker": worker}

    def write_status(self, state: str | None, observed: dict | None, error: str | None = None) -> None:
        payload = {
            "time": utc_now(),
            "state": state,
            "current_state": self.current_state,
            "observed": observed,
            "last_apply": self.last_apply,
        }
        if error:
            payload["error"] = error
        try:
            write_json_file(self.status_file, payload)
        except OSError as exc:
            LOG.warning("could not write status file %s: %s", self.status_file, exc)

    def run_watch(self) -> int:
        stop_requested = False

        def request_stop(_signum: int, _frame: object) -> None:
            nonlocal stop_requested
            stop_requested = True

        signal.signal(signal.SIGTERM, request_stop)
        signal.signal(signal.SIGINT, request_stop)
        LOG.info("starting adaptive power governor for %s", self.api_url)

        while not stop_requested:
            try:
                health, metrics = self.engine_state()
                desired, observed = classify_state(
                    health,
                    metrics,
                    self.current_state,
                    self.last_active,
                    time.monotonic(),
                    self.hold_seconds,
                    self.idle_after_seconds,
                )
                active_observed = bool(
                    observed["warming"]
                    or observed["requests_running"] > 0
                    or observed["requests_waiting"] > 0
                    or observed["admission_inflight"] > 0
                    or observed["connections"] > 0
                )
                if active_observed:
                    self.last_active = time.monotonic()
                if desired != self.current_state:
                    LOG.info("power state %s -> %s", self.current_state or "unset", desired)
                    self.apply_both(desired)
                self.write_status(desired, observed)
            except (ControllerError, OSError, ValueError, urllib.error.URLError,
                    urllib.error.HTTPError, json.JSONDecodeError) as exc:
                LOG.warning("power governor poll failed for state %s: %s", self.current_state, exc)
                self.write_status(self.current_state, None, str(exc))
            time.sleep(self.poll_seconds)

        LOG.info("stopping adaptive power governor")
        return 0

    def run_state_test(self, states: list[str], settle_seconds: float, report_file: str) -> int:
        results = []
        for state in states:
            LOG.info("testing power state %s", state)
            applied = self.apply_both(state)
            time.sleep(settle_seconds)
            results.append(
                {
                    "state": state,
                    "applied": applied,
                    "head": snapshot(),
                    "worker": self.snapshot_worker(),
                }
            )

        final_state = "idle"
        final_observed = None
        try:
            health, metrics = self.engine_state()
            final_state, final_observed = classify_state(
                health,
                metrics,
                None,
                None,
                time.monotonic(),
                self.hold_seconds,
                self.idle_after_seconds,
            )
        except (ControllerError, OSError, ValueError, urllib.error.URLError,
                urllib.error.HTTPError, json.JSONDecodeError) as exc:
            LOG.warning("could not classify engine after state test; restoring idle: %s", exc)

        final_applied = self.apply_both(final_state)
        report = {
            "time": utc_now(),
            "profiles": PROFILES,
            "results": results,
            "final_state": final_state,
            "final_observed": final_observed,
            "final_applied": final_applied,
        }
        write_json_file(report_file, report)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default=API_URL)
    parser.add_argument("--worker", default=WORKER, help="worker SSH target, or an empty string to disable")
    parser.add_argument("--ssh-user", default=SSH_USER, help="head-side account whose SSH key reaches the worker; empty runs ssh as root")
    parser.add_argument("--poll-seconds", type=float, default=1.0)
    parser.add_argument("--hold-seconds", type=float, default=15.0)
    parser.add_argument("--idle-after-seconds", type=float, default=15.0)
    parser.add_argument("--status-file", default=DEFAULT_STATUS_FILE)
    parser.add_argument("--log-level", default="INFO")

    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("watch", help="follow engine metrics and apply power profiles")
    subparsers.add_parser("snapshot", help="print CPU, GPU, and ASPM observations")
    subparsers.add_parser("restore", help="restore NVIDIA CPU and GPU defaults")

    apply_parser = subparsers.add_parser("apply", help="apply one profile")
    apply_parser.add_argument("--state", required=True, choices=sorted(PROFILES))

    test_parser = subparsers.add_parser("test-states", help="apply and sample all three profiles")
    test_parser.add_argument("--settle-seconds", type=float, default=4.0)
    test_parser.add_argument("--report-file", default=DEFAULT_TEST_REPORT)
    test_parser.add_argument("--states", nargs="+", default=["idle", "serving", "prefill"], choices=sorted(PROFILES))
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    logging.basicConfig(level=getattr(logging, args.log_level.upper()), format="%(asctime)s %(levelname)s %(message)s")
    worker = args.worker.strip() or None
    controller = PowerController(
        args.api,
        worker,
        args.ssh_user.strip() or None,
        args.poll_seconds,
        args.hold_seconds,
        args.idle_after_seconds,
        args.status_file,
    )

    if args.command == "snapshot":
        print(json.dumps(snapshot(), indent=2, sort_keys=True))
        return 0
    if args.command == "apply":
        print(json.dumps(controller.apply_local(args.state), indent=2, sort_keys=True))
        return 0
    if args.command == "restore":
        print(json.dumps(controller.restore(), indent=2, sort_keys=True))
        return 0
    if args.command == "watch":
        return controller.run_watch()
    if args.command == "test-states":
        return controller.run_state_test(args.states, args.settle_seconds, args.report_file)
    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
