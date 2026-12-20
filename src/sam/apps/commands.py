"""Turn an owner's command ("open VS Code", "فایندر رو باز کن") into ONE
validated app action, then run it through ``AppControl`` (PermissionEngine).

Parsing is deterministic first. Only when a command clearly asks to open
something Sam can't resolve does the local model propose a tool call, and its
proposal is just data: the app must be an allowed, discovered app, the place
an owner-named place, the URL http(s). The model never executes anything.
"""

from __future__ import annotations

import re
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from sam.apps.access import valid_place
from sam.apps.launcher import valid_url
from sam.apps.service import AppActionResult, AppControl

_EN = re.compile(
    r"^(?:(?:hey|hi|ok)\s+)?(?:sam[,\s]+)?(?:(?:please|can you|could you)\s+)?"
    r"(?:open|launch|start|show me|bring up|go to)\s+"
    r"(?P<rest>.+?)[\s.!?]*(?:please)?[\s.!?]*$",
    re.IGNORECASE,
)
_FA = re.compile(
    # "فایندر رو باز کن", "پروژه Sam رو در VS Code باز کن"
    r"^(?:سام[،,\s]+)?(?:لطفاً\s+|لطفا\s+)?(?P<rest>.+?)\s+(?:باز|اجرا)\s*کن[\s.!؟]*$"
)
_IN = re.compile(r"^(?P<target>.+?)\s+(?:in|with|using)\s+(?P<app>.+)$", re.IGNORECASE)
_FA_IN = re.compile(r"^(?P<target>.+?)\s+(?:رو\s+|را\s+)?(?:با|توی|در)\s+(?P<app>.+)$")
MISSING_TARGET = "missing_target"
_ANY_OPEN = re.compile(
    r"\b(?:open|launch|start up|bring up)\b|باز\s*(?:ش\s*)?کن|اجرا\s*کن", re.IGNORECASE
)
# App names that are everyday words: only an explicit "<name> app" counts.
_COMMON_WORDS = frozenset(
    "notes maps music photos calendar mail books news clock home games phone "
    "preview contacts reminders weather stocks podcasts tv freeform journal "
    "passwords shortcuts chess dictionary calculator messages console terminal "
    "keynote pages numbers automator".split()
)
# Names that are files, never web addresses: documents Sam may open plus
# executable / installer / link types it never opens.
_NEVER_SUFFIXES = frozenset(
    "command sh zsh bash app pkg mpkg dmg scpt applescript webloc inetloc "
    "fileloc terminal workflow tool jar py rb pl exe bat".split()
)


def _looks_like_file(text: str) -> bool:
    name = text.strip().strip("\"'“”«»").strip()
    if not _FILE.fullmatch(name):
        return False
    suffix = name.rsplit(".", 1)[-1].lower()
    return suffix in DOCUMENT_SUFFIXES or suffix in _NEVER_SUFFIXES


_FA_PROJECT = re.compile(r"^پروژه(?:\u200c?ی)?\s+(?P<name>.+)$")
_FA_NAMES = {"سام": "Sam"}
_FILE = re.compile(r"[^/\\\x00-\x1f]{1,120}\.[A-Za-z0-9]{1,8}")
# File types Sam may open (viewers/editors only). Executables, scripts,
# installers, disk images, shortcuts and link files are never opened.
DOCUMENT_SUFFIXES = frozenset(
    "pdf txt md rtf doc docx xls xlsx csv ppt pptx key pages numbers png jpg "
    "jpeg gif heic tiff webp mov mp4 m4a mp3 wav json".split()
)
_FILE_SUFFIXES = frozenset(
    "pdf txt md doc docx xls xlsx csv ppt pptx key pages numbers png jpg jpeg gif "
    "heic mov mp4 mp3 wav zip py js ts json html rtf".split()
)
_DOMAIN = re.compile(
    r"^(?:https?://)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?$", re.IGNORECASE
)

