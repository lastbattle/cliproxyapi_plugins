# Mia recipe operations for two DGX Sparks

Operations overlay for Mia AI's TensorFold recipes on two DGX Sparks: supervised startup, bounded admission, coordinated recovery, progress monitoring, diagnostics and adaptive host clocks. The current deployment uses [the native 1210 recipe](native-1210/README.md). This is a host-side package, not a CLIProxyAPI native plugin.

## Current deployment

Release 1210 serves four active streams with a 548,000-token context limit. See the [1210 deployment notes](native-1210/README.md) for the verified settings and health checks.

## Previous native 1104 deployment

The native 1104 deployment was verified on 2026-12-05 UTC: recipe `6c55c20da31a02d6d381a268fa42f8a9ebe0c5d2`, TensorFold native **1.3.0**, image `tensorfold-glm53-spark:748a4e4e3e89`, and recipe patches through native engine `81de26f649677aa72ae0034d4af6e010cd947038`. Hardware: **two DGX Sparks with 128 GB unified memory each**. The model remains `GLM-5.3-Flash-EXL3` on port 8888. Both ranks use container `glm53-spark`, supervised by `glm53-exl3.service`.

The adaptive power governor was added on 2026-12-08 UTC. `mia-power-governor.service` follows native TensorFold health and metrics, applies idle, serving and prefill CPU, GPU and PCIe ASPM profiles, and coordinates both nodes. Deployment account names, worker addresses, SSH identity, and private paths are placeholders in this repository; the installed environment file remains host-private. The earlier Python deployment used container `glm53-flash-tf`, TensorFold v0.6.0 and the legacy profile below.

## Legacy Python configuration profile

Merge [recipe-overrides.example.sh](recipe-overrides.example.sh) into the existing private recipe configuration. These are deployment settings and an external supervisor; all model-engine patches remain upstream Mia's. The earlier 21 GiB reserve / four-stream example is superseded by this profile.

| Setting | Legacy value |
| --- | --- |
| Active concurrency | `PARALLEL=3`, DFlash2, TP=2 |
| Prompt + reply window | `CONTEXT=548000` |
| Default reply limit | `MAX_TOKENS=32768` |
| Host memory reserve | `MEMORY_RESERVE_GIB=15` |
| Extra shared pool budget cap | `KV_POOL_GIB=9` |
| Actual shared pool | 1,511,424 token rows per rank at measured startup |
| Waiting requests | `MAX_QUEUED=6`; beyond the active lanes plus queue: 429 + Retry-After |
| Retained-state byte cap outside the pool | `TF_GLM_KEPT_BYTES_GIB=2` |
| Own turn-boundary states per conversation | `TF_GLM_KEEP_PER_CHAT=1`; shared-prefix states are separate |
| Prefill batching | `MULTI_PREFILL=0`: one filling prompt at a time; decode can still batch three streams |
| Shared-prefix waiting | `PREFIX_WAIT=1` |
| Disk checkpoint cap per rank | `SPILL_GIB=64`, local SSD, 50 GiB minimum disk-free floor |
| Disk retention | `SPILL_TURNS=2`, `SPILL_QUOTA=0.25` per conversation |
| Spill release staging | `SPILL_RELEASE_MIB=4096`; a RAM limit, not another disk allocation |
| Streaming heartbeat | `SSE_KEEPALIVE_S=15` |
| Effort tail / loop guard | `TF_GLM_EFFORT_TAIL=1`, `TF_GLM_LOOP_GUARD=1` |
| Engine per-step watchdog | Report after 180 s and exit enabled |
| External recovery | systemd supervises the watchdog and coordinates both ranks, capturing diagnostics before recovery |

This package deliberately leaves model selection, model revisions, HF credentials, networking, and quantization choices in your existing recipe configuration.

### Memory and queue limits

This profile does **not fit three completely full contexts simultaneously**: 3 × 548,000 = **1,644,000 rows**, versus the measured **1,511,424-row** pool, a **132,576-row shortfall before growth margin**. Pool size varies with startup memory and kept-state reservations. The scheduler may wait for memory even with an execution lane free.

