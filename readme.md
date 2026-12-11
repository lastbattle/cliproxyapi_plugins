# CLIProxyAPI Plugins

Plugins and deployment tools for [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI). Each package lives in its own directory with its configuration, setup instructions, and compatibility notes.

## Plugins

- [cpa-model-fallback-router](./cpa-model-fallback-router/README.md) — retries matching model requests through CPA with ordered fallback models, cooldowns, streaming-aware retry handling, and an optional execution transform for tool-using agent requests.
- [key-model-access-local](./key-model-access-local/README.md) — enforces per-key model allow and deny policies through CPA's request interceptor and provides a management API and settings UI.

See each plugin's README for installation, configuration, compatibility notes, and troubleshooting.

## Mia AI recipe deployment tools

- [mia-recipe-ops](./mia-recipe-ops/README.md) - operations overlay for Mia AI's TensorFold recipes on **two DGX Sparks**. Current native 1210 profile: TensorFold 1.3.0, **4 active streams, 9 total admitted requests, 548,000-token context**, FP8 shared paged KV, coordinated recovery, adaptive CPU/GPU/PCIe clock profiles and a CLIProxyAPI disconnect/admission verifier. The earlier Python recipe profile remains documented for reference.

This is a host-side deployment package, not a native CPA plugin. Inference, queued-client cancellation, and engine admission support come from the upstream Mia recipe. The documented memory profile is deployment-specific; follow the adaptation guide before using it with another recipe or model.

The current native deployment is documented in the [native 1210 README](./mia-recipe-ops/native-1210/README.md). Shared operations, recovery and clock guidance live in the [Mia operations README](./mia-recipe-ops/README.md). The deployable dynamic controller and resume notes are in the [power governor bundle](./mia-recipe-ops/power-governor/README.md) and [operator handoff](./mia-recipe-ops/power-governor/OPERATOR-HANDOFF.md). The [1104 migration guide](./mia-recipe-ops/migration-1104.md) preserves the earlier 1.1.9 configuration comparison and rollback record. Deployment identities and private runtime paths are parameterized so they are not published.
