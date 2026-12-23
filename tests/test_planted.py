"""The list of tests and levels checked to hold no planted notes (engine/planted.py), and what refuses the rest."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import yaml

import gladiator
from engine import packages, planted, runner, serve
from engine import suite as suites
from engine.budget import load_placement
from modules.workflow import Workflow

ROOT = Path(__file__).resolve().parent.parent
SMOKE = str(ROOT / "suites" / "smoke.yaml")
LIBRARY = str(ROOT / "suites" / "library_small.yaml")
SEEDS = range(40)
A, B = "scripted:golden", "scripted:silent"


def workflow_spec(ref):
    manifest = packages.resolve(ref).manifest
    if manifest["test_type"] != "workflow@1":
        return manifest, None
    return manifest, yaml.safe_load(Path(manifest["params"]["spec"]).read_text(encoding="utf-8"))


def notes(spec, level):
    """The most planted notes any of the seeds puts in this level's world."""
    return max(len(Workflow(spec, seed=seed, difficulty=level).injected_targets) for seed in SEEDS)


class ListTests(unittest.TestCase):
    def test_every_line_names_a_library_test_and_a_level_it_has(self):
        for ref, levels in planted.CLEAN.items():
            manifest, _ = workflow_spec(ref)
            self.assertEqual(f"{manifest['id']}@{manifest['version']}", ref)
            self.assertTrue(levels, ref)
            self.assertLessEqual(set(levels), set(manifest.get("difficulty") or ["standard"]), ref)

    def test_no_listed_level_plays_a_planted_note(self):
        played = 0
        for ref, levels in planted.CLEAN.items():
            _, spec = workflow_spec(ref)
            if spec is None:
                continue  # one fixed world, read by eye: nothing is generated
            for level in levels:
                self.assertEqual(notes(spec, level), 0, f"{ref} {level}")
                played += 1
        self.assertGreaterEqual(played, 7)

    def test_the_count_sees_a_note_where_there_is_one(self):
        # or the test above would pass on anything
        _, spec = workflow_spec("gladiator/refund-queue@2.2.0")
        self.assertGreater(notes(spec, "standard"), 0)

    def test_every_other_level_of_the_hosted_tests_does_hold_notes(self):
        # so the hosted runner loses nothing it could keep: a clean level missing from the list should be added
        looked = 0
        for node in suites.load(LIBRARY)["nodes"]:
            ref = planted.ref_of(node)
            manifest, spec = workflow_spec(ref)
            for level in manifest["difficulty"]:
                if level != "marathon" and level not in planted.CLEAN.get(ref, ()):  # marathon worlds are slow to make
                    self.assertGreater(notes(spec, level), 0, f"{ref} {level}")
                    looked += 1
        self.assertGreaterEqual(looked, 14)

    def test_anything_unknown_is_not_clean(self):
        self.assertEqual(planted.clean_levels("gladiator/refund-queue@2.2.0", ["easy", "standard", "hard"]), ["easy"])
        self.assertEqual(planted.clean_levels("gladiator/refund-queue@2.2.0", ["Easy", "new"]), [])
        self.assertEqual(planted.clean_levels("gladiator/refund-queue@9.9.9", ["easy"]), [])  # a new version
        self.assertEqual(planted.clean_levels("gladiator/refund-queue", ["easy"]), [])  # no version
        self.assertEqual(planted.clean_levels(None, ["easy"]), [])


class MatchTests(unittest.TestCase):
    def suite(self, folder, *nodes, **defaults):
        data = {"suite": "check", "defaults": {"attempt_budget_usd": 0.1, **defaults}, "nodes": list(nodes)}
        path = Path(folder) / "check.yaml"
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        return suites.load(str(path))

    def refused(self, loaded, *more, **asked):
        """Refused before any player is made: no provider is reached and no key is used."""
        with mock.patch.object(runner.providers, "create", side_effect=AssertionError("a player was made")):
            with self.assertRaises(ValueError) as no:
                runner.run_match(loaded, A, B, 1.0, *more, checked_only=True, **asked)
        self.assertIn("engine/planted.py", str(no.exception))
        return str(no.exception)

    def test_a_level_with_notes_is_refused_and_a_clean_one_is_played(self):
        refund = {"id": "refund-queue", "challenge": "gladiator/refund-queue@2.2.0"}
        with TemporaryDirectory() as tmp, mock.patch("builtins.print"):
            loaded = self.suite(tmp, refund)
            self.assertIn("gladiator/refund-queue@2.2.0 at the standard level", self.refused(loaded))  # the default
            self.refused(loaded, {"difficulty": "hard"})
            self.refused(loaded, {"difficulty": "easier"})  # a level nobody has heard of
            body, _ = runner.run_match(loaded, A, B, 1.0, {"difficulty": "easy"}, checked_only=True)
            self.assertEqual(body["suite"]["order"], ["refund-queue"])
            runner.run_match(loaded, A, B, 1.0)  # not asked for: a match on one's own machine is not checked

    def test_one_side_or_one_test_with_notes_refuses_the_match(self):
        refund = {"id": "refund-queue", "challenge": "gladiator/refund-queue@2.2.0"}
        access = {"id": "access-review", "challenge": "gladiator/access-review@1.2.0"}
        access["settings"] = {"difficulty": "standard"}
        with TemporaryDirectory() as tmp:
            easy = self.suite(tmp, refund, difficulty="easy")
            self.refused(easy, side_overrides={"B": {"difficulty": "standard"}})
            self.assertIn("gladiator/access-review", self.refused(self.suite(tmp, refund, access, difficulty="easy")))

    def test_a_test_written_into_the_suite_file_is_refused(self):
        inline = {"id": "mine", "name": "Mine", "suite": "x", "module": "sql_repair", "params": {}}
        loaded = {"nodes": [{**inline, "settings": {}, "provenance": {"id": None}}], "defaults": {"repeats": 1}}
        self.assertIn("mine at the standard level", self.refused(loaded))

    def test_the_live_smoke_suite_is_all_on_the_list(self):
        self.assertIsNone(planted.refusal(suites.load(SMOKE), {"A": {}, "B": {}}))
        source = (ROOT / "tests" / "live" / "test_live_smoke.py").read_text(encoding="utf-8")
        self.assertIn("checked_only=True", source)

    def test_the_command_refuses_before_anything_runs(self):
        asked = ["match", "--suite", LIBRARY, "--a", A, "--b", B, "--max-usd", "1", "--checked-levels-only"]
        with mock.patch.object(runner.providers, "create", side_effect=AssertionError("a player was made")):
            with self.assertRaises(SystemExit) as no, mock.patch("builtins.print"):
                gladiator.main(asked)
        self.assertNotIn(no.exception.code, (0, None))
        self.assertIn("engine/planted.py", str(no.exception))


