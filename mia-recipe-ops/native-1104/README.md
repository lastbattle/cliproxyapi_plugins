# Native 1104 recipe

Previous deployment, 2026-12-05: [Mia's recipe](https://github.com/MiaAI-Lab/GLM-5.3-Flash-DGX-Sparks-1104) at `6c55c20da31a02d6d381a268fa42f8a9ebe0c5d2`, TensorFold native **1.3.0** (`81de26f649677aa72ae0034d4af6e010cd947038` plus 16 recipe patches). Image `tensorfold-glm53-spark:748a4e4e3e89` runs as `glm53-spark` on both nodes. The existing Ablit checkpoint is reused.

| Setting | Current value |
| --- | --- |
| Context / active streams / default reply | 548,000 / 3 / 32,768 tokens |
| Admission | `--max-inflight 9`: three active plus six waiting |
| Quantization / drafter | FP8 shared paged KV, q8 dense and head, DFlash2 |
| Reserve / prompt cache | Native defaults: 6.5 GiB / 5 GiB per rank, cache first |
| Shared KV pool | 3,213 pages × 512 = 1,645,056 rows, 10.66 GiB per rank |
| Disk checkpoint tier | Disabled: pinned native 1.3.0 refuses GLM learned conversations; old Python SSD checkpoints are incompatible and removed |
| API | Port 8888, served model `GLM-5.3-Flash-EXL3` |
| Recovery | `glm53-exl3.service`, coordinated restart, bounded diagnostics before recovery, retries without systemd's start-limit lockout |
| Power governor | `mia-power-governor.service`, idle/serving/prefill CPU, GPU and PCIe ASPM profiles coordinated across both nodes |

The pool covers three configured full windows on paper (3 × 548,000 = 1,644,000 rows); this is capacity accounting, not a full-window stability guarantee. The in-memory prompt cache remains finite and can evict older sessions. Python spill, kept-state, prefix-wait and multi-prefill settings do not transfer to this engine. Native prefill scheduling uses upstream defaults.

Runtime checkout and supervisor paths live under the recipe service account's home directory and are intentionally not recorded in this repository. The watchdog gives requests with no generated tokens the conservative 1,800-second prefill allowance when native 1.3.0 omits the older fill-phase fields. Known decoding retains the 240-second stall limit. It does not send Python stack signals to native.

This deployment used `http://HEAD_ADDRESS:8888/v1` as the CLIProxyAPI provider URL. The adaptive governor applies the static 2,808 MHz CPU ceiling and 2,200 MHz GPU ceiling during serving and prefill, then lowers clocks while idle. Wi-Fi recovery remains a separate host service.

spark-attic remains installed on both hosts; this launch does not enable a carveout source or borrow its memory. No driver update or host reboot was required.

See [the configuration example for release 1104](recipe-overrides.example.sh).

## Keep streaming responses open during long prefills

For streaming `/v1/responses` through Cloudflare, configure CLIProxyAPI 8.1.15 to send SSE keepalives every 15 seconds and disable server response compression. In testing, gzip delayed delivery of the keepalives until prefill finished. Merge these settings into the existing configuration sections.

```yaml
server:
  response-compression:
    enabled: false
requests:
  streaming:
    keepalive-seconds: 15
```

After reloading the config, send a streaming request with an uncached prompt through the public endpoint. Check that `response.created` arrives promptly, `: keep-alive` comments arrive during prefill, and `response.completed` arrives once GLM finishes.

For failures near 125 seconds, correlate the CLIProxyAPI request and the Cloudflare tunnel logs with activity on the DGX Sparks. HTTP 499 records a downstream cancellation. The client and Cloudflare are both possible sources, so check for a Cloudflare 524 or a client timeout before changing a timeout setting. [Cloudflare 524 documentation](https://developers.cloudflare.com/support/troubleshooting/http-status-codes/cloudflare-5xx-errors/error-524/)

---

> Previous evaluation: rolled back on 2026-11-06 UTC to the Python recipe. Long-session cache eviction and repeated ~125-second client cancellations persisted, including after increasing the native prompt cache to 4 GiB with an 8 GiB reserve.

## Previous native 1.1.9 evaluation

The evaluated native recipe is [MiaAI-Lab/GLM-5.3-Flash-DGX-Sparks-1104](https://github.com/MiaAI-Lab/GLM-5.3-Flash-DGX-Sparks-1104), pinned to `138123c6f7f7ad6563382fec7b7af8d7e8825ebe`. See the [compatibility map](../migration-1104.md) and [native configuration example](../recipe-native-1104.example.sh).

Keep four streams, 786,432 context tokens, 32,768 maximum reply tokens, the existing Ablit weights and API route. Remove the custom 15 GiB reserve, 8 GiB extra KV cap and 2 GiB kept-state cap. Native defaults provide a **12 GiB reserve**, shared paged FP8 KV, automatic prompt-cache budgeting and no pinned host cache. The old Python bytes-per-token estimate below does not describe the native pool.

The native admission setting is `--max-inflight 10`: four execution lanes and up to ten model-using HTTP requests total, rather than an independent six-slot waiting limit. `--loop-guard` replaces the old environment flag. Unsupported Python effort-tail, kept-states-per-chat and scheduler-watchdog variables are omitted.

The external watchdog supports both health schemas. Native progress comes from live generation/KV metrics and `/stats` prefill progress (enabled with `--dashboard`), with a conservative 1,800-second prefill allowance. This GLM backend reports `fill_unknown` rather than precise chunk counters; see the [visibility limits](../migration-1104.md#native-watchdog-visibility). It retains idle completion probes and diagnostics before recovery; Python iteration checks have no native equivalent. Keep `MIA_STACK_SIGNAL=0` for native images.

Measured startup: **14.03 GiB shared KV (2,360,832 rows)** and about **0.45 GiB automatic prompt cache** per rank. Four completely full windows do not fit in that shared pool, and roughly 100k-token states exceed the automatic retained-state budget. See [live validation](../migration-1104.md#live-deployment-validation-2026-11-05-utc) for query, queue, memory and temperature results.

### Validated settings and load results

Validated on 2026-11-05 UTC with TensorFold native **1.1.9**. These are measurements from the deployed two-node profile, not guarantees for a different model or startup memory budget.

| Setting | Deployed value |
| --- | --- |
| Active streams / total admitted requests | 4 / 10; six can wait when all four lanes are occupied |
| Context / default maximum reply | 786,432 / 32,768 tokens |
| Reserve | Native default 12 GiB; custom 15 GiB override removed |
| Shared KV per rank | 14.03 GiB, 4,611 pages × 512 rows = 2,360,832 rows; old 8 GiB extra cap removed |
| Retained prompt cache per rank | Automatic, 488,222,464 bytes (~0.45 GiB); old 2 GiB cap removed |
| Pinned host cache | Disabled |
| API / container / systemd unit | Port 8888 / `glm53-spark` / `glm53-exl3.service` |

Four concurrent 90,027-token prompts all returned their requested answers in **62–274 seconds**. A 45,017-token prompt completed in **24.09 seconds**; four short parallel queries and an end-to-end CLIProxyAPI completion also passed. Admission, six queued-client disconnects, and cancellation through chat, streaming chat and streaming Responses passed. No OOM, NVIDIA/Xid, fabric or engine errors were found, and neither rank nor the supervisor restarted during validation.

| Measurement during the load check | Head | Worker |
| --- | ---: | ---: |
| Peak GPU temperature | 87°C | 84°C |
| Minimum available host RAM | 11.77 GiB | 12.86 GiB |
| GPU temperature after load | ~71°C | ~69°C |
| Swap used | <1 MiB | <1 MiB |

The head runs hot during sustained prefill. These checks do not establish day-long stability or four simultaneous full-window capacity. Four full windows need 3,145,728 rows, more than the measured shared pool. The automatic retained-state budget also refuses roughly 100k-token states that require about 856–880 MiB, so those states may need another prefill.

Stage the runtime with `render-service.py --container glm53-spark` and the new recipe directory. Keep the existing systemd unit name if other host services order against it. Before starting, install the bounded memory-guard capture hook:

```bash
python3 mia-recipe-ops/install-native-memguard-hook.py \
  --recipe-dir "$HOME/GLM-5.3-Flash-DGX-Sparks-1104" \
  --watchdog "$HOME/glm1104-ops/watchdog.py"
```

The hook gives quick evidence capture at most eight seconds before the built-in low-memory stop. The external watchdog detects stopped ranks and lets systemd restart both. Recheck this small launcher modification after upstream updates.

The power governor is wired to this recipe through `/etc/systemd/system/glm53-exl3.service.d/power-governor.conf`. That drop-in adds `Wants=mia-power-governor.service`. The governor reads the native API at `127.0.0.1:8888`, applies profiles on the head and worker, and stops with `glm53-exl3.service`. Its worker SSH target and SSH account come from a private environment file, while repository templates use placeholders. Host clock caps, Wi-Fi recovery and the recipe migration remain separate operations; installing the governor requires no host reboot. See the [power governor bundle](../power-governor/README.md) and [operator handoff](../power-governor/OPERATOR-HANDOFF.md) for installation and resume procedures.


Shared tools and host safeguards remain in [mia-recipe-ops](../README.md).
