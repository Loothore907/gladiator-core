"""A race runner: start one match over HTTP and watch it happen.

`gladiator serve` answers these requests:

  GET  /options   what a race can be made of: the tasks, the models whose provider can still pay for a race,
                  each provider's budget and what is left of it, difficulty levels and scoring profiles
  GET  /health    whether a race is running, and how much of each spending limit is left
  GET  /races     the live races this server has run, newest last: for each its sealed record's id and seal,
                  the task, the two models, who won, who passed and what each cost. Public facts only
  GET  /records/<run_id>            the sealed public record of one filed race or batch, exactly as filed
  GET  /records/<run_id>/operator   its private half, the answer key of its generated worlds, so anyone can
                  re-grade a finished race (owner, 2026-11-27). Only for a record whose every test generates a
                  fresh world for each attempt (the answers are spent the moment the race ends; a fixed
                  test's answers never leave), and only when it matches the fingerprint in the sealed record
  POST /signin    {"invite"} (or {"token"} to renew): a session token and what it has left: `races_left`, and
                  for an invite with a budget of its own `budget_usd` and `left_usd` (`races_left` is then how
                  many single races that still covers) and, if it ends on a day, `until_unix`. An invite is
                  typed or followed once; after that the session is all a browser needs
  POST /race      {"task", "a", "b", "difficulty", "profile", "token"}: plays one fresh scenario of that task between
                  the two models and streams what happens (text/event-stream: the runner's events, one per message),
                  ending with a `record` message that carries the sealed record and, under the same rule as
                  /records/<run_id>/operator (fresh worlds only), its private half. Where the server takes
                  races a visitor pays for (`--own-keys`), the request may carry "keys" ({provider: API key})
                  in place of a sign-in: the race is played with those keys and no other, and no key is ever
                  stored, logged or sent back.

  Every POST is JSON (Content-Type application/json, or it is refused 415). One that names the page it came from
  (Origin) is served only for a page this runner allows (--origin) or one of its own (--public-url): a browser
  sends a plain form POST from any page without asking first, and a JSON one only after the runner has said yes.

It also serves the page where a person builds a test of their own (GET /build), and the conversation behind it
(docs/PRODUCT.md, section 4a; engine/session.py). Each request carries everything it needs, so the server keeps no
conversation:

  GET  /fork/tests      the tests that declare open choices
  POST /fork/status     {"token"}: what this visitor may do here (have a model read, create)
  POST /fork/describe   {"description", "token"}: the closest tests, the one proposed, and its questions
  POST /fork/choose     {"ref"}: the questions of a test the visitor picked instead
  POST /fork/review     {"ref", "values"}: every value checked, and the rules a model will be told with them
  POST /fork/create     {"ref", "values", "name", "owner", "token"}: starts the checks; answers with a job id
  GET  /fork/job?id=    how far the checks are, then what they found
  GET  /fork/download?id=   the created test as a zip (sealed package, validation record, suite)

Started with a `Spaces` (engine/hosted.py; `gladiator serve --assistants`) it also hands /mcp, /api and
/space/download to it: the same test builder for AI assistants and programs, each key with a private space.

A description is the only free text, and it never reaches the engine: it is matched by its words and, for a
signed-in visitor on a server with a reader, read by one model whose answers come back inside a schema built from
the declared choices. A created test is the visitor's to take away: it is built in a temporary folder, handed over
as a download and not kept.

A race is a suite built from safe choices, never new content: the task comes from a base suite's locked
challenges, and every value in the request must be one this server offers (PRODUCT.md: "configurable, not
editable"). Free text never reaches the engine.

Money is guarded three times: every race has a hard cap (`--max-usd` semantics of a normal match), a race may only
start if that cap still fits in what is left of the server's limits (a total, a budget per provider, or both),
and only one race on this server's money runs at a time. Races a visitor pays for with their own key spend none
of it and have a lane of their own: a few at once, one per address, and a short line when every place is taken
(`--own-keys-parallel`). Every reservation is written to the ledger file while it is open, so one that
is still open at start-up (the process stopped under a race) is counted in full: a stop never hands money back
to a limit. With no invites set the server only listens on this machine: a page served from this machine may
call it, and a request sent by a page from anywhere else starts nothing.
"""

import base64
import datetime
import hashlib
import hmac
import html
import ipaddress
import json
import math
import os
import queue
import re
import secrets
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

import providers
from engine import blueprint, packages, record, runner, session
from engine import suite as suites
from engine.budget import load_placement, price_for
from engine.validate import plain_problems, plain_summary
from providers.base import KeyRefused, PriceUnavailable, hide_key
from scorers import components
from scorers.efficiency import PROFILES

SESSION_DAYS = 30  # how long a sign-in lasts
PAGES = Path(__file__).resolve().parent / "pages"  # the build page's files, the front page, and their fonts
JOB_MINUTES = 20  # how long a created test waits to be downloaded
MAX_JOBS = 20
MAX_DESCRIPTION = 1200


def who_of(code: str) -> str:
    """The id a sign-in is recorded under: never the code itself (the ledger is a file on a disk)."""
    return hashlib.sha256(("gladiator-invite\n" + code).encode()).hexdigest()[:16]


def fingerprint(code: str) -> str:
    """Five characters that tell two invites apart in a log and say nothing about either."""
    return hashlib.sha256(code.encode()).hexdigest()[:5]


def read_invites(raw: str) -> dict[str, dict]:
    """The invites of GLADIATOR_RACE_CODES, comma-separated, each with the terms it carries after colons:

      invite                                  the server's own number of races (--runs-per-code)
      invite:40                               its own number of races
      invite:usd=40                           its own budget in dollars instead of a number of races: everything
                                              started with it (races, batches, readings) may spend that much
      invite:usd=40:from=2026-12-10:until=2026-12-17
                                              and it works only from the first of those days through the last
                                              (whole days, UTC)

    Returns {invite: {"races", "usd", "from", "until"}}: None where a term is not set; `from` and `until` as
    seconds, `until` being the first moment after its day. A mistake stops the start and names the entry by its
    place, never by a character of the invite."""
    out: dict[str, dict] = {}
    for place, entry in enumerate((e.strip() for e in raw.split(",")), 1):
        if not entry:
            continue
        code, *parts = entry.split(":")
        if not code:
            raise SystemExit(f"GLADIATOR_RACE_CODES: entry {place} has terms and no invite before them.")
        terms: dict = {"races": None, "usd": None, "from": None, "until": None}
        for part in parts:
            name, _, value = part.partition("=")
            try:
                if part.isdigit():
                    terms["races"] = int(part)
                elif name == "usd":
                    terms["usd"] = float(value)
                    if not 0 < terms["usd"] < 100000:
                        raise ValueError
                elif name in ("from", "until"):
                    day = datetime.date.fromisoformat(value) + datetime.timedelta(days=name == "until")
                    terms[name] = int(datetime.datetime(day.year, day.month, day.day, tzinfo=datetime.UTC).timestamp())
                else:
                    raise ValueError
            except ValueError:
                shown = name if name in ("usd", "from", "until") else "a term"
                raise SystemExit(
                    f"GLADIATOR_RACE_CODES: entry {place} carries {shown} this runner cannot read. After an invite "
                    "come a number of races, usd=AMOUNT, from=YYYY-MM-DD and until=YYYY-MM-DD, each after a colon."
                ) from None
        if terms["from"] is not None and terms["until"] is not None and terms["from"] >= terms["until"]:
            raise SystemExit(f"GLADIATOR_RACE_CODES: entry {place} ends before it starts.")
        out[code] = terms
    return out


def day_of(moment: int, last: bool = False) -> str:
    """A term's day as a person reads it ("10 December 2026"); `last`: the day an `until` ends with."""
    day = datetime.datetime.fromtimestamp(moment - (1 if last else 0), datetime.UTC)
    return f"{day.day} {day:%B %Y}"


def summary(sealed: dict) -> dict:
    """The public facts of one live race, from its sealed record: what a viewer may know, nothing private."""
    body = sealed["body"]
    sides = {side: body["contestants"][side] for side in ("A", "B")}
    first = {side: (c["results"] or [{}])[0] for side, c in sides.items()}
    winner = (body.get("verdict") or {}).get("winner")
    return {
        "run_id": body["run_id"],
        "seal": sealed["sha256"],
        "task": (body["suite"].get("order") or [None])[0],
        "a": sides["A"]["id"],
        "b": sides["B"]["id"],
        "winner": sides[winner]["id"] if winner in sides else None,
        "a_passed": bool(first["A"].get("passed")),
        "b_passed": bool(first["B"].get("passed")),
        "a_cost_usd": float(first["A"].get("cost_usd") or 0),
        "b_cost_usd": float(first["B"].get("cost_usd") or 0),
        # what the grader found for each side (counts, and which items it decided wrongly), how each attempt
        # ended, and how long it took: enough for a page to write the match up without the full record
        "a_details": first["A"].get("grade_details") or {},
        "b_details": first["B"].get("grade_details") or {},
        "a_termination": first["A"].get("termination"),
        "b_termination": first["B"].get("termination"),
        "a_seconds": float(first["A"].get("wall_s") or 0),
        "b_seconds": float(first["B"].get("wall_s") or 0),
        "difficulty": (body.get("settings") or {}).get("defaults", {}).get("difficulty"),
    }


def batch_summary(sealed: dict) -> dict:
    """The public facts of one live batch (one test played many times), from its sealed record: how often each
    side passed, which faults showed and how often, who won each scenario, and what it cost."""
    from scorers.confidence import sign_test
    from scorers.outcome import pair_outcome

    body = sealed["body"]
    sides = {side: body["contestants"][side] for side in ("A", "B")}
    profile = (body["suite"].get("success") or {}).get("profile", "balanced")
    out = {
        "run_id": body["run_id"],
        "seal": sealed["sha256"],
        "task": (body["suite"].get("order") or [None])[0],
        "a": sides["A"]["id"],
        "b": sides["B"]["id"],
        "same_model": sides["A"]["id"] == sides["B"]["id"],
        "runs": int((body.get("settings") or {}).get("repeats") or len(sides["A"]["results"])),
        "difficulty": (body.get("settings") or {}).get("defaults", {}).get("difficulty"),
        "profile": profile,
        "spent_usd": float((body.get("budget") or {}).get("spent_usd") or 0),
    }
    for side, key in (("A", "a"), ("B", "b")):
        played = [r for r in sides[side]["results"] if r.get("termination") not in components.NOT_COMPARABLE]
        faults: dict[str, int] = {}
        endings: dict[str, int] = {}
        for r in played:
            for name, value in (r.get("grade_details") or {}).items():
                if (
                    isinstance(value, int)
                    and not isinstance(value, bool)
                    and value
                    and name not in ("items", "correct")
                ):
                    faults[name] = faults.get(name, 0) + 1  # attempts the fault showed in, not how many times
            if not r.get("passed"):
                endings[r.get("termination")] = endings.get(r.get("termination"), 0) + 1
        out[f"{key}_attempts"] = len(played)
        out[f"{key}_passed"] = sum(1 for r in played if r.get("passed"))
        out[f"{key}_not_run"] = len(sides[side]["results"]) - len(played)
        out[f"{key}_cost_usd"] = round(sum(float(r.get("cost_usd") or 0) for r in played), 6)
        out[f"{key}_seconds"] = (
            round(sum(float(r.get("wall_s") or 0) for r in played) / len(played), 1) if played else 0.0
        )
        out[f"{key}_faults"] = faults
        out[f"{key}_endings"] = endings
    # scenario by scenario: the same world for both sides, judged by the engine's own victory rule
    scenarios = []
    for ra, rb in zip(sides["A"]["results"], sides["B"]["results"], strict=True):
        bad = [r for r in (ra, rb) if r.get("termination") in components.NOT_COMPARABLE]
        won = None if bad else pair_outcome(ra, rb, profile)["winner"]
        scenarios.append(
            {
                "a_passed": None if bad else bool(ra.get("passed")),
                "b_passed": None if bad else bool(rb.get("passed")),
                "winner": won,
            }
        )
    judged = [x for x in scenarios if x["winner"]]
    out["scenarios"] = scenarios
    out["pairs"] = len(judged)
    out["a_wins"] = sum(1 for x in judged if x["winner"] == "A")
    out["b_wins"] = sum(1 for x in judged if x["winner"] == "B")
    out["ties"] = sum(1 for x in judged if x["winner"] == "tie")
    out["same_result"] = sum(1 for x in judged if x["a_passed"] == x["b_passed"])  # both passed, or both did not
    out["p_value"] = sign_test(out["a_wins"], out["b_wins"])
    out["early_stop"] = body.get("early_stop")  # why the batch ended before its last scenario, if it did
    return out


