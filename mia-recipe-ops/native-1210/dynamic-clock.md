# Dynamic Mia clock governor

The dynamic clock governor runs beside the GLM-5.3 release 1210 service and adjusts host clock ceilings from live TensorFold state. It applies the configured caps during serving and prefill and reduces clocks after the engine becomes quiet.

## Limits

| State | CPU | GPU | PCIe ASPM |
| --- | --- | --- | --- |
| Idle | `schedutil`, maximum 1,378 MHz | Fixed at 800 MHz | `powersave` |
| Serving / decode | `schedutil`, maximum 2,808 MHz | 0–2,200 MHz | `performance` |
| Prefill | `performance`, maximum 2,808 MHz | 0–2,200 MHz | `performance` |

The serving and prefill CPU ceiling matches the prior host-wide 2.808 GHz cap. Their GPU ceiling matches the prior `nvidia-smi -lgc 0,2200` setting. The idle state lowers both controls below those limits.

PCIe ASPM is global on the DGX Spark. The controller can select `powersave` or `performance` for the host PCIe tree but cannot tune the GPU, NVMe and ConnectX links independently.

## Engine state

The controller polls `/health` and `/metrics` once per second. It distinguishes the states with these fields:

- `warming` selects prefill while a model reloads.
- `tensorfold:engine_parked` selects idle when the engine has been unloaded.
- `tensorfold:filling_prompt_tokens_left`, prefill throughput, admission state and waiting work select prefill.
- `tensorfold:generation_tokens_running` and decode throughput select serving.
- Running requests, waiting requests, admission reservations and live connections keep the governor active.

Health checks and dashboard requests do not extend the active window through `http_requests_active{route="other"}`. After real engine activity ends, the controller holds serving for 15 seconds and then returns to idle.

## Deployment

The head runs `mia-power-governor.service` alongside `glm53-exl3.service`. It polls the local engine and applies profiles to the worker over ConnectX-7. The worker helper is installed at `/usr/local/sbin/mia-power-governor`, with passwordless sudo limited to the three profile applications, snapshot and restore commands.

The service starts with the Mia engine through `/etc/systemd/system/glm53-exl3.service.d/power-governor.conf`, which adds `Wants=mia-power-governor.service`. The governor requires `glm53-exl3.service`, starts after it, and is `PartOf` it. Its stop command restores NVIDIA's CPU governor and 2.808 GHz policy, resets GPU clock locks, and restores the default PCIe ASPM policy on both nodes.

Runtime state is written to `/run/mia-power-governor/status.json`. The state file records the selected profile, the metrics used for classification and the results from both nodes.

## Testing

The manual profile test applies each state in sequence and records CPU, GPU, power and ASPM observations. Set `WORKER_SSH_TARGET` to the worker's SSH destination before running it.

```bash
sudo /usr/local/sbin/mia-power-governor --worker "${WORKER_SSH_TARGET:?set the worker SSH target}" \
  test-states --settle-seconds 4 \
  --report-file /var/log/mia-power-governor/test-states.json
```

The live probe sends a synthetic long prompt and reads the governor status while TensorFold processes it:

```bash
python3 ../power-governor/live_probe.py --rows 1500 --max-tokens 64 \
  --request-timeout 120 --observe-timeout 120
```

A successful run records `idle -> prefill -> serving -> idle`. Compare the transition timestamps with the request completion time to verify the 15-second quiet window.

## Validated profile behavior

The capped profiles were validated on both nodes under release 1104 on 2026-12-08 UTC. The governor was confirmed active alongside release 1210 after the December 10 restart. The December 8 manual profile test reported:

| State | CPU result | GPU result | ASPM |
| --- | --- | --- | --- |
| Idle | maximum 1,378 MHz, current mean 910–945 MHz | 780–799 MHz, 4.68–5.36 W | `powersave` |
| Serving | policy maximum 2,808 MHz | 2,184 MHz, 8.23–9.16 W | `performance` |
| Prefill | all CPUs at 2,808 MHz | 2,184 MHz, 8.25–9.20 W | `performance` |

The live request test entered prefill, then serving, and returned to idle 15.37 seconds after the request finished. NVML still reports the hardware maximum as 3,003 MHz because `nvidia-smi -lgc` does not expose the requested lock through the standard query fields. The applied GPU profile is recorded in `/run/mia-power-governor/status.json`, and the observed clock stayed within the 2,200 MHz cap.

## Operational checks

```bash
systemctl is-enabled mia-power-governor.service
systemctl is-active mia-power-governor.service
journalctl -u mia-power-governor.service --since today --no-pager
cat /run/mia-power-governor/status.json
```

The controller logs profile transitions and worker synchronization failures. If the GPU driver rejects clock locking, CPU and ASPM profiles continue and the status records the GPU limitation. If the engine API is unavailable, the controller leaves the current profile in place instead of changing clocks from an unknown state.

## Rollback

Stop and disable the dynamic service to return both nodes to the static host configuration:

```bash
sudo systemctl disable --now mia-power-governor.service
```

The service's stop hook restores NVIDIA's default CPU policy and GPU clocks. The static `gx10-thermal-throttle.service` and `glm-gpu-clock-cap.service` remain available for boot-time caps.
