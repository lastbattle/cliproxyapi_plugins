import importlib.util
from pathlib import Path
import unittest


spec = importlib.util.spec_from_file_location("mia_watchdog", Path(__file__).with_name("watchdog.py"))
watchdog = importlib.util.module_from_spec(spec)
spec.loader.exec_module(watchdog)


class NativeProgressTests(unittest.TestCase):
    def test_native_130_unknown_prefill_gets_long_allowance(self):
        metrics = "tensorfold:requests_running 1\ntensorfold:generation_tokens_running 0\ntensorfold:kv_cache_usage_ratio 0.2\n"
        health = watchdog.normalize_health(
            {"status": "ok"}, metrics,
            {"running": 1, "generation_tokens_running": 0, "prefill_tokens_per_second": 0.0},
        )
        progress = watchdog.Progress()
        progress.observe(health, metrics, 0)
        reason, _ = progress.observe(health, metrics, 300)
        self.assertIsNone(reason, "a 5-minute prefill must not trigger the decode timeout")
        reason, _ = progress.observe(health, metrics, 1801)
        self.assertIsNotNone(reason, "a stalled request must still trigger bounded recovery")

        decoding = watchdog.normalize_health(
            {"status": "ok"}, metrics,
            {"running": 1, "generation_tokens_running": 20, "prefill_tokens_per_second": 0.0},
        )
        progress = watchdog.Progress()
        progress.observe(decoding, metrics, 0)
        reason, _ = progress.observe(decoding, metrics, 300)
        self.assertIsNotNone(reason, "known decoding must retain its shorter stall timeout")


if __name__ == "__main__":
    unittest.main()
