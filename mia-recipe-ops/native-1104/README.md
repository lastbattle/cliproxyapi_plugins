> Rolled back on 2026-11-06 UTC to the previous Python recipe. Long-session cache eviction and repeated ~125-second client cancellations persisted, including after increasing the native prompt cache to 4 GiB with an 8 GiB reserve. The measurements below describe the initial native validation, not the current deployment.

# Native 1104 recipe (not currently deployed)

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

The hook gives quick evidence capture at most eight seconds before the built-in low-memory stop. The external watchdog detects stopped ranks and lets systemd restart both. Recheck this small launcher modification after upstream updates. Host clock caps and Wi-Fi recovery remain independent; this migration requires no host reboot.


Shared tools and host safeguards remain in [mia-recipe-ops](../README.md).
