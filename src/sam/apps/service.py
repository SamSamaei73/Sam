"""Owner-approved application control, decided by the PermissionEngine.

    owner command / local-model proposal
        -> AppCommandRouter (trusted parsing + validation against the catalog)
        -> AppControl.open (PermissionRequest APPLICATION EXECUTE app:<bundle>)
        -> PermissionEngine.evaluate (the ONLY authority)
        -> MacLauncher (/usr/bin/open -b <bundle> [allowed place | http(s) URL])

A model never executes anything: it can only propose an action, which goes
through this path like any other request. Voice identity is authentication,
not authorization; per-app "confirm" grants always ask.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sam.apps.access import AccessState, AppAccessStore
from sam.apps.catalog import AppCatalog
from sam.apps.launcher import MacLauncher
from sam.permissions.engine import PermissionEngine
from sam.permissions.models import (
    DecisionOutcome,
    PermissionAction,
    PermissionGrant,
    PermissionRequest,
    PermissionResource,
    PermissionScope,
    Principal,
)
from sam.permissions.store import InMemoryPermissionStore

ORIGIN = "app_access"
Status = Literal["ok", "confirmation_required", "denied", "not_found", "failed"]


def app_scope(bundle_id: str) -> PermissionScope:
    return PermissionScope(segments=("applications", bundle_id))


@dataclass(frozen=True)
class AppActionResult:
    status: Status
    bundle_id: str | None = None
    app_name: str | None = None
    target_label: str | None = None
    confirmation_id: str | None = None
    # CDI in-app actions: the grouped, user-facing step ("Paused playback").
    action: str | None = None


class AppControl:
    def __init__(
        self,
        *,
        engine: PermissionEngine,
        grants: InMemoryPermissionStore,
        store: AppAccessStore,
        catalog: AppCatalog,
        launcher: MacLauncher,
        principal: Principal,
        clock: Callable[[], datetime],
    ) -> None:
        self.engine = engine
        self.grants = grants
        self.store = store
        self.catalog = catalog
        self.launcher = launcher
        self.principal = principal
        self.clock = clock
        self._seq = 0
        # Called after the owner changes an app's access (CDI resyncs grants).
        self.listeners: list[Callable[[], None]] = []

    # ------------------------------------------------------------ access

    def sync_grants(self) -> None:
        """Rebuild APPLICATION grants from the owner's decisions (only here)."""

        now = self.clock()
        for grant in self.grants.list_grants(principal=self.principal):
            if grant.metadata.get("origin") == ORIGIN and grant.revoked_at is None:
                self.grants.revoke_grant(grant.grant_id, now=now)
        for bundle_id, state in sorted(self.store.states().items()):
            self._seq += 1
            self.grants.create_grant(
                PermissionGrant(
                    grant_id=f"app-{self._seq:04d}",
                    principal=self.principal,
                    resource=PermissionResource.APPLICATION,
                    action=PermissionAction.EXECUTE,
                    scope=app_scope(bundle_id),
                    always_require_confirmation=state == "confirm",
                    created_at=now,
                    updated_at=now,
                    metadata={"origin": ORIGIN},
                )
            )

    def set_access(self, bundle_id: str, state: AccessState | None) -> None:
        self.store.set_state(bundle_id, state)
        self.sync_grants()
        for listener in self.listeners:
            listener()

    # ------------------------------------------------------------ action

    def authorize(
        self,
        bundle_id: str,
        verb: str,
        *,
        confirmation_id: str | None = None,
    ) -> AppActionResult:
        """PermissionEngine decision for one in-app step that rides on the
        app's own grant (e.g. Spotify playback): same scope as opening the
        app, but the confirmation is bound to ``"<App>: <verb>"`` so an
        approval for one step can never be replayed for another."""

        app = self.catalog.get(bundle_id)
        if app is None:
            return AppActionResult("not_found", bundle_id, action=verb)
        request = PermissionRequest(
            principal=self.principal,
            action=PermissionAction.EXECUTE,
            resource=PermissionResource.APPLICATION,
            scope=app_scope(bundle_id),
            reason=f"{app.name}: {verb}",
            target=f"{app.name}: {verb}",
        )
        decision = self.engine.evaluate(request, confirmation_id=confirmation_id)
        if decision.outcome is DecisionOutcome.CONFIRM_REQUIRED:
            record = decision.confirmation
            return AppActionResult(
                "confirmation_required",
                bundle_id,
                app.name,
                confirmation_id=record.confirmation_id if record else None,
                action=verb,
            )
        if decision.outcome is not DecisionOutcome.ALLOW:
            return AppActionResult("denied", bundle_id, app.name, action=verb)
        return AppActionResult("ok", bundle_id, app.name, action=verb)

    def launch(
        self,
        bundle_id: str,
        target: str | None = None,
        *,
        target_label: str | None = None,
        confirmation_id: str | None = None,
    ) -> AppActionResult:
        app = self.catalog.get(bundle_id)
        if app is None:
            return AppActionResult("not_found", bundle_id)
        request = PermissionRequest(
            principal=self.principal,
            action=PermissionAction.EXECUTE,
            resource=PermissionResource.APPLICATION,
            scope=app_scope(bundle_id),
            reason=f"Open {app.name}" + (f": {target_label}" if target_label else ""),
            target=app.name,
        )
        decision = self.engine.evaluate(request, confirmation_id=confirmation_id)
        if decision.outcome is DecisionOutcome.CONFIRM_REQUIRED:
            record = decision.confirmation
            return AppActionResult(
                "confirmation_required",
                bundle_id,
                app.name,
                target_label,
                record.confirmation_id if record else None,
            )
        if decision.outcome is not DecisionOutcome.ALLOW:
            return AppActionResult("denied", bundle_id, app.name, target_label)
        ok = self.launcher.open(bundle_id, target)
        return AppActionResult(
            "ok" if ok else "failed", bundle_id, app.name, target_label
        )


__all__ = ["AppActionResult", "AppControl", "app_scope"]