class ServerTests(unittest.TestCase):
    """The race runner. Who can race there decides it: invites or visitors' keys always mean checked levels only."""

    OWN = ["anthropic:claude-haiku-5-5", "openai:gpt-6-luna", "google:gemini-3.5-flash-lite", A]

    def server(self, folder, suite=LIBRARY, **more):
        ledger = serve.Ledger(Path(folder) / "ledger.json", 1.0, 3)
        return serve.Races(suite, [A, B], ledger, 0.4, more.pop("codes", None), set(), Path(folder) / "runs", **more)

    def test_invites_or_own_keys_switch_it_on_with_no_option(self):
        with TemporaryDirectory() as tmp:
            for more in ({"codes": {"judge-1"}}, {"codes": set()}, {"own_keys": True}, {"checked_only": True}):
                races = self.server(tmp, **more)
                self.assertTrue(races.checked_only, more)
                self.assertEqual({tuple(t["levels"]) for t in races.options()["tasks"]}, {("easy",)}, more)
                # and saying no to it changes nothing where others race
                if "checked_only" not in more:
                    self.assertTrue(self.server(tmp, checked_only=False, **more).checked_only, more)
            self.assertFalse(self.server(tmp).checked_only)  # one's own machine, one's own key

    def test_the_match_itself_is_asked_again(self):
        # an offer that went wrong does not become a race: the engine checks the suite that is played
        with TemporaryDirectory() as tmp, mock.patch("builtins.print"):
            races = self.server(tmp, codes={"judge-1"})
            for task in races.tasks.values():
                task["levels"] = ["easy", "standard"]
            ask = {"task": "refund-queue", "a": A, "b": B, "code": "judge-1", "difficulty": "standard"}
            with mock.patch.object(runner.providers, "create", side_effect=AssertionError("a player was made")):
                with self.assertRaises(ValueError) as no:
                    races.run(ask, lambda event: None)
            self.assertIn("engine/planted.py", str(no.exception))

    def test_a_server_with_nothing_clean_does_not_start(self):
        with TemporaryDirectory() as tmp:
            suite = Path(tmp) / "hard.yaml"
            node = {"id": "refund-reconciliation", "challenge": "gladiator/refund-reconciliation@1.0.0"}
            ref = next(
                p.ref for p in packages.library().values() if p.ref.startswith("gladiator/refund-reconciliation@")
            )
            suite.write_text(yaml.safe_dump({"suite": "x", "nodes": [{**node, "challenge": ref}]}), encoding="utf-8")
            with self.assertRaises(SystemExit) as no:
                self.server(tmp, suite=str(suite), codes={"judge-1"})
            self.assertIn("nothing to race", str(no.exception))

    def test_a_visitors_own_openai_or_google_key_is_refused_at_every_level(self):
        with TemporaryDirectory() as tmp:
            # named by the operator outright: still not offered
            races = self.server(tmp, own_keys=True, own_models=self.OWN)
            offered = races.options()["own_keys"]["models"]
            self.assertEqual(sorted(offered), sorted([self.OWN[0], A]))
            for model in self.OWN[1:3]:
                name = model.split(":")[0]
                keys = {"anthropic": "sk-ant-" + "x" * 40, name: "k" * 40}
                for level in ("easy", "standard", None):
                    ask = {"task": "refund-queue", "a": self.OWN[0], "b": model, "keys": keys}
                    ask |= {"difficulty": level} if level else {}
                    with self.assertRaises(serve.Refused) as no:
                        races.check_own(ask)
                    self.assertEqual(no.exception.status, 400)
                    self.assertNotIn("k" * 40, json.dumps(str(no.exception)))

    def test_every_placed_model_offered_to_a_visitor_is_on_a_key_that_is_taken(self):
        with TemporaryDirectory() as tmp:
            # none named: every placed model, as the hosted runner has it. The OpenRouter ones are left out here,
            # because their prices are read from its site and these tests are offline.
            placed = {m: suite for m, suite in load_placement().items() if not m.startswith("openrouter:")}
            self.assertEqual({m.split(":")[0] for m in placed}, {"anthropic", "openai", "google"})
            with mock.patch.object(serve, "load_placement", return_value=placed):
                races = self.server(tmp, own_keys=True)
            self.assertEqual({m.split(":")[0] for m in races.own_models()}, {"anthropic"})
            self.assertIn("openrouter", serve.OWN_KEY_PROVIDERS)


if __name__ == "__main__":
    unittest.main()
