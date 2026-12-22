"""Candidate extraction from the OWNER's own words (English + Persian).

Deterministic on purpose: it works the same in CLOUD BEST, LOCAL PRIVATE and
OFFLINE ONLY, needs no model call, and cannot be steered by retrieved
documents or web pages, because it is only ever given the owner's message
(never Sam's reply, Knowledge passages or tool output).

It proposes; it never stores. ``policy`` and ``engine`` decide.
"""

from __future__ import annotations

import re

from sam.lifememory.models import (
    GLOBAL,
    Candidate,
    Domain,
    Importance,
    Kind,
    Temporal,
    norm,
    slug,
)

_I = re.IGNORECASE


def _fa(pattern: str) -> re.Pattern[str]:
    """Persian writing joins word parts with ZWNJ (U+200C) or spaces."""

    return re.compile(
        pattern.replace(r"\s*", "[\\s\u200c]*").replace(r"\s+", "[\\s\u200c]+"), re.S
    )


# --- explicit memory intent ------------------------------------------------
_EXPLICIT = re.compile(
    r"^\s*(?:sam[,،]?\s*)?(?:please\s+|pls\s+)?"
    r"(?:remember(?:\s+this)?|don'?t\s+forget|do\s+not\s+forget|never\s+forget|"
    r"keep\s+(?:this\s+)?in\s+mind|make\s+a\s+note|note\s+that|for\s+future\s+reference)"
    r"\s*(?:that|:|,|-)?\s*(?P<body>.*)$",
    _I | re.S,
)
_STANDING = re.compile(
    r"^\s*(?:sam[,،]?\s*)?(?P<lead>from\s+now\s+on|going\s+forward|always|never|in\s+future)"
    r"\b\s*[,:]?\s*(?P<body>.+)$",
    _I | re.S,
)
_EXPLICIT_FA = _fa(
    r"^\s*(?:سام[،,]?\s*)?(?:لطفا\s*)?"
    r"(?:یادت\s*باشه|یادت\s*نره|به\s*خاطر\s*بسپار|اینو\s*یادت\s*باشه|"
    r"در\s*نظر\s*داشته\s*باش|یادداشت\s*کن)"
    r"\s*(?:که|:|،)?\s*(?P<body>.*)$"
)
_STANDING_FA = _fa(
    r"^\s*(?:سام[،,]?\s*)?(?P<lead>از\s*این\s*به\s*بعد|همیشه|هیچ\s*وقت)\s*[،,:]?\s*(?P<body>.+)$"
)

# --- corrections (high-value workflow/style preferences) --------------------
_CORRECTION = re.compile(
    r"(?:don'?t|do\s+not|stop|quit)\s+(?:keep\s+)?ask(?:ing)?\s+(?:me\s+)?(?P<what>[^.!?]*)"
    r"|(?:no[,.]?\s+)?(?:don'?t|do\s+not)\s+do\s+it\s+like\s+that"
    r"|this\s+is\s+how\s+i\s+want\s+it"
    r"|i\s+(?:already\s+)?told\s+you\s+(?:not\s+to|to)\b",
    _I,
)
_CORRECTION_FA = _fa(
    r"دیگه\s*(?:از\s*من|ازم)\s*نپرس|اینطوری\s*نه|این\s*جوری\s*نه|اینطوری\s*می\s*خوام"
)

