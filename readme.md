# CLIProxyAPI Plugins

Plugins and deployment tools for [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI). Each package lives in its own directory with its configuration, setup instructions, and compatibility notes.

## Plugins

- [cpa-model-fallback-router](./cpa-model-fallback-router/README.md) — retries matching model requests through CPA with ordered fallback models, cooldowns, streaming-aware retry handling, and an optional execution transform for tool-using agent requests.
- [key-model-access-local](./key-model-access-local/README.md) — enforces per-key model allow and deny policies through CPA's request interceptor and provides a management API and settings UI.

See each plugin's README for installation, configuration, compatibility notes, and troubleshooting.

## Mia AI recipe deployment tools

- [mia-recipe-ops](./mia-recipe-ops/README.md) — operations overlay for Mia AI's TensorFold recipes on **two DGX Sparks**. Current Python profile: **3 active streams, 6 waiting requests, 548,000-token context**, serial prefill and SSD checkpoint spill. Includes memory-first cache behavior, measured pool capacity, validation limits, coordinated recovery and diagnostics, archived native notes, a systemd service renderer and a CLIProxyAPI disconnect/admission verifier.

This is a host-side deployment package, not a native CPA plugin. Inference, queued-client cancellation, and engine admission support come from the upstream Mia recipe. The documented memory profile is deployment-specific; follow the adaptation guide before using it with another recipe or model.

The restored deployment is documented in the [Mia operations README](./mia-recipe-ops/README.md). Native recipe measurements and limitations are preserved separately in the [native 1104 README](./mia-recipe-ops/native-1104/README.md). The detailed [1104 migration guide](./mia-recipe-ops/migration-1104.md) records configuration translations and rollback.
