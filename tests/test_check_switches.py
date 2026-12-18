"""The test-only switches of `gladiator match`: a fixed instance salt and parallel tool calls for an Anthropic
model. Both are off by default, so a race played without them is unchanged."""

import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import gladiator  # noqa: E402
from engine import runner  # noqa: E402
from engine import suite as suites  # noqa: E402
from providers.anthropic_api import AnthropicProvider  # noqa: E402
from providers.base import Settings  # noqa: E402

CHECK = ROOT / "suites" / "refund_queue_241_check.yaml"


def quiet(fn, *a, **kw):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **kw)


class FixedSalt(unittest.TestCase):
    def test_a_fixed_salt_is_used_and_kept_in_the_record(self):
        s = suites.load(CHECK)
        one, _ = quiet(runner.run_match, s, "scripted:silent", "scripted:invalid", 1.0, None, 2, salt=20261218)
        two, _ = quiet(runner.run_match, s, "scripted:silent", "scripted:invalid", 1.0, None, 2, salt=20261218)
        self.assertEqual(one["settings"]["instance_salt"], 20261218)
        self.assertEqual(two["settings"]["instance_salt"], 20261218)

    def test_the_default_is_still_a_fresh_salt(self):
        s = suites.load(CHECK)
        salts = {
            quiet(runner.run_match, s, "scripted:silent", "scripted:invalid", 1.0)[0]["settings"]["instance_salt"]
            for _ in range(3)
        }
        self.assertGreater(len(salts), 1)

    def test_a_salt_out_of_range_is_refused_before_anything_runs(self):
        with self.assertRaises(ValueError):
            quiet(runner.run_match, suites.load(CHECK), "scripted:silent", "scripted:invalid", 1.0, salt=-1)

    def test_the_seed_is_the_one_other_harnesses_compute(self):
        node = runner.get_node(suites.load(CHECK), "refund-queue")
        import hashlib

        expected = int(hashlib.sha256(b"20261218:refund-queue:1").hexdigest()[:12], 16)
        self.assertEqual(runner.instance_for(20261218, node, 1, suites.load(CHECK), {})["seed"], expected)


class ParallelTools(unittest.TestCase):
    def test_only_anthropic_contestants_take_it(self):
        with self.assertRaises(SystemExit):
            gladiator.parallel_tools_extra(suites.load(CHECK), "openai:gpt-6-luna")

    def test_it_lifts_the_block_and_nothing_else(self):
        extra = gladiator.parallel_tools_extra(suites.load(CHECK), "anthropic:claude-haiku-5-5")
        p = AnthropicProvider.__new__(AnthropicProvider)
        off = p.request_params(Settings(max_output_tokens=4096, effort="low", extra=extra))
        on = p.request_params(Settings(max_output_tokens=4096, effort="low"))
        self.assertEqual(on["tool_choice"], {"type": "auto", "disable_parallel_tool_use": True})
        self.assertEqual(off["tool_choice"], {"type": "auto", "disable_parallel_tool_use": False})
        self.assertEqual(
            {k: v for k, v in off.items() if k != "tool_choice"}, {k: v for k, v in on.items() if k != "tool_choice"}
        )

    def test_the_cli_flags_reach_the_match_only_when_given(self):
        seen = []

        class Stop(Exception):
            pass

        def fake(*a, **kw):
            seen.append((a, kw))
            raise Stop

        base = ["match", "--suite", str(CHECK), "--a", "anthropic:claude-haiku-5-5", "--b", "scripted:silent"]
        with mock.patch.object(gladiator.runner, "run_match", fake), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(Stop):
                gladiator.main([*base, "--max-usd", "1"])
            with self.assertRaises(Stop):
                gladiator.main([*base, "--max-usd", "1", "--salt", "20261218", "--a-parallel-tools"])
        (a0, kw0), (a1, kw1) = seen
        self.assertEqual(a0[6], {})  # no per-side settings: both race as today
        self.assertIsNone(kw0["salt"])
        self.assertEqual(kw1["salt"], 20261218)
        self.assertEqual(
            a1[6], {"A": {"provider_extra": {"tool_choice": {"type": "auto", "disable_parallel_tool_use": False}}}}
        )

    def test_the_flag_is_refused_for_a_contestant_that_is_not_anthropic(self):
        args = ["match", "--suite", str(CHECK), "--a", "scripted:silent", "--b", "scripted:silent", "--max-usd", "1"]
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(io.StringIO()):
            gladiator.main([*args, "--b-parallel-tools"])


if __name__ == "__main__":
    unittest.main()
