# AitherAAC — Free, Offline-First Open AAC Voice Platform

**AitherAAC** is a free, privacy-first Augmentative & Alternative Communication (AAC) progressive web app and native AitherOS desktop/LAN launcher built for nonverbal children, parents, and Speech-Language Pathologists (SLPs).

It replaces **$300+ locked AAC apps** and **$5,000+ proprietary eye-gaze rigs** with a zero-cost app that runs offline on any phone, iPad, Android tablet, Chromebook, or PC.

---

## Core Clinical & Accessibility Principles

1. **LAMP / Core-First Motor-Planning Stability**
   - High-frequency core words (`I`, `want`, `more`, `help`, `stop`, `yes`, `no`, `go`, `like`, `all done`) stay pinned in **fixed grid slots** across every category switch and page so children develop automatic muscle memory.
   - Hiding a core word masks its slot in place rather than shifting neighbors.

2. **Fitzgerald Key Color Coding + Always-On Urgent Strip**
   - **Yellow** = People / Pronouns (`I`, `Mom`, `Dad`, `you`)
   - **Green** = Verbs / Actions (`want`, `go`, `like`, `eat`, `play`)
   - **Blue** = Feelings / Descriptors (`more`, `all done`, `happy`, `tired`, `hungry`)
   - **Orange** = Nouns & Category Folders (`water`, `Food & Drink`, `Places`)
   - **Pink** = Social / Polite (`yes`, `no`, `please`, `thank you`, `hi`)
   - **Red Urgent Safety Strip** (`HELP`, `STOP`, `HURT`, `BATHROOM`, `BREAK`) is always 1 tap away.

3. **Adaptive Grids & Speaking Modes**
   - Switch instantly between **2×2** (early learner / severe motor), **3×3**, **4×4**, and **6×4** (rich sentence building).
   - Toggle **Sentence-Strip Builder** (`I want more water` → Speak / Undo / Clear) or **Quick-Speak** (speaks immediately on tap).

4. **Zero-Cost Multi-Modal Access**
   - **Touch + Tremor Hold-to-Select (0–600 ms)**: Prevents accidental tremor brushes from speaking unintended words.
   - **1-Switch Auto-Scan**: Row → column highlight driven by Space, Enter, screen tap, or Bluetooth accessibility switch; automatically loops back to row scan if no column is selected.
   - **2-Switch Step + Select**: Dedicated Step (`Space`/`ArrowRight`) and Select (`Enter`) controls.
   - **Hands-Free Eye / Head / Mouth Mode**:
     - Animated SVG **dwell ring** (adjustable 400–2000 ms).
     - **Involuntary blink rejection** freezes gaze and pauses dwell during natural bilateral blinks.
     - Optional **deliberate wink**, **mouth-open**, and **head-nod** selection gestures.
     - Dedicated **Hands-Free Pause / Rest** corner target (`__pause_rest__`) blocks accidental selections while resting until gazed again.
     - Works offline via built-in front-camera head tracking or external feeds via `window.__aac.injectFace(...)`.

5. **Child-Safe Caregiver Studio & 100% Privacy**
   - Locked behind a **3-second hold** (or optional 4-digit caregiver PIN) so kids cannot accidentally delete words.
   - Add, edit, hide, or reorder tiles, attach **real family photos** (auto-resized on-device), and record **parent/family voice clips** (with automatic fallback to offline Web Speech API).
   - Sensory & vision themes: **Calm Dark**, **Soft Pastel**, and **High-Contrast CVI (Yellow on Black)**.
   - **100% On-Device Privacy**: Zero tracking, zero accounts, zero subscriptions. Export and import JSON boards freely across devices.

---

## Quick Start

### 1. Run Locally & Pair Any Phone/Tablet on Home Wi-Fi
```bash
python3 /var/mnt/d/aitheros-ui/desktop/linux/awnix-aac
```
- Open the printed **Phone QR** URL (e.g. `http://192.168.x.x:8785/pair`) or open **Caregiver Studio → Backup & Phone QR**.
- Scan the QR code on any iPhone, iPad, Android phone, or tablet on the same Wi-Fi, then tap **Add to Home Screen**.
- Once installed, the Service Worker (`sw.js`) caches all files so it works **100% offline** (even in Airplane Mode).

> **Tip for front-camera access on phones over LAN:** Pass `--https` to `awnix-aac` (`python3 awnix-aac --https`) so mobile browsers grant camera permission over TLS.

---

## Verification & Developer Tests

```bash
# Syntax check ES modules & Service Worker
node --check /var/mnt/d/aitheros-ui/apps/aac-comms/aacCore.mjs
node --check /var/mnt/d/aitheros-ui/apps/aac-comms/aacApp.mjs
node --check /var/mnt/d/aitheros-ui/apps/aac-comms/sw.js

# Run launcher self-test
python3 /var/mnt/d/aitheros-ui/desktop/linux/awnix-aac --self-test

# Run full pytest + Node ESM unit test suite
python3 -m pytest -v /var/mnt/d/aitheros-ui/desktop/linux/tests/test_aac_comms.py
```
