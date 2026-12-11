# Native 1210 recipe

Two DGX Sparks run release **1210** over ConnectX-7. [Mia AI Lab release 1210](https://github.com/MiaAI-Lab/GLM-5.3-Flash-1210-DGX-Spark/tree/9d8e256c53dc605ea061dbb14eb131857caf7544)

- `glm53-exl3.service` serves `GLM-5.3-Flash-EXL3` on port 8888 with the existing 4-bit Ablit checkpoint and DFlash2 drafter.
- Four concurrent chat requests completed in the rollout check. The 548,000-token context limit uses a shared KV cache sized for three full windows at startup.

Check the API from the head. The firewall limits port 8888 to loopback.

```bash
systemctl is-active glm53-exl3.service mia-power-governor.service
curl -fsS http://127.0.0.1:8888/health
```

## Clock controls

- The [dynamic Mia clock governor](dynamic-clock.md) adjusts CPU, GPU and PCIe ASPM settings from live TensorFold state.
- The [host clock-limit instructions](../clock-limits.md) cover the static caps.