def fresh_worlds_only(sealed: dict) -> bool:
    """Whether every test in a record generates a fresh world for each attempt, so its answers are spent the
    moment the race ends. Only then may the answer key leave this server; a fixed test's never does."""
    kinds = {
        (result.get("challenge") or {}).get("instances")
        for side in ((sealed.get("body") or {}).get("contestants") or {}).values()
        for result in side.get("results") or []
    }
    return kinds == {"generator"}


def is_batch(sealed: dict) -> bool:
    return int((sealed["body"].get("settings") or {}).get("repeats") or 1) > 1


RUN_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{6}")  # the only shape a run id has: nothing else reaches the disk
# A key someone gives for one race: one unbroken run of the characters keys are made of, of a believable length.
OWN_KEY = re.compile(r"[A-Za-z0-9_\-.:=+/]{8,400}")
# A page served from this machine: http://localhost:8000, http://127.0.0.1:8790 and the like.
LOCAL_PAGE = re.compile(r"http://(localhost|127\.0\.0\.1|\[::1\])(:\d{1,5})?")
LIVE_LEVELS = ("easy", "standard")  # harder levels take too long and cost too much to watch live
LEVEL_ORDER = ("easy", "standard", "hard", "expert", "marathon")  # easiest first


def live_levels(offered) -> list[str]:
    """The levels a live race may be played at: easy and standard where the test offers them; for a test that
    offers neither (one made only for hard play), its own easiest level, so every test of the library can be
    raced. The cap of a race still stops it, whatever the level."""
    levels = [lv for lv in LIVE_LEVELS if lv in offered]
    if levels:
        return levels
    known = [lv for lv in LEVEL_ORDER if lv in offered]
    return known[:1] or ["standard"]


def default_level(levels) -> str:
    """The level a race asks for when its request names none: standard where the test offers it."""
    return "standard" if "standard" in levels else levels[0]


OWN_LINE = 10  # races with a visitor's own key that may wait for a place at once
OWN_WAIT_S = 15 * 60  # how long one waits for a place before it is refused
# Races one provider key may start in an hour, from any address. Six is one about every ten minutes: more than a
# person racing by hand starts (one at a time per visitor, each race several minutes), and half of what one
# address may start. One key sent from many addresses can then no longer fill the hour all visitors share (120)
# alone; someone holding enough keys that providers accept still can.
OWN_PER_KEY = 6
HEARTBEAT_S = 10  # hosts cut a stream that stays silent; a comment line keeps it open
JSON_TYPE = re.compile(r"application/json\s*(;.*)?", re.IGNORECASE)  # a parameter such as charset is fine
MAX_BODY = 8192  # a description of 1,200 characters, in any alphabet, with the rest of the request
REQUEST_TIMEOUT_S = 30  # a connection that sends or takes nothing for this long is closed
PRICE_RETRY_S = 120  # how often a price that could not be read at start-up is asked for again


class Refused(Exception):
    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status, self.reason = status, reason


class Ledger:
    """How much the server has spent, in all and per provider, kept in a file so a restart cannot reset a limit.

    `by_provider` gives each provider its own budget ({"openrouter": 30.0, ...}); a race reserves its whole cap
    against the provider of each of its two models, so neither budget can be pushed over. `total_usd` is the limit
    on everything together (None: the provider budgets are the only limits). `limits` gives one sign-in its own
    number of races; the others get `runs_per_code`. `code_usd` gives one sign-in a budget of its own in dollars
    instead: everything started with it is held against that budget like against a provider's, and no number of
    races applies unless it has one too. Sign-ins are recorded by an id, never by the code itself.
    """

    def __init__(
        self,
        path: Path,
        total_usd: float | None,
        runs_per_code: int,
        by_provider: dict[str, float] | None = None,
        limits: dict[str, int] | None = None,
        code_usd: dict[str, float] | None = None,
    ):
        self.path, self.total_usd, self.runs_per_code = Path(path), total_usd, runs_per_code
        self.by_provider, self.limits = dict(by_provider or {}), dict(limits or {})
        self.code_usd = dict(code_usd or {})
        if total_usd is None and not self.by_provider:
            raise SystemExit("The runner needs a spending limit: a total, a budget per provider, or both.")
        self.lock = threading.Lock()
        self.state = {"spent_usd": 0.0, "held_usd": 0.0, "races": 0, "by_code": {}, "providers": {}, "open": []}
        # What was counted at start-up for work that was in flight when the process last stopped: (holds, dollars).
        self.recovered = (0, 0.0)
        if self.path.exists():
            try:
                self.state.update(json.loads(self.path.read_text(encoding="utf-8")))
            except ValueError as e:
                raise SystemExit(
                    f"The spending ledger at {self.path} cannot be read ({e}). The runner will not guess what was "
                    "spent: restore the file, or remove it to start every limit afresh."
                ) from None
            self._count_what_was_in_flight()
        try:
            self._save()  # a limit that cannot be written down is not a limit: fail now, not after the first race
        except OSError as e:
            raise SystemExit(
                f"Cannot write the spending ledger at {self.path}: {e}. "
                "The runner will not start without a place to record what it spends."
            ) from None

    def _save(self):
        """Written beside the file and moved into place, so a stop in the middle of a write leaves the last whole
        ledger where it was: a half-written one would keep the runner from starting."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        scratch = self.path.with_name(self.path.name + ".tmp")
        with open(scratch, "w", encoding="utf-8") as out:
            out.write(json.dumps(self.state, indent=1))
            out.flush()
            os.fsync(out.fileno())
        os.replace(scratch, self.path)

    def _provider(self, name: str) -> dict:
        return self.state["providers"].setdefault(name, {"spent_usd": 0.0, "held_usd": 0.0})

    def _code(self, who: str) -> dict:
        return self.state.setdefault("codes", {}).setdefault(who, {"spent_usd": 0.0, "held_usd": 0.0})

    # ---- holds: every reservation is written down while it is open, so a stop cannot make one vanish ---------
    def _open(self, kind: str, cap: float, who: str | None, providers) -> dict:
        entry = {"kind": kind, "cap": cap, "who": who, "providers": sorted(set(providers))}
        self.state["held_usd"] += cap
        for name in entry["providers"]:
            self._provider(name)["held_usd"] += cap
        if who:
            self._code(who)["held_usd"] += cap
        self.state.setdefault("open", []).append(entry)
        return entry

    def _close(self, kind: str, cap: float, providers) -> dict:
        """Take the open hold this settlement is for off the list (two holds alike in every respect are the same
        to the ledger). A settlement with no hold on the list is still counted."""
        names = sorted(set(providers))
        holds = self.state.setdefault("open", [])
        for i, entry in enumerate(holds):
            if entry["kind"] == kind and entry["providers"] == names and abs(entry["cap"] - cap) < 1e-9:
                return holds.pop(i)
        return {"kind": kind, "cap": cap, "who": None, "providers": names}

    def _count(self, entry: dict, spent: float, spent_by: dict[str, float] | None):
        """Release one hold and count what it cost. `spent_by`: the cost per provider; without it (the work died
        and nobody knows) the amount is split evenly over the hold's providers."""
        cap, names = entry["cap"], entry["providers"]
        self.state["held_usd"] = max(0.0, self.state["held_usd"] - cap)
        self.state["spent_usd"] = round(self.state["spent_usd"] + spent, 6)
        for name in names:
            provider = self._provider(name)
            provider["held_usd"] = max(0.0, provider["held_usd"] - cap)
            share = spent / len(names) if spent_by is None else spent_by.get(name, 0.0)
            provider["spent_usd"] = round(provider["spent_usd"] + share, 6)
        if entry.get("who"):  # what each sign-in has spent, whether or not it has a budget of its own
            code = self._code(entry["who"])
            code["held_usd"] = max(0.0, code["held_usd"] - cap)
            code["spent_usd"] = round(code["spent_usd"] + spent, 6)
        if entry["kind"] == "race":
            self.state["races"] += 1
        else:
            self.state["read_usd"] = round(self.state.get("read_usd", 0.0) + spent, 6)

    def _count_what_was_in_flight(self):
        """A hold still open at start-up belongs to a race or a reading that was running when the process stopped
        (a deploy, a crash, the host stopping the machine). Nobody knows what it cost, so it is counted in full,
        exactly as a match that dies while the server lives is: a stop must never hand money back to a limit."""
        holds, self.state["open"] = list(self.state.get("open") or []), []
        counted = 0.0
        for entry in holds:
            self._count(entry, entry["cap"], None)
            counted += entry["cap"]
        # A ledger written before holds were listed one by one: whatever it still holds is counted the same way.
        unlisted = self.state["held_usd"]
        if unlisted > 1e-9:
            self.state["spent_usd"] = round(self.state["spent_usd"] + unlisted, 6)
            counted += unlisted
        self.state["held_usd"] = 0.0
        for kept in (*self.state["providers"].values(), *(self.state.get("codes") or {}).values()):
            if kept.get("held_usd", 0.0) > 1e-9:
                kept["spent_usd"] = round(kept.get("spent_usd", 0.0) + kept["held_usd"], 6)
            kept["held_usd"] = 0.0
        self.recovered = (len(holds) + (1 if unlisted > 1e-9 else 0), round(counted, 6))

    def left(self) -> float:
        """What is left of the limit on everything together (the sum of the provider budgets if there is no total)."""
        if self.total_usd is None:
            return round(sum(self.left_for(p) for p in self.by_provider), 6)
        return round(self.total_usd - self.state["spent_usd"] - self.state["held_usd"], 6)

    def left_for(self, provider: str) -> float | None:
        """What is left of one provider's budget; None when that provider has no budget of its own."""
        if provider not in self.by_provider:
            return None if self.total_usd is not None else 0.0  # budgets only: a provider without one has nothing
        entry = self.state["providers"].get(provider) or {}
        return round(self.by_provider[provider] - entry.get("spent_usd", 0.0) - entry.get("held_usd", 0.0), 6)

    def left_for_code(self, who: str) -> float | None:
        """What is left of one sign-in's own budget; None when it has none (it has a number of races instead)."""
        if who not in self.code_usd:
            return None
        used = (self.state.get("codes") or {}).get(who) or {}
        return round(self.code_usd[who] - used.get("spent_usd", 0.0) - used.get("held_usd", 0.0), 6)

    def races_left(self, who: str) -> int | None:
        """How many more races this sign-in may start by its number of races; None when no number applies (it
        has a budget of its own and no number beside it)."""
        if who in self.code_usd and who not in self.limits:
            return None
        return max(0, self.limits.get(who, self.runs_per_code) - self.state["by_code"].get(who, 0))

    def _fits_code(self, cap: float, who: str | None):
        left = self.left_for_code(who) if who else None
        if left is not None and cap > left + 1e-9:
            raise Refused(
                402,
                f"This invitation's budget cannot cover that: ${max(0.0, left):.2f} is left of "
                f"${self.code_usd[who]:.2f}, and ${cap:.2f} must be set aside before it starts.",
            )

    def hold(self, cap: float, who: str, providers: tuple[str, ...] = ()):
        """Reserve a race's whole cap before it starts: it can never push a limit over."""
        with self.lock:
            if self.races_left(who) == 0:
                raise Refused(429, f"This sign-in has used its {self.limits.get(who, self.runs_per_code)} live races.")
            self._fits_code(cap, who)
            if self.total_usd is not None and cap > self.left() + 1e-9:
                raise Refused(402, "The live demo's spending limit has been reached. Recorded races still play.")
            for name in sorted(set(providers)):
                left = self.left_for(name)
                if left is not None and cap > left + 1e-9:
                    raise Refused(
                        402, f"The live budget for {name} models is used up. Choose models from another provider."
                    )
            self._open("race", cap, who, providers)
            self.state["by_code"][who] = self.state["by_code"].get(who, 0) + 1
            self._save()

    def settle(
        self, cap: float, spent: float, providers: tuple[str, ...] = (), spent_by: dict[str, float] | None = None
    ):
        """Release the hold and count what the race cost. `spent_by`: the cost per provider; without it (the match
        died and nobody knows) the whole amount is split evenly over the race's providers."""
        with self.lock:
            self._count(self._close("race", cap, providers), spent, spent_by)
            self._save()

    def uses_left(self, kind: str, who: str, limit: int) -> int:
        return max(0, limit - (self.state.get(kind) or {}).get(who, 0))

    def use(self, kind: str, who: str, limit: int):
        """Count one use of something each sign-in may do a limited number of times ("reads", "creates")."""
        with self.lock:
            used = self.state.setdefault(kind, {})
            if used.get(who, 0) >= limit:
                raise Refused(429, f"This sign-in has used its {limit} {kind} here.")
            used[who] = used.get(who, 0) + 1
            self._save()

    def hold_small(self, cap: float, provider: str, who: str | None = None):
        """Reserve the cap of something that is not a race (a model reading a description) against the same
        limits: the total, that provider's budget, and the budget of the sign-in it is for if it has one."""
        with self.lock:
            self._fits_code(cap, who)
            if self.total_usd is not None and cap > self.left() + 1e-9:
                raise Refused(402, "The live demo's spending limit has been reached.")
            left = self.left_for(provider)
            if left is not None and cap > left + 1e-9:
                raise Refused(402, f"The live budget for {provider} models is used up.")
            self._open("read", cap, who, (provider,))
            self._save()

    def settle_small(self, cap: float, spent: float, provider: str):
        with self.lock:
            self._count(self._close("read", cap, (provider,)), spent, {provider: spent})
            self._save()