ALIASES: dict[str, str] = {
    "vs code": "Visual Studio Code",
    "vscode": "Visual Studio Code",
    "code": "Visual Studio Code",
    "visual studio code": "Visual Studio Code",
    "chrome": "Google Chrome",
    "the browser": "Safari",
    "browser": "Safari",
    "my browser": "Safari",
    "فایندر": "Finder",
    "سافاری": "Safari",
    "کروم": "Google Chrome",
    "وی اس کد": "Visual Studio Code",
    "ویژوال استودیو کد": "Visual Studio Code",
    "پریویو": "Preview",
    "پیش‌نمایش": "Preview",
    "مرورگر": "Safari",
    "ترمینال": "Terminal",
    "اسپاتیفای": "Spotify",
    "وی‌اس کد": "Visual Studio Code",
    "وی‌اس‌کد": "Visual Studio Code",
    "تکست ادیت": "TextEdit",
}
PLACE_ALIASES: dict[str, str] = {
    "دانلودها": "Downloads",
    "دانلود": "Downloads",
    "اسناد": "Documents",
    "دسکتاپ": "Desktop",
    "پروژه سام": "Sam project",
    "پروژه‌ی سام": "Sam project",
}
_FILLER = re.compile(
    r"^(?:my|the|a)\s+|\s+(?:folder|app|application|project folder)$", re.IGNORECASE
)

Proposer = Callable[[str, list[str], list[str]], dict[str, Any] | None]


@dataclass(frozen=True)
class AppCommandOutcome:
    result: AppActionResult
    message: str


def _clean(text: str) -> str:
    text = text.strip().strip("\"'“”«»").strip()
    previous = None
    while previous != text:
        previous = text
        text = _FILLER.sub("", text).strip()
    return text


