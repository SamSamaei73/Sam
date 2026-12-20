"""Intercept owner app commands before any language model sees them.

Wraps the agent used by chat and voice. An app command ("open VS Code") is
handled by the trusted ``AppCommandRouter`` (PermissionEngine-checked) and
answered with a short fixed sentence. Everything else goes to the agent
unchanged. Guests never reach this wrapper (the guest agent is separate).
"""

from __future__ import annotations

from typing import Any

from sam.agent.models import AgentRequest, AgentResponse, ExecutionStatus
from sam.apps.commands import AppCommandRouter
from sam.apps.service import AppActionResult

_OUTCOMES = {
    "ok": "completed",
    "confirmation_required": "confirmation requested",
    "denied": "denied",
    "not_found": "not found",
    "failed": "failed",
}


def activity_entry(result: AppActionResult) -> tuple[str, str]:
    """ONE grouped, user-facing event per app action ("Opened Downloads in
    Finder"); the PermissionEngine audit keeps the raw decision evidence."""

    app = result.app_name or "app"
    if result.status == "ok":
        label = (
            f"Opened {result.target_label} in {app}"
            if result.target_label
            else f"Opened {app}"
        )
    elif result.status == "not_found":
        label = "Open app or folder"
    else:
        label = f"Open {app}"
    return label, _OUTCOMES.get(result.status, result.status)


APP_CAPABILITY_NOTE = (
    "Sam can open Mac apps, named folders and web pages that the owner has "
    "allowed, when the owner asks directly (for example 'Open Finder' or "
    "'فایندر رو باز کن'). Never say you cannot open or control apps. If an app "
    "request did not run, tell the owner to say 'Open' and the app's name, or "
    "to allow the app in Settings, Access & Permissions, Applications. You "
    "cannot play media, type, click or change anything inside apps."
)


class AppCommandAgent:
    def __init__(
        self, inner: Any, router: AppCommandRouter, record: Any | None = None
    ) -> None:
        self.inner = inner
        self.router = router
        self.record = record

    def execute(
        self,
        request: AgentRequest,
        execution_id: str = "direct",
        *,
        response_language: str | None = None,
        context: Any = None,
        history: Any = None,
    ) -> AgentResponse:
        outcome = self.router.handle(request.message, response_language, execution_id)
        if outcome is not None:
            self.router.mark_handled(execution_id)
            if self.record is not None:
                self.record("apps", *activity_entry(outcome.result))
            return AgentResponse(
                message=outcome.message,
                execution_id=execution_id,
                status=ExecutionStatus.COMPLETED,
            )
        from sam.desktop.conversation import accepts_context

        extra: dict[str, Any] = {}
        if accepts_context(self.inner):
            extra["context"] = [*(context or ()), APP_CAPABILITY_NOTE]
        if history is not None:
            extra["history"] = history
        response: AgentResponse = self.inner.execute(
            request, execution_id, response_language=response_language, **extra
        )
        return response


__all__ = ["AppCommandAgent"]
