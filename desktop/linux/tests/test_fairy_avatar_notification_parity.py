"""Cross-OS Fairy, Avatar & Notification parity tests (Windows Desk <-> awnix Linux)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path

LINUX_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = LINUX_DIR.parents[1]
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_card_format as cf  # noqa: E402


def _load_script(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_sanitize_card_text_parity_with_windows_whisper():
    dirty = (
        'Who: Delivery team <support@cb-stay.online> -- ? (no tenant), NOT a known customer (lead).\n'
        'Subject: A quick update on your parcel\n'
        'They wrote: "<IMG style="HEIGHT: 110px; WIDTH: 611px" src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAABGQ…"\n'
        '<style>a.trustifiDeviceButton:visited { color: #ffffff; }</style>\n'
        'Diagnosis: False positive inbound spam email with embedded image.\n'
        'Severity: low. Recommended: Close as not-a-bug.'
    )
    cleaned = cf.face_summary(dirty, "Delivery team (?, lead): A quick update on your parcel", limit=560)
    assert "iVBORw0KGgo" not in cleaned
    assert "<IMG" not in cleaned
    assert "trustifiDeviceButton" not in cleaned
    assert "[embedded image]" in cleaned
    assert "Diagnosis: False positive" in cleaned
    assert "Subject:" not in cleaned


def test_clip_word_never_chops_mid_word():
    long_cons = (
        "The GitHub issue gets agent:demiurge (agent:atlas removed) so local-agent-worker "
        "picks it up on the local pool; it opens a PR, merging stays your call. A comment records who decided."
    )
    assert cf.clip_word(long_cons, 280).endswith("A comment records who decided.")
    clipped = cf.clip_word(long_cons, 160)
    assert not clipped.endswith("commen…")
    assert clipped.endswith("…")


def test_extract_source_links_and_options_preserve_consequences():
    card = {
        "id": "d-9jcz",
        "title": "Delivery team (?, lead): A quick update on your parcel",
        "source": {"agent": "feedback-triage", "host": "DESKTOP-EG38V5F"},
        "default_key": "dismiss",
        "facts": [
            "from: Delivery team <support@cb-stay.online>",
            "issue: https://github.com/Aitherium/AitherOS/issues/21480",
            "internal: http://127.0.0.1:8182/health",
        ],
        "options": [
            {
                "key": "dismiss",
                "label": "Close as not-a-bug",
                "consequence": "Closes the GitHub issue and resolves the ticket.",
            },
            {
                "key": "fix",
                "label": "Dispatch a fix agent",
                "consequence": "Opens a fix PR on the local pool; merging stays your call.",
            },
        ],
    }
    agent, host = cf.extract_source(card)
    assert agent == "feedback-triage" and host == "DESKTOP-EG38V5F"

    links = cf.extract_links(card)
    assert len(links) == 1
    assert links[0]["label"] == "Issue #21480 ↗"
    assert links[0]["url"] == "https://github.com/Aitherium/AitherOS/issues/21480"

    opts = cf.normalize_options(card)
    assert len(opts) == 2
    assert opts[0]["recommended"] is True
    assert "Closes the GitHub issue" in opts[0]["consequence"]


def test_read_local_decision_cards_reads_per_card_dir_and_single_file(tmp_path):
    dec_dir = tmp_path / ".aither" / "decisions"
    dec_dir.mkdir(parents=True)
    (dec_dir / "d-aaaa.json").write_text(
        json.dumps({"id": "d-aaaa", "title": "Per-card file", "status": "open", "created_at": 200}),
        encoding="utf-8",
    )
    (dec_dir / "d-closed.json").write_text(
        json.dumps({"id": "d-closed", "title": "Already done", "status": "answered", "created_at": 300}),
        encoding="utf-8",
    )
    (tmp_path / ".aither" / "decisions.json").write_text(
        json.dumps({"decisions": [{"id": "d-bbbb", "title": "Single file card", "status": "open", "created_at": 100}]}),
        encoding="utf-8",
    )
    cards = cf.read_local_decision_cards(tmp_path)
    assert [c["id"] for c in cards] == ["d-aaaa", "d-bbbb"]


def test_companion_mode_roundtrip_and_explicit_avatar_override(tmp_path):
    st = cf.set_companion_mode("both", tmp_path)
    assert st["displayMode"] == "both"
    assert st["explicit"] is True
    assert st["fairy"] is True and st["avatar"] is True

    st_al = cf.set_fairy_alerts_enabled(False, tmp_path)
    assert st_al["alerts_enabled"] is False
    st_al2 = cf.set_fairy_alerts_enabled(True, tmp_path)
    assert st_al2["alerts_enabled"] is True

    # Even with legacy 72-desk-avatar-clickthrough.conf present, explicit user avatar toggle wins.
    conf_d = tmp_path / ".config" / "hypr" / "conf.d"
    conf_d.mkdir(parents=True)
    (conf_d / "72-desk-avatar-clickthrough.conf").write_text(
        "windowrulev2 = workspace special:desk-nudge-muted silent, class:^(desk|Desk)$, title:^(Aither|AitherOS)$\n",
        encoding="utf-8",
    )
    ad = _load_script("aither_desktop_parity_mod", LINUX_DIR / "aither-desktop")
    assert ad._hypr_mutes_desk_avatar(tmp_path) is False

    # Switching to fairy-only re-engages avatar mute cleanly.
    cf.set_companion_mode("fairy", tmp_path)
    assert ad._hypr_mutes_desk_avatar(tmp_path) is True


def test_awnix_decisions_normalizes_cleanly_and_reads_per_card_dir(tmp_path):
    dec = _load_script("awnix_decisions_parity_mod", LINUX_DIR / "awnix-decisions")
    dec_dir = tmp_path / ".aither" / "decisions"
    dec_dir.mkdir(parents=True)
    (dec_dir / "d-9jcz.json").write_text(
        json.dumps({
            "id": "d-9jcz",
            "title": "Delivery team (?, lead): A quick update on your parcel",
            "summary": 'They wrote: "<IMG src="data:image/png;base64,iVBORw0KGgoAAA"\nDiagnosis: False positive spam.',
            "source": {"agent": "feedback-triage", "host": "DESKTOP-EG38V5F"},
            "default_key": "dismiss",
            "options": [
                {"key": "dismiss", "label": "Close as not-a-bug", "consequence": "Closes issue and resolves ticket."}
            ],
            "facts": ["issue: https://github.com/Aitherium/AitherOS/issues/21480"],
            "status": "open",
        }),
        encoding="utf-8",
    )
    cards, sources = dec.list_local_decisions(awdesk_base="http://127.0.0.1:1", home=tmp_path)
    assert sources["local_store"] is True
    assert len(cards) == 1
    c = cards[0]
    assert "iVBORw0KGgo" not in c["summary"]
    assert "Diagnosis: False positive spam." in c["summary"]
    assert c["source"] == "feedback-triage · DESKTOP-EG38V5F"
    assert c["options"][0]["consequence"] == "Closes issue and resolves ticket."
    assert c["options"][0]["recommended"] is True
    assert c["links"][0]["label"] == "Issue #21480 ↗"


def test_fleet_checkin_ships_awnix_card_format():
    fc = _load_script("awnix_fleet_checkin_parity_mod", LINUX_DIR / "awnix-fleet-checkin")
    assert "awnix_card_format.py" in fc.BIN_FILES
    fv_src = (LINUX_DIR / "awnix-fairy-voice").read_text(encoding="utf-8")
    assert "awnix_card_format" in fv_src
    sm_src = (LINUX_DIR / "awnix-shell-mode").read_text(encoding="utf-8")
    assert "awnix_card_format" in sm_src
    assert "--sync-companion" in sm_src

    ad = _load_script("aither_desktop_cli_sync_mod", LINUX_DIR / "aither-desktop")
    assert ad.main(["--sync-companion"]) == 0
