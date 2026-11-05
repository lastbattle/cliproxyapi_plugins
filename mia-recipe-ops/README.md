# Mia recipe operations for two DGX Sparks

A reusable operations overlay for [MiaAI-Lab's native GLM recipe](https://github.com/MiaAI-Lab/GLM-5.3-Flash-DGX-Sparks-1104) and its [legacy Python recipe](https://github.com/MiaAI-Lab/GLM-5.3-Flash-EXL3-2x-DGX-Sparks-TensorFold): bounded admission, coordinated recovery, progress monitoring, and diagnostics captured before recovery. It runs beside the recipe on the head node. It is **not a CLIProxyAPI native plugin** and does not change inference code.

## Native 1104 profile

The deployed native recipe is [MiaAI-Lab/GLM-5.3-Flash-DGX-Sparks-1104](https://github.com/MiaAI-Lab/GLM-5.3-Flash-DGX-Sparks-1104), pinned to `138123c6f7f7ad6563382fec7b7af8d7e8825ebe`. See the [compatibility map](migration-1104.md) and [native configuration example](recipe-native-1104.example.sh).

Keep four streams, 786,432 context tokens, 32,768 maximum reply tokens, the existing Ablit weights and API route. Remove the custom 15 GiB reserve, 8 GiB extra KV cap and 2 GiB kept-state cap. Native defaults provide a **12 GiB reserve**, shared paged FP8 KV, automatic prompt-cache budgeting and no pinned host cache. The old Python bytes-per-token estimate below does not describe the native pool.

The native admission setting is `--max-inflight 10`: four execution lanes and up to ten model-using HTTP requests total, rather than an independent six-slot waiting limit. `--loop-guard` replaces the old environment flag. Unsupported Python effort-tail, kept-states-per-chat and scheduler-watchdog variables are omitted.

The external watchdog supports both health schemas. Native progress comes from live generation/KV metrics and `/stats` prefill progress (enabled with `--dashboard`), with a conservative 1,800-second prefill allowance. This GLM backend reports `fill_unknown` rather than precise chunk counters; see the [visibility limits](migration-1104.md#native-watchdog-visibility). It retains idle completion probes and diagnostics before recovery; Python iteration checks have no native equivalent. Keep `MIA_STACK_SIGNAL=0` for native images.

Measured startup: **14.03 GiB shared KV (2,360,832 rows)** and about **0.45 GiB automatic prompt cache** per rank. Four completely full windows do not fit in that shared pool, and roughly 100k-token states exceed the automatic retained-state budget. See [live validation](migration-1104.md#live-deployment-validation-2026-11-05-utc) for query, queue, memory and temperature results.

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

## Legacy Python configuration profile

Recipe baseline: Mia `main` commit [`3fd60dfc836fab0f1ed0fd4f0afaf2a1d62b2aab`](https://github.com/MiaAI-Lab/GLM-5.3-Flash-EXL3-2x-DGX-Sparks-TensorFold/tree/3fd60dfc836fab0f1ed0fd4f0afaf2a1d62b2aab). TensorFold `v0.6.0`, recipe patch hash `e66c657a433d`. Hardware profile: **two DGX Sparks with 128 GB unified memory each**. These are deployment settings and an external supervisor; all model-engine patches remain upstream Mia's.

| Setting or behavior | Stock recipe at this revision | Example profile / overlay |
| --- | --- | --- |
| Active concurrency | 4 with DFlash2, TP=2 | 4 with DFlash2, TP=2 |
| Per-request prompt + reply window | 1,048,576 tokens with FP8 KV; startup can reduce it to fit | 786,432 tokens |
| Default reply limit | 32,768 tokens | 32,768 tokens |
| Host memory reserve | 14.5 GiB at 4 streams / 32-row verify window | 21 GiB |
| Extra shared pool budget, `KV_POOL_GIB` | Up to 12.5 GiB per rank, subject to startup memory | Up to 8 GiB per rank |
| Waiting requests, `MAX_QUEUED` | Unset: unbounded queue | 6 waiting, beyond 4 active; further arrivals receive 429 + Retry-After |
| Kept-state byte cap | Disabled (`TF_GLM_KEPT_BYTES_GIB=0`) | 2 GiB |
| Own turn-boundary states per chat | Unlimited (`TF_GLM_KEEP_PER_CHAT=0`) | 2; shared states are accounted separately |
| Effort line at prompt tail | Opt-in, disabled | `TF_GLM_EFFORT_TAIL=1` |
| Loop guard | Available in the recipe | Explicitly opted in: `TF_GLM_LOOP_GUARD=1` |
| Native per-step watchdog | Stack report after 300 s; exit disabled | Report after 180 s and exit enabled |
| External recovery | Recipe provides start/stop and foreground mode | systemd supervises the external watchdog and restarts both ranks |
| Evidence before external recovery | Rank logs / native stack report | Health, metrics, history, both nodes' memory/GPU/container/kernel/network state and rank logs |
| Client disconnect cancellation | **Already stock Mia** (patch 0073 and related patches) | Retained; verify through CLIProxyAPI |

This package deliberately leaves model selection, model revisions, HF credentials, networking, and quantization choices in your existing recipe configuration.

### Memory and queue limits

This profile does **not guarantee that four full-size contexts fit simultaneously**. Pool size varies with startup memory and kept-state reservations. The scheduler may wait for memory even with an execution lane free.

`KV_POOL_GIB` is a budget cap, not a dedicated block guaranteed to reach that size. The host reserve reduces the memory budget available at startup; it is not a separate allocation or hard runtime RAM limit. Runtime work can consume part of the reserve. These machines use unified CPU/GPU memory, so queue RAM competes with the model too.

For this legacy Python profile only, token-dependent storage costs about 6,748 bytes per row, so each additional GiB of pool holds roughly 159,120 rows once fixed-state reservations are met. `KV_POOL_GIB` is budget beyond the baseline context allocation and partly holds fixed states, so its cap does not translate into a direct multiple of that figure.

Waiting requests retain their request body, token lists, connection and server/proxy bookkeeping. They generally do not get an active lane's GPU KV cache until admission, but prompt parsing/tokenization and optional stored-state reads can happen earlier. Six waiting requests smooth bursts; they do not increase throughput. Many large prompts can still use material RAM, and long queues can exceed client/proxy timeouts.

Idle kept prompts can occupy pool rows. They are reusable cache and can be evicted for new work; an almost-full pool alone is not proof of an OOM or a deadlock.

## Files

- [`recipe-native-1104.example.sh`](recipe-native-1104.example.sh): the current native profile, with obsolete memory overrides removed.
- [`migration-1104.md`](migration-1104.md): pinned revisions, configuration conflicts, measured capacity, validation results, watchdog visibility and rollback.
- [`install-native-memguard-hook.py`](install-native-memguard-hook.py): installs the bounded diagnostic capture before the native TP2 memory guard stops both ranks.
- [`recipe-overrides.example.sh`](recipe-overrides.example.sh): the legacy Python profile; do not copy its memory knobs into the native recipe.
- [`watchdog.py`](watchdog.py): Python standard-library supervisor; configurable API, model, SSH worker, container, metric and time limits.
- [`supervise.sh`](supervise.sh): runs the recipe's coordinated `start.sh restart`, then the watchdog.
- [`render-service.py`](render-service.py): stages a systemd service and runtime files without modifying or restarting a deployment.
- [`verify-cancellation.py`](verify-cancellation.py): opt-in live check through CLIProxyAPI for plain chat, streaming chat and streaming Responses requests.
- [`clock-limits.md`](clock-limits.md): CPU/GPU clock-cap setup, boot persistence, verification and rollback.
- [`wifi-recovery.md`](wifi-recovery.md): unlimited Wi-Fi retries and a saved-profile reconnect timer on both nodes, with installation, verification and rollback.
- [`kernel-cve-patching.md`](kernel-cve-patching.md): review and deployment requirements for [ashhart/CVE-patch](https://github.com/ashhart/CVE-patch), including Secure Boot and NVIDIA driver compatibility.

### Kernel CVE patching

[ashhart/CVE-patch](https://github.com/ashhart/CVE-patch) carries an upstream backport for CVE-2026-98432. The reviewed revision's two code changes match the upstream Linux fix. It builds a custom kernel; it is **not a livepatch**. On these two nodes, Secure Boot and precompiled NVIDIA modules block its unsigned automatic installation. Reviewed patch files are staged on each node, but **no kernel patch has been applied or installed**, and no reboot was performed. See [kernel-cve-patching.md](kernel-cve-patching.md) for the pinned revision, deployment prerequisites and post-reboot verification method. Reboots require an explicit operator instruction.

## Install on the head node

Requirements: Linux/systemd, Python 3.10+, Bash, Docker access for the service account, `nvidia-smi`, `journalctl`, `ss`, and key-based noninteractive SSH from the head to the worker. The service account needs permission to read kernel/service logs for complete diagnostics. API health, metrics and completion probes assume a trusted local TensorFold endpoint without API authentication; adapt the HTTP helper if your recipe requires authentication.

1. Keep the Mia checkout intact and retain its working network/model settings. Merge `recipe-native-1104.example.sh` into `scripts/local.sh` for native 1104, or use the legacy example for the Python recipe; do not overwrite an existing file containing credentials. Retain `WORKER`, `FABRIC_PEER`, model selection and tokens privately. Changing a recipe setting requires a coordinated restart.
2. On the head, stage runtime files as the account that runs the recipe. Substitute your actual checkout path and worker SSH address:

   ```bash
   python3 mia-recipe-ops/render-service.py \
     --recipe-dir "$HOME/GLM-5.3-Flash-DGX-Sparks-1104" \
     --container glm53-spark \
     --worker user@192.0.2.2 \
     --output-dir "$HOME/.local/share/mia-recipe-ops"
   ```

   Use `--api-base`, `--model`, `--container`, `--service` and `--user` for other deployments. The output directory is the permanent runtime location; keep it after installation. The renderer refuses to overwrite existing runtime files. Back them up and choose a new directory when upgrading.
3. Inspect the generated `runtime.env` and `mia-recipe.service`. Confirm `start.sh restart` waits until this recipe is actually ready; otherwise add a readiness wait to `supervise.sh` before enabling recovery. Do not run two supervisors for the same containers. If replacing an existing supervisor, stop and disable its service in the maintenance window first (substitute its unit name):

   ```bash
   # Only when replacing that existing service; this stops current requests.
   sudo systemctl disable --now your-existing-supervisor.service
   ```

4. Install and enable the generated service when ready for a restart. This starts/restarts both ranks and can interrupt active requests:

   ```bash
   sudo install -m 644 "$HOME/.local/share/mia-recipe-ops/mia-recipe.service" /etc/systemd/system/mia-recipe.service
   sudo systemctl daemon-reload
   sudo systemctl enable --now mia-recipe.service
   journalctl -u mia-recipe.service -f
   ```

The account must own the runtime directory and be able to read the recipe checkout. Docker-group access is privileged host access; use the same trusted service account already operating the recipe.

### Recovery behavior

- Every 20 s: inspect both containers and read `/health` and `/metrics`; native engines also expose optional `/stats` through `--dashboard`.
- Three consecutive health/container/probe failures: capture diagnostics, exit with failure, and let systemd restart the coordinated supervisor after 60 s.
- During work: compare live per-stream KV usage and generation state. The legacy Python engine also exposes prefill chunks/rows and stream state. Native GLM reports `fill_unknown`, so it has no precise per-chunk prefill signal. **Completed-only counters are not live decode progress.**
- No observed progress: allow 240 s during known decode or 1,800 s during prefill/unknown phase. Native GLM uses the conservative prefill allowance when it reports `fill_unknown`. The 210 s scheduler-iteration check and internal 180 s per-step watchdog apply only to the legacy Python engine; there is no equivalent GPU-step timer in this native deployment.
- Every five minutes while idle: submit a tiny real completion, with a 15 s timeout. A 429 race is skipped. Any response containing choices counts as a successful inference probe; this does not test answer quality.
- systemd allows at most three starts in 30 minutes. After fixing a repeated startup failure, use `sudo systemctl reset-failed mia-recipe.service` followed by `sudo systemctl start mia-recipe.service`.

An external detector's recovery captures evidence before it exits. A native watchdog exit, OOM kill or host crash can happen first, so pre-failure stack capture is not guaranteed; the recipe's stop/start logs and rotating telemetry still help. A host/network outage cannot be repaired by this service while the head is unreachable.

Optional `MIA_STACK_SIGNAL=1` sends SIGUSR1 to both containers during capture. **Leave it disabled for new images until their nonfatal stack handler is verified.** CUDA/LLVM can overwrite the worker handler, so worker manual stack dumps are not guaranteed. The legacy Python engine's internal per-rank timer dumps are independent; they are not available in this native deployment.

Diagnostics live under the configured `MIA_STATE_DIR/recovery/`; telemetry rotates at about 8 MiB with one previous file. Recovery folders are retained until manually pruned. Full Docker environments and HTTP request bodies are not collected by this overlay, but engine logs can still contain sensitive information: review bundles before sharing.

Manual capture without an intentional restart (stack signals remain opt-in):

```bash
sudo systemd-run --wait --pipe --collect --uid "$(id -un)" \
  --property="EnvironmentFile=$HOME/.local/share/mia-recipe-ops/runtime.env" \
  /usr/bin/python3 "$HOME/.local/share/mia-recipe-ops/watchdog.py" --capture-only
```

## Verify CLIProxyAPI cancellation

Repeat this check after proxy/plugin/recipe changes. A dead network peer that has not produced a TCP close/reset can take longer to detect than an explicit client disconnect. Cancellation cannot undo a GPU kernel already in flight.

The verifier below accepts both Python and native health/metric schemas. It creates four long-running synthetic streams, queues one request at a time through CPA, disconnects it, and verifies removal while all four lanes remain active. On Python it checks actual prefill chunk counters; on native it checks queue removal and retention of four active lanes, without claiming per-request GPU-work attribution; `prompt_tokens_total` can include cancelled request accounting and must not be treated as GPU work. It skips if user traffic is already active; run it in a quiet maintenance window because requests arriving afterward can invalidate results. It closes synthetic streams in cleanup.

```bash
export CPA_API_KEY='your-local-proxy-key'  # do not commit it
python3 mia-recipe-ops/verify-cancellation.py \
  --backend http://127.0.0.1:8888 \
  --proxy http://127.0.0.1:8317 \
  --backend-model GLM-5.3-Flash-EXL3 \
  --proxy-model glm-5.3-flash-exl3
unset CPA_API_KEY
```

For the native ten-total profile, add `--check-admission` to also verify four active plus six queued requests, overflow HTTP 429, and removal of all six disconnected queued requests. The verifier waits for actual content from each held stream before testing cancellation.

From another host, expose the backend through an SSH local forward if necessary. Backend and proxy do not have to be on the same machine. Configure access to the trusted backend separately if it requires authentication.

## Adapt to a future Mia recipe

1. Pin and record its recipe commit, image digest, model revision and hardware. Compare that revision's own `scripts/config.sh` and `/health` schema before carrying settings over.
2. Confirm it supports these knobs. `MAX_QUEUED` is the recipe setting exported as `TF_GLM_MAX_QUEUED`; native watchdog exit, kept-state caps, effort tail and loop guard are engine/recipe-specific features.
3. Keep model/quantization/network settings in the new recipe. Update runtime API/model/container/worker and the supervisor's start/stop commands as needed. This package currently targets **two nodes**, not arbitrary distributed topologies.
4. Check that `tensorfold:kv_cache_usage_ratio` changes during live decode and that `multi_prefill` counters represent actual chunk work. Update `MIA_LIVE_METRIC_PREFIX` or the progress signature for a new engine. If live metrics disappear, the elapsed-progress check skips recovery for that sample and logs a warning; health, idle probes and iteration checks remain active. `MIA_PROGRESS_CHECK=0` disables progress/iteration checks while adapting a schema.
5. Recalculate reserve and pool under sustained concurrent prompts. A fresh idle memory reading is insufficient. Check both nodes' `MemAvailable`, swap, memory PSI, GPU usage, OOM/Xid logs and pool pressure. Do not assume this profile fits a different model or GPU count.
6. Verify real completions, saturation/queue behavior, client cancellation and long prefill behavior before relying on recovery. Retain enough client/proxy timeout budget for queue wait **plus** prefill and decode.
