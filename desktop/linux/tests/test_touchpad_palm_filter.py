"""Regression tests for MT_TOOL_PALM filtering and SYN_DROPPED recovery in awnix-gestures."""
from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load_gestures(name: str = "awnix_gestures_palm_test_mod"):
    path = LINUX_DIR / "awnix-gestures"
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _touch(st, g, slot: int, tid: int, x: int, y: int, tool: int | None = None) -> None:
    st.process_abs(g._ABS_MT_SLOT, slot)
    st.process_abs(g._ABS_MT_TRACKING_ID, tid)
    if tool is not None:
        st.process_abs(g._ABS_MT_TOOL_TYPE, tool)
    st.process_abs(g._ABS_MT_POSITION_X, x)
    st.process_abs(g._ABS_MT_POSITION_Y, y)


def test_mt_tool_palm_excluded_from_active_items_and_mid_contact_reclassification():
    g = _load_gestures("awnix_gestures_palm_excl")
    st = g.EvdevMtSlotState()

    # Slot 0 is flagged by firmware as MT_TOOL_PALM; slots 1..3 are real fingers.
    _touch(st, g, slot=0, tid=100, x=150, y=1500, tool=g._MT_TOOL_PALM)
    _touch(st, g, slot=1, tid=101, x=1000, y=800, tool=g._MT_TOOL_FINGER)
    _touch(st, g, slot=2, tid=102, x=1220, y=790, tool=g._MT_TOOL_FINGER)
    _touch(st, g, slot=3, tid=103, x=1440, y=805, tool=g._MT_TOOL_FINGER)

    assert st.palm_slot_count() == 1
    assert st.active_items() == [
        (1, (1000, 800)),
        (2, (1220, 790)),
        (3, (1440, 805)),
    ]

    # Mid-contact reclassification: slot 3 turns into a palm -> immediately filtered out.
    st.process_abs(g._ABS_MT_SLOT, 3)
    st.process_abs(g._ABS_MT_TOOL_TYPE, g._MT_TOOL_PALM)
    assert st.palm_slot_count() == 2
    assert st.active_items() == [
        (1, (1000, 800)),
        (2, (1220, 790)),
    ]


def test_mt_protocol_b_tool_type_persists_across_lift_until_kernel_emits_finger():
    g = _load_gestures("awnix_gestures_palm_persist")
    st = g.EvdevMtSlotState()

    # Palm lands in slot 0 and lifts.
    _touch(st, g, slot=0, tid=200, x=120, y=1400, tool=g._MT_TOOL_PALM)
    assert st.active_items() == []
    st.process_abs(g._ABS_MT_SLOT, 0)
    st.process_abs(g._ABS_MT_TRACKING_ID, -1)
    assert st.palm_slot_count() == 0

    # Next palm contact in slot 0 omits redundant ABS_MT_TOOL_TYPE (MT Protocol B) -> stays filtered.
    _touch(st, g, slot=0, tid=201, x=140, y=1410, tool=None)
    assert st.active_items() == []
    assert st.palm_slot_count() == 1

    # Lift and land a real finger in slot 0 -> kernel emits ABS_MT_TOOL_TYPE = MT_TOOL_FINGER (0).
    st.process_abs(g._ABS_MT_SLOT, 0)
    st.process_abs(g._ABS_MT_TRACKING_ID, -1)
    _touch(st, g, slot=0, tid=202, x=1100, y=750, tool=g._MT_TOOL_FINGER)
    assert st.active_items() == [(0, (1100, 750))]
    assert st.palm_slot_count() == 0


def test_palm_slot_plus_3f_parallel_swipe_never_latches_pinch_or_suppresses_swipes(monkeypatch):
    g = _load_gestures("awnix_gestures_palm_pinch")
    monkeypatch.setattr(g, "load_config", lambda: dict(g.DEFAULT_CONFIG))
    g._MT_PINCH_ACTIVE = False
    g._MT_PINCH_SUPPRESS_UNTIL = 0.0

    st = g.EvdevMtSlotState()
    tracker = g.MultiTouchPinchTracker()

    # Resting palm at far bottom-left + 3 fingers swiping horizontally to the right.
    _touch(st, g, slot=0, tid=300, x=80, y=1620, tool=g._MT_TOOL_PALM)
    _touch(st, g, slot=1, tid=301, x=900, y=820, tool=g._MT_TOOL_FINGER)
    _touch(st, g, slot=2, tid=302, x=1120, y=810, tool=g._MT_TOOL_FINGER)
    _touch(st, g, slot=3, tid=303, x=1340, y=825, tool=g._MT_TOOL_FINGER)

    for step in range(10):
        dx = step * 55
        for slot, bx, by in ((1, 900, 820), (2, 1120, 810), (3, 1340, 825)):
            st.process_abs(g._ABS_MT_SLOT, slot)
            st.process_abs(g._ABS_MT_POSITION_X, bx + dx)
            st.process_abs(g._ABS_MT_POSITION_Y, by)
        pts = [(float(p[0]), float(p[1])) for _, p in st.active_items()]
        assert len(pts) == 3, f"palm slot leaked into 3F swipe: {pts}"
        assert tracker.feed(pts, now=1.0 + step * 0.015) is None

    assert tracker.latched is False
    assert g._is_mt_pinch_suppressed() is False


def test_syn_dropped_discards_corrupt_tail_and_clears_stale_slots():
    g = _load_gestures("awnix_gestures_syn_dropped")
    st = g.EvdevMtSlotState()

    _touch(st, g, slot=0, tid=400, x=900, y=900, tool=g._MT_TOOL_FINGER)
    assert st.active_items() == [(0, (900, 900))]

    # Kernel signals buffer overflow with SYN_DROPPED -> immediately clears slots and ignores tail events.
    st.on_syn_dropped()
    assert st.is_dropping is True
    assert st.active_items() == []

    _touch(st, g, slot=1, tid=401, x=1500, y=700, tool=g._MT_TOOL_FINGER)
    assert st.active_items() == [], "events before SYN_REPORT after SYN_DROPPED must be discarded"

    # Next SYN_REPORT exits drop mode cleanly.
    st.finish_syn_drop()
    assert st.is_dropping is False
    assert st.active_items() == []

    # Subsequent fresh events track normally.
    _touch(st, g, slot=0, tid=402, x=1200, y=600, tool=g._MT_TOOL_FINGER)
    assert st.active_items() == [(0, (1200, 600))]