# --- passive statements -----------------------------------------------------
_PREFER = re.compile(
    r"\bi\s+(?:really\s+|much\s+|generally\s+)?(?P<verb>prefer|like|love|enjoy|hate|dislike|"
    r"can'?t\s+stand|don'?t\s+like|do\s+not\s+like|would\s+rather|'d\s+rather)\b\s+(?P<obj>[^.!?؟]{3,160})",
    _I,
)
# "I want short answers", "keep your replies brief", "give me detailed responses".
_ANSWER_STYLE = re.compile(
    r"\b(?:answers?|repl(?:y|ies)|responses?)\b[^.!?؟]{0,40}\b(?:short|concise|brief|detailed|long)\b"
    r"|\b(?:short|concise|brief|detailed|long(?:er)?)\s+(?:answers?|repl(?:y|ies)|responses?)\b"
    r"|جواب\S*\s+(?:کوتاه|مختصر|کامل)",
    _I,
)
_PREFER_FA = _fa(
    r"(?P<obj>[^.!?؟]{2,120}?)\s*(?P<verb>رو\s*ترجیح\s*می\s*دم|ترجیح\s*می\s*دم|"
    r"دوست\s*دارم|خوشم\s*میاد|خوشم\s*نمیاد|بدم\s*میاد|دوست\s*ندارم)"
)
_STYLE_SIGNAL = re.compile(
    r"\b(?P<sig>(?:be\s+)?(?:more\s+)?(?:concise|brief|shorter)|too\s+long|keep\s+it\s+short|"
    r"tl;?dr|more\s+detail(?:ed)?|explain\s+in\s+persian|in\s+persian\s+please|"
    r"in\s+english\s+please|less\s+verbose|just\s+do\s+it|stop\s+explaining)\b",
    _I,
)
_STYLE_SUBJECT = (
    (
        re.compile(r"concise|brief|short|too long|tl;?dr|less verbose", _I),
        "style:length",
        "Prefers concise responses.",
    ),
    (re.compile(r"more detail", _I), "style:length", "Prefers detailed responses."),
    (
        re.compile(r"persian|فارسی", _I),
        "style:language",
        "Prefers explanations in Persian.",
    ),
    (
        re.compile(r"english|انگلیسی", _I),
        "style:language",
        "Prefers explanations in English.",
    ),
    (
        re.compile(r"just do it|stop explaining", _I),
        "style:action",
        "Prefers direct action over long explanations.",
    ),
)
_RELATION_WORDS = (
    "friend|best friend|wife|husband|partner|girlfriend|boyfriend|brother|sister|mother|mom|"
    "mum|father|dad|son|daughter|cousin|uncle|aunt|colleague|coworker|co-worker|manager|boss|"
    "cofounder|co-founder|mentor|teacher|client|neighbour|neighbor|roommate|doctor"
)
_RELATION = re.compile(
    rf"\b(?i:my)\s+(?P<rel>(?i:{_RELATION_WORDS}))[,\s]+(?P<name>[A-Z][\w-]{{1,30}})\b(?P<rest>[^.!?؟]*)"
)
_RELATION_REV = re.compile(
    rf"\b(?P<name>[A-Z][\w-]{{1,30}})\s+(?i:is\s+my)\s+(?P<rel>(?i:{_RELATION_WORDS}))\b(?P<rest>[^.!?؟]*)"
)
_RELATION_FA = _fa(
    r"(?P<rel>دوستم|همکارم|برادرم|خواهرم|مادرم|پدرم|همسرم|مدیرم|استادم)\s+(?P<name>[^\s،,.]{2,30})(?P<rest>[^.!?؟]*)"
)
_EVENT = re.compile(
    r"\bi(?:'ve|\s+have)?\s+(?:just\s+|recently\s+|finally\s+)?(?P<verb>got|started|moved|finished|"
    r"graduated|married|had|lost|joined|left|quit|launched|bought|passed|won|completed|signed|"
    r"accepted|became|been\s+preparing\s+for|am\s+preparing\s+for|'m\s+preparing\s+for)\b"
    r"(?P<rest>[^.!?؟]{3,200})",
    _I,
)
_UPCOMING = re.compile(
    r"\b(?:i\s+have|i'?ve\s+got|there'?s)\s+(?:an?\s+)?(?:important\s+|big\s+)?"
    r"(?P<what>presentation|interview|exam|meeting|trip|deadline|appointment|talk|launch|"
    r"demo|wedding|surgery|move)\b(?P<rest>[^.!?؟]{0,160})",
    _I,
)
_GOAL = re.compile(
    r"\b(?:my\s+(?:main\s+|big\s+)?goal\s+is|i\s+want\s+to|i'?m\s+trying\s+to|i\s+plan\s+to|"
    r"i'?m\s+planning\s+to|i\s+hope\s+to|i'?d\s+love\s+to|i\s+aim\s+to)\s+(?P<what>[^.!?؟]{4,200})",
    _I,
)
_GOAL_FA = _fa(r"(?:هدفم\s+اینه\s+که|می\s*خوام\s+(?:که\s+)?)(?P<what>[^.!?؟]{4,160})")
_DECISION = re.compile(
    r"\b(?:we|i)(?:'ve|\s+have)?\s+decided\s+(?:to\s+|that\s+|on\s+)?(?P<what>[^.!?؟]{3,200})"
    r"|\b(?:let'?s|we'?re|we\s+are)\s+going\s+(?:to\s+go\s+)?with\s+(?P<what2>[^.!?؟]{2,200})"
    r"|\bdecision\s*:\s*(?P<what3>[^.!?؟]{3,200})",
    _I,
)
_DECISION_FA = _fa(r"تصمیم\s*(?:گرفتم|گرفتیم)\s*(?:که\s*)?(?P<what>[^.!?؟]{3,160})")
_FEELING = re.compile(
    r"\bi(?:'m|\s+am|\s+feel|'ve\s+been|\s+have\s+been|\s+was|\s+felt)\s+(?:feeling\s+)?"
    r"(?:a\s+bit\s+|really\s+|so\s+|quite\s+|very\s+|kind\s+of\s+)?"
    r"(?P<feel>nervous|anxious|worried|frustrated|stressed|excited|sad|happy|tired|exhausted|"
    r"overwhelmed|angry|upset|concerned|scared|afraid|lonely|proud|disappointed|annoyed|"
    r"burned\s+out|burnt\s+out)\b(?P<rest>[^.!?؟]{0,200})",
    _I,
)
_FEELING_FA = _fa(
    r"(?P<feel>استرس\s*دارم|نگرانم|ناراحتم|خسته\s*ام|خسته‌ام|عصبانیم|هیجان\s*دارم|می\s*ترسم)(?P<rest>[^.!?؟]{0,160})"
)
_ROUTINE = re.compile(
    r"\b(?:every\s+(?:morning|evening|night|day|week|weekend|monday|tuesday|wednesday|thursday|"
    r"friday|saturday|sunday)|each\s+(?:morning|day|week)|i\s+usually|i\s+normally|i\s+tend\s+to|"
    r"most\s+(?:mornings|days|evenings))\b[^.!?؟]{3,200}",
    _I,
)
_WORK = re.compile(
    r"\bi\s+(?:work\s+(?:as|at|for|in)|run\s+(?:a|my)|own\s+a|am\s+a|'m\s+a|am\s+an|'m\s+an)\s+"
    r"(?P<what>[^.!?؟]{3,160})",
    _I,
)
_WORK_NOUN = re.compile(
    r"engineer|developer|designer|founder|manager|consultant|scientist|researcher|student|"
    r"business|company|startup|clinic|doctor|lawyer|teacher|freelance|director|analyst",
    _I,
)
_PROJECT_NAME = re.compile(r"\bProject\s+(?P<name>[A-Z][\w-]{1,30})")
_PROJECT_OWN = re.compile(
    r"\b(?:my|our|the)\s+(?P<name>[A-Z][\w-]{1,30})\s+(?:project|app|codebase|repo)\b"
)
_SAM_DEV = re.compile(
    r"\bsam\b[^.!?؟]{0,40}\b(?:development|dev|project|codebase|repo|build|app\s+code|engineering)\b"
    r"|\b(?:developing|building|working\s+on|coding)\s+sam\b|\bsam\s+development\b",
    _I,
)
_WORKING_ON = re.compile(
    r"\bi'?m\s+(?:currently\s+)?(?:working\s+on|building|developing)\s+(?P<what>[^.!?؟]{3,160})",
    _I,
)
_CAREER = re.compile(
    r"\b(?:job|career|role|interview|cv|resume|promotion|salary|hiring|apply|application)\b",
    _I,
)
_HEALTH_LABEL = re.compile(
    r"\b(?:depress\w*|bipolar|adhd|ocd|ptsd|anxiety\s+disorder|disorder|diagnos\w*|"
    r"narcissis\w*|psychopath\w*|mentally\s+ill)\b",
    _I,
)
_SENTENCE = re.compile(r"(?<=[.!?؟\n])\s+")
_FA_CHARS = re.compile(r"[\u0600-\u06FF]")


