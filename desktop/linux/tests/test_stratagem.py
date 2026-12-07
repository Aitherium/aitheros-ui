"""Unit tests for Helldivers Stratagem Caller + MMO Hotbar hotkey/gesture badges."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

LINUX_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = LINUX_DIR.parent.parent
STRATAGEM_SCRIPT = LINUX_DIR / "awnix-stratagem"
STRATAGEM_JSON = REPO_ROOT / "tokens" / "stratagems.json"
HOTBAR_SCRIPT = LINUX_DIR / "awnix-mmo-hotbar"
USER_CONF = LINUX_DIR / "awnix-user.conf"


def test_stratagem_catalog_and_self_test():
    data = json.loads(STRATAGEM_JSON.read_text(encoding="utf-8"))
    assert len(data["banks"]) == 4
    assert len(data["stratagems"]) == 32

    # Prefix-free invariant per bank
    by_bank = {}
    for s in data["stratagems"]:
        by_bank.setdefault(s["bank"], []).append(tuple(s["seq"]))
    for bank, seqs in by_bank.items():
        for i, a in enumerate(seqs):
            for j, b in enumerate(seqs):
                if i != j:
                    assert b[: len(a)] != a, f"prefix collision in bank {bank}: {a} vs {b}"

    proc = subprocess.run(
        [sys.executable, str(STRATAGEM_SCRIPT), "--self-test"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "PASS" in proc.stdout


def test_hotbar_wing_badges_stratagem_button_and_user_conf_binds():
    hb = HOTBAR_SCRIPT.read_text(encoding="utf-8")
    assert "WING_SHORTCUT_META" in hb
    assert 'Gtk.Button(label="⚡↑↓")' in hb
    assert "Super+F1..F10 · 3F↓ Dock · 3F↑ Recall" in hb
    for badge in ("S⌥D", "S⌥R", "S⌥M", "S⌥A", "S⇧C", "S⇧R", "S⇧S", "S+V", "S+M", "S⌥B", "S⌥K", "S+E", "A+␣"):
        assert badge in hb, f"missing badge {badge} in awnix-mmo-hotbar"

    conf = USER_CONF.read_text(encoding="utf-8")
    for line in (
        "bind = SUPER, Caps_Lock, exec, ~/.local/bin/awnix-stratagem",
        "bind = SUPER SHIFT, space, exec, ~/.local/bin/awnix-stratagem",
        "bind = SUPER ALT, G, exec, ~/.local/bin/awnix-stratagem",
        "bind = SUPER ALT, D, exec, ~/.local/bin/awnix-dictate toggle",
        "bind = SUPER ALT, R, exec, ~/.local/bin/awnix-read-aloud toggle",
        "bind = SUPER ALT, B, exec, ~/.local/bin/awnix-open-app http://127.0.0.1:9446/brain",
        "bind = SUPER ALT, K, exec, ~/.local/bin/awnix-open-app http://127.0.0.1:9446/decisions",
        "bind = SUPER ALT, C, exec, ~/.local/bin/awnix-open-app http://127.0.0.1:9446/chat",
        "layerrule = noanim, awnix-stratagem",
    ):
        assert line in conf, f"missing bind in awnix-user.conf: {line}"
