"""Regression tests for Linux fairy clickability, duplicate card suppression & HTTP 409 ghost purge."""
from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import io
import json
import urllib.error
from pathlib import Path
from unittest import mock


LINUX_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = LINUX_DIR.parent.parent


def _load_script(mod_name: str, script_path: Path):
    loader = importlib.machinery.SourceFileLoader(mod_name, str(script_path))
    spec = importlib.util.spec_from_loader(mod_name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_orb_window_linux_clickthrough_and_hypr_swarm_watcher():
    src = (REPO_ROOT / "apps" / "desk" / "electron" / "orb-window.cjs").read_text(encoding="utf-8")
    assert "function setFairyPassThrough(" in src
    assert "function startLinuxSwarmHitWatcher(" in src
    # Never leave raw setIgnoreMouseEvents(true, { forward: true }) on orbWindow/swarmWindow creation
    assert "orbWindow.setIgnoreMouseEvents(true, { forward: true })" not in src
    assert "swarmWindow.setIgnoreMouseEvents(true, { forward: true })" not in src
    assert 'setFairyPassThrough(orbWindow, "orb", true)' in src
    assert 'setFairyPassThrough(swarmWindow, "swarm", true)' in src


def test_encasing_shell_delegates_bubble_on_linux_hyprland_and_hypr_rule_mutes_dup():
    es_src = (REPO_ROOT / "apps" / "desk" / "electron" / "encasing-shell.cjs").read_text(encoding="utf-8")
    assert 'delegated: "awnix-fairy-voice"' in es_src
    uconf = (LINUX_DIR / "awnix-user.conf").read_text(encoding="utf-8")
    assert "special:desk-nudge-muted silent, class:^(desk|Desk)$, title:^(Aither Fairy Action Card)$" in uconf


def test_encasing_shell_bubble_all_four_copies_synced_and_handle_409():
    paths = [
        REPO_ROOT / "packages" / "awkit-shell" / "surfaces" / "encasing-shell-bubble.html",
        REPO_ROOT / "apps" / "desk" / "electron" / "encasing-shell-bubble.html",
        REPO_ROOT / "apps" / "desk" / "vendor" / "awkit-shell" / "surfaces" / "encasing-shell-bubble.html",
        REPO_ROOT / "desktop" / "windows" / "encasing-shell-bubble.html",
    ]
    # sync-awkit-shell.cjs rewrites ../shared/win-controls.* -> ./shared/win-controls.*
    # for electron/ and windows/ targets; normalize that relative prefix when verifying parity.
    hashes = {
        hashlib.sha256(
            p.read_text(encoding="utf-8").replace("../shared/win-controls.", "./shared/win-controls.").encode("utf-8")
        ).hexdigest()
        for p in paths
    }
    assert len(hashes) == 1, f"encasing-shell-bubble.html copies drifted: {hashes}"
    txt = paths[0].read_text(encoding="utf-8")
    assert 'String(c.status || "open").toLowerCase() === "open"' in txt
    assert "function isTerminalCardConflict(" in txt
    assert 'String(c.status).trim().toLowerCase() !== "open"' in txt


def test_fairy_voice_409_already_cancelled_clears_local_mirror(tmp_path, monkeypatch):
    fv = _load_script("awnix_fairy_voice_409_test", LINUX_DIR / "awnix-fairy-voice")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    ddir = tmp_path / ".aither" / "decisions"
    ddir.mkdir(parents=True, exist_ok=True)
    card_path = ddir / "d-canc.json"
    card_path.write_text(json.dumps({"id": "d-canc", "status": "open", "title": "Stale"}), encoding="utf-8")

    err_body = json.dumps({"detail": "card is already cancelled"}).encode("utf-8")
    http_409 = urllib.error.HTTPError(
        url="https://app.aitherium.com/api/decisions/d-canc/answer",
        code=409,
        msg="Conflict",
        hdrs={},
        fp=io.BytesIO(err_body),
    )

    with (
        mock.patch.object(fv, "_read_token", return_value=""),
        mock.patch.object(fv, "_read_cloud_tokens", return_value=["tok-1"]),
        mock.patch.object(fv.urllib.request, "urlopen", side_effect=http_409),
        mock.patch.object(fv, "_mark_cards_announced") as mark_mock,
    ):
        ok, detail = fv._submit_answer_detailed("d-canc", "approve", "approve this one")

    assert ok is True
    assert "cancelled" in detail.lower()
    updated = json.loads(card_path.read_text(encoding="utf-8"))
    assert updated["status"] == "cancelled"
    mark_mock.assert_called_with(["d-canc"])


def test_decision_mesh_sync_reconciles_unlinked_hub_mirror_404(tmp_path):
    ms = _load_script("awnix_mesh_sync_404_test", LINUX_DIR / "awnix-decision-mesh-sync")
    ddir = tmp_path / ".aither" / "decisions"
    ddir.mkdir(parents=True, exist_ok=True)
    mirror_p = ddir / "d-gone.json"
    mirror_p.write_text(
        json.dumps({
            "id": "d-gone",
            "status": "open",
            "title": "Swept on hub",
            "dedupe_key": "hub-mirror:d-gone",
            "options": [{"key": "approve", "label": "Approve"}],
        }),
        encoding="utf-8",
    )

    def fake_opener(req, _timeout):
        url = req.full_url
        if "status=open" in url or "status=all" in url:
            return 200, json.dumps({"decisions": []})
        if url.endswith("/d-gone"):
            return 404, json.dumps({"detail": "not found"})
        return 200, json.dumps({})

    res = ms.sync_once(
        home=tmp_path,
        hub_url="https://hub.example/api/decisions",
        token="tok-test",
        opener=fake_opener,
        skip_wsl=False,
    )
    assert res["ok"] is True
    assert any("d-gone" in item for item in res["pulled_answers"])
    updated = json.loads(mirror_p.read_text(encoding="utf-8"))
    assert updated["status"] == "cancelled"


def test_fairy_voice_unblocks_stale_engaged_dead_card_and_drains_queue(tmp_path):
    fv = _load_script("awnix_fairy_voice_queue_test", LINUX_DIR / "awnix-fairy-voice")
    state_file = tmp_path / "bubble-state.json"
    pid_file = tmp_path / "bubble.pid"
    queue_file = tmp_path / "bubble-queue.json"

    # 1. Foreign tenant peers (garg-*) must never hijack Aitherium owner laptops
    assert fv._is_foreign_tenant_peer("awnix0", "garg-desktop") is True
    assert fv._is_foreign_tenant_peer("awnix0", "awnix-garg") is True
    assert fv._is_foreign_tenant_peer("awnix0", "desktop-wsl") is False
    assert fv._is_foreign_tenant_peer("garg-jason", "garg-desktop") is False

    # 2. A confirmed-cancelled card with stale engaged=True (not hovered) MUST auto-dismiss
    killed = []
    state_file.write_text(json.dumps({
        "pid": 99999,
        "card_id": "d-dead",
        "shown_at": 1000.0,
        "hovered": False,
        "engaged": True,
        "browsing_history": False,
    }), encoding="utf-8")
    misses = {}
    for _ in range(3):
        assert fv._reconcile_live_bubble([], True, misses, now=1200.0, state_file=state_file, kill_fn=lambda p, s: killed.append((p, s))) is None
    assert fv._reconcile_live_bubble([], True, misses, now=1200.0, state_file=state_file, kill_fn=lambda p, s: killed.append((p, s))) == "d-dead"
    assert killed and killed[0][0] == 99999

    # 3. Stale engaged=True older than 120s must not defer new approval cards
    assert fv._should_defer_bubble_preemption(
        {"card_id": "d-new", "kind": "decision_card"},
        now=1200.0,
        state_file=state_file,
        pid_alive_fn=lambda _p: True,
    ) is False

    # 4. Main-loop queue drainer prunes closed cards and surfaces the newest open approval card
    state_file.unlink()
    queue_file.write_text(json.dumps([
        {"card_id": "d-closed", "title": "Already closed"},
        {"card_id": "d-open-old", "title": "Older open"},
        {"card_id": "d-open-new", "title": "Newest G5 approval"},
    ]), encoding="utf-8")
    nxt = fv._pop_next_open_deferred_bubble(
        [{"id": "d-open-old"}, {"id": "d-open-new"}],
        True,
        queue_file=queue_file,
        state_file=state_file,
        pid_file=pid_file,
        pid_alive_fn=lambda _p: False,
    )
    assert nxt is not None and nxt["card_id"] == "d-open-new"
    rem = json.loads(queue_file.read_text(encoding="utf-8"))
    assert [x["card_id"] for x in rem] == ["d-open-old"]


def test_layershell_cards_never_trap_wl_keyboard_focus():
    """Layer 3 notification/action cards must default to KeyboardMode.NONE and release on leave."""
    fv_src = (LINUX_DIR / "awnix-fairy-voice").read_text(encoding="utf-8")
    # _run_streaming_bubble starts in KeyboardMode.NONE, arms ON_DEMAND only on Entry press,
    # and releases keyboard focus on pointer leave, button clicks, and close.
    assert 'ls.set_namespace(win, "awnix-fairy-bubble")' in fv_src
    assert "ls.set_keyboard_mode(win, ls.KeyboardMode.NONE)" in fv_src
    assert "def _arm_keyboard_for_entry()" in fv_src
    assert "def _release_keyboard()" in fv_src
    assert "elif a == \"--replace\":" in fv_src
    # _leave MUST call _release_keyboard() so clicking back in Antigravity always works
    leave_idx = fv_src.index("def _leave(*_):")
    assert "_release_keyboard()" in fv_src[leave_idx : leave_idx + 450]
    # Never unconditionally grab_focus on bubble finish when not hovered/typing
    assert 'if st["hovered"] and st["typing"]:' in fv_src

    # Button-only overlays must stay KeyboardMode.NONE
    pwr_src = (LINUX_DIR / "awnix-power").read_text(encoding="utf-8")
    crit_idx = pwr_src.index('layer_shell.set_namespace(win, "awnix-battery-critical")')
    assert "layer_shell.KeyboardMode.NONE" in pwr_src[crit_idx : crit_idx + 480]

    rec_src = (LINUX_DIR / "awnix-record").read_text(encoding="utf-8")
    rec_idx = rec_src.index('LayerShell.set_namespace(win, "awnix-record-hud")')
    assert "LayerShell.KeyboardMode.NONE" in rec_src[rec_idx : rec_idx + 480]

    sm_src = (LINUX_DIR / "awnix-shell-mode").read_text(encoding="utf-8")
    hud_idx = sm_src.index('ls.set_namespace(win, "awnix-shell-hud")')
    assert "ls.KeyboardMode.NONE" in sm_src[hud_idx : hud_idx + 1200]

    ado_src = (LINUX_DIR / "awnix-agent-do").read_text(encoding="utf-8")
    assert "def _release_ado_kb()" in ado_src
    assert "ls.KeyboardMode.NONE" in ado_src


def test_orb_window_swarm_sole_ownership_and_native_card_delegation():
    orb_src = (REPO_ROOT / "apps" / "desk" / "electron" / "orb-window.cjs").read_text(encoding="utf-8")
    assert "function isCursorOverSwarmMate(" in orb_src
    assert "function openLinuxNativeFairyCard(" in orb_src
    assert '"desk:swarm-layout"' in orb_src
    assert "focusable: !isLinuxElectronRuntime()" in orb_src
    # On Linux Hyprland, setFairyPassThrough for swarm returns early so hoverGuard never deafens ShapeInput
    fn_idx = orb_src.index("function setFairyPassThrough(")
    fn_body = orb_src[fn_idx : fn_idx + 950]
    assert "if (isLinuxHyprlandSession()) {" in fn_body
    assert "return;" in fn_body

    uconf = (LINUX_DIR / "awnix-user.conf").read_text(encoding="utf-8")
    assert "windowrulev2 = float, title:^(Aither spirit|Aither swarm|Aither spirit trail|Aither pinned fairy)$" in uconf
    assert "windowrulev2 = float, class:^(desk|Desk)$, title:^(Ask Aither|Aither menu)$" in uconf
    assert "windowrulev2 = pin, class:^(desk|Desk)$, title:^(Ask Aither|Aither menu|Aither quick menu)$" in uconf
    assert "windowrulev2 = float, class:^(desk|Desk)$, title:^(Aither quick menu)$" in uconf
    assert "function isCursorOverOrbDisc(" in orb_src
    assert "function computeBubblePlacement(" in orb_src
    assert "bubbleHiddenByDrag" in orb_src

    conf72 = (LINUX_DIR / "hypr-conf.d" / "72-desk-avatar-clickthrough.conf").read_text(encoding="utf-8")
    assert "windowrulev2 = pin, class:^(desk|Desk|aitheros)$, title:^(Ask Aither|Aither menu|Aither quick menu)$" in conf72
    assert "windowrulev2 = float, class:^(desk|Desk|aitheros)$, title:^(Aither tip|Aither pin .*)$" in conf72
    assert "windowrulev2 = nofocus, class:^(desk|Desk|aitheros)$, title:^(Aither tip)$" in conf72
    assert "windowrulev2 = float, class:^(desk|Desk|aitheros)$, title:^(Aither tip|Aither pin .*)$" in uconf
    assert "windowrulev2 = nofocus, class:^(desk|Desk|aitheros)$, title:^(Aither tip)$" in uconf


def test_single_fairy_migration_clears_paused_sentinel_and_hardens_desk_contracts(tmp_path):
    """Retire zombie swarm cluster onto singular fairy, strip fake PAUSED sentinel, and prevent Linux drag/click freezes."""
    ad = _load_script("aither_desktop_single_fairy_test", LINUX_DIR / "aither-desktop")
    desk_dir = tmp_path / ".config" / "Desk"
    desk_dir.mkdir(parents=True)
    (desk_dir / "avatar-dock.json").write_text(
        json.dumps({"displayMode": "swarm", "preDrawerMode": "swarm", "displaySwarm": 6, "explicit": True}),
        encoding="utf-8",
    )
    (desk_dir / "orb.json").write_text(
        json.dumps({"visible": True, "swarm": True, "cluster": True, "muteUntil": 4102444800000, "card": {"mode": "open"}}),
        encoding="utf-8",
    )
    ch = ad.converge_desk_headless_config(home=tmp_path)
    assert ch["avatar_dock_json"] is True
    assert ch["orb_json"] is True
    dock = json.loads((desk_dir / "avatar-dock.json").read_text(encoding="utf-8"))
    orb = json.loads((desk_dir / "orb.json").read_text(encoding="utf-8"))
    assert dock["displayMode"] == "fairy"
    assert dock["preDrawerMode"] == "fairy"
    assert dock["singleFairyMigrated"] is True
    assert orb["visible"] is True
    assert orb["swarm"] is False
    assert orb["cluster"] is False
    assert orb["muteUntil"] == 0
    assert orb["card"]["mode"] == "off"

    # Real user quiet timer (1 hour) must NOT be clobbered by convergence
    future_1h = 1_800_000_000_000
    orb["muteUntil"] = future_1h
    (desk_dir / "orb.json").write_text(json.dumps(orb), encoding="utf-8")
    ad.converge_desk_headless_config(home=tmp_path)
    assert json.loads((desk_dir / "orb.json").read_text(encoding="utf-8"))["muteUntil"] == future_1h

    # Desk Electron contracts: single-fairy migration, no async showSwarm race, no fake PAUSED, self-healing drag, quick-menu title
    main_src = (REPO_ROOT / "apps" / "desk" / "electron" / "main.cjs").read_text(encoding="utf-8")
    assert "singleFairyMigrated" in main_src
    assert "const effectiveSwarm = Boolean(swarmWanted && displayMode.isSwarmMode(applied.mode));" in main_src
    assert "getSwarmHost().showSwarm(effectiveSwarm)" in main_src

    orb_src = (REPO_ROOT / "apps" / "desk" / "electron" / "orb-window.cjs").read_text(encoding="utf-8")
    assert "LEGACY_MUTE_SENTINEL_MS" in orb_src
    assert "isCardNudgeMutedByEnv()" in orb_src
    assert "active: state.swarm === true," in orb_src
    assert "stopLinuxSwarmHitWatcher();" in orb_src

    qm_src = (REPO_ROOT / "apps" / "desk" / "electron" / "quick-menu.cjs").read_text(encoding="utf-8")
    assert 'title: "Aither quick menu"' in qm_src

    orb_html = (REPO_ROOT / "apps" / "desk" / "electron" / "orb.html").read_text(encoding="utf-8")
    assert "if (!sv.active) return null;" in orb_html
    assert 'orb.addEventListener("lostpointercapture", cancelDragState);' in orb_html
    assert "if (!moved && (!r || r.click !== false)) api.click();" in orb_html


def test_windows_to_awnix_action_card_parity_and_no_card_stacking():
    """Linux awnix-fairy-voice matches Windows encasing-shell-bubble (queue bar, All(N) drawer,
    priority pill, Read Aloud, Mic Dictate, Fix with Aither, Snooze 15m, Passkey), and Windows
    bubble clears prior card thread entries when switching cardId."""
    fv = _load_script("awnix_fairy_voice_parity_test", LINUX_DIR / "awnix-fairy-voice")
    fv_src = (LINUX_DIR / "awnix-fairy-voice").read_text(encoding="utf-8")

    # 1. Pure queue & priority helpers
    assert fv._normalize_bubble_priority("high") == ("HIGH", "high")
    assert fv._normalize_bubble_priority("CRITICAL") == ("CRITICAL", "critical")
    assert fv._normalize_bubble_priority("", urgent=True) == ("HIGH", "high")
    assert fv._normalize_bubble_priority("") == ("", "")

    assert fv._card_requires_passkey({"card_id": "d-ejjn", "title": "Owner terminal (G5)"}) is True
    assert fv._card_requires_passkey({"card_id": "d-norm", "title": "Regular check"}) is False
    assert fv._card_requires_passkey({"card_id": "", "title": "No id (G5)"}) is False

    items = fv._build_bubble_queue_items(
        [
            {"id": "d-1", "status": "open", "title": "First", "summary": "S1", "urgency": "high"},
            {"id": "d-closed", "status": "cancelled", "title": "Closed"},
            {"id": "d-cred", "status": "open", "kind": "credential", "title": "Secret"},
            {"id": "d-2", "status": "open", "title": "Second", "summary": "S2", "urgency": "critical"},
        ],
        {"card_id": "d-0", "title": "Initial", "text": "Init"},
    )
    assert [x["card_id"] for x in items] == ["d-0", "d-1", "d-2"]
    assert items[1]["urgency"] == "high"
    assert items[2]["urgency"] == "critical"
    assert fv._resolve_bubble_queue_index(items, "d-2", 0) == 2
    assert fv._resolve_bubble_queue_index(items, "d-missing", 99) == 2

    # 2. Linux GTK4 action card carries full Windows parity controls
    for marker in (
        "fb-queue-bar",
        "fb-queue-drawer",
        "fb-prio",
        'label="Fix with Aither"',
        'label="Open Thread ↗"',
        'label="Passkey ↗"',
        'label="Snooze 15m"',
        'label="🔊"',
        'label="◉"',
        "def _render_queue_ui()",
        "def _show_inbox_card_at(",
        "def _hydrate_queue_async(",
        "def _advance_or_close_after_settle(",
    ):
        assert marker in fv_src, f"awnix-fairy-voice missing parity control: {marker}"

    # 3. Windows encasing-shell-bubble clears #thread on cardId switch (no multi-card stacking) & adds Passkey ↗
    bubble_html = (REPO_ROOT / "packages" / "awkit-shell" / "surfaces" / "encasing-shell-bubble.html").read_text(encoding="utf-8")
    assert 'id="passkeyBtn"' in bubble_html
    assert "const switchedCard = Boolean(" in bubble_html
    assert "if (instant || switchedCard) {" in bubble_html
    assert 'threadEl.innerHTML = "";' in bubble_html
