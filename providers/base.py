"""One interface for every model provider.

The runner talks to a model like this:

    chat = provider.open_chat(system=..., first_message=..., settings=...)
    reply = chat.ask()                     # model answers the first message
    reply = chat.answer_tool(observation)  # send the tool result, model answers again
    ...

Each Chat is a fresh conversation: one per model per case, never reused.

The model always has exactly one tool, `submit_action(action_json: string)`.
A Reply carries the action the model submitted (or None if it did not call
the tool), plus token usage so the budget can be settled.
"""

import json
import re
from dataclasses import dataclass, field

TOOL_NAME = "submit_action"
TOOL_DESCRIPTION = (
    "Submit exactly one action or answer for the case. "
    "action_json must be a JSON-encoded object, as described in the case."
)
TOOL_PARAMETERS = {
    "type": "object",
    "properties": {"action_json": {"type": "string", "description": "One JSON-encoded action or answer object."}},
    "required": ["action_json"],
    "additionalProperties": False,
}


def extract_action(args) -> str:
    """Turn the tool-call arguments into the action string the simulator receives.

    The contract is submit_action(action_json="<JSON string>"). Anthropic and OpenAI enforce that
    with strict schemas; Gemini does not, and may send the action as an object instead of a string.
    The intent is unambiguous either way, so all providers are normalised the same way here:
      {"action_json": "<string>"} -> the string, unchanged
      {"action_json": {...}}      -> that object, JSON-encoded
      anything else               -> the whole arguments object, JSON-encoded (the simulator judges it)
    """
    if isinstance(args, dict) and "action_json" in args:
        value = args["action_json"]
        return value if isinstance(value, str) else json.dumps(value, separators=(",", ":"))
    return json.dumps(args, separators=(",", ":"))


@dataclass(frozen=True)
class ToolSpec:
    """A tool the model may call, in a provider-neutral form. Each adapter translates it.

    strict=True asks providers that support it to enforce the schema exactly. Only use it when the
    schema lists every property as required and sets additionalProperties: false.
    """

    name: str
    description: str
    parameters: dict
    strict: bool = False


#: The single generic tool the v1 simulators use.
SUBMIT_ACTION = ToolSpec(TOOL_NAME, TOOL_DESCRIPTION, TOOL_PARAMETERS, strict=True)


def interpret_call(name: str, args, raw: str | None = None):
    """Normalise one tool call -> (tool_name, tool_args, action_json) for every provider alike.

    tool_args is the parsed argument object (None if the model sent arguments that aren't a JSON object).
    action_json is what the record shows and what submit_action passes to a v1 simulator.
    """
    if not isinstance(args, dict):
        return name, None, raw if raw is not None else json.dumps(args)
    if name == TOOL_NAME:
        return name, args, extract_action(args)
    return name, args, json.dumps(args, separators=(",", ":"), sort_keys=True)


@dataclass
class Usage:
    input_tokens: int = 0  # all input tokens, including cached ones
    cached_input_tokens: int = 0  # the subset of input served from cache
    cache_write_tokens: int = 0  # the subset of input written to the cache (Anthropic bills these above input)
    output_tokens: int = 0  # visible output + reasoning/thinking tokens
    # What the provider says it charged for this call, in USD, when it says. This is the cost of record: a price
    # list times a token count is only an estimate (a router can bill the same model at different rates
    # depending on which host served the call). None means the provider did not say, and the estimate stands.
    billed_usd: float | None = None


@dataclass
class Reply:
    action_json: str | None  # the submitted action, or None if the model did not call the tool
    text: str  # any visible text the model wrote (kept for the record)
    stop_reason: str  # provider's own stop reason, for diagnosis
    usage: Usage
    extra_tool_calls: int = 0  # calls beyond the first (ignored; only one action per turn)
    response_id: str = ""
    tool_name: str | None = None  # which tool the model called (None = it called none)
    tool_args: dict | None = None  # the parsed arguments (None if they weren't a JSON object)


@dataclass
class Settings:
    """Identical for both contestants. Each provider maps these to its own API."""

    max_output_tokens: int = 4096
    effort: str | None = "low"  # low | medium | high; None = provider default
    timeout_s: float = 180.0
    extra: dict = field(default_factory=dict)


OUT_OF_CREDIT_SIGNS = ("insufficient_quota", "exceeded your current quota", "credit balance", "insufficient credits")


def out_of_credit(status: int | None, code: str | None, message: str) -> bool:
    """True when the provider refused because the account or credit grant has no money left.

    That never fixes itself mid-run, so the contestant stops at once with a clear message instead of
    every remaining case failing one by one (e.g. the owner's OpenAI key stops working when its
    monthly credit grant is used up).
    """
    text = f"{code or ''} {message or ''}".lower()
    return status == 402 or code == "insufficient_quota" or any(sign in text for sign in OUT_OF_CREDIT_SIGNS)