def project_of(text: str) -> str | None:
    """The project a message is about, as a stable scope key."""

    if _SAM_DEV.search(text):
        return "sam"
    for pattern in (_PROJECT_NAME, _PROJECT_OWN):
        match = pattern.search(text)
        if match:
            return slug(match.group("name"))
    return None


def scope_for(project: str | None) -> str:
    return f"project:{project}" if project else GLOBAL


def _clean(text: str, limit: int = 600) -> str:
    text = " ".join(text.strip().strip(",;:-").split())
    if text and text[-1] not in ".!?؟":
        text += "."
    if text:
        text = text[0].upper() + text[1:]
    return text[:limit]


def _style_subject(text: str) -> tuple[str, str] | None:
    for pattern, subject, canonical in _STYLE_SUBJECT:
        if pattern.search(text):
            return subject, canonical
    return None


_VOICE = re.compile(r"\b(samantha|mana|ava|maya|dilara|farid|elevenlabs)\b", _I)
_ROUTINE_Q = re.compile(
    r"routine\s+questions?|ask(?:ing)?\s+(?:me\s+)?(?:for\s+)?(?:permission|confirmation)|keep\s+moving",
    _I,
)


def subject_of(text: str, domain: Domain, project: str | None) -> str | None:
    """A supersession key: a newer CURRENT memory with the same subject
    replaces the older one (it becomes SUPERSEDED, not deleted)."""

    lowered = norm(text)
    if domain is Domain.PREFERENCE:
        if _VOICE.search(text) and "voice" in lowered:
            lang = "fa" if ("persian" in lowered or "فارسی" in lowered) else "any"
            return f"voice:{lang}"
        if _ROUTINE_Q.search(text):
            return f"workflow:routine_questions:{project or 'all'}"
        style = _style_subject(text)
        if style:
            return style[0]
    if domain is Domain.WORK and re.search(
        r"\b(?:work\s+as|am\s+an?|'m\s+an?)\b", lowered
    ):
        return "work:role"
    return None


