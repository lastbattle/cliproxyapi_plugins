# Compatibility map for the 1104 native recipe

> This file records the historical native 1.1.9 migration, which was rolled back on 2026-11-06 UTC. The current native 1.3.0 deployment is documented in [native-1104/README.md](native-1104/README.md). The adaptive clock governor was added after this migration record.

Source comparison on 2026-11-04, before any live migration:

- Current Python recipe: `GLM-5.3-Flash-EXL3-2x-DGX-Sparks-TensorFold`, deployed commit `bf5f94523a8251029cedae86bf61f8ce37fac218`.
- Proposed recipe: [GLM-5.3-Flash-DGX-Sparks-1104](https://github.com/MiaAI-Lab/GLM-5.3-Flash-DGX-Sparks-1104), inspected commit [`138123c6f7f7ad6563382fec7b7af8d7e8825ebe`](https://github.com/MiaAI-Lab/GLM-5.3-Flash-DGX-Sparks-1104/tree/138123c6f7f7ad6563382fec7b7af8d7e8825ebe).
- New engine: native Zig/CUDA TensorFold `f350cd3ea253a042e205746928271f9d8f71a82d`, with 106 recipe patches in the pinned checkout (the first 105 were applied locally for the initial source inspection). No engine code was built or executed during this comparison.

This is a different engine lineage and a separate deployment, not a `git pull` of the current recipe. During the initial comparison, the live service, containers, model cache and host settings were left unchanged. The approved migration and its live results are recorded below.

## Previous deployment versus the legacy package example

Use the live configuration as the migration baseline. `recipe-overrides.example.sh` still describes an older Python-engine profile with a 21 GiB reserve. The previous live configuration had a **15 GiB reserve and 8 GiB extra KV budget cap**, with a measured pool of **1,605,632 rows**. Context is **786,432**, concurrency **4**, default reply maximum **32,768**, and waiting capacity **6**.

## Conflicts and translations

| Current override or behavior | 1104 compatibility | Migration action |
| --- | --- | --- |
| `CONTEXT=786432` | Supported; new default is `auto` up to 1,048,576 | Set the explicit existing value. Disable context retry if preserving the exact limit is mandatory; verify it after startup. |
| `PARALLEL=4`, `MAX_TOKENS=32768` | Supported | Preserve both; do not copy the lab's eight-stream profile. |
| `PORT=8888`, `SERVED_NAME=GLM-5.3-Flash-EXL3` | Supported; new defaults are port 8020 and a different model ID | Preserve both so the current CLIProxyAPI route and aliases continue to work. |
| `WORKER=<WORKER_USER>@<WORKER_ADDRESS>`, `FABRIC_PEER=<WORKER_ADDRESS>` | Supported; dual-rail discovery remains available | Preserve worker/fabric routing and verify both rails. Bootstrap port changes from the old recipe; the new default is 29583. |
| `ABLIT=1` and existing weights | Same Ablit revision is pinned, but `ABLIT=1` explicitly conflicts with `MODEL_SOURCE=local` | Reuse the exact cached Ablit checkpoint through local mode: `ABLIT=0`, explicit Ablit `MODEL_ID`/revision and `MODEL_DIR`. This flag selects launcher behavior; explicit paths determine the weights actually served. Do not silently switch to the default non-Ablit checkpoint. |
| Hugging Face snapshot paths | New launcher mounts only the selected model/drafter directories as `/model` and `/dflash2` | Snapshot symlinks pointing to sibling HF blobs need container-visible targets. Stage dereferenced/hardlinked model directories or adapt mounts; do not mount a snapshot with broken external symlinks. Reuse existing weights rather than downloading another 164 GiB copy. |
| Cached DFlash2 revision `bf582e4e...` | Same revision available; native path defaults to 4-bit drafter | Reuse cached drafter with an appropriate local directory and `WORKER_WEIGHTS=check`. Verify the main and drafter bytes match between nodes. |
| `MEMORY_RESERVE_GIB=15` | Same exposed knob, new engine budgeting and allocations | Remove the custom override and use the recipe default of 12 GiB. This is a startup budgeting allowance, not a guarantee of runtime free memory. |
| `KV_POOL_GIB=8` | No corresponding old-style extra-budget knob found in the pinned native implementation | Remove the obsolete knob. Native FP8 shared pages use `KV_PAGES=on`; pool size depends on memory budgeting and whole-context-window allocation. Measure resulting pages/rows. Do not promise the old pool size or reuse the old 6,748-bytes-per-row model. |
| `TF_GLM_KEPT_BYTES_GIB=2` | No old variable consumer found | Remove the old cap and leave native `PROMPT_CACHE_GIB` automatic, with `HOST_CACHE_GIB=0`. This is a different cache budget/layout, not exact equivalence. Verify at least one useful retained state fits after KV allocation. |
| `TF_GLM_KEEP_PER_CHAT=2` | No equivalent per-chat limiter found | Native cache eviction and global checkpoint-slot/budget controls differ. `--checkpoint-slots` is global, not two states per chat. Document the behavioral change rather than passing an ignored variable. |
| `MAX_QUEUED=6` / `TF_GLM_MAX_QUEUED=6` | Old variables are not consumed by the native engine | `SERVE_EXTRA_ARGS='--max-inflight 10 --loop-guard --dashboard'` is the closest bounded admission translation: ten model-using HTTP requests total, four execution lanes. It caps the total before reading request bodies, not strictly six waiting. If fewer lanes can run because of memory, waiting can exceed six while total remains ten. Saturation and disconnect behavior need live validation. |
| `TF_GLM_LOOP_GUARD=1` | Native engine uses a CLI option | Translate to `--loop-guard`; do not substitute `--loop-guard-stop`, which changes reply-ending behavior. |
| `TF_GLM_EFFORT_TAIL=1` | Old variable is not consumed; native template renders its own effort line near the beginning | Preserve supported reasoning-effort behavior explicitly, but do not claim prompt-tail equivalence. New config defaults to `REASONING_EFFORT=xhigh`; its README table says high. Inspect rendered prompts and request overrides. |
| Default thinking off | Supported via `THINKING=0` | Preserve it, and verify client-request overrides and multi-turn reasoning clearing. |
| Native Python watchdog `TF_GLM_MULTI_WATCHDOG_S=180`, `...EXIT=1` | No consumers found in the new native engine | These protections do not carry over by exporting the old variables. Adapt external progress recovery; native peer-failure handling and the recipe memory guard are complementary, not a 180-second GPU-step watchdog replacement. |
| SSE keepalive | Present; native setting is `TF_SSE_KEEPALIVE_S` and defaults to 15 seconds | Use the native variable if overriding; revalidate CLIProxyAPI streaming during queue wait and long prefill. |
| Queued-client cancellation | Native source checks disconnection before submission and cancels unfinished generations | Re-run end-to-end plain chat, streaming chat and Responses cancellation checks. Source support alone does not prove the old proxy-route behavior. |
| Old `/health` watchdog | Incompatible | New health uses `status: "ok"`, `live.connections`, `live.waiting`, rates and memory; old code expects `ok`, `requests_running`, `streams`, `multi_prefill` and `iteration_s`. Running it unchanged can cause repeated healthy-engine restarts. |
| Progress counters and metrics | Some metric names remain, health counters change | Normalize native `/metrics` gauges and live KV occupancy. `generation_tokens_total` is completed-request accounting; do not treat it as live progress. No direct old `iteration_s` signal was found. |
| Diagnostics before recovery | Reusable concept; old implementation contains Python-engine assumptions | Adapt container names/log paths, capture native health/metrics, and disable Python-specific SIGUSR1 stack requests unless a safe native handler is verified. |
| systemd supervisor and paths | Existing service points entirely at the old checkout and `glm53-flash-tf` | Retarget `WorkingDirectory`, supervisor recipe path, `ExecStop`, and diagnostics consistently. New container default is `glm53-spark`; either preserve the old name deliberately or update every reference. Stop the old supervisor before cutover so it cannot recover the retired pair. |
| New recipe memory guard | Additional protection, defaults 2.5 GiB floor | Keep enabled. Integrate evidence capture before its coordinated stop, otherwise this path can stop first and bypass the external pre-recovery snapshot. A higher initial floor can be chosen for remote safety. |
| CPU 2,808 MHz / GPU 2,200 MHz caps | Static host services remain independent of the recipe. `mia-power-governor.service` lowers clocks when idle and reapplies both caps for serving and prefill. | Retain the static cap services as boot fallback and keep the adaptive governor wired to `glm53-exl3.service` on both nodes. Do not assume upstream performance numbers measured with other clocks apply. |
| Wi-Fi recovery timer and unlimited retries | Host settings, independent of recipe | Retain on both nodes; the recipe uses ConnectX-7 for inter-node traffic. |
| Staged CVE patch files | Independent of recipe and still not installed | Migration does not resolve the Secure Boot/custom-kernel blockers or activate a kernel fix. No host reboot is needed for the engine migration. |

The new recipe also defaults to q8 dense linears; `scripts/config.sh` defaults the LM head to bf16 while the measured lab profile and README table use q8. Set `DENSE` and `HEAD` explicitly. Engine, draft precision, scheduling, template and dense/head choices mean responses and throughput are not guaranteed to match the old engine bit for bit.

## Proposed starting profile

Use a separate checkout and keep the old deployment ready for rollback. Start with four streams, explicit 786,432 context, 32,768 replies, port/name unchanged, the recipe default 12 GiB reserve, FP8 shared pages, automatic native prompt-cache budgeting, no pinned host cache, and a ten-request total admission cap. The exact resulting KV pool and cache capacity are unknown until native startup; accept neither a reduced context nor fewer than four lanes silently.

Reuse the pinned local Ablit/drafter weights without relying on the previously rejected HF token. `WORKER_WEIGHTS=check` avoids automatic large copying; each model directory must be validated and mount-safe first. Build and transfer the new image separately. Live free memory is limited, so build concurrency/resources need bounds, and resource-heavy preparation should not run unrestricted beside inference.

Before cutover, finish the native watchdog/schema adaptation and memory-guard evidence integration. Then stop the old supervised pair, start the native pair and validate real completions, four concurrent streams, long prefill, ten-total admission, disconnected queued clients, prompt reuse, both nodes' memory/thermal headroom, and coordinated recovery. Revert to the old checkout/image/config if startup, retained-state capacity, client compatibility or headroom fails acceptance. Retain CPU/GPU and Wi-Fi host settings through either direction.

No host reboot is part of this migration. The initial source comparison alone was not a completed deployment; see live validation below.

## Approved implementation

The user selected removal of all three old custom memory settings: 15 GiB reserve, 8 GiB extra KV cap, and 2 GiB kept-state cap. The native profile is [recipe-native-1104.example.sh](recipe-native-1104.example.sh). It uses upstream memory defaults; removing a custom reserve does not request zero reserve. Old Python effort-tail, keep-per-chat and scheduler-watchdog environment variables are omitted because there are no equivalent consumers.

The external watchdog now accepts both engine schemas. On native it reads running requests and live KV/generation gauges from `/metrics`, plus live prefill remaining/run counters from `/stats` when available. Completed-request counters and throughput rates alone do not establish progress. If `/stats` is unavailable, it allows the conservative 1,800-second prefill timeout. The old Python iteration check has no native counterpart. SIGUSR1 remains disabled. Idle completion probes and diagnostic capture before systemd recovery remain.

Keep the native recipe memory guard enabled. `install-native-memguard-hook.py` adds a single bounded (8-second maximum) quick capture before its TP2 stop. This trades up to eight seconds of delayed recovery for best-effort health, metrics, memory and log evidence. The normal watchdog then observes stopped ranks, captures fuller evidence, and exits for systemd to restart the pair. Reapply/review the hook after upstream updates; it refuses an unfamiliar or already modified stop site. No GPU stack signal is sent.

The native `/stats` route is gated by `--dashboard`; the approved deployment profile enables it to expose live prefill counters to the watchdog. This also serves the engine dashboard on the existing trusted API port; it adds no process or inference queue. No additional port is opened.

## Deployment and rollback paths

Place the native checkout and staged runtime under the recipe service account's private home directory; record the actual paths outside this repository. The service name stays `glm53-exl3.service` so host service ordering remains valid. Local model and drafter directories under the service account's cache hardlink the resolved Hugging Face blobs: no second 164 GiB checkpoint copy, and no dangling snapshot links inside the container. Never modify those hardlinked files in place.

Before cutover, save the existing unit, supervisor, watchdog, private recipe configuration and old image ID in a private backup directory owned by the recipe service account. Preserve the old checkout and image. To roll back, stop the native unit first (its `ExecStop` stops both native ranks), restore the saved unit, run `systemctl daemon-reload` and `systemctl reset-failed glm53-exl3.service`, then start it. Do not start the old ranks while either native rank is still running. Keep private backup configurations off GitHub.

No old recipe configuration, model blob, CPU/GPU clock cap, Wi-Fi recovery timer, firmware, driver or kernel is replaced by these operations. The only native launcher diff is the bounded pre-stop diagnostic hook. Service generation is verified with `systemd-analyze verify` before installing the unit; path-valued directives must not retain literal quote characters.

## Native watchdog visibility

Live validation of this GLM CUDA backend showed `/stats` reporting `fill_unknown: true`, not per-chunk prefill counters. The generic native adapter accepts precise counters when a backend provides them, but this deployment uses the 1,800-second prefill stall allowance and coarse KV/stream/generation state changes. KV occupancy can already reflect a reserved prompt window before prefill completes, so it must not be described as a guaranteed per-chunk progress counter. The old 180-second Python GPU-step watchdog has no native equivalent here and is removed. Health failures, rank exits, idle completion failures and the memory guard still trigger recovery. This is cluster-level monitoring; progress in one stream can mask a stalled individual stream.

## Live deployment validation (2026-11-05 UTC)

Deployed the pinned 1104 checkout above on both nodes, with image `tensorfold-glm53-spark:74e19a63a9a5` (`sha256:85e011605e4351370eedee4196e2e14caa53ace470c0cc46c2d1693805c81cdb`), reporting `tensorfold-native 1.1.9`. The first build used two compile jobs with inference stopped. No host reboot, driver change or kernel change was performed. Both ranks use the same image. The service remains enabled as `glm53-exl3.service`; the old deployment and explicitly tagged rollback image remain available.

The loaded engine's `/v1/models` reports **786,432** context tokens; `/health` reports **four lanes**. The configured default reply maximum remains **32,768**. The three custom memory overrides are absent: the engine used its **12 GiB reserve**, automatically allocated **4,611 shared 512-row pages = 2,360,832 rows (14.03 GiB)**, and gave the prompt cache **488,222,464 bytes (about 0.45 GiB)** per rank. The shared pool cannot hold four completely full 786,432-token windows (3,145,728 rows) simultaneously. Long requests can wait on memory despite four execution lanes. No claim of four full-window simultaneous capacity is made.

The automatic prompt cache can keep a small state (`prompt_cache_can_keep_state=1`), but roughly 100k-token retained states exceed its budget; logs report a roughly 856–880 MiB state refused against a 465 MiB budget. That is a cache miss/performance consequence, not an inference failure. The old 2 GiB cap was not carried over or replaced with a custom native cap.

Validation completed:

- Recipe startup completion and watchdog idle completion probe succeeded.
- Four simultaneous arithmetic queries returned correct answers in about 0.86 s each.
- A 45,017-token prompt returned the requested answer in 24.09 s.
- Four independent concurrent 90,027-token prompts all returned the requested distinct answers in 62.28, 147.93, 243.82 and 273.52 s. These were bounded functional/load checks, not a full-window or day-long stability test.
- A real completion through the existing CLIProxyAPI alias returned the requested answer.
- Four held decoding streams plus six waiting requests were accepted. A request above ten total received HTTP 429. Closing the six queued clients removed their requests.
- Plain chat, streaming chat and streaming Responses cancellation through CLIProxyAPI removed queued work in about 0.13–0.14 s, retaining four active lanes. Native validation confirms queue/lane lifecycle, not per-request GPU-work attribution.
- Both-node telemetry was sampled approximately every five seconds during sustained load. GPU peaks were **87°C head / 84°C worker**; available-memory minima were **11.766 / 12.856 GiB**. Swap use stayed below 1 MiB on either node; current memory PSI averages were zero. The ACPI thermal sensor peaked around 83°C and is not identified as a CPU core sensor. After load, sampled GPU temperatures cooled to about 71°C / 69°C.
- No OOM, NVIDIA/Xid, thermal/fabric kernel error or engine error was found in either node's logs since startup. The systemd service and both containers had zero restarts during validation. This does not rule out future failures or prove no throttling occurred between samples.

The adapted watchdog remained active throughout long prefills. The native memory guard and bounded pre-stop evidence hook remain installed. Temporary telemetry sampling and the local test tunnel were stopped after validation. A separate persistent `mia-power-governor.service` was installed later for the current 1104 deployment and runs beside the watchdog.