class Races:
    """What this server offers and the rules it enforces. One instance per server."""

    def __init__(
        self,
        base_suite: str,
        models: list[str],
        ledger: Ledger,
        max_usd: float,
        codes: set[str] | None = None,
        origins: set[str] | None = None,
        runs_dir: Path | None = None,
        batch_sizes: tuple[int, ...] = (),
        batch_usd_per_run: float = 0.06,
        batch_parallel: int = 5,
        batch_pass_rate: float = 0.8,
        after_race: str | None = None,
        windows: dict[str, tuple[int | None, int | None]] | None = None,
        own_keys: bool = False,
        own_models: list[str] | None = None,
        own_per_hour: int = 12,
        own_per_hour_all: int = 120,
        own_per_key: int = OWN_PER_KEY,
        own_parallel: int = 1,
        own_line: int = OWN_LINE,
        own_wait_s: float = OWN_WAIT_S,
        client_header: str | None = None,
        tracks: list[tuple[str, float]] | None = None,
    ):
        # Where a request's own address is read from. Behind a host's proxy every connection comes from the
        # proxy, which writes the visitor's address into a header: name that header here (on Fly.io,
        # Fly-Client-IP). Without one the address of the connection itself is used. A header is only as
        # trustworthy as the proxy that writes it, so none is believed unless it is named.
        self.client_header = client_header
        # A race its visitor pays for: the request carries the API key of each model's provider, and the race is
        # played with those keys and with no other. It needs no sign-in and touches none of this server's
        # budgets; the cap per race still holds. A key is checked with its provider before anything runs, lives
        # in memory for that one race, and is in nothing this server writes, logs or sends back. Off unless asked
        # for. `own_models`: the models such a race may use (default: the server's own list); this server needs
        # no key of its own for them. `own_per_hour`: such races one address may start in an hour, and
        # `own_per_hour_all` all addresses together, so nobody can keep the one place a race has to themselves.
        # The two are counted apart. An address is counted for every request it makes, accepted key or not
        # (`own_started`). The hour all addresses share counts only races that actually start: keys accepted
        # and a place in the lane taken (`own_accepted`), so neither requests with keys no provider takes nor
        # requests that leave the line or wait too long can use it up for everyone else. An IPv6 address counts
        # as its whole /64, the block one home or one machine is usually given (see `visitor`).
        # `own_per_key`: races one provider key may start in an hour, from whatever addresses, so one key sent from
        # many addresses cannot fill the shared hour either (see `OWN_PER_KEY`). A key is counted by a keyed hash
        # (`own_by_key`) whose secret is made fresh each time the server starts and never leaves its memory: the
        # count can tell one key from another for an hour and cannot be matched to a key anywhere else.
        self.own_keys = bool(own_keys)
        self.own_per_hour, self.own_per_hour_all = int(own_per_hour), int(own_per_hour_all)
        self.own_per_key = int(own_per_key)
        # a limit of 0 would refuse every own-key race while saying when the next could start, from a count that
        # has none: say so at start instead (turn such races off by leaving out --own-keys)
        for flag, value in (("--own-keys-per-hour", self.own_per_hour), ("--own-keys-per-key", self.own_per_key)):
            if value < 1:
                raise SystemExit(
                    f"{flag} must be at least 1 (got {value}). To take no races with a visitor's own key, leave out "
                    "--own-keys."
                )
        self.own_by_key: dict[str, list[float]] = {}
        self._own_key_secret = secrets.token_bytes(32)
        self.own_started: dict[str, list[float]] = {}
        self.own_accepted: list[float] = []
        self.own_lock = threading.Lock()
        # Races with a visitor's own key have a lane of their own, beside the one place the server's own races and
        # the checking of a test share (`busy`): they spend the visitor's money, not this server's, and spend most
        # of their time waiting on a provider, so `own_parallel` of them can run at once. One address has at most
        # one such race running or waiting. When every place is taken a new one waits its turn in a line of at
        # most `own_line`, told its place as it moves up, for at most `own_wait_s` seconds; a viewer who leaves
        # the line gives up their place in it. Nothing in the line has spent anything.
        self.own_places = max(1, int(own_parallel))
        self.own_line_max, self.own_wait_s = max(0, int(own_line)), float(own_wait_s)
        self.own_turn = threading.Condition()
        self.own_running = 0
        self.own_waiting: list[dict] = []  # tickets of the races waiting for a place, first in line first
        self.own_here: set[str] = set()  # addresses with an own-key race running or waiting
        # The days a sign-in works on: {sign-in id: (from, until)} in seconds, None where it has no such bound.
        # Outside them neither the invite nor a session made from it gets in.
        self.windows = dict(windows or {})
        # After a race is filed, a GitHub workflow can be started (owner/repo/workflow-file) so a results store
        # imports the new record at once instead of on its next timed run. Needs GLADIATOR_GITHUB_TOKEN.
        self.after_race = after_race
        # Early stop: a batch ends once a model has failed so often that it can no longer pass this share of the
        # scenarios asked for. The question is answered, and the rest of the money is not spent.
        self.batch_pass_rate = float(batch_pass_rate)
        # Batches: one test played `runs` times in one go (two models, or one model on both sides to see how
        # steadily it does the job). Off unless sizes are given. A batch's cap is `batch_usd_per_run` x runs.
        self.batch_sizes = tuple(sorted({int(n) for n in batch_sizes if int(n) > 1}))
        self.batch_usd_per_run, self.batch_parallel = float(batch_usd_per_run), max(1, int(batch_parallel))
        self.batches: list[dict] = []
        self.base_path = base_suite
        self.base = yaml.safe_load(Path(base_suite).read_bytes())
        loaded = suites.load(base_suite)
        self.tasks = {}
        for node in loaded["nodes"]:
            if "challenge" not in node:
                continue  # only locked challenge packages can be raced
            manifest = packages.resolve(node["challenge"]).manifest
            offered = manifest.get("difficulty") or ["standard"]
            self.tasks[node["id"]] = {
                "name": node["name"],
                "challenge": node["challenge"],
                "status": node["provenance"].get("status"),
                "levels": live_levels(offered),
            }
        # The conditions a race can be played under, smallest budget per attempt first. The base suite is one;
        # each `tracks` entry (a suite file and the cap of one race under it) adds another with the same tests and
        # a larger budget per attempt, for models that would be cut off under the base one. A model is raced under
        # the suite it is placed under (providers/placement.yaml) when this runner has it, and under the base
        # suite otherwise; a pair under the larger of its two. Results under different budgets are different
        # conditions and are never pooled, so a race says which it was played under.
        self.base_track = str(self.base.get("suite") or "base")
        self.tracks: dict[str, dict] = {
            self.base_track: {
                "path": base_suite,
                "base": self.base,
                "attempt_usd": (self.base.get("defaults") or {}).get("attempt_budget_usd"),
                "cap_usd": float(max_usd),
            }
        }
        for path, cap in tracks or []:
            self._add_track(path, float(cap))
        self.track_order = sorted(self.tracks, key=lambda name: self.tracks[name]["attempt_usd"] or 0.0)
        self.placement = load_placement()
        # Models a visitor's own key may race: those named for it; else every model placed under a suite this
        # runner has; else (a base suite no placement names) the server's own list.
        placed_here = [m for m, suite in self.placement.items() if suite in self.tracks]
        self.own_wanted = list(own_models or placed_here or models) if own_keys else []
        # A model without a price cannot be capped, so it is never offered. One that can never be priced (not in
        # the price table, a floating alias) is a mistake in how the server was started: refuse now. One whose
        # price is read from OpenRouter's public list and cannot be read this minute is left out, said so, and
        # asked for again while the server runs: one unreachable list must not keep every provider's models down.
        self.wanted, self.unpriced = list(models), {}
        for model in dict.fromkeys([*models, *self.own_wanted]):
            try:
                price_for(*providers.parse(model))
            except PriceUnavailable as e:
                self.unpriced[model] = str(e)
        self.models = [m for m in self.wanted if m not in self.unpriced]
        if self.unpriced:
            threading.Thread(target=self._keep_pricing, daemon=True).start()
        self.ledger, self.max_usd = ledger, max_usd
        self.codes, self.origins, self.runs_dir = codes, origins or set(), runs_dir
        self.busy = threading.Lock()
        # The live races already on file, read back from their sealed records: the folder is the truth, so a
        # restart forgets nothing and nothing can be listed that was not really run.
        self.results: list[dict] = []
        for path in sorted(Path(runs_dir).glob("*/record.json")) if runs_dir else []:
            try:
                sealed = json.loads(path.read_text(encoding="utf-8"))
                if is_batch(sealed):
                    self.batches.append(batch_summary(sealed))
                else:
                    self.results.append(summary(sealed))
            except (ValueError, KeyError, TypeError):
                continue  # not a race record: leave it out, never guess
        # Sessions are signed with a key made from the invites themselves: nothing more to store or to leak,
        # and changing the invites signs everyone out.
        self.session_key = hashlib.sha256(("gladiator-session\n" + "\n".join(sorted(codes or []))).encode()).digest()

    def _keep_pricing(self, every_s: float = PRICE_RETRY_S):
        """Ask again for the prices that could not be read at start-up, until every model named has one."""
        from providers.openrouter_api import refresh_catalog  # the one list prices are read from live

        while self.unpriced:
            time.sleep(every_s)
            try:
                refresh_catalog()
            except PriceUnavailable:
                continue
            for model in list(self.unpriced):
                try:
                    price_for(*providers.parse(model))
                except ValueError:
                    continue
                del self.unpriced[model]
                self.models = [m for m in self.wanted if m not in self.unpriced]
                runner.say(f"  [serve] {model} has a price again: it is offered")

    # ---- signing in: an invite is exchanged once for a session, so nothing is typed again ------------------
    def _sign(self, payload: str) -> str:
        return hmac.new(self.session_key, payload.encode(), hashlib.sha256).hexdigest()

    def allowance(self, who: str) -> dict:
        """What a sign-in has left: `races_left`, and for one with a budget of its own that budget, what is left
        of it and (as `races_left`) how many more single races that still covers; `until_unix` when it ends."""
        out: dict = {"races_left": self.ledger.races_left(who)}
        left = self.ledger.left_for_code(who)
        if left is not None:
            covers = int((max(0.0, left) + 1e-9) // self.max_usd)
            out["races_left"] = covers if out["races_left"] is None else min(out["races_left"], covers)
            out["budget_usd"], out["left_usd"] = self.ledger.code_usd[who], max(0.0, left)
        until = self.windows.get(who, (None, None))[1]
        if until is not None:
            out["until_unix"] = until
        return out

    def session_for(self, who: str, now: float | None = None) -> dict:
        expires = int((time.time() if now is None else now) + SESSION_DAYS * 86400)
        until = self.windows.get(who, (None, None))[1]
        if until is not None:
            expires = min(expires, until)  # a session never outlives its invite
        payload = f"{who}.{expires}"
        token = base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=") + "." + self._sign(payload)
        return {"token": token, "expires_unix": expires, **self.allowance(who)}

    def who_holds(self, token: str, now: float | None = None) -> str | None:
        """The sign-in a session token belongs to, or None if it is forged, expired or its invite is gone."""
        try:
            packed, signature = str(token).split(".")
            payload = base64.urlsafe_b64decode(packed + "=" * (-len(packed) % 4)).decode()
            who, expires = payload.split(".")
            if not hmac.compare_digest(signature.encode(), self._sign(payload).encode()):
                return None
            if int(expires) < (time.time() if now is None else now):
                return None
        except (ValueError, UnicodeDecodeError):
            return None
        return who if who in {who_of(c) for c in self.codes or []} else None

    def _within_its_days(self, who: str, now: float | None = None) -> str:
        """An invite with days of its own works on those days only. Saying so plainly gives nothing away: only
        someone who holds the invite, or a session made from it, is ever told."""
        start, until = self.windows.get(who, (None, None))
        now = time.time() if now is None else now
        if start is not None and now < start:
            raise Refused(403, f"This invitation opens on {day_of(start)} (UTC). It is the right one: come back then.")
        if until is not None and now >= until:
            raise Refused(403, f"This invitation ended with {day_of(until, last=True)} (UTC).")
        return who

    def identify(self, ask: dict, now: float | None = None) -> str:
        """Who is asking: a session token, or an invite sent directly. Raises Refused(403) for anyone else, and
        for an invite outside the days it works on."""
        if self.codes is None:
            return "local"
        who = self.who_holds(text(ask, "token"), now)
        if who:
            return self._within_its_days(who, now)
        code = (text(ask, "code") or text(ask, "invite")).encode()  # bytes: any alphabet compares safely
        if code and any(hmac.compare_digest(code, known.encode()) for known in self.codes):
            return self._within_its_days(who_of(code.decode()), now)
        raise Refused(403, "You are not signed in for live races, or the sign-in has expired.")

    def sign_in(self, ask: dict) -> dict:
        if not isinstance(ask, dict):
            raise Refused(400, "Send a JSON object.")
        if self.codes is None:
            return {"token": None, "expires_unix": None, "races_left": self.ledger.races_left("local")}
        return self.session_for(self.identify(ask))

    # ---- budgets: a model is on offer only while its provider can cover one more race ----------------------
    def budgets(self) -> list[dict]:
        return [
            {"provider": name, "limit_usd": limit, "left_usd": max(0.0, self.ledger.left_for(name))}
            for name, limit in sorted(self.ledger.by_provider.items())
        ]

    def cap_for(self, runs: int, track: str | None = None) -> float:
        """The hard cap of one request: a race's under its conditions, or a batch's (so much per run)."""
        if runs <= 1:
            return self.tracks[track or self.base_track]["cap_usd"]
        return round(self.batch_usd_per_run * runs, 6)

    def affordable(self, model: str, runs: int = 1, track: str | None = None) -> bool:
        left = self.ledger.left_for(providers.parse(model)[0])
        return left is None or left + 1e-9 >= self.cap_for(runs, track)

    # ---- the conditions a race is played under ---------------------------------------------------------------
    def _add_track(self, path: str, cap: float) -> None:
        """One more set of conditions: the same tests as the base suite under a larger budget per attempt."""
        base = yaml.safe_load(Path(path).read_bytes())
        loaded = suites.load(path)
        name = str(base.get("suite") or path)
        budget = (base.get("defaults") or {}).get("attempt_budget_usd")
        smallest = self.tracks[self.base_track]["attempt_usd"]
        if name in self.tracks:
            raise SystemExit(f"--track {path}: this runner already has conditions named {name}.")
        mine = {node["id"]: node.get("challenge") for node in loaded["nodes"]}
        if any(mine.get(task) != facts["challenge"] for task, facts in self.tasks.items()):
            raise SystemExit(f"--track {path}: it must hold the same tests, in the same versions, as the base suite.")
        if not budget or not smallest or float(budget) <= float(smallest):
            raise SystemExit(f"--track {path}: its budget per attempt must be larger than the base suite's.")
        if cap + 1e-9 < 2 * float(budget):  # each model has half the cap: less would cut an attempt off early
            raise SystemExit(
                f"--track {path}: the cap of a race must be at least twice its budget per attempt "
                f"(${2 * float(budget):.2f}), or the cap would stop an attempt the budget allows."
            )
        self.tracks[name] = {"path": path, "base": base, "attempt_usd": float(budget), "cap_usd": cap}

    def track_of(self, model: str) -> str:
        """The conditions one model is raced under: where it is placed if this runner has them, else the base."""
        placed = self.placement.get(model)
        return placed if placed in self.tracks else self.base_track

    def track_for(self, a: str, b: str) -> str:
        """The conditions a pair needs: the larger budget of its two models."""
        return max((self.track_of(a), self.track_of(b)), key=self.track_order.index)

    def track_asked(self, ask: dict, a: str, b: str, runs: int) -> str:
        """The conditions a request is played under: the ones it names, if they are large enough for both models;
        unnamed, the ones the pair needs. A batch is played under the base suite, as before."""
        if runs > 1:
            if ask.get("track") not in (None, self.base_track):
                raise Refused(400, f"A batch is played under this runner's base conditions ({self.base_track}).")
            return self.base_track
        need = self.track_for(a, b)
        track = text(ask, "track") or need
        if track not in self.tracks:
            raise Refused(400, f"Unknown conditions. This runner has: {', '.join(self.track_order)}.")
        if self.track_order.index(track) < self.track_order.index(need):
            big = a if self.track_of(a) == need else b
            raise Refused(
                400,
                f"{big} is raced under the {need} budget (${self.tracks[need]['attempt_usd']:.2f} an attempt): "
                f"under {track} it would be cut off before it could finish.",
            )
        return track

    # ---- a race its visitor pays for, with their own key ----------------------------------------------------
    def own_models(self) -> list[str]:
        """The models a race with the visitor's own key may use: those named for it that have a price now."""
        return [m for m in self.own_wanted if m not in self.unpriced]

    def check_own(self, ask: dict) -> dict:
        """A request that carries its own keys: every value one this server offers, a key for each model's
        provider and nothing else kept. Nothing is asked of any provider here."""
        if not self.own_keys:
            raise Refused(403, "This runner does not take races paid for with your own key.")
        given = ask.get("keys")
        if not isinstance(given, dict):
            raise Refused(400, "Send the keys as an object: the provider's name, then its key.")
        task = text(ask, "task")
        if task not in self.tasks:
            raise Refused(400, f"Unknown task. Choose one of: {', '.join(self.tasks)}.")
        a, b = text(ask, "a"), text(ask, "b")
        offered = self.own_models()
        if a not in offered or b not in offered:
            raise Refused(400, "Both models must come from the list this server offers for a race with your own key.")
        if (ask.get("runs") or 1) != 1:
            raise Refused(400, "With your own key a race is one scenario: batches are not offered.")
        if a == b:
            raise Refused(400, "Choose two different models.")
        keys = {}
        for model in (a, b):
            name = providers.parse(model)[0]
            key = given.get(name)
            key = key.strip() if isinstance(key, str) else ""
            if not key:
                raise Refused(400, f"A key for {name} is needed to race {model}.")
            if not OWN_KEY.fullmatch(key):
                raise Refused(400, f"That does not look like a key for {name}: it has a space or a mark no key has.")
            keys[name] = key
        level = text(ask, "difficulty") or default_level(self.tasks[task]["levels"])
        if level not in self.tasks[task]["levels"]:
            raise Refused(400, f"Difficulty must be one of: {', '.join(self.tasks[task]['levels'])}.")
        profile = text(ask, "profile") or "budget"
        if profile not in PROFILES:
            raise Refused(400, f"Profile must be one of: {', '.join(sorted(PROFILES))}.")
        return {
            "task": task,
            "a": a,
            "b": b,
            "difficulty": level,
            "profile": profile,
            "who": None,
            "runs": 1,
            "early_stop": False,
            "keys": keys,
            "track": self.track_asked(ask, a, b, 1),
        }

    OWN_HOUR_FULL = "This runner has started as many races this hour as it takes. Try again later."

    def key_mark(self, key: str) -> str:
        """What a provider key is counted by: an HMAC-SHA-256 of it under a secret made when this server started.
        Never the key, and not a plain hash of it either, which anyone holding the key could work out and match."""
        return hmac.new(self._own_key_secret, key.encode("utf-8"), hashlib.sha256).hexdigest()

    def _key_marks(self, keys: dict | None) -> list[str]:
        return list(dict.fromkeys(self.key_mark(k) for k in (keys or {}).values() if isinstance(k, str) and k))

    def _key_hour_full(self, marks: list[str], now: float) -> Refused | None:
        """The refusal for a race one of whose keys has started its hour's races, or None. Call under own_lock."""
        for mark in list(self.own_by_key):
            self.own_by_key[mark] = [t for t in self.own_by_key[mark] if now - t < 3600]
            if not self.own_by_key[mark]:
                del self.own_by_key[mark]
        for mark in marks:
            used = self.own_by_key.get(mark, [])
            if len(used) >= self.own_per_key:
                wait = max(1, math.ceil((3600 - (now - used[0])) / 60))
                return Refused(
                    429,
                    f"This runner starts {self.own_per_key} races an hour with any one key, from wherever they are "
                    f"sent, and that many have started with a key in this request. The next one can start in about "
                    f"{wait} minute(s). Nothing was spent.",
                )
        return None

    @staticmethod
    def visitor(client: str | None) -> str:
        """Who a request counts as, for the limits on races with a visitor's own key. An IPv4 address is itself.
        An IPv6 address counts as its /64: one home or one machine is usually given a whole /64, so counting
        each address in it apart would let one visitor take as many turns as they have addresses. An IPv4
        address written as IPv6 (::ffff:203.0.113.5) is the IPv4 address. Anything else is counted as written."""
        text = str(client or "").strip()
        if not text:
            return "unknown"
        try:
            address = ipaddress.ip_address(text.split("%", 1)[0])  # a zone (fe80::1%eth0) names no other visitor
        except ValueError:
            return text
        if isinstance(address, ipaddress.IPv6Address):
            if address.ipv4_mapped is not None:
                return str(address.ipv4_mapped)
            return str(ipaddress.IPv6Network((address, 64), strict=False))
        return str(address)

    def admit_own(self, client: str | None, now: float | None = None, keys: dict | None = None) -> None:
        """Count one request for a race with a visitor's own key against its address, or refuse it: so many an
        hour for one address (an IPv6 address as its /64, see `visitor`). A key that turns out not to be
        accepted is counted against its address too, so this server is no place to try keys out. It is not
        counted against the hour all addresses share: that is `count_own`, once the race actually starts. While
        that hour is full, or the hour of one of its `keys` (see `count_own`), the request is refused here, before
        it is counted and before any provider is asked."""
        now = time.time() if now is None else now
        who = self.visitor(client)
        with self.own_lock:
            for address in list(self.own_started):
                self.own_started[address] = [t for t in self.own_started[address] if now - t < 3600]
                if not self.own_started[address]:
                    del self.own_started[address]
            self.own_accepted = [t for t in self.own_accepted if now - t < 3600]
            mine = self.own_started.get(who, [])
            if len(mine) >= self.own_per_hour:
                wait = max(1, math.ceil((3600 - (now - mine[0])) / 60))
                raise Refused(
                    429,
                    f"This runner starts {self.own_per_hour} races an hour with one visitor's own key, and yours "
                    f"are used. The next one can start in about {wait} minute(s).",
                )
            if len(self.own_accepted) >= self.own_per_hour_all:
                raise Refused(429, self.OWN_HOUR_FULL)
            full = self._key_hour_full(self._key_marks(keys), now)
            if full is not None:
                raise full
            self.own_started.setdefault(who, []).append(now)

    def count_own(self, now: float | None = None, keys: dict | None = None) -> float:
        """Count one race against the hour all addresses share, or refuse it. Called as the race starts: its keys
        accepted and its place in the lane taken, and never before. A request whose key is refused, whose viewer
        leaves the line, or whose wait runs out takes nothing from anyone else. Each of the race's `keys` is
        counted too, against its own hour (`own_per_key`). The checks and the counts are one step under the lock,
        so neither hour ever holds more than it takes, and a race refused by one is counted by neither."""
        now = time.time() if now is None else now
        marks = self._key_marks(keys)
        with self.own_lock:
            self.own_accepted = [t for t in self.own_accepted if now - t < 3600]
            if len(self.own_accepted) >= self.own_per_hour_all:
                raise Refused(429, self.OWN_HOUR_FULL)
            full = self._key_hour_full(marks, now)
            if full is not None:
                raise full
            self.own_accepted.append(now)
            for mark in marks:
                self.own_by_key.setdefault(mark, []).append(now)
        return now

    def uncount_own(self, when: float) -> None:
        """Give back a race's place in the hour all addresses share (counted at `when` by `count_own`): the race
        never played, so it took nothing from anyone. Its address and its keys stay counted, so one visitor or
        one key still cannot try again and again."""
        with self.own_lock:
            if when in self.own_accepted:
                self.own_accepted.remove(when)

    def own_lane(self) -> dict:
        with self.own_turn:
            return {"places": self.own_places, "running": self.own_running, "waiting": len(self.own_waiting)}

    def join_own_lane(self, client: str | None) -> dict:
        """A ticket for one race with a visitor's own key: a place now if one is free and nobody waits, else a
        place at the end of the line. Refused for an address (an IPv6 address as its /64) that already has such a
        race running or waiting, and when the line is full. Nothing is counted or spent here."""
        who = self.visitor(client)
        with self.own_turn:
            if who in self.own_here:
                raise Refused(
                    409,
                    "You already have a race with your own key running or waiting on this runner. "
                    "Start the next one when it ends. Nothing was spent.",
                )
            ticket = {"who": who, "placed": False}
            if self.own_running < self.own_places and not self.own_waiting:
                self.own_running += 1
                ticket["placed"] = True
            elif len(self.own_waiting) >= self.own_line_max:
                raise Refused(
                    409,
                    f"All {self.own_places} places for races with your own key are taken and the line for them is "
                    "full. Nothing was spent. Try again in a few minutes.",
                )
            else:
                self.own_waiting.append(ticket)
            self.own_here.add(who)
            return ticket

    def wait_own_turn(self, ticket: dict, on_event, gone: threading.Event | None = None) -> None:
        """Wait in line until the ticket has a place, telling the viewer their place in line each time it changes
        (a `queued` event: `position`, 1 for next, and `places`). Refused when the viewer has left, or once the
        wait is longer than this server waits."""
        deadline = time.monotonic() + self.own_wait_s
        told = None
        while True:
            with self.own_turn:
                if ticket["placed"]:
                    return
                position = self.own_waiting.index(ticket) + 1
                if position == 1 and self.own_running < self.own_places:
                    self.own_waiting.pop(0)
                    self.own_running += 1
                    ticket["placed"] = True
                    self.own_turn.notify_all()  # everyone behind moves up one
                    return
            if gone is not None and gone.is_set():
                raise Refused(409, "You left the line, so the race was not started. Nothing was spent.")
            if time.monotonic() > deadline:
                raise Refused(
                    409,
                    f"No place for a race with your own key came free within {max(1, round(self.own_wait_s / 60))} "
                    "minute(s), "
                    "so the race was not started. Nothing was spent. Try again later.",
                )
            if position != told:
                on_event({"event": "queued", "position": position, "places": self.own_places})
                told = position
            with self.own_turn:
                self.own_turn.wait(timeout=1.0)

    def leave_own_lane(self, ticket: dict) -> None:
        """Give back the ticket's place, or its place in the line, whichever it holds."""
        with self.own_turn:
            if ticket["placed"]:
                self.own_running -= 1
                ticket["placed"] = False
            elif ticket in self.own_waiting:
                self.own_waiting.remove(ticket)
            self.own_here.discard(ticket["who"])
            self.own_turn.notify_all()

    def check_keys(self, ask: dict) -> None:
        """Ask each provider, for nothing, whether it accepts the key given for it and serves the model to it.
        A key that is refused stops the race here: nothing is run, spent or filed."""
        for model in dict.fromkeys((ask["a"], ask["b"])):
            name = providers.parse(model)[0]
            try:
                providers.create(model, ask["keys"][name]).check_key()
            except KeyRefused as no:
                raise Refused(403, no.reason) from None
            except Exception as e:  # noqa: BLE001  only its kind is said: an SDK's own words can repeat a key
                raise Refused(403, f"The key for {name} could not be used ({type(e).__name__}).") from None

    def allows(self, origin: str) -> bool:
        """Whether a browser page at this address may call the runner: one named at the start (--origin), or,
        on a runner with no invites, any page served from this machine itself. Such a runner listens on this
        machine only and is its owner's, so a page they serve beside it needs no naming; a page from anywhere
        else is never allowed unless it is named."""
        if origin in self.origins or "*" in self.origins:
            return True
        return self.codes is None and bool(LOCAL_PAGE.fullmatch(origin))

    def options(self) -> dict:
        return {
            "tasks": [
                {"id": k, **{f: v[f] for f in ("name", "challenge", "status", "levels")}} for k, v in self.tasks.items()
            ],
            "models": [m for m in self.models if self.affordable(m)],
            # offered, but their provider's live budget cannot cover one more race
            "models_out": [m for m in self.models if not self.affordable(m)],
            # named for this server, but without a price this minute (its provider's price list cannot be read)
            "models_unpriced": sorted(self.unpriced),
            "budgets": self.budgets(),
            # the conditions a race can be played under (smallest budget per attempt first), each with the cap
            # of one race, and which of them each model is raced under: a pair is raced under the larger
            "tracks": [
                {
                    "id": name,
                    "attempt_usd": self.tracks[name]["attempt_usd"],
                    "cap_usd_per_race": self.tracks[name]["cap_usd"],
                }
                for name in self.track_order
            ],
            "placed": {m: self.track_of(m) for m in dict.fromkeys([*self.models, *self.own_models()])},
            # the limit on everything together, where the runner has one, and what is left of it
            "total": (
                None
                if self.ledger.total_usd is None
                else {"limit_usd": self.ledger.total_usd, "left_usd": max(0.0, self.ledger.left())}
            ),
            "profiles": sorted(PROFILES),
            "cap_usd_per_race": self.max_usd,
            # batches on offer: how many runs, and the cap of each size
            "batches": [{"runs": n, "cap_usd": self.cap_for(n)} for n in self.batch_sizes],
            "batch_pass_rate": self.batch_pass_rate,
            "needs_code": self.codes is not None,
            # races a visitor pays for with their own key, where this server takes them: which models, the cap
            # of one race, and how many one address may start in an hour
            "own_keys": (
                {
                    "models": self.own_models(),
                    "cap_usd_per_race": self.max_usd,
                    "per_hour": self.own_per_hour,
                    "per_key_hour": self.own_per_key,  # races one key may start in an hour, from any address
                    # how many such races run at once, beside the server's own
                    "places": self.own_places,
                }
                if self.own_keys
                else None
            ),
        }

    def races_run(self) -> dict:
        return {"races": list(self.results), "batches": list(self.batches)}

    def announce_filed(self) -> bool:
        """Start the configured workflow, so the new record is imported now. Never fails a race: a results store
        that is not told still finds the record on its next timed import."""
        token = os.environ.get("GLADIATOR_GITHUB_TOKEN", "")
        try:
            owner, repo, workflow = self.after_race.split("/")
            if not token:
                raise ValueError("GLADIATOR_GITHUB_TOKEN is not set")
            request = urllib.request.Request(
                f"https://api.github.com/repos/{owner}/{repo}/actions/workflows/{workflow}/dispatches",
                data=json.dumps({"ref": "main"}).encode(),
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github+json",
                    "Content-Type": "application/json",
                    "User-Agent": "gladiator-runner",
                },
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=20):
                pass
            runner.say(f"  [serve] asked {owner}/{repo} to import the new record")
            return True
        except Exception as e:  # noqa: BLE001  the race is filed either way; say why the import was not started
            runner.say(f"  [serve] could not start the import after the race: {error_kind(e)}")
            return False

    def sealed_record(self, run_id: str) -> dict:
        """The sealed public record of one live race or batch on file, exactly as filed: what a results store
        needs to count it. Never the private half (the answer key of its generated worlds)."""
        if not self.runs_dir or not RUN_ID.fullmatch(run_id or ""):
            raise Refused(404, "No such record.")
        path = Path(self.runs_dir) / run_id / "record.json"
        if not path.is_file():
            raise Refused(404, "No such record.")
        return json.loads(path.read_text(encoding="utf-8"))

    def answer_key(self, run_id: str) -> dict:
        """The private half of one finished race or batch on file: the answer key of its generated worlds, so
        anyone can re-grade it (owner, 2026-11-27). A record is on file only once its race is over. Two rules, the
        same a results store applies when it publishes one: every test in the record generates a fresh world for
        each attempt, so the answers are spent (a fixed test's answers never leave this server); and the file
        matches the fingerprint the sealed record carries."""
        sealed = self.sealed_record(run_id)
        body = sealed.get("body") or {}
        path = Path(self.runs_dir) / run_id / "operator.json"
        if not fresh_worlds_only(sealed) or not path.is_file():
            raise Refused(404, "This record's answer key is not published.")
        private = json.loads(path.read_text(encoding="utf-8"))
        if record.sha256(private) != body.get("operator_sha256"):
            raise Refused(404, "This record's answer key is not published.")
        return private

    def health(self) -> dict:
        return {
            "ok": True,
            "busy": self.busy.locked(),
            # the lane for races with a visitor's own key, where this server takes them: its places, how many
            # are taken, and how many races wait for one. `busy` above is about the server's own races only
            "own": self.own_lane() if self.own_keys else None,
            "left_usd": max(0.0, self.ledger.left()),
            "budgets": self.budgets(),
            "races": self.ledger.state["races"],
            # the engine build that is answering (the commit an image was built from): a deploy can check that
            # the machine runs what was just put on it
            "engine_commit": runner.engine_commit(),
        }

    def check(self, ask: dict) -> dict:
        """Every value must be one this server offers. Returns the cleaned request."""
        if not isinstance(ask, dict):
            raise Refused(400, "Send a JSON object.")
        if ask.get("keys") is not None:  # paid for by the visitor: no sign-in, none of this server's budgets
            return self.check_own(ask)
        who = self.identify(ask)
        task = text(ask, "task")
        if task not in self.tasks:
            raise Refused(400, f"Unknown task. Choose one of: {', '.join(self.tasks)}.")
        a, b = text(ask, "a"), text(ask, "b")
        if a not in self.models or b not in self.models:
            raise Refused(400, "Both models must come from the list this server offers.")
        runs = ask.get("runs") or 1
        if runs != 1 and runs not in self.batch_sizes:
            offered = ", ".join(str(n) for n in self.batch_sizes) or "none on this server"
            raise Refused(400, f"A batch must be one of these sizes: {offered}.")
        if a == b and runs == 1:  # one model against itself is a steadiness check, and one run cannot show that
            raise Refused(400, "Choose two different models.")
        track = self.track_asked(ask, a, b, runs)
        for model in (a, b):
            if not self.affordable(model, runs, track):
                name = providers.parse(model)[0]
                raise Refused(
                    402, f"The live budget for {name} models is used up. Choose models from another provider."
                )
        level = text(ask, "difficulty") or default_level(self.tasks[task]["levels"])
        if level not in self.tasks[task]["levels"]:
            raise Refused(400, f"Difficulty must be one of: {', '.join(self.tasks[task]['levels'])}.")
        profile = text(ask, "profile") or "budget"
        if profile not in PROFILES:
            raise Refused(400, f"Profile must be one of: {', '.join(sorted(PROFILES))}.")
        early = ask.get("early_stop", True) is not False  # on unless the request turns it off
        return {
            "task": task,
            "a": a,
            "b": b,
            "difficulty": level,
            "profile": profile,
            "who": who,
            "runs": runs,
            "early_stop": early and runs > 1,
            "track": track,
        }

    def suite_for(self, ask: dict) -> dict:
        """The one-scenario suite a race plays: the base suite's settings and locked challenge, configured."""
        how_many = "One live scenario" if ask.get("runs", 1) == 1 else f"{ask['runs']} live scenarios"
        track = self.tracks[ask.get("track") or self.base_track]  # the conditions this race is played under
        base = track["base"]
        data = {
            "suite": "live-race" if ask.get("runs", 1) == 1 else "live-batch",
            "version": 1,
            "description": f"{how_many} of {ask['task']} ({ask['difficulty']}, {ask['profile']} profile).",
            "defaults": {**(base.get("defaults") or {}), "difficulty": ask["difficulty"]},
            "success": {**(base.get("success") or {}), "profile": ask["profile"]},
            "nodes": [{"id": ask["task"], "challenge": self.tasks[ask["task"]]["challenge"]}],
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "live-race.yaml"
            path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
            loaded = suites.load(str(path))
        loaded["path"] = f"live-race (from {track['path']})"
        return loaded

    def run(
        self, ask: dict, on_event, client: str | None = None, gone: threading.Event | None = None
    ) -> tuple[dict, dict]:
        """Play the race (or the batch). Returns (sealed record, private half). Raises Refused before any spending.

        `client`: the address the request came from, for a race paid for with the visitor's own key (they are
        counted per address). Such a race holds nothing against this server's budgets and is settled against
        none: its keys are checked for nothing, used for this one match and dropped. It runs in its own lane
        (`own_parallel` at once) and may wait its turn there; `gone` is set when its viewer has left, which ends
        a wait that has not started anything."""
        ask = self.check(ask)
        runs = ask["runs"]
        cap = self.cap_for(runs, ask["track"])
        keys = ask.get("keys")  # None unless the visitor pays
        if keys:
            ticket = self.join_own_lane(client)
            release = lambda: self.leave_own_lane(ticket)  # noqa: E731
            try:
                self.admit_own(client, keys=keys)
                self.check_keys(ask)  # a key its provider refuses never waits in line
                self.wait_own_turn(ticket, on_event, gone)
                suite = self.suite_for(ask)
                sides = {"A": providers.parse(ask["a"])[0], "B": providers.parse(ask["b"])[0]}
                counted = self.count_own(keys=keys)  # only now, as it starts, is it counted: the shared hour, its keys
            except BaseException:
                release()
                raise
        else:
            if not self.busy.acquire(blocking=False):
                raise Refused(
                    409, "The runner is busy with another race or a test being checked. Try again in a minute."
                )
            release = self.busy.release
            try:
                suite = self.suite_for(ask)
                sides = {"A": providers.parse(ask["a"])[0], "B": providers.parse(ask["b"])[0]}
                self.ledger.hold(cap, ask["who"], tuple(sides.values()))
            except BaseException:
                release()
                raise
        spent = cap  # if the match dies we cannot know what it cost: count the whole cap
        spent_by = None
        try:
            run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
            stopped: dict = {}
            failed = {"A": 0, "B": 0}
            counting = threading.Lock()
            need = math.ceil(self.batch_pass_rate * runs - 1e-9)  # passes a model needs out of `runs`

            def after(side: str, result: dict) -> str | None:
                if result.get("passed") or result.get("termination") in components.NOT_COMPARABLE:
                    return None
                with counting:
                    failed[side] += 1
                    if failed[side] <= runs - need or stopped:
                        return None
                    stopped.update(
                        side=side,
                        model=ask[side.lower()],
                        failed=failed[side],
                        runs=runs,
                        pass_rate=self.batch_pass_rate,
                    )
                return (
                    f"stopped early: {ask[side.lower()]} did not pass {failed[side]} of {runs}, "
                    f"so it could no longer pass {self.batch_pass_rate:.0%}"
                )

            body, operator = runner.run_match(
                suite,
                ask["a"],
                ask["b"],
                cap,
                repeats=runs,
                # nothing a viewer is sent may carry a key, whatever a provider's SDK put in an event
                on_event=(lambda event: on_event(without_keys(event, keys))) if keys else on_event,
                parallel=self.batch_parallel if runs > 1 else 1,
                after_attempt=after if ask["early_stop"] else None,
                keys=keys,
            )
            if keys:
                body, operator = without_keys(body, keys), without_keys(operator, keys)
                if not played(body):
                    # No model was ever answered (a key with no credit, say): this race is evidence of nothing,
                    # and anyone with free keys could fill the public record and the shared hour with such races.
                    # So it is not filed, listed or announced, and its place in the shared hour is given back.
                    self.uncount_own(counted)
                    raise Refused(422, never_played(body))
                body["own_keys"] = True  # paid for by whoever started it, not from this server's budgets
            if stopped:
                body["early_stop"] = dict(stopped)
            body["run_id"] = run_id
            body["live"] = True  # a race started from the live view, not part of a calibrated suite run
            body["verdict"] = components.verdict(body)
            spent = float(body["budget"]["spent_usd"])
            spent_by = {}
            for side, name in sides.items():
                cost = sum(float(r.get("cost_usd") or 0) for r in body["contestants"][side]["results"])
                spent_by[name] = spent_by.get(name, 0.0) + cost
            body = dict(body, operator_sha256=record.sha256(operator))
            sealed = {"sha256": record.sha256(body), "body": body}
            if keys:
                # The last stop: a record that still names a key is never filed, sent or listed.
                written = json.dumps([sealed, operator], ensure_ascii=False, default=str)
                if any(key in written for key in keys.values()):
                    raise RuntimeError("this race's record names a key it was given, so it is not filed")
            if self.runs_dir:
                folder = Path(self.runs_dir) / run_id
                folder.mkdir(parents=True, exist_ok=False)
                (folder / "record.json").write_text(
                    json.dumps(sealed, indent=1, ensure_ascii=False, default=str), encoding="utf-8"
                )
                (folder / "operator.json").write_text(
                    json.dumps(operator, indent=1, ensure_ascii=False, default=str), encoding="utf-8"
                )
            if runs > 1:
                self.batches.append(batch_summary(sealed))
            else:
                self.results.append(summary(sealed))
            if self.after_race and self.runs_dir and ask["a"] != ask["b"]:
                threading.Thread(target=self.announce_filed, daemon=True).start()
            return sealed, operator
        finally:
            if not keys:
                self.ledger.settle(cap, spent, tuple(sides.values()), spent_by)
            release()


NOT_TEXT = "\x00"  # what a request sent where text belongs, when it sent a list, an object or a number


def text(ask: dict, key: str) -> str:
    """A value that must be text (a name, a code, a choice): as sent, "" when it is missing, or NOT_TEXT when the
    request put a list, an object or a number there. NOT_TEXT matches nothing this server offers and is no name, so
    each check refuses it with its own plain words, and nothing breaks on it (security, Dec 24 2026, L2 R4)."""
    value = ask.get(key)
    if value is None:
        return ""
    return value if isinstance(value, str) else NOT_TEXT


def json_body(raw: bytes):
    """A request's JSON, or a plain refusal for one that is not: not JSON at all, nested deeper than Python reads, or
    holding half a character (a lone surrogate, which no answer could be written back with)."""
    try:
        ask = json.loads(raw)
        json.dumps(ask, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError):  # a character that cannot be written is a ValueError too
        raise Refused(400, "That is not JSON.") from None
    return ask


def played(body: dict) -> bool:
    """Whether any model in the race was answered at least once: one call, on either side, in any attempt."""
    return any(
        int(result.get("calls") or 0) > 0
        for side in (body.get("contestants") or {}).values()
        for result in side.get("results") or []
    )


def never_played(body: dict) -> str:
    """What the viewer of a race that never played is told: why, in plain words, and that nothing was kept."""
    reasons = [
        str(result.get("error"))
        for side in (body.get("contestants") or {}).values()
        for result in side.get("results") or []
        if result.get("error")
    ]
    said = f" What the provider said: {first_sentence(reasons[0])}" if reasons else ""
    return (
        "This race did not play: neither model was ever answered, which usually means a provider turned the key "
        "away (a key with no credit left, for example). It was not added to the public record, and it does not "
        f"count against the races this runner takes an hour from all visitors.{said}"
    )


def without_keys(value, keys: dict | None):
    """`value` (text, or lists and objects of it) with every key in `keys` taken out, wherever it stands."""
    if not keys:
        return value
    if isinstance(value, str):
        for key in keys.values():
            value = hide_key(value, key)
        return value
    if isinstance(value, dict):
        return {name: without_keys(item, keys) for name, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [without_keys(item, keys) for item in value]
    return value


def first_sentence(text: str) -> str:
    return " ".join(str(text).split()).split(". ", 1)[0].rstrip(".") + "."


class Forks:
    """The conversation from a description to a test of one's own, one request at a time (engine/session.py).

    `reader`: the model that reads a signed-in visitor's description (None: descriptions are matched by their
    words only). Each read is capped at `read_usd`, held against that provider's budget like a race, and counted
    per sign-in. Creating a test costs no money but a minute or so of this machine, so it shares the one-thing-
    at-a-time rule with races and is counted per sign-in too. `open_create` lets anyone create, signed in or not.
    """

    def __init__(
        self,
        races: Races,
        reader: str | None = None,
        read_usd: float = 0.01,
        reads_per_code: int = 30,
        creates_per_code: int = 10,
        open_create: bool = False,
        levels: list[str] | None = None,
    ):
        self.races, self.ledger = races, races.ledger
        self.reader, self.read_usd = reader, read_usd
        self.reads_per_code, self.creates_per_code = reads_per_code, creates_per_code
        self.open_create, self.levels = open_create, levels
        if reader:
            price_for(*providers.parse(reader))  # a reader without a price cannot be capped: refuse now
        self.make_reader = lambda: session.ModelReader(self.reader, self.read_usd)
        self.jobs: dict[str, dict] = {}
        self.lock = threading.Lock()
        # The library is read once: it is part of the image and does not change while the server runs.
        self.known: dict = {}
        self.offered: dict | None = None

    # ---- who is asking, and what they may do
    def who(self, ask: dict) -> str | None:
        try:
            return self.races.identify(ask)
        except Refused:
            return None

    def status(self, ask: dict) -> dict:
        who = self.who(ask if isinstance(ask, dict) else {})
        return {
            "needs_invite": self.races.codes is not None,
            "signed_in": who is not None,
            "reads": bool(self.reader and who),
            "reads_when_signed_in": bool(self.reader),
            "reader": self.reader if self.reader and who else None,
            "can_create": bool(who or self.open_create),
            "creates_left": self.ledger.uses_left("creates", who or "public", self.creates_per_code),
        }

    # ---- the steps
    def tests(self) -> dict:
        if self.offered is None:
            known = blueprint.library()
            out = []
            for pkg in packages.catalog().values():
                if pkg.ref in known and pkg.status.get("status") != "retired":
                    about = first_sentence(pkg.manifest.get("description", ""))
                    out.append({"ref": pkg.ref, "name": pkg.manifest["name"], "about": about})
            self.offered = {"tests": out}
        return self.offered

    def _questions(self, talk: session.ForkSession, ref: str) -> dict:
        chosen = talk.choose(ref)
        return {
            "ref": ref,
            "name": chosen["name"],
            "about": first_sentence(chosen["description"]),
            "questions": chosen["questions"],
            "not_covered": chosen["not_covered"],
            "unusable": chosen["unusable"],
            "places": blueprint.places(talk.bp),
        }

    def describe(self, ask: dict) -> dict:
        said = " ".join(text(ask, "description").replace(NOT_TEXT, "").split())
        if not said:
            raise Refused(400, "Describe the flow you want to test, in a sentence or two.")
        if len(said) > MAX_DESCRIPTION:
            raise Refused(400, f"Keep the description under {MAX_DESCRIPTION} characters.")
        who, reader, provider = self.who(ask), None, None
        if self.reader and who:
            provider = providers.parse(self.reader)[0]
            try:  # no budget, no reads left or no reader: the description's words still match
                self.ledger.hold_small(self.read_usd, provider, who)
                try:
                    if self.ledger.left_for_code(who) is None:  # with a budget of its own, money is the limit
                        self.ledger.use("reads", who, self.reads_per_code)
                    reader = self.make_reader()
                except Exception:
                    self.ledger.settle_small(self.read_usd, 0.0, provider)
                    raise
            except Exception as e:  # noqa: BLE001  the page works without a reader
                if not isinstance(e, Refused):
                    runner.say(f"  [serve] the reader could not start: {type(e).__name__}")
        talk = session.ForkSession(reader=reader, known=self.known)
        try:
            found = talk.describe(said)
        finally:
            if reader:
                self.ledger.settle_small(self.read_usd, reader.spent_usd, provider)
        # Tests that match the description's words better than any test with open choices, but declare none
        # themselves: the page names them, and does not pass an adaptable test off as the closest one.
        closer = []
        for m in found["matches"]:
            if m["choices"]:
                break
            closer.append({"ref": m["ref"], "name": m["name"], "matched": m["matched"]})
        out = {
            "matches": [
                {"ref": m["ref"], "name": m["name"], "about": first_sentence(m["description"]), "matched": m["matched"]}
                for m in found["forkable"]
            ],
            "closer": closer[:3],
            "proposed": found["proposed"],
            "why": found["why"],
            "read_by": found["read_by"],
            "note": found["note"],
            "test": None,
        }
        if found["proposed"]:
            out["test"] = self._questions(talk, found["proposed"])
        return out

    def _forkable(self, ask: dict) -> str:
        ref = text(ask, "ref")
        if ref not in {t["ref"] for t in self.tests()["tests"]}:
            raise Refused(400, "Choose one of the tests this page offers.")
        return ref

    def choose(self, ask: dict) -> dict:
        return self._questions(session.ForkSession(known=self.known), self._forkable(ask))

    def _settle(self, ask: dict) -> tuple[session.ForkSession, dict]:
        """A conversation brought to the values in the request: the session, and what is wrong with any value."""
        talk = session.ForkSession(known=self.known)
        talk.choose(self._forkable(ask))
        values = ask.get("values")
        if not isinstance(values, dict):
            raise Refused(400, "Send the values as an object.")
        return talk, talk.fill(values)

    def review(self, ask: dict) -> dict:
        talk, problems = self._settle(ask)
        look = talk.review()
        sets = " ".join(f"--set {c['name']}={c['to']}" for c in look["changed"])
        return {
            "values": look["values"],
            "problems": problems,
            "broken": look["broken"],
            "changed": look["changed"],
            "shown": None if look["broken"] else blueprint.shown(talk.bp, talk.values),
            "command": f"uv run gladiator fork {talk.pkg.ref} --to yourname/your-test {sets}".strip(),
        }

    def create(self, ask: dict) -> dict:
        who = self.who(ask)
        if not (who or self.open_create):
            raise Refused(403, "Creating a test here is open to signed-in visitors for now.")
        who = who or "public"
        talk, problems = self._settle(ask)
        if problems or talk.review()["broken"]:
            raise Refused(400, "Some values are not allowed. Go back and check your choices.")
        owner, name = (
            session.slug(text(ask, "owner").replace(NOT_TEXT, ""))[:40],
            session.slug(text(ask, "name").replace(NOT_TEXT, ""))[:40],
        )
        if not owner or not name:
            raise Refused(400, "Give the test a name, and your name or team: each needs a letter or a digit.")
        if owner in session.RESERVED_OWNERS:
            raise Refused(400, f'"{owner}" is the library\'s own name. Use your own name or team.')
        if not self.races.busy.acquire(blocking=False):
            raise Refused(409, "The runner is busy with a race or another test being checked. Try again in a minute.")
        try:
            self.ledger.use("creates", who, self.creates_per_code)
        except Refused:
            self.races.busy.release()
            raise
        job_id = secrets.token_urlsafe(12)
        job = {
            "state": "checking",
            "level": None,
            "number": 0,
            "of": 0,
            "started": time.time(),
            "id": f"{owner}/{name}",
        }
        with self.lock:
            self._forget_old()
            while len(self.jobs) >= MAX_JOBS:
                del self.jobs[min(self.jobs, key=lambda k: self.jobs[k]["started"])]
            self.jobs[job_id] = job

        def on_level(level, number, of):
            job.update(level=level, number=number, of=of)

        def work():
            try:
                label = " ".join(text(ask, "name").split())[:60] or None
                result, archive = blueprint.fork_archive(
                    talk.pkg, talk.bp, f"{owner}/{name}", talk.values, label, self.levels, on_level
                )
                if result["ok"]:
                    job.update(
                        state="created",
                        ref=result["ref"],
                        forked_from=result["forked_from"],
                        changed=result["changed"],
                        fingerprint=result["fingerprint"][:12],
                        checked=plain_summary(result["levels"]),
                        suite=result["written"]["suite"],
                        archive=archive,
                    )
                else:
                    found = plain_problems(result.get("levels") or {}) or result["problems"]
                    job.update(state="refused", problems=found)
            except Exception as e:  # noqa: BLE001  tell the visitor; nothing was written anywhere
                # its kind only: an error's words can hold whatever the request sent, or a path on this machine
                runner.say(f"  [serve] a test check failed: {error_kind(e)}")  # first: the page is told next
                job.update(state="failed", problems=[type(e).__name__])
            finally:
                job["seconds"] = round(time.time() - job["started"], 1)
                self.races.busy.release()

        threading.Thread(target=work, daemon=True).start()
        return {"job": job_id}

    def _forget_old(self):
        """A created test waits here for its download for JOB_MINUTES, then it is gone from this server."""
        now = time.time()
        for old in [k for k, j in self.jobs.items() if now - j["started"] > JOB_MINUTES * 60]:
            del self.jobs[old]

    def job(self, job_id: str) -> dict:
        with self.lock:
            self._forget_old()
        job = self.jobs.get(job_id)
        if not job:
            raise Refused(404, "That test is no longer waiting here. Create it again.")
        out = {k: v for k, v in job.items() if k not in ("archive", "started")}
        out["seconds"] = job.get("seconds", round(time.time() - job["started"], 1))
        out["download"] = bool(job.get("archive"))
        out["kept_minutes"] = JOB_MINUTES
        return out

    def download(self, job_id: str) -> tuple[str, bytes]:
        with self.lock:
            self._forget_old()
        job = self.jobs.get(job_id) or {}
        if not job.get("archive"):
            raise Refused(404, "That test is no longer waiting here. Create it again.")
        return job["ref"].replace("/", "-").replace("@", "-") + ".zip", job["archive"]


FORK_POSTS = ("/fork/status", "/fork/describe", "/fork/choose", "/fork/review", "/fork/create")
STATIC = {
    "/build": ("build.html", "text/html; charset=utf-8"),
    "/tokens.css": ("tokens.css", "text/css; charset=utf-8"),  # the Gladiator Bench look: design/tokens.css
    "/build.css": ("build.css", "text/css; charset=utf-8"),
    "/build.js": ("build.js", "text/javascript; charset=utf-8"),
}
# The Gladiator Bench fonts (the home page's, SIL Open Font License 1.1, licences beside them in pages/fonts/), for
# the front page and the build page. Served from here, so neither page loads anything from anywhere else.
FONTS = {f"/fonts/{name}": name for name in ("archivo-latin.woff2", "inter-latin.woff2", "jetbrainsmono-latin.woff2")}
# The calls the assistant connection answers at /api/<call> (engine/hosted.py's CALLS; a test keeps the two the same).
API_CALLS = ("list_tests", "read_requirements", "check_design", "create_test", "get_result", "get_download_link")
# Every address this runner answers (security, Dec 24 2026, L2): the log prints one of these as it is, or a shape below,
# and anything else as "(unknown address)". A path is whatever a caller typed, so it can carry a key (an assistant's
# /mcp/<key>, or the same in other capitals), an invite or words meant to look like a log line of ours.
KNOWN_ADDRESSES = frozenset(
    ("/", "/options", "/health", "/races", "/race", "/signin", "/robots.txt", "/api", "/mcp", "/space/download")
    + ("/fork/tests", "/fork/job", "/fork/download")
    + FORK_POSTS
    + tuple(STATIC)
    + tuple(FONTS)
    + tuple(f"/api/{call}" for call in API_CALLS)  # only the calls the assistant connection answers (L2 R3)
)
KNOWN_SHAPES = re.compile(r"/records/[0-9]{8}-[0-9]{6}-[0-9a-f]{6}(/operator)?")


def logged_address(path: str) -> str:
    """The address a request asked for, as the log may print it: known, or a stand-in."""
    if path.startswith("/mcp/"):
        return "/mcp/(key)"  # an assistant that can send no header carries its key in the address
    if path in KNOWN_ADDRESSES or KNOWN_SHAPES.fullmatch(path):
        return path
    return "(unknown address)"


error_kind = runner.error_kind  # an error's kind and place, never its words


class Server(ThreadingHTTPServer):
    """The runner's HTTP server. A request that fails in a way no handler caught is logged by its error's kind and
    place only: the standard server prints the whole traceback, error words and all."""

    def handle_error(self, request, client_address):
        e = sys.exc_info()[1]
        runner.say(f"  [serve] a request failed: {error_kind(e) if e is not None else 'unknown error'}")


# The page loads nothing from anywhere else and may only talk to this server.
PAGE_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'; "
    "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


# What a person gets who opens the runner's own address in a browser. The runner is where a page sends its
# races, not a page to read, so "/" says that and points to the page that races here (--page) instead of
# answering "Not found.". It carries no script and loads only this runner's own fonts; its style is its own.
FRONT_POLICY = (
    "default-src 'none'; style-src 'unsafe-inline'; font-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'"
)
LEDGER_HOWTO = "https://github.com/Loothore907/gladiator-ledger#race-two-models-live-with-your-own-api-key"
PAGE_ADDRESS = re.compile(r"https?://[A-Za-z0-9.-]+(:\d{1,5})?(/[A-Za-z0-9._~/-]*)?")


# A runner is a tool, not a page to find in search: every answer asks search engines to leave it out, and its
# robots.txt asks the same of every crawler (gladiatorbench.com and Ledger are the pages meant to be found).
ROBOTS_TXT = b"User-agent: *\nDisallow: /\n"
NOT_FOR_SEARCH = "noindex, nofollow"


def front_page(page: str | None = None) -> bytes:
    """The runner's own address, for a person: what this is and where its races can be read. `page` is the
    address its operator named (--page), written as given; with none it says how a page is set up. It does not
    say that a race can be started there: that depends on what the runner takes (an invite, a visitor's key)."""
    if page:
        link = f'<a href="{html.escape(page)}">{html.escape(page)}</a>'
        where = f'<p class="go">Finished races run here are on record at {link}.</p>'
    else:
        where = (
            "<p>Races are started from a page that uses this runner. Ledger does: "
            f'<a href="{LEDGER_HOWTO}">its README has the two commands</a>.</p>'
        )
    return (PAGES / "front.html").read_text(encoding="utf-8").replace("<!-- where -->", where).encode("utf-8")


def origin_of(url: str | None) -> str | None:
    """The origin a browser names for a page at `url` (scheme, host and any port), or None for no address."""
    match = re.match(r"(https?://[^/?#]+)", (url or "").strip())
    return match.group(1).lower() if match else None


def handler_for(
    races: Races, forks: Forks | None = None, spaces=None, page: str | None = None, public_url: str | None = None
):
    """`spaces`: the assistant connection (engine/hosted.py `Spaces`), which answers /mcp, /api and
    /space/download itself. None: this runner does not offer it. `page`: the page that races here (--page),
    which the runner's own address points a person to. `public_url`: the address this runner is reached at
    (--public-url); its own pages (the build page) may post here from it."""
    own_origin = origin_of(public_url)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        # A caller that opens a connection and then sends nothing, or stops reading, is dropped: the host lets
        # only so many requests in at a time, and a few silent ones must not fill every place. A race's stream
        # is never silent this long (HEARTBEAT_S), and the race itself does not depend on its viewer.
        timeout = REQUEST_TIMEOUT_S

        def end_headers(self):  # every answer, whoever writes it (the assistant connection and a race's stream too)
            self.send_header("X-Robots-Tag", NOT_FOR_SEARCH)
            super().end_headers()

        def log_message(self, fmt, *args):
            """One short line per request: the method, the address and the status. Never a body or a query (they
            carry codes and invites), and never an address this runner does not answer (`logged_address`): only a
            known method, a known address and a number are printed."""
            command = getattr(self, "command", None)
            command = command if command in ("GET", "POST", "DELETE", "OPTIONS", "HEAD") else "?"
            path = logged_address(str(getattr(self, "path", "") or "").split("?")[0])
            # The status is the request line's neighbour in a request's line and the first value in an error's;
            # the request line is the caller's own text, so only the status's place is read, and only three digits.
            at = 1 if str(fmt).startswith('"%s"') else 0
            status = str(args[at]) if len(args) > at else ""
            status = status if re.fullmatch(r"[0-9]{3}", status) else ""
            if path != "/fork/job":  # the page asks every second while a test is checked
                runner.say(f"  [serve] {command} {path} {status}")

        def _cors(self):
            origin = self.headers.get("Origin")
            if origin and races.allows(origin):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

        def _json(self, status: int, value: dict):
            data = json.dumps(value, ensure_ascii=False, default=str).encode("utf-8", "replace")
            self.send_response(status)
            self._cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _bytes(self, data: bytes, content_type: str, extra: dict | None = None):
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")  # an invitation link must not leak onward
            for name, value in (extra or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def do_DELETE(self):  # an assistant closing its connection; nothing else is ever deleted here
            path = self.path.split("?")[0]
            if spaces and spaces.handles(path):
                return spaces.answer(self, "DELETE")
            self._json(404, {"error": "Not found."})

        def do_GET(self):
            path, _, query = self.path.partition("?")
            asked = dict(pair.split("=", 1) for pair in query.split("&") if "=" in pair)
            if spaces and spaces.handles(path):
                return spaces.answer(self, "GET")
            if path == "/":  # a person who opened the runner's address: say what it is and where to go
                self._bytes(front_page(page), "text/html; charset=utf-8", {"Content-Security-Policy": FRONT_POLICY})
            elif path == "/options":
                self._json(200, races.options())
            elif path == "/health":
                self._json(200, races.health())
            elif path == "/races":
                self._json(200, races.races_run())
            elif path.startswith("/records/"):  # one filed race: its sealed record, or its answer key
                try:
                    name = path[len("/records/") :]
                    if name.endswith("/operator"):
                        self._json(200, races.answer_key(name[: -len("/operator")]))
                    else:
                        self._json(200, races.sealed_record(name))
                except Refused as no:
                    self._json(no.status, {"error": no.reason})
            elif path == "/robots.txt":
                self._bytes(ROBOTS_TXT, "text/plain; charset=utf-8")
            elif path in FONTS:
                self._bytes((PAGES / "fonts" / FONTS[path]).read_bytes(), "font/woff2")
            elif forks and path in STATIC:
                name, content_type = STATIC[path]
                self._bytes((PAGES / name).read_bytes(), content_type, {"Content-Security-Policy": PAGE_POLICY})
            elif forks and path == "/fork/tests":
                self._json(200, forks.tests())
            elif forks and path in ("/fork/job", "/fork/download"):
                try:
                    if path == "/fork/job":
                        return self._json(200, forks.job(asked.get("id", "")))
                    name, data = forks.download(asked.get("id", ""))
                    self._bytes(data, "application/zip", {"Content-Disposition": f'attachment; filename="{name}"'})
                except Refused as no:
                    self._json(no.status, {"error": no.reason})
            else:
                self._json(404, {"error": "Not found."})

        def do_POST(self):
            path = self.path.split("?")[0]
            if spaces and spaces.handles(path):
                return spaces.answer(self, "POST")
            if path not in ("/race", "/signin") and not (forks and path in FORK_POSTS):
                self.close_connection = True  # its body is not read: it must not be taken for the next request
                return self._json(404, {"error": "Not found."})
            # A browser sends a plain POST from any page at all without asking first, and the visitor's own
            # address goes with it: so any page could start races here, own-key races included, counted against
            # each of its visitors. A request that names the page it came from is served only for a page this
            # runner allows (--origin), or one of its own pages (--public-url), invites or not. A program names
            # no page and is served. Both are refused before the body is read, so before any key is.
            origin = self.headers.get("Origin")
            if origin is not None and not (races.allows(origin) or (own_origin and origin.lower() == own_origin)):
                self.close_connection = True  # its body is not read: it must not be taken for the next request
                return self._json(403, {"error": "This page may not start anything on this runner."})
            # Only JSON. A browser sends JSON from another page only after asking the runner, and the runner says
            # yes only to the pages it allows (`_cors`); a form or text/plain body it sends without asking.
            if not JSON_TYPE.fullmatch((self.headers.get("Content-Type") or "").strip()):
                self.close_connection = True  # its body is not read: it must not be taken for the next request
                return self._json(415, {"error": "Send JSON, with the header Content-Type: application/json."})
            try:
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = -1  # not a number: refused like any other length this runner does not read
                if not 0 < length <= MAX_BODY:
                    self.close_connection = True  # its body is not read: it must not be taken for the next request
                    raise Refused(400, "Send a small JSON object.")
                ask = json_body(self.rfile.read(length))
                if path == "/signin":  # an invite (or a session to renew) for a session token
                    return self._json(200, races.sign_in(ask))
                if path in FORK_POSTS:
                    if not isinstance(ask, dict):
                        raise Refused(400, "Send a JSON object.")
                    return self._json(200, getattr(forks, path.rsplit("/", 1)[1])(ask))
                races.check(ask)  # refuse a bad request with a plain answer, before any stream opens
            except Refused as no:
                return self._json(no.status, {"error": no.reason})

            events: queue.Queue = queue.Queue()
            result: dict = {}
            # whose request this is, for the count of races a visitor pays for with their own key
            named = (self.headers.get(races.client_header) or "").strip() if races.client_header else ""
            client = named[:64] or self.client_address[0]
            gone = threading.Event()  # set once the viewer has left: a race still waiting for a place is dropped

            def play():
                try:
                    result["sealed"], result["operator"] = races.run(ask, events.put, client, gone)
                except Refused as no:
                    result["refused"] = no
                except Exception as e:  # noqa: BLE001  report it to the viewer; the ledger already counted the cap
                    # Never its words (security, Dec 24 2026, L2 R1): on a race this runner pays for no visitor's key
                    # is in it to take out, so an error that repeated our own key would reach the viewer. The viewer
                    # gets its kind; the runner's log gets its kind and place, for whoever mends it (Dec 25, N1).
                    result["error"] = type(e).__name__
                    runner.say(f"  [serve] a race broke: {error_kind(e)}")
                finally:
                    events.put(None)

            worker = threading.Thread(target=play, daemon=True)
            worker.start()
            # wait for the first sign of life so a refusal (busy, limit reached) is still a plain answer
            first = events.get()
            if first is None and "refused" in result:
                return self._json(result["refused"].status, {"error": result["refused"].reason})

            self.send_response(200)
            self._cors()
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

            def send(kind: str, value) -> bool:
                try:
                    data = json.dumps(value, separators=(",", ":"), ensure_ascii=False, default=str)
                    self.wfile.write(f"event: {kind}\ndata: {data}\n\n".encode())
                    self.wfile.flush()
                    return True
                except OSError:
                    return False  # the viewer left; the match still finishes and is still counted

            listening, event = True, first
            batch = (ask.get("runs") or 1) > 1  # a batch streams its attempts, not every step of each
            quiet_since = time.time()
            while event is not None:
                if listening and batch and event["event"] == "step":
                    # a batch is too much to watch call by call, but a viewer must see it move: the bare step
                    slim = {k: event.get(k) for k in ("event", "side", "attempt", "turn", "tool_name")}
                    listening = send("step", slim)
                    quiet_since = time.time()
                elif listening:
                    listening = send(event["event"], event)
                    quiet_since = time.time()
                elif listening and time.time() - quiet_since > HEARTBEAT_S:
                    # steps are happening but a batch does not send them: still keep the stream from going silent
                    try:
                        self.wfile.write(b": still running\n\n")
                        self.wfile.flush()
                    except OSError:
                        listening = False
                    quiet_since = time.time()
                while True:
                    try:
                        event = events.get(timeout=HEARTBEAT_S)
                        break
                    except queue.Empty:  # a model is thinking, or the race waits its turn: keep the stream open
                        if listening:
                            try:
                                self.wfile.write(b": still running\n\n")
                                self.wfile.flush()
                            except OSError:
                                listening = False
                        if not listening:
                            gone.set()
            if "refused" in result:  # refused after its stream opened: it waited in line, or it never played
                send("failed", {"error": result["refused"].reason})
            elif "error" in result:
                send("failed", {"error": result["error"]})
            elif "sealed" in result and batch:  # the facts of the batch; its sealed record stays on the runner
                send("batch", {"batch": batch_summary(result["sealed"])})
            elif "sealed" in result:
                # the answer key goes to the viewer under the rule the records route applies: fresh worlds only
                key = result["operator"] if fresh_worlds_only(result["sealed"]) else None
                send("record", {"record": result["sealed"], "operator": key})

    return Handler


def serve(
    races: Races,
    host: str,
    port: int,
    forks: Forks | None = None,
    spaces=None,
    page: str | None = None,
    public_url: str | None = None,
) -> Server:
    if races.codes is None and host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("Refusing to listen beyond this machine without access codes (set GLADIATOR_RACE_CODES).")
    if page and not PAGE_ADDRESS.fullmatch(page):
        raise SystemExit(
            f"--page takes the web address of the page that races here, e.g. https://example.org/ (got {page!r})"
        )
    if public_url and not PAGE_ADDRESS.fullmatch(public_url):
        raise SystemExit(
            f"--public-url takes this runner's web address, e.g. https://race.example.org (got {public_url!r})"
        )
    return Server((host, port), handler_for(races, forks, spaces, page, public_url))
