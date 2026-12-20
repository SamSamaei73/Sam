"""Settings -> Language: the owner's language-lock choices.

Sam converses in English and Persian only. The owner may choose the default
conversation language and whether an EXPLICIT request ("speak Turkish") may
add one temporary language to the current conversation. Owner-bound bridge
routes only; nothing a model, a document or a guest says reaches them.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from sam.desktop.runtime import DesktopRuntime
from sam.desktop.security import owner_bridge_runtime
from sam.language.catalog import LANGUAGE_NAMES

router = APIRouter(prefix="/desktop/v1", tags=["desktop-language"])
_owner_runtime = Depends(owner_bridge_runtime)


class LanguageSetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    default_language: Literal["auto", "en", "fa"]
    allow_temporary: bool


class LanguageStatus(BaseModel):
    allowed: list[str]
    default_language: Literal["auto", "en", "fa"]
    allow_temporary: bool
    active_language: str | None = None
    temporary_language: str | None = None
    temporary_language_name: str | None = None


def _status(runtime: DesktopRuntime) -> LanguageStatus:
    settings = runtime.owner_settings
    chosen = settings.choice("language.default")
    default: Literal["auto", "en", "fa"] = (
        "en" if chosen == "en" else "fa" if chosen == "fa" else "auto"
    )
    state = runtime.language.lock.state()
    temporary = state.temporary_language
    return LanguageStatus(
        allowed=sorted(runtime.language.lock.allowed()),
        default_language=default,
        allow_temporary=settings.choice("language.allow_temporary") != "off",
        active_language=state.current,
        temporary_language=temporary,
        temporary_language_name=LANGUAGE_NAMES.get(temporary) if temporary else None,
    )


@router.post("/language", response_model=LanguageStatus)
def language_status(runtime: DesktopRuntime = _owner_runtime) -> LanguageStatus:
    return _status(runtime)


@router.post("/language/set", response_model=LanguageStatus)
def language_set(
    payload: LanguageSetRequest, runtime: DesktopRuntime = _owner_runtime
) -> LanguageStatus:
    settings = runtime.owner_settings
    settings.set_choice(
        "language.default",
        None if payload.default_language == "auto" else payload.default_language,
    )
    settings.set_choice(
        "language.allow_temporary", "on" if payload.allow_temporary else "off"
    )
    if not payload.allow_temporary:
        runtime.language.lock.begin_conversation()  # drop any temporary language
    runtime.activity.add("language", "Language settings", payload.default_language)
    return _status(runtime)


__all__ = ["router"]