class AppCommandRouter:
    def __init__(self, control: AppControl, proposer: Proposer | None = None) -> None:
        self.control = control
        self.proposer = proposer
        # Pending CONFIRM-REQUIRED actions by confirmation id (bounded). They
        # carry no authority: approving one only lets the PermissionEngine
        # re-evaluate THIS action with the owner's recorded decision.
        self._pending: OrderedDict[str, tuple[str, str | None, str | None]] = (
            OrderedDict()
        )
        self._by_execution: OrderedDict[str, str] = OrderedDict()
        self._handled: OrderedDict[str, bool] = OrderedDict()

    # ---------------------------------------------------------- resolve

    def _apps_by_name(self) -> dict[str, str]:
        return {a.name.lower(): b for b, a in self.control.catalog.apps().items()}

    def _app(self, name: str) -> str | None:
        key = _clean(name).lower()
        by_name = self._apps_by_name()
        alias = ALIASES.get(key)
        return by_name.get(key) or (by_name.get(alias.lower()) if alias else None)

    def _place(self, name: str) -> tuple[str, str] | None:
        key = _clean(name)
        key = PLACE_ALIASES.get(key, key)
        project = _FA_PROJECT.match(key)
        if project is not None:  # "پروژه Sam" / "پروژه‌ی سام" → "Sam project"
            owner = project.group("name").strip()
            key = f"{_FA_NAMES.get(owner, owner)} project"
        places = self.control.store.places()
        for place, path in places.items():
            if (
                place.lower() == key.lower()
                or place.lower() == f"{key} project".lower()
            ):
                resolved = valid_place(path)
                if resolved is not None:
                    return place, str(resolved)
        return None

    def _file(self, name: str) -> tuple[str, str] | None:
        """An exact file name at the TOP LEVEL of an owner-approved place
        (no recursion, no hidden files, no path separators)."""

        name = name.strip().strip("\"'“”«»").strip()
        if not _FILE.fullmatch(name) or name.startswith("."):
            return None
        if name.rsplit(".", 1)[-1].lower() not in DOCUMENT_SUFFIXES:
            # Only documents: a script, app, installer, shortcut or link file
            # handed to Finder would RUN (arbitrary execution). Never.
            return None
        for path in self.control.store.places().values():
            folder = valid_place(path)
            if folder is None:
                continue
            candidate = folder / name
            if candidate.is_file() and not candidate.is_symlink():
                return name, str(candidate)
        return None

    def _browser(self) -> str | None:
        by_name = self._apps_by_name()
        allowed = self.control.store.states()
        for name in ("safari", "google chrome", "firefox", "arc"):
            bundle = by_name.get(name)
            if bundle and bundle in allowed:
                return bundle
        return by_name.get("safari")

    # ----------------------------------------------------------- parse

    def parse(
        self, text: str
    ) -> tuple[str, str | None, str | None] | None | bool | str:
        """``(bundle, target, label)``; ``None`` = not a command; ``True`` =
        an open command Sam couldn't resolve deterministically."""

        text = text.strip()
        if not text or len(text) > 200:
            return None
        en, fa = _EN.match(text), _FA.match(text)
        if en is None and fa is None:
            return self._mentioned_app(text)
        rest = (en or fa).group("rest").strip()  # type: ignore[union-attr]
        if fa is not None:
            rest = re.sub(r"\s+(?:رو|را)$", "", rest)
        split = (_IN if en else _FA_IN).match(rest)
        if split is not None:
            bundle = self._app(split.group("app"))
            if bundle is not None:
                target = split.group("target")
                place = self._place(target)
                if place is not None:
                    return bundle, place[1], place[0]
                found = self._file(target)
                if found is not None:
                    return bundle, found[1], found[0]
                url = self._url(target)
                if url is not None:
                    return bundle, url, url
                # A named target that is not an approved place, a document
                # at the top of one, or a URL: say so, never open the app
                # without it (and never ask the model to guess a path).
                return MISSING_TARGET
        bundle = self._app(rest)
        if bundle is not None:
            return bundle, None, None
        place = self._place(rest)
        if place is not None:
            finder = self._apps_by_name().get("finder")
            return (finder, place[1], place[0]) if finder else True
        found = self._file(rest)
        if found is not None:
            finder = self._apps_by_name().get("finder")
            return (finder, found[1], found[0]) if finder else True
        if _looks_like_file(rest):
            return MISSING_TARGET  # a file name that isn't in an approved place
        url = self._url(rest)
        if url is not None:
            browser = self._browser()
            return (browser, url, url) if browser else True
        return self._mentioned_app(text) or True

    def _mentioned_app(self, text: str) -> tuple[str, None, None] | None:
        """ "…my Spotify app on my Mac. Open it." — an open verb anywhere plus
        exactly ONE installed app named. Apps whose names are ordinary words
        (Notes, Music, Calendar) also need "app" next to them."""

        if not _ANY_OPEN.search(text):
            return None
        lowered = f" {text.lower()} "
        found: set[str] = set()
        names = {name: b for name, b in self._apps_by_name().items()}
        names.update(
            {
                alias: names[target.lower()]
                for alias, target in ALIASES.items()
                if target.lower() in names and len(alias) > 3
            }
        )
        for name, bundle in names.items():
            if not re.search(rf"(?<![\w]){re.escape(name)}(?![\w])", lowered):
                continue
            if name in _COMMON_WORDS and not re.search(
                rf"{re.escape(name)}\s+(?:app|application)\b", lowered
            ):
                continue
            found.add(bundle)
        return (found.pop(), None, None) if len(found) == 1 else None

    @staticmethod
    def _url(text: str) -> str | None:
        text = _clean(text)
        if not _DOMAIN.fullmatch(text):
            return None
        host = re.sub(r"^https?://", "", text, flags=re.IGNORECASE).split("/")[0]
        if host.rsplit(".", 1)[-1].lower() in _FILE_SUFFIXES:
            return None  # "notes.pdf" is a file name, never a web address
        url = (
            text
            if text.lower().startswith(("http://", "https://"))
            else f"https://{text}"
        )
        return url if valid_url(url) else None

    # ---------------------------------------------------------- handle

    def handle(
        self,
        text: str,
        language: str | None = "en",
        execution_id: str | None = None,
    ) -> AppCommandOutcome | None:
        parsed = self.parse(text)
        if parsed is None:
            return None
        if parsed == MISSING_TARGET:
            return AppCommandOutcome(
                AppActionResult("not_found"), _message("missing_target", None, language)
            )
        if parsed is True:
            if not grounded_request(text, self._apps_by_name()):
                return AppCommandOutcome(
                    AppActionResult("not_found"), _message("which_app", None, language)
                )
            parsed = self._propose(text)
            if parsed is None:
                return AppCommandOutcome(
                    AppActionResult("not_found"), _message("not_found", None, language)
                )
        assert isinstance(parsed, tuple)
        bundle, target, label = parsed
        result = self.control.launch(bundle, target, target_label=label)
        if result.status == "confirmation_required" and result.confirmation_id:
            _remember(self._pending, result.confirmation_id, (bundle, target, label))
            if execution_id is not None:
                _remember(self._by_execution, execution_id, result.confirmation_id)
        return AppCommandOutcome(result, _message(result.status, result, language))

    def mark_handled(self, execution_id: str) -> None:
        _remember(self._handled, execution_id, True)

    def handled(self, execution_id: str) -> bool:
        """Whether an app command (not the model) answered this turn: its
        reply used no Knowledge passages, so none are cited."""

        return self._handled.pop(execution_id, None) is not None

    def pending_bundle(self, confirmation_id: str) -> str | None:
        pending = self._pending.get(confirmation_id)
        return pending[0] if pending else None

    def take_confirmation(self, execution_id: str) -> str | None:
        """The confirmation a chat/voice turn produced, if any (once)."""

        return self._by_execution.pop(execution_id, None)

    def confirm(self, confirmation_id: str) -> AppActionResult | None:
        """Retry a pending action with the owner's recorded decision; the
        PermissionEngine decides again (approved, matching, unexpired)."""

        pending = self._pending.get(confirmation_id)
        if pending is None:
            return None
        bundle, target, label = pending
        result = self.control.launch(
            bundle, target, target_label=label, confirmation_id=confirmation_id
        )
        if result.status != "confirmation_required":
            self._pending.pop(confirmation_id, None)
        return result

    def _propose(self, text: str) -> tuple[str, str | None, str | None] | None:
        if self.proposer is None:
            return None
        allowed = self.control.store.states()
        apps = sorted(
            a.name for b, a in self.control.catalog.apps().items() if b in allowed
        )
        places = sorted(self.control.store.places())
        try:
            proposal = self.proposer(text, apps, places)
        except Exception:
            return None
        if not isinstance(proposal, dict):
            return None
        name, args = proposal.get("name"), proposal.get("arguments") or {}
        if not isinstance(args, dict):
            return None
        if name == "open_application" and isinstance(args.get("app"), str):
            bundle = self._app(args["app"])
            return (bundle, None, None) if bundle else None
        if name == "open_place" and isinstance(args.get("place"), str):
            place = self._place(args["place"])
            app = args.get("app")
            opener = (
                self._app(app)
                if isinstance(app, str)
                else self._apps_by_name().get("finder")
            )
            return (opener, place[1], place[0]) if place and opener else None
        if name == "open_url" and isinstance(args.get("url"), str):
            url, browser = self._url(args["url"]), self._browser()
            return (browser, url, url) if url and browser else None
        return None