def classify(body: str, *, explicit: bool, project: str | None) -> Candidate:
    """The domain/kind/time semantics of one statement."""

    text = _clean(body)
    lowered = norm(text)
    scope = scope_for(project)
    importance = Importance.HIGH if explicit else Importance.MEDIUM
    confidence = 1.0 if explicit else 0.75

    def make(domain: Domain, kind: Kind, **kw: object) -> Candidate:
        kw.setdefault("importance", importance)
        kw.setdefault("confidence", confidence)
        kw.setdefault("scope", scope)
        kw.setdefault("subject", subject_of(text, domain, project))
        return Candidate(domain, kind, text, explicit=explicit, project=project, **kw)  # type: ignore[arg-type]

    people = tuple(
        m.group("name")
        for pattern in (_RELATION, _RELATION_REV, _RELATION_FA)
        for m in pattern.finditer(text)
    )
    if people:
        return make(
            Domain.RELATIONSHIP,
            Kind.OWNER_STATED_FACT,
            people=people,
            subject=f"person:{slug(people[0])}" if len(people) == 1 else None,
        )
    if _FEELING.search(text) or _FEELING_FA.search(text):
        # Situational and temporary; never a trait. Explicit requests keep it
        # longer, but it is still dated context, not a personality label.
        return make(
            Domain.REFLECTION,
            Kind.OWNER_STATED_FACT,
            temporal=Temporal.TEMPORARY,
            valid_days=120 if explicit else 45,
            sensitive=True,
        )
    if _DECISION.search(text) or _DECISION_FA.search(text):
        return make(Domain.DECISION, Kind.DECISION, importance=Importance.HIGH)
    if (
        _PREFER.search(text)
        or _PREFER_FA.search(text)
        or _STYLE_SIGNAL.search(text)
        or _STANDING.match(text)
        or _STANDING_FA.match(text)
        or _ROUTINE_Q.search(text)
        or _ANSWER_STYLE.search(text)
        or "prefer" in lowered
    ):
        return make(Domain.PREFERENCE, Kind.OWNER_PREFERENCE)
    if _UPCOMING.search(text):
        return make(
            Domain.LIFE_EVENT,
            Kind.LIFE_EVENT,
            temporal=Temporal.TEMPORARY,
            valid_days=75,
            importance=Importance.HIGH
            if ("important" in lowered or explicit)
            else Importance.MEDIUM,
        )
    if _EVENT.search(text):
        return make(Domain.LIFE_EVENT, Kind.LIFE_EVENT)
    if _GOAL.search(text) or _GOAL_FA.search(text):
        return make(Domain.GOAL, Kind.OWNER_STATED_FACT)
    if _ROUTINE.search(text):
        return make(Domain.ROUTINE, Kind.OWNER_STATED_FACT)
    work = _WORK.search(text)
    if work and _WORK_NOUN.search(work.group("what")):
        return make(Domain.WORK, Kind.OWNER_STATED_FACT)
    if project is not None or _WORKING_ON.search(text):
        return make(Domain.PROJECT, Kind.OWNER_STATED_FACT)
    return make(Domain.PERSONAL_CONTEXT, Kind.OWNER_STATED_FACT)


