# Adaptive power governor handoff

This document gives another operator or AI the context needed to continue validating and tuning the native 1104 deployment. Repository files use placeholders for deployment identities. Installed host configuration remains private.

## What is implemented

The governor coordinates two DGX Spark nodes running the native 1104 recipe:

| Component | Generic identity |
| --- | --- |
| Head engine service | `glm53-exl3.service` |
| Engine container on both nodes | `glm53-spark` |
| Head power controller | `mia-power-governor.service` |
| Worker helper | `/usr/local/sbin/mia-power-governor` |
| Engine drop-in | `/etc/systemd/system/glm53-exl3.service.d/power-governor.conf` |
| Runtime status | `/run/mia-power-governor/status.json` |

The controller polls the head API at `http://127.0.0.1:8888` once per second and sends profile commands to the worker through a narrow noninteractive SSH and sudo path. The worker login, worker address, head-side SSH account, model paths, and private environment file are deliberately absent from the repository.

## Profile intent

| State | Selection signal | CPU | GPU | PCIe ASPM |
| --- | --- | --- | --- | --- |
| Idle | Parked engine, or no genuine activity for 15 seconds | `schedutil`, 1,378 MHz ceiling | 800 MHz fixed | `powersave` |
| Serving | Live generation or decode rate | `schedutil`, 2,808 MHz ceiling | 0–2,200 MHz | `performance` |
| Prefill | Prompt fill, prefill rate, admission, or waiting work | `performance`, 2,808 MHz ceiling | 0–2,200 MHz | `performance` |

Serving and prefill preserve the historical 2,808 MHz CPU and 2,200 MHz GPU caps. Idle lowers both. Dashboard requests, health probes, and retained last-rate counters do not by themselves select an active profile.

The controller uses this precedence:

1. `tensorfold:engine_parked` selects idle.
2. `/health.warming` selects prefill.
3. `tensorfold:generation_tokens_running` greater than zero or a positive decode rate selects serving.
4. `tensorfold:filling_prompt_tokens_left`, a positive prefill rate, waiting work, or admission work selects prefill.
5. Other active engine work selects serving.
6. The last active profile remains serving for the configured 15-second quiet window before idle is applied.

## Prior validation evidence

The deployed controller passed a real engine transition check. Status transitions observed were idle, prefill, serving, and idle. The service returned to idle 15.37 seconds after the synthetic request completed, consistent with the 15-second quiet window plus polling/settling delay.

`nvidia-smi -lgc` does not reliably expose the requested lock through standard query fields, so NVML may continue to print the hardware maximum. Use `status.json` to confirm the applied GPU range and separately confirm that sampled graphics clocks stay within the cap. CPU governor and policy ceilings can be confirmed from cpufreq sysfs. ASPM policy comes from `/sys/module/pcie_aspm/parameters/policy`.

A live test is intentionally synthetic. It tests state classification and profile application, not production throughput, thermal stability over hours, or idle power across every connected peripheral.

## Installation sequence

1. Install `power_governor.py` as `/usr/local/sbin/mia-power-governor` on both nodes with mode `0755`.
2. On the worker, replace `WORKER_USER` in `sudoers-mia-power-governor.example`, install the result as `/etc/sudoers.d/mia-power-governor`, and validate it with `visudo -cf`. The allowlist contains only idle, serving, prefill, snapshot, and restore helper commands.
3. On the head, copy `mia-power-governor.env.example` to a private `/etc/mia-power-governor.env` with mode `0600`. Replace `MIA_POWER_WORKER` and `MIA_POWER_SSH_USER` locally and do not commit that file.
4. Confirm the head-side SSH account can reach the worker with `BatchMode=yes` and that the worker's SSH key and sudo permissions work noninteractively.
5. Install `mia-power-governor.service` and the engine drop-in, reload systemd, and enable the governor.
6. Run `test-states` on both nodes before relying on live mode.
7. Run `live_probe.py` while the governor watches the engine and verify the idle, prefill, serving, idle transition sequence.
8. Sample idle power, active serving power, temperatures, and status output after the transition has settled.

## Resume checklist

- Inspect `systemctl is-active mia-power-governor.service` and `journalctl -u mia-power-governor.service`.
- Read `/run/mia-power-governor/status.json` and retain the `observed` evidence with the selected state.
- Check that the static boot cap services and the adaptive governor do not conflict during startup.
- Confirm worker failures are visible in `status.json`; the head profile remains applied while the worker profile fails.
- Measure idle power over a sustained quiet period before attributing a reduction to clock changes.
- If power remains elevated, inspect non-engine services, NIC activity, storage activity, cooling behavior, and NVML power readings before changing additional host policy.
- Re-run the profile test after changing any value in `PROFILES`.
- Stopping the governor restores the NVIDIA CPU and GPU defaults and PCIe ASPM `default` on both nodes.

## Safety constraints

The service changes host-wide power policy and therefore runs as root. Keep the helper allowlist narrow. Treat SSH failures as degraded worker control and investigate them before restarting the service. Do not expose private environment files, keys, account names, addresses, or deployment paths in public commits. Avoid rebooting hosts or changing kernel/driver policy as part of governor debugging unless the operator explicitly requests it.
