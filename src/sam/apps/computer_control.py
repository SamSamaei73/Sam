"""Computer-control onboarding for macOS 27.3+ (System & App Protection Override).

On macOS 27.3 an app that wants to control other apps must REQUEST it: the
documented call is ``AXIsProcessTrustedWithOptions`` with
``kAXTrustedCheckOptionTargetBundleIdentifier`` (+ the prompt option). macOS
then lists the requester in Privacy & Security → System & App Protection
Override ("Recently Requested"), where the owner chooses, per target app,
"Ask First" or "Always". The old untargeted prompt does not register an app
there, which is why Sam never appeared and could not be added by hand.

This module only ASKS and READS. macOS (and the owner) decide; an OS grant
never authorizes anything inside Sam, where PermissionEngine, per-app
allowlists and confirmations still apply to every action.
"""

from __future__ import annotations

import hashlib
import platform
import plistlib
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from sam.apps import os_permissions

ControlState = Literal[
    "not_requested", "requested", "partial", "allowed", "blocked", "unavailable"
]

# Apps Sam's workflows control. Requests are only ever made for these.
CONTROL_TARGETS: dict[str, str] = dict(
    zip(
        os_permissions.WORKFLOW_APPS,
        ("TextEdit", "Finder", "Safari", "Spotify", "VS Code", "Preview"),
        strict=True,
    )
)
PROBE_TARGET = "com.apple.TextEdit"
REQUEST_KEY = "control.requested"


@dataclass(frozen=True)
class Identity:
    app_path: str | None
    bundle_id: str | None
    signing: str  # "adhoc", "developer: <authority>", "unsigned", "unknown"
    cdhash: str | None
    requirement: str | None
    hardened_runtime: bool | None

    @property
    def stable(self) -> bool:
        return self.signing not in ("adhoc", "unsigned", "unknown")


@dataclass
class ControlStatus:
    state: ControlState
    os_version: str
    targeted_api: bool
    full_override: bool | None
    targets: dict[str, str] = field(
        default_factory=dict
    )  # bundle -> allowed|not_allowed|unknown
    requested_at: str | None = None
    probe: str | None = None
    identity: Identity | None = None
    sam_control_on: bool = False


def app_bundle(executable: str | None = None) -> Path | None:
    """The .app this backend runs inside (Sam.app/Contents/Resources/backend)."""

    for parent in Path(executable or sys.executable).resolve().parents:
        if parent.suffix == ".app" and (parent / "Contents" / "Info.plist").is_file():
            return parent
    return None


_identity_cache: dict[str, Identity] = {}


def identity(bundle: Path | None = None) -> Identity:
    bundle = bundle or app_bundle()
    if bundle is None:
        return Identity(None, None, "unknown", None, None, None)
    key = str(bundle)
    if key in _identity_cache:
        return _identity_cache[key]
    bundle_id: str | None = None
    try:
        with open(bundle / "Contents" / "Info.plist", "rb") as handle:
            value = plistlib.load(handle).get("CFBundleIdentifier")
            bundle_id = value if isinstance(value, str) else None
    except (OSError, plistlib.InvalidFileException):
        pass
    info = _codesign(["-dvv", str(bundle)])
    requirement = _codesign(["-d", "-r-", str(bundle)])
    if info is None:
        signing, cdhash, hardened = "unknown", None, None
    elif "code object is not signed" in info:
        signing, cdhash, hardened = "unsigned", None, False
    else:
        authority = re.search(r"^Authority=(.+)$", info, re.M)
        signing = (
            "adhoc"
            if "Signature=adhoc" in info
            else f"developer: {authority.group(1)}"
            if authority
            else "signed"
        )
        found = re.search(r"^CDHash=([0-9a-f]+)$", info, re.M)
        cdhash = found.group(1) if found else None
        hardened = (
            "runtime" in (re.search(r"flags=\S+\(([^)]*)\)", info) or ["", ""])[1]
        )
    designated = None
    if requirement:
        match = re.search(r"designated => (.+)$", requirement, re.M)
        designated = match.group(1).strip()[:300] if match else None
    result = Identity(str(bundle), bundle_id, signing, cdhash, designated, hardened)
    _identity_cache[key] = result
    return result


def _codesign(args: list[str]) -> str | None:
    try:
        done = subprocess.run(
            ["/usr/bin/codesign", *args], capture_output=True, text=True,
            timeout=5, check=False,
        )  # fmt: skip
    except Exception:
        return None
    return (done.stdout or "") + (done.stderr or "")


