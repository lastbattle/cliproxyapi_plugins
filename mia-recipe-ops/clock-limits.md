# CPU and GPU clock limits on two DGX Sparks

Set static CPU and GPU ceilings on each node independently of the Mia recipe. The optional dynamic governor reads native TensorFold health and metrics and coordinates the same ceilings across both nodes.

| Control | Setting on each node |
| --- | --- |
| CPU maximum | 2,808 MHz on all 20 cores |
| GPU graphics-clock range | 0–2,200 MHz; zero leaves the lower bound unconstrained |
| Persistence | systemd oneshot services on each host |
| GLM restart / host reboot during application | Neither required |

CPU and GPU limits are separate: `cpupower` controls CPUs, while `nvidia-smi -lgc` controls the GPU. The CPU command below applies the maximum to all cores.

## Apply live on each node

Run on each node:

```bash
sudo cpupower -c all frequency-set -u 2808MHz
sudo nvidia-smi -lgc 0,2200
```

These commands alone reset on reboot. The persistent configuration below reapplies them through equivalent CPU sysfs controls and the same GPU command. Before adapting to another host, inspect its existing frequency services so an older cap does not overwrite the new one.

## Dynamic clock profiles

The deployable controller, probe, systemd unit, sudoers rule, and engine drop-in are in [`power-governor/`](power-governor/README.md). The adaptive governor keeps the same ceilings during engine work while lowering CPU and GPU clocks when the engine has no active requests. It reads the TensorFold health and metrics endpoints once per second and applies profiles to both Spark nodes.

| State | CPU governor and ceiling | GPU graphics-clock range | PCIe ASPM |
| --- | --- | --- | --- |
| Idle | `schedutil`, 1,378 MHz | 800 MHz fixed | `powersave` |
| Serving / decode | `schedutil`, 2,808 MHz | 0–2,200 MHz | `performance` |
| Prefill | `performance`, 2,808 MHz | 0–2,200 MHz | `performance` |

The serving and prefill profiles inherit the prior CPU and GPU caps exactly. The idle profile is lower than both ceilings. A GPU lower bound of zero leaves NVML free to select its idle clock within the upper bound.

The controller classifies prefill from `tensorfold:requests_running`, `tensorfold:filling_prompt_tokens_left`, `/health.live.prefill_tokens_per_second`, admission state and waiting work. Decode is identified by `tensorfold:generation_tokens_running` and `/health.live.decode_tokens_per_second`. Health polling and dashboard traffic do not count as model activity. The governor holds the last serving profile for 15 seconds after genuine engine activity ends before returning to idle.

Install the root-owned service beside the native 1104 supervisor, `glm53-exl3.service`. The bundled templates keep deployment identities out of the repository. Install `sudoers-mia-power-governor.example` on the worker after replacing `WORKER_USER`, and install `mia-power-governor.env.example` as `/etc/mia-power-governor.env` on the head with the worker target and SSH account. The helper and sudoers rule permit only the three profile applications, snapshot and restore. The controller does not replace the recipe watchdog or modify TensorFold.

The engine drop-in at `/etc/systemd/system/glm53-exl3.service.d/power-governor.conf` contains `Wants=mia-power-governor.service`. The governor unit also requires `glm53-exl3.service`, starts after it, and uses `PartOf=glm53-exl3.service` so the two services stop together.

```bash
sudo systemctl enable --now mia-power-governor.service
systemctl status mia-power-governor.service --no-pager
cat /run/mia-power-governor/status.json
```

Run the profile test on both nodes before enabling live mode:

```bash
sudo /usr/local/sbin/mia-power-governor \
  --worker WORKER_USER@WORKER_ADDRESS --ssh-user SSH_ACCOUNT \
  test-states --settle-seconds 4 \
  --report-file /var/log/mia-power-governor/test-states.json
```

The test applies idle, serving and prefill, samples CPU frequencies, GPU clocks and power, ASPM policy, and then returns to the state classified from the live engine. To exercise real engine transitions, run the companion probe while the service watches `/metrics`:

```bash
python3 live_probe.py --rows 1500 --max-tokens 64
```

Stopping `mia-power-governor.service` restores NVIDIA's CPU governor and ceiling, resets GPU clock locks, and restores the default PCIe ASPM policy on both nodes. The static boot services remain available as the host-level fallback.

## Persistent configuration

Back up any existing scripts and units before replacing them. Record the current CPU limits if you need to restore them later.

Create `/usr/local/sbin/gx10-thermal-throttle`, owned by root and executable (`0755`):

```sh
#!/bin/sh
set -eu
limit_khz=2808000
for cpu in /sys/devices/system/cpu/cpu[0-9]*; do
  if [ -w "$cpu/cpufreq/max_perf" ]; then
    printf '%s\n' "$limit_khz" > "$cpu/cpufreq/max_perf"
  elif [ -w "$cpu/cpufreq/scaling_max_freq" ]; then
    printf '%s\n' "$limit_khz" > "$cpu/cpufreq/scaling_max_freq"
  fi
done
```

Create `/etc/systemd/system/gx10-thermal-throttle.service` (`0644`):

```ini
[Unit]
Description=Cap DGX Spark CPU frequency at 2.808 GHz for thermal control
After=systemd-modules-load.service nv-cpu-governor.service
Before=deepseek-dspark.service glm53-exl3.service

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/gx10-thermal-throttle
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
```

Ordering after NVIDIA's CPU governor service ensures the boot-time governor setup precedes the cap.

Create `/etc/systemd/system/glm-gpu-clock-cap.service` (`0644`):

```ini
[Unit]
Description=Cap NVIDIA GPU graphics clocks at 2200 MHz
After=systemd-modules-load.service nvidia-persistenced.service
Before=glm53-exl3.service

[Service]
Type=oneshot
ExecStart=/usr/bin/nvidia-smi -lgc 0,2200
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
```

After writing the files, run on **each node**:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now gx10-thermal-throttle.service glm-gpu-clock-cap.service
```

If updating an already active CPU service, run `sudo systemctl restart gx10-thermal-throttle.service` to apply the new limit. Adjust `Before=` if your inference service uses another name. The cap services do not make inference depend on successful cap application; check them after boot or driver changes.

## Verify

Run on both nodes:

```bash
systemctl is-enabled gx10-thermal-throttle.service glm-gpu-clock-cap.service
systemctl is-active gx10-thermal-throttle.service glm-gpu-clock-cap.service
for p in /sys/devices/system/cpu/cpufreq/policy*; do
  printf '%s: ' "${p##*/}"
  cat "$p/scaling_max_freq"
done
journalctl -u glm-gpu-clock-cap.service -b --no-pager
nvidia-smi --query-gpu=clocks.current.graphics,clocks.current.sm,temperature.gpu --format=csv
```

Expected CPU maximum: `2808000` kHz for every policy. The GPU service log should confirm `gpuClkMin 0, gpuClkMax 2200`. Allow the GPU clock reading to settle after changing the cap. GPU hardware `Max Clocks` and `Applications Clocks` fields are not proof of the active locked-clock ceiling. Check service status and limits again after reboot.

## Rollback

To restore an earlier CPU limit, restore your backed-up script and unit, run `sudo systemctl daemon-reload`, then `sudo systemctl restart gx10-thermal-throttle.service`.

To remove the GPU ceiling on each node:

```bash
sudo systemctl disable --now glm-gpu-clock-cap.service
sudo nvidia-smi -rgc
```

Stopping this oneshot service alone does not undo the clock setting; `-rgc` resets GPU locked clocks. Keep the disabled unit for reference or remove it later. Neither rollback requires restarting GLM.