`KV_POOL_GIB` is a budget cap, not a dedicated block guaranteed to reach that size. The host reserve reduces the memory budget available at startup; it is not a separate allocation or hard runtime RAM limit. Runtime work can consume part of the reserve. These machines use unified CPU/GPU memory, so queue RAM competes with the model too.

For this legacy Python profile only, token-dependent storage costs about 6,748 bytes per row, so each additional GiB of pool holds roughly 159,120 rows once fixed-state reservations are met. `KV_POOL_GIB` is budget beyond the baseline context allocation and partly holds fixed states, so its cap does not translate into a direct multiple of that figure.

Waiting requests retain their request body, token lists, connection and server/proxy bookkeeping. They generally do not get an active lane's GPU KV cache until admission, but prompt parsing/tokenization and optional stored-state reads can happen earlier. Six waiting requests smooth bursts; they do not increase throughput. Many large prompts can still use material RAM, and long queues can exceed client/proxy timeouts.

Idle kept prompts can occupy pool rows. They are reusable cache and can be evicted for new work; an almost-full pool alone is not proof of an OOM or a deadlock.

Raising the extra cap from 8 to 9 GiB did not enlarge the actual pool in this combined change: reducing context from 786,432 to 548,000 reduced the baseline allocation, while spill staging also consumes memory. The measured pool changed from 1,605,632 to 1,511,424 rows. Always verify `/health.pool_tokens`, rather than interpreting the cap as an allocation.

### Memory first, SSD second, then prefill

For a drafted request, the scheduler finds the longest compatible prefix retained in memory. It checks disk for a complete compatible checkpoint **longer than that memory hit**; when both ranks have it and pool placement succeeds, it restores that checkpoint. It then computes the remaining prompt suffix. A full memory hit therefore does not read the SSD. Changes to tokenized prefixes, reasoning settings or model/runtime compatibility can prevent reuse.

The KV pool holds token-dependent rows for active streams and retained prefixes. `TF_GLM_KEPT_BYTES_GIB` limits additional retained-state memory outside that pool (recurrent state and DFlash2 window copies). SSD spill is a separate tier, written on both nodes. On unified-memory hardware, pinned staging competes with model and host RAM. The 4 GiB release cap bounds rows held while waiting for disk writes; it is not necessarily allocated or occupied in full at idle.

Disk spill mitigates repeated computation after eviction; it does not increase active GPU token capacity. Admission already checks prompt placement plus limited growth headroom, but does **not** reserve every request's full reply budget. If all active streams cannot grow, the scheduler can return the youngest replayable stream to the queue. There is no configuration-only guarantee against active replay.

`MULTI_PREFILL=0` disables grouping several prompts into one prefill chunk. Other admitted prompts can still be labelled prefilling while they wait. Continuous serial prefill can remain hot; it is not a thermal duty-cycle limit. `PREFIX_WAIT=1` avoids duplicate work for eligible shared-prefix checkpoints, not arbitrary unrelated prompts.

The multi-stream spill tier writes eligible checkpoints when kept (minimum 8,192 tokens). It retains two disk turns per conversation and one own in-memory turn; shared-prefix checkpoints are separate. Changing concurrency can change the disk-cache compatibility namespace. After switching among one, three and four streams, allow fresh checkpoints to be built rather than assuming old ones will restore.

### Reading PREFILL and cache counters

Read `/health.streams.prefilling` / `filling`, `decoding` and `requests_running` for the current engine state. In sparkDash, `prefillActive` identifies activity; the displayed prefill throughput can retain the last measured rate while idle. A rate alone does not mean prefill is active. A follow-up agent/tool request may prefill a new suffix immediately after the previous answer; that is not proof the whole prompt was evicted.

Useful cumulative counters are `cached_tokens_total`, `kept_bytes`, `pool_free_tokens`, and `spill.loaded`, `loaded_tokens`, `disk_hits`, `write_failed`, `load_failed`, `crc_failed`, `release_dropped` and `pending`. Compare snapshots around a request. A memory hit is not a disk restore; only increasing disk-load counters establishes the latter. Background checkpoint writes are not prefill.

