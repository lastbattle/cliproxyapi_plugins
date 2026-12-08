# Mia adaptive power governor

This bundle coordinates CPU governor and ceilings, NVIDIA graphics-clock limits, and PCIe ASPM policy across the two-node native 1104 deployment. It is a host-side root service attached to `glm53-exl3.service`.

## Files

| File | Purpose |
| --- | --- |
| `power_governor.py` | Controller, worker helper, profile test, snapshot, and restore implementation |
| `live_probe.py` | Synthetic request that exercises prefill, serving, and the quiet-window return to idle |
| `mia-power-governor.service` | Head controller unit; reads `/etc/mia-power-governor.env` |
| `mia-power-governor.env.example` | Worker SSH target and head-side SSH account template |
| `sudoers-mia-power-governor.example` | Narrow worker sudo rule template for the helper commands |
| `glm53-exl3-power-governor.conf` | Engine drop-in that starts and stops the governor with the engine |
| `OPERATOR-HANDOFF.md` | Deployment context, validation evidence, resume checklist, and safety constraints for another operator or AI |

Do not commit the installed environment file or any real worker login, host address, SSH key, or private deployment path.

## Profiles and state selection

| State | CPU governor | CPU ceiling | GPU graphics-clock range | PCIe ASPM |
| --- | --- | ---: | --- | --- |
| Idle | `schedutil` | 1,378 MHz | 800 MHz fixed | `powersave` |
| Serving | `schedutil` | 2,808 MHz | 0–2,200 MHz | `performance` |
| Prefill | `performance` | 2,808 MHz | 0–2,200 MHz | `performance` |

The serving and prefill ceilings match the prior static deployment caps. A GPU range starting at zero lets NVML choose a clock below the upper limit.

Every poll reads `/health` and `/metrics`. The controller records `warming`, `engine_parked`, `requests_running`, `requests_waiting`, `admission_inflight`, `filling_prompt_tokens_left`, `generation_tokens_running`, connection count, and prefill/decode rates in `status.json`. Classification follows this order:

1. A parked engine is idle.
2. A warming engine is prefill.
3. Active generation or a nonzero decode rate selects serving.
4. Active prompt filling, waiting work, admission work, or prefill rate selects prefill.
5. Other genuinely active engine work selects serving.
6. After activity stops, the controller holds the previous serving profile for the 15-second quiet window and then selects idle.

Health polling and dashboard traffic alone do not count as model activity. If `/health` or `/metrics` fails, the current profile is retained and the poll error is written to `status.json`.

## Install

Choose `WORKER_USER`, `WORKER_ADDRESS`, and `SSH_ACCOUNT` without storing the real values in this repository. `SSH_ACCOUNT` is the head-side account whose key can reach the worker. The controller runs as root; when `SSH_ACCOUNT` is non-empty, it invokes that account's `ssh` with `sudo -u`. An empty SSH account runs `ssh` directly as root.

Install `power_governor.py` as `/usr/local/sbin/mia-power-governor` on both nodes:

```bash
sudo install -m 0755 power_governor.py /usr/local/sbin/mia-power-governor
```

On the worker, make a private copy of the sudoers template, replace `WORKER_USER`, validate it, and install it:

```bash
sudo install -m 0600 sudoers-mia-power-governor.example /etc/sudoers.d/mia-power-governor
sudo visudo -cf /etc/sudoers.d/mia-power-governor
```

Edit `/etc/sudoers.d/mia-power-governor` so its first field is the real worker login. The rule permits only `apply` for the three profiles, `snapshot`, and `restore`, with no wildcard arguments.

On the head, create the private environment file before enabling the service:

```bash
sudo install -m 0600 mia-power-governor.env.example /etc/mia-power-governor.env
sudoedit /etc/mia-power-governor.env
```

Set `MIA_POWER_WORKER=WORKER_USER@WORKER_ADDRESS` and `MIA_POWER_SSH_USER=SSH_ACCOUNT`. If the worker is intentionally disabled, leave both values empty.

Install the head unit and engine drop-in:

```bash
sudo install -m 0644 mia-power-governor.service /etc/systemd/system/mia-power-governor.service
sudo install -m 0644 glm53-exl3-power-governor.conf /etc/systemd/system/glm53-exl3.service.d/power-governor.conf
sudo systemctl daemon-reload
sudo systemctl enable --now mia-power-governor.service
```

No reboot is required. The governor and engine share a `PartOf` relationship, so stopping the engine stops the governor and lets its `ExecStop` restore host power policy.

## Verify and inspect

Apply and sample idle, serving, and prefill on both nodes, then return to the state classified from the live engine:

```bash
sudo /usr/local/sbin/mia-power-governor \
  --worker WORKER_USER@WORKER_ADDRESS --ssh-user SSH_ACCOUNT \
  test-states --settle-seconds 4 \
  --report-file /var/log/mia-power-governor/test-states.json
```

Run the synthetic live transition probe while the service watches the engine:

```bash
python3 live_probe.py --rows 1500 --max-tokens 64 \
  --status-file /run/mia-power-governor/status.json
```

The observed deployment entered prefill, then serving, and returned to idle 15.37 seconds after request completion. NVML may continue to report the hardware maximum in its standard query fields because `nvidia-smi -lgc` does not expose the requested lock there; the applied range is recorded in `status.json` and the observed graphics clock must remain within the configured cap.

Useful checks are:

```bash
systemctl is-enabled mia-power-governor.service
systemctl is-active mia-power-governor.service
journalctl -u mia-power-governor.service --since today --no-pager
cat /run/mia-power-governor/status.json
```

`status.json` contains the desired state, last applied local and worker profiles, classification evidence, and any current poll error. A worker SSH or helper failure is reported under `last_apply.worker`; the head profile remains applied.

## Change and rollback

Edit the `PROFILES` dictionary in `power_governor.py` to change frequencies, governors, ASPM policies, or GPU ranges. Reinstall the helper on both nodes, rerun `test-states`, then exercise a real prefill and completion through `live_probe.py` before leaving the service enabled.

Stopping the governor restores NVIDIA's CPU governor and 2,808 MHz ceiling, releases GPU clock locks, and restores PCIe ASPM `default` on both nodes. The static boot services remain available as the host-level fallback.

```bash
sudo systemctl disable --now mia-power-governor.service
```

See [`../clock-limits.md`](../clock-limits.md) for static boot caps and host fallback services.