def _identity_tag(ident: Identity) -> str:
    """What a stored request is tied to: the stable signer if there is one,
    else this exact build (an ad-hoc rebuild is a new app to macOS)."""

    if ident.stable and ident.requirement:
        return "dr:" + hashlib.sha256(ident.requirement.encode()).hexdigest()[:16]
    return "cd:" + (ident.cdhash or "unknown")[:16]


def _read_request(settings: object, ident: Identity) -> str | None:
    choice = getattr(settings, "choice", None)
    value = choice(REQUEST_KEY) if callable(choice) else None
    if not isinstance(value, str) or "|" not in value:
        return None
    when, tag = value.split("|", 1)
    return when if tag == _identity_tag(ident) else None


def status(settings: object, *, probe: str | None = None) -> ControlStatus:
    os_version = platform.mac_ver()[0] or "unknown"
    ident = identity()
    choice = getattr(settings, "choice", None)
    sam_on = callable(choice) and choice("apps.control") == "on"
    if sys.platform != "darwin":
        return ControlStatus("unavailable", os_version, False, None, identity=ident)
    targeted = os_permissions.targeted_control_supported()
    full = os_permissions.full_override_allowed()
    local = {b: os_permissions.control_allowed(b) for b in CONTROL_TARGETS}
    if not full and not all(local.values()):
        # Grants made while Sam runs are only visible to a fresh process.
        fresh = os_permissions.fresh_trust(tuple(CONTROL_TARGETS))
        if fresh is not None:
            full = bool(fresh.get("all")) or full
            seen = fresh.get("targets")
            if isinstance(seen, dict):
                local = {
                    b: bool(seen.get(b)) or bool(local[b]) for b in CONTROL_TARGETS
                }
    targets: dict[str, str] = {}
    for bundle in CONTROL_TARGETS:
        allowed = local[bundle]
        targets[bundle] = (
            "unknown" if allowed is None else "allowed" if allowed else "not_allowed"
        )
    requested = _read_request(settings, ident)
    granted = sum(1 for v in targets.values() if v == "allowed")
    if full or granted == len(targets):
        state: ControlState = "allowed"
    elif granted:
        state = "partial"
    elif requested:
        state = "requested"
    else:
        state = "not_requested"
    if state in ("allowed", "partial") and not sam_on:
        # macOS allows it, but the owner's own switch in Sam is off.
        state = "blocked"
    return ControlStatus(
        state=state, os_version=os_version, targeted_api=targeted,
        full_override=full, targets=targets, requested_at=requested,
        probe=probe, identity=ident, sam_control_on=sam_on,
    )  # fmt: skip


def request(
    settings: object,
    targets: tuple[str, ...],
    *,
    everything: bool = False,
    launch_probe_app: bool = True,
) -> ControlStatus:
    """Owner-pressed only. Ask macOS for control of the named Sam workflow
    apps (never arbitrary ones), then make ONE harmless read-only request to
    TextEdit (its role attribute) so macOS registers Sam as a requester."""

    wanted = tuple(t for t in targets if t in CONTROL_TARGETS) or tuple(CONTROL_TARGETS)
    os_permissions.request_control(wanted, everything=everything)
    probe = os_permissions.probe_app(PROBE_TARGET)
    if probe == "not_running" and launch_probe_app:
        # Open TextEdit in the background (no window raised, nothing typed).
        subprocess.run(
            ["/usr/bin/open", "-g", "-j", "-b", PROBE_TARGET],
            capture_output=True, timeout=10, check=False,
        )  # fmt: skip
        for _ in range(12):
            time.sleep(0.25)
            probe = os_permissions.probe_app(PROBE_TARGET)
            if probe != "not_running":
                break
    setter = getattr(settings, "set_choice", None)
    if callable(setter):
        stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        setter(REQUEST_KEY, f"{stamp}|{_identity_tag(identity())}")
    return status(settings, probe=probe)


def open_settings() -> bool:
    """Privacy & Security → System & App Protection Override. On 27.3 the
    ``Privacy_Accessibility`` anchor opens that pane (verified); the new
    assistive-tech pane is ``Privacy_AccessibilityApps``, never used here."""

    try:
        return (
            subprocess.run(
                ["/usr/bin/open", os_permissions.SETTINGS_URLS["accessibility"]],
                capture_output=True, timeout=10, check=False,
            ).returncode
            == 0
        )  # fmt: skip
    except Exception:
        return False


__all__ = [
    "CONTROL_TARGETS",
    "ControlStatus",
    "Identity",
    "app_bundle",
    "identity",
    "open_settings",
    "request",
    "status",
]