## Files

- [`recipe-native-1104.example.sh`](recipe-native-1104.example.sh): the archived native profile; see [native notes](native-1104/README.md).
- [`migration-1104.md`](migration-1104.md): pinned revisions, configuration conflicts, measured capacity, validation results, watchdog visibility and rollback.
- [`install-native-memguard-hook.py`](install-native-memguard-hook.py): installs the bounded diagnostic capture before the native TP2 memory guard stops both ranks.
- [`recipe-overrides.example.sh`](recipe-overrides.example.sh): the legacy Python profile; do not copy its memory knobs into the native recipe.
- [`watchdog.py`](watchdog.py): Python standard-library supervisor; configurable API, model, SSH worker, container, metric and time limits.
- [`supervise.sh`](supervise.sh): runs the recipe's coordinated `start.sh restart`, then the watchdog.
- [`render-service.py`](render-service.py): stages a systemd service and runtime files without modifying or restarting a deployment.
- [`verify-cancellation.py`](verify-cancellation.py): opt-in live check through CLIProxyAPI for plain chat, streaming chat and streaming Responses requests.
- [`native-1210/README.md`](native-1210/README.md) covers the current deployment.
- [`native-1104/README.md`](native-1104/README.md) records the prior deployment and its load results.
- [`clock-limits.md`](clock-limits.md): static CPU/GPU caps, dynamic idle/serving/prefill profiles, boot persistence, verification and rollback.
- [`power-governor/README.md`](power-governor/README.md): deployable adaptive controller, probe, systemd assets, worker sudo template, installation and transition evidence.
- [`power-governor/OPERATOR-HANDOFF.md`](power-governor/OPERATOR-HANDOFF.md): AI/operator resume context, state-selection precedence, validation checklist and safety constraints.
- [`wifi-recovery.md`](wifi-recovery.md): unlimited Wi-Fi retries and a saved-profile reconnect timer on both nodes, with installation, verification and rollback.
- [`kernel-cve-patching.md`](kernel-cve-patching.md): review and deployment requirements for [ashhart/CVE-patch](https://github.com/ashhart/CVE-patch), including Secure Boot and NVIDIA driver compatibility.

### Kernel CVE patching

[ashhart/CVE-patch](https://github.com/ashhart/CVE-patch) carries an upstream backport for CVE-2026-98432. The reviewed revision's two code changes match the upstream Linux fix. It builds a custom kernel; it is **not a livepatch**. On these two nodes, Secure Boot and precompiled NVIDIA modules block its unsigned automatic installation. Reviewed patch files are staged on each node, but **no kernel patch has been applied or installed**, and no reboot was performed. See [kernel-cve-patching.md](kernel-cve-patching.md) for the pinned revision, deployment prerequisites and post-reboot verification method. Reboots require an explicit operator instruction.

## Install the legacy Python supervisor

Requirements: Linux/systemd, Python 3.10+, Bash, Docker access for the service account, `nvidia-smi`, `journalctl`, `ss`, and key-based noninteractive SSH from the head to the worker. The service account needs permission to read kernel/service logs for complete diagnostics. API health, metrics and completion probes assume a trusted local TensorFold endpoint without API authentication; adapt the HTTP helper if your recipe requires authentication.

1. Keep the Mia checkout intact and retain its working network/model settings. Merge `recipe-overrides.example.sh` into `scripts/local.sh` for the legacy Python recipe; do not overwrite an existing file containing credentials. Retain `WORKER`, `FABRIC_PEER`, model selection and tokens privately. Changing a recipe setting requires a coordinated restart. See the [current native deployment](native-1210/README.md) for the 1210 settings.
2. On the head, stage runtime files as the account that runs the recipe. Substitute your actual checkout path and worker SSH address:

   ```bash
   python3 mia-recipe-ops/render-service.py \
     --recipe-dir "$HOME/GLM-5.3-Flash-EXL3-2x-DGX-Sparks-TensorFold" \
     --container glm53-flash-tf \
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