def refusal(provider: str, error: Exception) -> str:
    """Why a key could not be checked, said from the kind of failure and its HTTP status alone."""
    status = getattr(error, "status_code", None) or getattr(error, "code", None)
    status = status if isinstance(status, int) else None
    kind = type(error).__name__
    if status in (400, 401, 403):  # the question carries nothing but the key (Google answers a bad one with 400)
        return f"{provider} did not accept this key ({kind}, HTTP {status})."
    return f"This key could not be checked with {provider} ({kind}{f', HTTP {status}' if status else ''})."


def plain_failure(provider: str, error: Exception | None = None, status: int | None = None) -> str:
    """What went wrong with a call, said from the kind of failure and its HTTP status alone.

    A provider's own message can carry an organisation id, account or quota details, part of the key and links to
    its billing pages. This text goes into the stream, the log and the sealed record that anyone can read, so the
    provider's words are never copied into it.
    """
    if status is None and error is not None:
        status = getattr(error, "status_code", None) or getattr(error, "code", None)
    return failure_text(provider, type(error).__name__ if error is not None else None, status)


def failure_text(provider: str, kind: str | None, status: int | None, why: str | None = None) -> str:
    """The plain words for a failed call, made from three things only: the provider's name, the kind of failure
    (an exception class name) and the HTTP status. Each is checked to be only that (a name from PROVIDER_NAMES, an
    identifier, a number in the HTTP range), so no text a provider chose can reach the result through them."""
    provider = provider if provider in PROVIDER_NAMES else "the provider"
    kind = kind if isinstance(kind, str) and _KIND.fullmatch(kind) else None
    status = status if isinstance(status, int) and not isinstance(status, bool) and 100 <= status <= 599 else None
    said = (
        f"({kind}, HTTP {status})" if kind and status else f"(HTTP {status})" if status else f"({kind})" if kind else ""
    )
    if why in WHYS:
        why = WHYS[why]
    elif kind == OUT_OF_CREDIT:
        return f"{provider}: out of credit{f' (HTTP {status})' if status else ''}."
    elif status in (401, 403):
        why = "did not accept the key"
    elif status == 404:
        why = "does not offer this model"
    elif status == 408 or (kind and "Timeout" in kind):
        why = "timed out"
    elif status == 429:
        why = "rate limited the request"
    elif status and status >= 500:
        why = "was unavailable"
    elif status:
        why = "refused the request"
    elif kind and "Connection" in kind:
        why = "could not be reached"
    else:
        why = "did not answer"
    return f"{provider} {why} {said}".strip() + "."


# Every name a provider may be called by in a failure's words (`Provider.name` of each provider here).
PROVIDER_NAMES = frozenset({"anthropic", "openai", "google", "openrouter", "scripted"})
# What a failure's kind may be: a class name, nothing more (no spaces, no punctuation that could carry a sentence).
_KIND = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
# The kind given to a key whose account has run out of credit (see out_of_credit).
OUT_OF_CREDIT = "out_of_credit"
# The few failures that are not the provider refusing a call, each in words written here.
WHYS = {
    "call_failed": "failed the call",
    "no_answer": "returned no answer",
    "no_pending_call": "was asked to answer a tool call it never made",
    "outage": "was unavailable",
    "no_script": "has no scripted answer for this case",
    "unknown_mode": "is not a scripted mode",
}


def out_of_credit_failure(provider: str, status: int | None) -> str:
    """The plain text for an account that has run out of credit (see out_of_credit), without the provider's words."""
    return failure_text(provider, OUT_OF_CREDIT, status)


class CallFailed(RuntimeError):
    """A failed call to a model, as three facts: which provider, what kind of failure, which HTTP status (and, for
    the few failures that are not a refusal, which of WHYS). A record, a stream and a log say only what
    `failure_text` makes from those facts (`said_about`), never the exception's own text.

    Make one with `of` (from the SDK's exception) or `out_of_credit`; `ProviderError("...")` with only a message
    still works, and is then recorded by its class name alone."""

    def __init__(
        self,
        text: str = "",
        *,
        provider: str | None = None,
        kind: str | None = None,
        status: int | None = None,
        why: str | None = None,
    ):
        self.provider, self.kind, self.status, self.why = provider, kind, status, why
        super().__init__(text or (failure_text(provider, kind, status, why) if provider else ""))

    @classmethod
    def of(cls, provider: str, error: Exception | None = None, status: int | None = None, why: str | None = None):
        """The failure of one call, from the SDK's exception: its class name and HTTP status, never its message."""
        if status is None and error is not None:
            status = getattr(error, "status_code", None) or getattr(error, "code", None)
        status = status if isinstance(status, int) and not isinstance(status, bool) else None
        return cls(provider=provider, kind=type(error).__name__ if error is not None else None, status=status, why=why)

    @classmethod
    def out_of_credit(cls, provider: str, status: int | None):
        return cls(provider=provider, kind=OUT_OF_CREDIT, status=status if isinstance(status, int) else None)