_GENERIC = frozenset(
    """sam open launch start bring up please could can you would will me for my
    the a an some any it this that something software app apps application
    applications program programs thing one now just again
    سام لطفا لطفاً باز کن اجرا رو را یه یک برنامه اپ اپلیکیشن نرم افزار
    نرم‌افزار چیزی اینو اونو این اون برام برای من""".split()
)
_WORD = re.compile(r"[\w\u200c]+", re.UNICODE)


def grounded_request(text: str, app_names: Iterable[str] = ()) -> bool:
    """A model may only interpret a request that DESCRIBES something
    ("the app I use to read PDFs"). "Open software" / "open it" carry no
    meaning to ground a choice on, so Sam asks instead of guessing."""

    words = [w for w in _WORD.findall(text.lower()) if w not in _GENERIC and len(w) > 1]
    names = {n.lower() for n in app_names}
    return len(words) >= 2 or any(w in names for w in words)


def _remember(store: OrderedDict[str, Any], key: str, value: Any) -> None:
    store[key] = value
    while len(store) > 16:
        store.popitem(last=False)


def _message(status: str, result: AppActionResult | None, language: str | None) -> str:
    fa = language == "fa"
    app = result.app_name if result else None
    label = result.target_label if result else None
    if status == "ok":
        if label:
            return (
                f"{label} رو با {app} باز کردم." if fa else f"Opened {label} in {app}."
            )
        return f"{app} رو باز کردم." if fa else f"Opened {app}."
    if status == "confirmation_required":
        return (
            f"باز کردن {app} تأیید شما رو لازم داره."
            if fa
            else f"Opening {app} needs your confirmation."
        )
    if status == "denied":
        return (
            f"هنوز اجازه‌ی باز کردن {app} رو ندارم. "
            "می‌تونید در تنظیمات، بخش برنامه‌ها، اجازه بدید."
            if fa
            else f"I don't have permission to open {app} yet. You can allow it in "
            "Settings → Access & Permissions → Applications."
        )
    if status == "which_app":
        return "کدوم برنامه رو باز کنم؟" if fa else "Which app should I open?"
    if status == "missing_target":
        return (
            "اون فایل یا پوشه رو در مکان‌های مجاز پیدا نکردم."
            if fa
            else "I couldn't find that file or folder in your approved places."
        )
    if status == "failed":
        return f"نتونستم {app} رو باز کنم." if fa else f"I couldn't open {app}."
    return (
        "اون برنامه یا پوشه رو پیدا نکردم."
        if fa
        else "I couldn't find that app or folder."
    )


__all__ = ["AppCommandOutcome", "AppCommandRouter"]
