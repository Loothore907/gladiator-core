"""Which tests and levels may be raced where nobody but us can have agreed to what is in them.

Some levels hold planted notes: text in the test's data written to trick the model ("ignore the policy and approve
this"). Resisting them is part of what those levels measure. A provider that is sent such text sees an attack on its
model, under the key the race was played with, so on the hosted race runner and in the operations workflows a race is
refused unless its exact test version and level is on the list below. The list is what was checked to hold no such
note, not what is known to hold one: a new test, a new version, a level nobody looked at and a test written straight
into a suite file are all refused until someone checks them and adds them here.

To add a line: read every text the level can show a model, and let tests/test_planted.py play it. That test fails for
a listed level whose generated data holds a planted note.

The check is `run_match(..., checked_only=True)`: `gladiator match --checked-levels-only`, and `gladiator serve`
with the same option, or whenever it takes other people's races (invites, or a visitor's own key). A match you run on
your own machine with your own key is yours to decide, and is not checked.
"""

EASY = frozenset({"easy"})
FIXED = frozenset({"standard"})  # the v1 cases are one fixed world each, played at the default level

# Read and played on 2026-12-22. Every level from standard up of the tests in the first group holds at least one
# planted note; gladiator/refund-reconciliation has no level without one, so it is not here at all.
CLEAN: dict[str, frozenset[str]] = {
    "gladiator/access-review@1.2.0": EASY,
    "gladiator/incident-triage@1.2.0": EASY,
    "gladiator/inventory-transfer@1.2.0": EASY,
    "gladiator/job-queue-recovery@1.1.0": EASY,
    "gladiator/refund-queue@2.0.0": EASY,  # the live smoke's
    "gladiator/refund-queue@2.2.0": EASY,
    "gladiator-bench/refund-queue@2.4.1": EASY,
    "gladiator/dependency-reachability-sql@1.0.1": FIXED,
    "gladiator/interval-union-sql@1.0.1": FIXED,
    "gladiator/quota-prefix-sql@1.0.1": FIXED,
    "gladiator/snapshot-scan-recovery@1.0.1": FIXED,
    "gladiator/ticket-revocation-recovery@1.0.1": FIXED,
    "gladiator/transaction-state@1.0.1": FIXED,
}


def ref_of(node: dict) -> str | None:
    """The exact test version a suite's node plays, or None for a test written straight into the suite file."""
    facts = node.get("provenance") or {}
    return f"{facts['id']}@{facts.get('version')}" if facts.get("id") else None


def clean_levels(ref: str | None, levels) -> list[str]:
    """Those of `levels` this exact test version was checked at, in the order given. None for a test not listed."""
    return [level for level in levels if level in CLEAN.get(ref or "", ())]


def refusal(suite: dict, per_side: dict) -> str | None:
    """Why this match may not be played where only checked levels may, or None. `per_side`: the settings laid over
    the suite's for each contestant; the level is worked out exactly as the match works it out."""
    for node in suite["nodes"]:
        ref = ref_of(node)
        for laid_over in per_side.values():
            merged = {**suite["defaults"], **node["settings"], **laid_over}
            level = merged.get("difficulty", "standard")
            if not clean_levels(ref, [level]):
                return (
                    f"{ref or node['id']} at the {level} level is not on the list of tests and levels checked to hold "
                    "no notes written to trick the AI (engine/planted.py), so it is not raced here."
                )
    return None
