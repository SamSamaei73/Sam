"""macOS 27.3 computer-control onboarding (System & App Protection Override)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from sam.apps import computer_control as cc
from sam.apps import os_permissions
from sam.storage.settings import InMemoryOwnerSettings
from tests.test_device_agent import _apps_bridge

ADHOC = cc.Identity("/Applications/Sam.app", "app.sam.desktop", "adhoc", "ab" * 20, 'cdhash H"ab"', False)
STABLE = cc.Identity(
    "/Applications/Sam.app", "app.sam.desktop", "developer: Sam Development", "cd" * 20,
    'identifier "app.sam.desktop" and certificate leaf = H"01"', True,
)  # fmt: skip


@pytest.fixture
def mac(monkeypatch: Any) -> dict[str, Any]:
    state: dict[str, Any] = {
        "allowed": set(), "full": False, "requests": [], "probe": "not_allowed",
        "identity": ADHOC, "opened": [],
    }  # fmt: skip
    monkeypatch.setattr(cc.sys, "platform", "darwin")
    monkeypatch.setattr(cc, "identity", lambda bundle=None: state["identity"])
    monkeypatch.setattr(os_permissions, "targeted_control_supported", lambda: True)
    monkeypatch.setattr(os_permissions, "control_allowed", lambda b: b in state["allowed"])
    monkeypatch.setattr(os_permissions, "full_override_allowed", lambda: state["full"])
    monkeypatch.setattr(
        os_permissions, "request_control",
        lambda targets, everything=False: state["requests"].append((targets, everything)) or True,
    )  # fmt: skip
    monkeypatch.setattr(os_permissions, "probe_app", lambda b: state["probe"])
    monkeypatch.setattr(os_permissions, "fresh_trust", lambda targets=(): None)
    monkeypatch.setattr(cc, "open_settings", lambda: state["opened"].append(1) or True)
    return state


def _settings(control: bool = True) -> InMemoryOwnerSettings:
    s = InMemoryOwnerSettings()
    if control:
        s.set_choice("apps.control", "on")
    return s


def test_not_requested_until_sam_asks(mac: dict[str, Any]) -> None:
    s = _settings()
    assert cc.status(s).state == "not_requested"
    out = cc.request(s, ("com.apple.TextEdit",), launch_probe_app=False)
    assert mac["requests"] == [(("com.apple.TextEdit",), False)]
    assert out.state == "requested" and out.probe == "not_allowed" and out.requested_at


def test_request_is_limited_to_sams_workflow_apps(mac: dict[str, Any]) -> None:
    cc.request(_settings(), ("com.evil.app", "com.apple.Safari"), launch_probe_app=False)
    assert mac["requests"][-1] == (("com.apple.Safari",), False)
    cc.request(_settings(), ("com.evil.app",), launch_probe_app=False)
    assert mac["requests"][-1] == (tuple(cc.CONTROL_TARGETS), False)


def test_partial_allowed_and_blocked(mac: dict[str, Any]) -> None:
    s = _settings()
    mac["allowed"] = {"com.apple.TextEdit"}
    assert cc.status(s).state == "partial"
    mac["allowed"] = set(cc.CONTROL_TARGETS)
    assert cc.status(s).state == "allowed"
    mac["allowed"], mac["full"] = set(), True
    assert cc.status(s).state == "allowed"
    # macOS allows it but the owner's own switch in Sam is off: BLOCKED.
    assert cc.status(_settings(control=False)).state == "blocked"


def test_a_request_by_another_adhoc_build_does_not_count(mac: dict[str, Any]) -> None:
    s = _settings()
    cc.request(s, (), launch_probe_app=False)
    assert cc.status(s).state == "requested"
    mac["identity"] = cc.Identity("/Applications/Sam.app", "app.sam.desktop", "adhoc", "ff" * 20, None, False)
    assert cc.status(s).state == "not_requested"


def test_a_stable_signer_keeps_its_request_across_rebuilds(mac: dict[str, Any]) -> None:
    s = _settings()
    mac["identity"] = STABLE
    cc.request(s, (), launch_probe_app=False)
    rebuilt = cc.Identity(STABLE.app_path, STABLE.bundle_id, STABLE.signing, "ee" * 20, STABLE.requirement, True)
    mac["identity"] = rebuilt
    assert cc.status(s).state == "requested"


def test_identity_reads_a_real_bundle(tmp_path: Path) -> None:
    app = tmp_path / "Sam.app" / "Contents"
    (app / "Resources" / "backend" / "bin").mkdir(parents=True)
    (app / "Info.plist").write_bytes(
        b'<?xml version="1.0"?><plist version="1.0"><dict><key>CFBundleIdentifier</key>'
        b"<string>app.sam.desktop</string></dict></plist>"
    )
    exe = app / "Resources" / "backend" / "bin" / "python3"
    exe.write_text("")
    assert cc.app_bundle(str(exe)) == tmp_path / "Sam.app"
    assert cc.app_bundle(str(tmp_path / "nothing")) is None


def test_api_requests_reads_and_opens_the_right_pane(tmp_path: Any, mac: dict[str, Any]) -> None:
    bridge = _apps_bridge(tmp_path)
    first = bridge.post("/apps/computer-control", {"action": "status"}).json()
    assert first["state"] in ("not_requested", "blocked")
    assert "request computer-control access first" in first["message"] or first["state"] == "blocked"
    assert "manually" not in first["message"]
    asked = bridge.post("/apps/computer-control", {"action": "request", "targets": ["com.apple.TextEdit"]}).json()
    assert asked["state"] == "requested" and asked["identity"]["bundle_id"] == "app.sam.desktop"
    assert {t["name"] for t in asked["targets"]} >= {"TextEdit", "Safari", "Spotify"}
    bridge.post("/apps/computer-control", {"action": "open_settings"})
    assert mac["opened"] == [1]


def test_full_override_needs_explicit_acknowledgement(tmp_path: Any, mac: dict[str, Any]) -> None:
    bridge = _apps_bridge(tmp_path)
    bridge.post("/apps/computer-control", {"action": "request", "everything": True})
    assert mac["requests"] == []
    bridge.post("/apps/computer-control", {"action": "request", "everything": True, "acknowledged": True})
    assert mac["requests"][-1][1] is True


def test_api_is_closed_and_owner_only(tmp_path: Any, mac: dict[str, Any]) -> None:
    bridge = _apps_bridge(tmp_path)
    assert bridge.post("/apps/computer-control", {"action": "grant"}).status_code == 422
    assert bridge.post("/apps/computer-control", {"action": "request", "targets": ["x"] * 7}).status_code == 422
    assert bridge.post("/apps/computer-control", {"action": "status", "extra": 1}).status_code == 422
    assert (
        bridge.client.post("/desktop/v1/apps/computer-control", json={"action": "status"}).status_code in (401, 403)
    )


def test_os_grant_never_authorizes_inside_sam(tmp_path: Any, mac: dict[str, Any]) -> None:
    mac["allowed"], mac["full"] = set(cc.CONTROL_TARGETS), True
    bridge = _apps_bridge(tmp_path)
    bridge.post("/apps/access", {"bundle_id": "com.apple.TextEdit", "state": "not_allowed"})
    assert bridge.runtime.app_control.authorize("com.apple.TextEdit", "x").status == "denied"


def test_settings_url_is_the_override_pane_not_assistive_accessibility() -> None:
    url = os_permissions.SETTINGS_URLS["accessibility"]
    assert url.endswith("Privacy_Accessibility") and "AccessibilityApps" not in url


def test_a_grant_made_while_sam_runs_is_seen_without_restart(mac: dict[str, Any], monkeypatch: Any) -> None:
    # In-process trust is cached by macOS; a fresh child process sees the grant.
    monkeypatch.setattr(
        os_permissions, "fresh_trust",
        lambda targets=(): {"any": True, "all": False, "targets": {b: b == "com.apple.TextEdit" for b in targets}},
    )  # fmt: skip
    assert cc.status(_settings()).state == "partial"


def test_fresh_check_only_when_in_process_says_no(monkeypatch: Any) -> None:
    calls: list[int] = []
    monkeypatch.setattr(os_permissions, "fresh_trust", lambda targets=(): calls.append(1) or {"any": True})
    monkeypatch.setattr(os_permissions, "accessibility_granted", lambda: True)
    assert os_permissions.accessibility_granted_fresh() and calls == []
    monkeypatch.setattr(os_permissions, "accessibility_granted", lambda: False)
    assert os_permissions.accessibility_granted_fresh() and calls == [1]
    monkeypatch.setattr(os_permissions, "fresh_trust", lambda targets=(): None)
    assert os_permissions.accessibility_granted_fresh() is False
