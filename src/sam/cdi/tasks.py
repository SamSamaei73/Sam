"""Multi-step device tasks: deterministic planning into CLOSED steps.

"Open Spotify, search for Pink Floyd and play something" becomes
  open(Spotify) -> play_query("Pink Floyd")
"Open TextEdit, press cmd+n and type Hello from Sam" becomes
  open(TextEdit) -> shortcut(cmd+n) -> type("Hello from Sam")

The planner only recognises a fixed step vocabulary; any piece it cannot
parse makes the whole plan None (the request then goes the normal way). No
step carries authority: CdiRouter runs each one through CapabilityRegistry,
PermissionEngine, the bounded executor and a verifier, stopping at the first
failure, confirmation or block (OBSERVE -> ACT -> VERIFY per step).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_STEPS = 6

# A step boundary: ", then", "and then", "then", ",", or "and" when the next
# words start a new command ("search for Simon and Garfunkel" stays whole).
_VERBS = (
    r"open|launch|start|activate|switch\s+to|go\s+to|search|look\s+up|find|type|write|enter|"
    r"click|tap|double[\s-]?click|right[\s-]?click|press|hit|play|pause|stop|resume|skip|"
    r"scroll|select|choose|wait|zoom|center|centre|maximi[sz]e|move|show"
)
_SPLIT = re.compile(
    rf"\s*(?:,\s*(?:and\s+)?then\s+|\s+and\s+then\s+|;\s*|\s+then\s+|,\s*(?:and\s+)?(?=(?:{_VERBS})\b)|\s+and\s+(?=(?:{_VERBS})\b))",
    re.I,
)
_OPEN = re.compile(r"^(?:open|launch|start|activate|switch\s+to|go\s+to)\s+(?P<app>.+)$", re.I)
_SEARCH = re.compile(
    r"^(?:search|look\s+up|find)(?:\s+(?:spotify|it))?(?:\s+for)?\s+(?P<q>.+?)(?:\s+(?:on|in)\s+(?P<where>spotify|safari|the\s+browser))?$",
    re.I,
)
_PLAY_RESULT = re.compile(
    r"^play\s+(?:something|anything|it|that|the\s+(?:first|top)\s+(?:one|result|song|track)|"
    r"the\s+first|a\s+song|some(?:thing)?\s+by\s+them|one\s+of\s+(?:them|their\s+songs))$",
    re.I,
)
_MUSIC = re.compile(
    r"\b(?:soundtrack|song|songs|album|playlist|artist|band|music|ost|discography|podcast)\b",
    re.I,
)
_WAIT = re.compile(r"^wait(?:\s+(?:a\s+(?:second|moment|bit)|(?P<n>[1-5])\s+seconds?))?$", re.I)


@dataclass(frozen=True)
class Step:
    kind: str  # open | play_query | spotify_search | web_search | intent | wait
    argument: str = ""
    verb: str = ""  # for kind == "intent": the CDI executor verb
    capability: str = ""


def split(text: str) -> list[str]:
    return [p.strip(" .,!") for p in _SPLIT.split(text) if p and p.strip(" .,!")]


def music_query(query: str) -> bool:
    return bool(_MUSIC.search(query))


def plan(
    text: str,
    *,
    resolve_app: object,
    parse_intent: object,
    spotify_name: str = "spotify",
) -> list[Step] | None:
    """Steps for a multi-step request, or None (single step / unknown)."""

    pieces = split(text)
    if len(pieces) < 2 or len(pieces) > MAX_STEPS:
        return None
    steps: list[Step] = []
    app_context: str | None = None
    for piece in pieces:
        opened = _OPEN.match(piece)
        if opened:
            bundle = resolve_app(opened.group("app"))  # type: ignore[operator]
            if bundle is None:
                return None
            app_context = bundle
            steps.append(Step("open", bundle))
            continue
        wait = _WAIT.match(piece)
        if wait:
            steps.append(Step("wait", wait.group("n") or "1"))
            continue
        search = _SEARCH.match(piece)
        if search:
            query = search.group("q").strip()
            where = (search.group("where") or "").lower()
            in_spotify = (
                where == "spotify"
                or app_context == "com.spotify.client"
                or (not where and music_query(query))
            )
            steps.append(Step("spotify_search" if in_spotify else "web_search", query))
            continue
        if _PLAY_RESULT.match(piece) and steps and steps[-1].kind == "spotify_search":
            # "search for X and play something": play X's top result.
            steps[-1] = Step("play_query", steps[-1].argument)
            continue
        intent = parse_intent(piece)  # type: ignore[operator]
        if intent is None:
            return None
        if intent.verb == "play_specific":
            steps.append(Step("play_query", intent.argument or ""))
            continue
        steps.append(
            Step("intent", intent.argument or "", intent.verb, intent.capability)
        )
    # "Open Spotify" + "play music": opening is implied by playback steps.
    return steps if len(steps) >= 2 or (steps and steps[0].kind != "open") else None


__all__ = ["MAX_STEPS", "Step", "music_query", "plan", "split"]