def explicit_body(message: str) -> tuple[str, bool] | None:
    """(body, standing) when the owner explicitly asks Sam to remember."""

    for pattern in (_EXPLICIT, _EXPLICIT_FA):
        match = pattern.match(message.strip())
        if match and len(match.group("body").strip()) >= 3:
            return match.group("body").strip(), False
    for pattern in (_STANDING, _STANDING_FA):
        match = pattern.match(message.strip())
        if match and len(match.group("body").strip()) >= 3:
            return message.strip(), True
    return None


def extract(message: str, *, project_hint: str | None = None) -> list[Candidate]:
    """Every memory candidate in one owner message."""

    message = message.strip()
    if not message:
        return []
    project = project_of(message) or project_hint
    explicit = explicit_body(message)
    if explicit is not None:
        body, _standing = explicit
        candidate = classify(body, explicit=True, project=project_of(body) or project)
        return [candidate]
    found: list[Candidate] = []
    for sentence in _SENTENCE.split(message):
        sentence = sentence.strip()
        if len(sentence) < 6 or is_question(sentence):
            continue
        sentence_project = project_of(sentence) or project
        if _CORRECTION.search(sentence) or _CORRECTION_FA.search(sentence):
            found.append(
                classify(sentence, explicit=False, project=sentence_project).with_(
                    domain=Domain.PREFERENCE,
                    kind=Kind.OWNER_PREFERENCE,
                    importance=Importance.HIGH,
                    confidence=0.9,
                    correction=True,
                    subject=subject_of(sentence, Domain.PREFERENCE, sentence_project),
                )
            )
            continue
        style = _STYLE_SIGNAL.search(sentence)
        if style and not _PREFER.search(sentence):
            subject = _style_subject(sentence)
            if subject is not None:
                # One "be concise" is a request, not a trait: an OBSERVED
                # pattern candidate that only counts once repeated.
                found.append(
                    Candidate(
                        Domain.PREFERENCE,
                        Kind.OBSERVED_PATTERN,
                        subject[1],
                        Importance.MEDIUM,
                        0.4,
                        subject=subject[0],
                    )
                )
            continue
        if any(
            p.search(sentence)
            for p in (
                _PREFER,
                _PREFER_FA,
                _RELATION,
                _RELATION_REV,
                _RELATION_FA,
                _EVENT,
                _UPCOMING,
                _GOAL,
                _GOAL_FA,
                _DECISION,
                _DECISION_FA,
                _FEELING,
                _FEELING_FA,
                _ROUTINE,
                _WORKING_ON,
            )
        ) or (_WORK.search(sentence) and _WORK_NOUN.search(sentence)):
            found.append(classify(sentence, explicit=False, project=sentence_project))
    return found


def is_question(message: str) -> bool:
    stripped = message.strip()
    return stripped.endswith(("?", "؟")) or bool(
        re.match(
            r"^(?:what|who|why|how|when|where|which|do|does|did|can|could|is|are)\b",
            stripped,
            _I,
        )
    )


def health_label(text: str) -> bool:
    return bool(_HEALTH_LABEL.search(text))


def career_related(text: str) -> bool:
    return bool(_CAREER.search(text))


def persian(text: str) -> bool:
    return bool(_FA_CHARS.search(text))


__all__ = [
    "career_related",
    "classify",
    "explicit_body",
    "extract",
    "health_label",
    "is_question",
    "persian",
    "project_of",
    "scope_for",
    "subject_of",
]