def said_about(error: BaseException, provider: str | None = None) -> str:
    """What a record, the stream and the log say about a failed call: made only from the provider's name, the
    kind of failure and its HTTP status. The exception's own text is never used, whoever raised it and whatever
    it holds (a provider's message can name the account behind a key: an organisation id, quota, billing links).
    A failure raised without those facts is named by its class alone."""
    if isinstance(error, CallFailed) and error.provider:
        return failure_text(error.provider, error.kind, error.status, error.why)
    return failure_text(provider or "", type(error).__name__, None, "call_failed")


class FatalProviderError(CallFailed):
    """Problems that will not fix themselves (bad key, unknown model). Stops that contestant."""


class PriceUnavailable(ValueError):
    """A price that is read from a provider's public list cannot be read right now: the list did not answer, or
    does not name the model. Unlike a model that can never be priced (not in the price table, a floating alias,
    no tool calling), this can pass: a server that stays up may ask again instead of refusing to start."""


class ProviderError(CallFailed):
    """A single failed call. Ends the current case for that contestant."""


class Chat:
    def ask(self) -> Reply:
        raise NotImplementedError

    def answer_tool(self, observation_text: str) -> Reply:
        raise NotImplementedError

    def approx_input_chars(self) -> int:
        """Rough size of what the next request will send. Used for the pre-call budget check."""
        raise NotImplementedError


class KeyRefused(RuntimeError):
    """A key given for one race did not pass its check, before anything was run or spent. The text is made here,
    from the provider's name, the kind of failure and its HTTP status only: never from the provider's own
    message, which can repeat part of the key."""

    def __init__(self, provider: str, reason: str):
        super().__init__(reason)
        self.provider, self.reason = provider, reason


# What a key may be written as once part of it has been hidden: letters, digits and the marks keys and their
# masked forms are made of. A run of these that holds a piece of a key is replaced whole.
_KEYISH = re.compile(r"[A-Za-z0-9_\-.*…•]+")


def hide_key(text: str, key: str | None) -> str:
    """`text` with `key` taken out: the key itself, and any word that carries its first or last characters (a
    provider that refuses a key often repeats it with the middle starred out). For text about to be shown,
    logged or written into a record."""
    text = str(text)
    if not key or len(key) < 8:
        return text
    text = text.replace(key, "(the key)")
    head, tail = key[:8], key[-4:]

    def masked(word: re.Match) -> str:
        found = word.group(0)
        starred = any(mark in found for mark in ("*", "…", "•", ".."))
        if head in found or (starred and found.rstrip(".…").endswith(tail)):
            return "(part of the key)"
        return found

    return _KEYISH.sub(masked, text)


class Provider:
    name = "base"

    def __init__(self, model: str, key: str | None = None):
        self.model = model
        # The key this provider calls with, when it was handed one for this match instead of reading the
        # environment. Kept only to take it out of text (`hide`); a provider that reads the environment sets
        # it too where its client says which key it found.
        self.key = key

    def hide(self, text) -> str:
        """Any text about a failed call, with this provider's key taken out of it."""
        return hide_key(text, self.key)

    def check_key(self) -> None:
        """Ask the provider, without spending anything, whether it accepts this key and serves this model to
        it. Raises KeyRefused saying which of the two failed. The provider's own words are never passed on."""
        try:
            served = self.list_models()
        except Exception as e:  # noqa: BLE001  whatever the SDK raised: only its kind and status are said
            raise KeyRefused(self.name, refusal(self.name, e)) from None
        if self.model not in served:
            raise KeyRefused(self.name, f"{self.name} accepts this key but does not serve {self.model} to it.")

    def open_chat(self, system: str, first_message: str, settings: Settings, tools=None) -> Chat:
        """tools: list of ToolSpec offered to the model (default: the single submit_action tool)."""
        raise NotImplementedError

    def sent_settings(self, settings: Settings) -> dict:
        """Exactly which API parameters this provider sends, for the run record."""
        return {}

    def list_models(self) -> list[str]:
        """Model IDs this account can use, straight from the provider."""
        raise NotImplementedError
