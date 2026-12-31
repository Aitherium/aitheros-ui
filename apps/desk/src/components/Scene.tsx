import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Canvas, createPortal, useFrame } from '@react-three/fiber';
import { useThree } from '@react-three/fiber';
import { Environment, Html, OrbitControls } from '@react-three/drei';
import dawnEnvironment from '@pmndrs/assets/hdri/dawn.exr';
import * as THREE from 'three';
import { Avatar, type AvatarProps } from './Avatar';
import type { AnimationType } from '../animation-catalog';
import {
  calculateFullBodyFraming,
  dampFraming,
  shouldReframe,
  type FullBodyFraming,
} from '../camera-framing';
import { clampBodyScale, outsideView } from '../body-norm';
import { POSITION_BOUND, useAvatarLayout, type AvatarTransform } from '../hooks/useAvatarLayout';
import { arrange, isArrangement } from '../stage/arrangements';
import { dropTarget, sanitizeGroups, type StageGroup } from '../stage/stage-direct';
import { StageHandles } from '../stage/StageHandles';
import { EntityMotion } from '../stage/EntityMotion';
import { useAvatarDrag } from '../hooks/useAvatarDrag';
import { authoredFields, freeSpot } from '../hooks/stagePlacement';
import { anyoneAudible } from '../hooks/voiceLevels';
import { anyVisemes } from '../hooks/voiceVisemes';
import { avatarPointerOut, avatarPointerOver } from '../hooks/clickThrough';
import { forgetSlot, getPickState, hasPicker, PICK_SLOP_PX, pickNear, registerAvatarGroup, setSelected } from '../hooks/avatarPick';
import { createFrameGap } from '../perf/frameGap';
import { AvatarPicker } from './AvatarPicker';
import { onDragAbort } from '../hooks/dragSafety';
import type { VRM } from '@pixiv/three-vrm';
import { applySpringScale, applyCustomise, sanitizeSpringTuning, DEFAULT_SPRING_TUNING, type DeskSpringTuning, type DeskCustomise } from '../hooks/useVrmLoader';
import type { SpeechBubble } from '../speech-bubble';
import { SpeechBubbleView } from './SpeechBubbleView';
import { sanitizeDeskInjuries, useInjuryOverlay, type DeskInjuries } from '../injuries/useInjuryOverlay';

/** Middle mouse button is owned by Electron's window move / Shift+middle-drag resize
 *  (preload.cjs + main.cjs). Leaving OrbitControls' default MIDDLE = MOUSE.DOLLY
 *  caused every middle-drag to zoom the camera straight into the avatar's body
 *  and lock userCamera=true so FullBodyCamera never re-framed her back. */
const ORBIT_MOUSE_BUTTONS: Partial<{ LEFT: THREE.MOUSE; MIDDLE: THREE.MOUSE; RIGHT: THREE.MOUSE }> = {
  LEFT: THREE.MOUSE.ROTATE,
  MIDDLE: undefined,
  RIGHT: THREE.MOUSE.PAN,
};

/** How long an authored placement waits for its slot to go live (see applyPlace).
 *  One render is all it needs; a second is generous and keeps a placement for a
 *  slot that never spawns from lingering into the next body that reuses the id. */
const PLACE_PENDING_MS = 1000;
/** True while any pointer button is down in this window: the fit watch never re-frames under a drag. */
let pointerHeld = false;
if (typeof window !== 'undefined') {
  window.addEventListener('pointerdown', () => { pointerHeld = true; }, true);
  for (const end of ['pointerup', 'pointercancel', 'lostpointercapture']) {
    window.addEventListener(end, () => { pointerHeld = false; }, true);
  }
  window.addEventListener('blur', () => { pointerHeld = false; });
}
/** No giant bodies (owner P0 2026-11-17): the wheel AND every stored/authored scale are clamped
 *  to body-norm's [0.3, 1.25] -- the old 3x cap let a session body tower over the desk. */
const clampScale = clampBodyScale;
/** The caption's anchor, in the HEAD BONE's own space: just over the crown.
 *  It used to be a guessed height in the avatar group's units (1.78, "a VRM is
 *  about 1.6 tall"), and on the real desk that landed ~290 px above the head and
 *  outside the window entirely -- the group's units are not the model's metres.
 *  A bone is: normalized humanoid bones are in metres whatever the group scale,
 *  and parenting to it makes the caption follow a head tilt for free. */
const BUBBLE_OVER_HEAD = 0.2;

interface SceneProps {
  animation: AnimationType | string;
  animationRequest: number;
  audioLevel: number;
  onAnimationComplete: () => void;
  playback: 'loop' | 'once';
  speaking: boolean;
  extraSlots?: Array<{ slotId: string; modelUrl: string }>;
  /** Mouth state per spawned slot (the room stage speaks through these). */
  slotVoices?: Record<string, { level: number; speaking: boolean }>;
  /** What each body is saying, as text -- shown over its head, and the ONLY
   *  trace of a line when that speaker (or the whole room) is muted. */
  bubbles?: Record<string, SpeechBubble>;
  /** Detached-window mode: render THIS character in slot0's spot instead of the default
   *  `./assets/model.vrm`. Set by App.tsx from the `?solo=` query param a detached
   *  avatar window is opened with (see detached-avatar-window.cjs). */
  modelUrl?: string;
  /** The resident is shown as a VaM picture (VamAvatarView), so slot0's VRM
   *  is not mounted. Extra slots are unaffected. */
  hideResident?: boolean;
  /** Bodies main hid without removing (the swarm). A hidden slot is not mounted. */
  hiddenSlots?: Record<string, true>;
}

interface TargetControls {
  target: THREE.Vector3;
  update: () => void;
}

function supportsTarget(controls: unknown): controls is TargetControls {
  if (!controls || typeof controls !== 'object') return false;
  const candidate = controls as Partial<TargetControls>;
  return candidate.target instanceof THREE.Vector3 &&
    typeof candidate.update === 'function';
}

// D-2xxx: extraSlots avatars WERE rendering — the bug was invisibility, not absence.
// spawn_avatar sent the event, App.tsx updated state, Scene.tsx mounted a real <Avatar> at
// a 1.6-unit x-offset — but FullBodyCamera framed ONLY slot 0's tight bounding box at a
// narrow 20deg FOV, so anything positioned beside slot 0 fell outside the frame entirely.
// The feature was fully wired and completely invisible, which reads identically to "not
// implemented" from the one vantage point that matters (what's on screen). Now frames the
// UNION of every avatar's bounding box, not just slot 0's — with zero extra slots this
// degenerates to exactly the old single-box behavior (a union of one box is that box), so
// nothing changes for the existing single-avatar case.
function FullBodyCamera({
  objects,
  focusUuid,
}: {
  objects: THREE.Object3D[];
  /** When set (per-avatar "Focus camera here"), frame ONLY the object with this uuid
   *  instead of the union of all avatars. Cleared by "Frame everyone". */
  focusUuid?: string | null;
}) {
  const getThreeState = useThree((state) => state.get);
  const controlsReady = useThree((state) => Boolean(state.controls));
  // Measured: this used to guard on `framedObject.current === object` and
  // never re-run for the SAME avatar — so the window is user-resizable
  // (Electron default; nothing sets resizable:false) but resizing it left
  // the framing computed for the OLD aspect ratio in place, which reads as
  // the model being "cut off" the moment the window doesn't match whatever
  // size it first loaded at. Re-frame on size change too, not just on a
  // new avatar object.
  const size = useThree((state) => state.size);
  // Re-frame when the SET of objects changes (count and identity), not just on size —
  // spawning/removing an avatar must re-trigger framing even though slot 0's own object
  // reference never changes.
  const objectsKey = objects.map((o) => o.uuid).join(',');
  // Focus narrows the framed set to one avatar. A focus whose object has since been
  // removed filters to nothing and the effect returns early — the camera holds its last
  // framing until "Frame everyone" clears it, which is the least surprising hold.
  const framed = focusUuid ? objects.filter((o) => o.uuid === focusUuid) : objects;

  // Frame the union of `framed`. Shared by the layout effect (the set or the window changed)
  // and the fit watch below (a body moved, grew or loaded outside the frame).
  // The person moved the camera (orbit, pan, wheel zoom): the fit watch leaves it alone until
  // the stage itself changes (the next frame() from the effect below).
  const userCamera = useRef(false);
  const initializedRef = useRef(false);
  const desiredFramingRef = useRef<FullBodyFraming | null>(null);

  const computeUnionBox = useCallback((targetBox: THREE.Box3) => {
    targetBox.makeEmpty();
    const bonePos = new THREE.Vector3();
    const crownVec = new THREE.Vector3();
    for (const object of framed) {
      object.updateWorldMatrix(true, true);
      const objBox = new THREE.Box3().setFromObject(object);
      // SkinnedMesh Box3.setFromObject uses bind-pose geometry and can underestimate
      // the animated head crown + hair height; expand explicitly using live bone world
      // positions (head + 0.32m crown/hair headroom, feet floor) so Aither's head is
      // never sliced off at the top edge of the companion window.
      object.traverse((node) => {
        const n = (node.name || '').toLowerCase();
        if (n.includes('head') || n.includes('hair') || n.includes('foot') || n.includes('toe')) {
          node.getWorldPosition(bonePos);
          if (Number.isFinite(bonePos.x) && Number.isFinite(bonePos.y) && Number.isFinite(bonePos.z)) {
            objBox.expandByPoint(bonePos);
            if (n.includes('head')) {
              crownVec.set(bonePos.x, bonePos.y + 0.32, bonePos.z);
              objBox.expandByPoint(crownVec);
            }
          }
        }
      });
      targetBox.union(objBox);
    }
    return targetBox;
  }, [framed]);

  const frame = useCallback((opts?: { immediate?: boolean }) => {
    userCamera.current = false;
    const { camera, controls, invalidate } = getThreeState();
    if (
      framed.length === 0 ||
      !(camera instanceof THREE.PerspectiveCamera) ||
      !supportsTarget(controls)
    ) {
      return;
    }

    const box = computeUnionBox(new THREE.Box3());
    if (box.isEmpty()) return;

    // Fit the full head-to-toe bounding box with generous crown headroom (margin=1.22, zoom=1)
    const framing = calculateFullBodyFraming(
      box,
      camera.fov,
      camera.aspect,
      1.22,
      1,
    );
    const reduced =
      typeof window !== 'undefined'
      && (document.documentElement.dataset.reduceMotion === 'true'
        || Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches));
    const immediate = Boolean(opts?.immediate) || !initializedRef.current || reduced;

    if (!immediate && !shouldReframe(camera.position, controls.target, framing)) {
      return;
    }

    camera.near = Math.max(0.01, framing.distance / 100);
    camera.far = Math.max(100, framing.distance * 100);
    camera.updateProjectionMatrix();

    if (immediate) {
      initializedRef.current = true;
      desiredFramingRef.current = null;
      camera.position.copy(framing.position);
      camera.lookAt(framing.target);
      camera.updateMatrixWorld();
      controls.target.copy(framing.target);
      controls.update();
      invalidate();
      return;
    }

    desiredFramingRef.current = framing;
    invalidate();
  }, [computeUnionBox, framed.length, getThreeState]);

  const prevSizeKey = useRef(`${size.width}x${size.height}`);
  useLayoutEffect(() => {
    const sizeKey = `${size.width}x${size.height}`;
    const resized = prevSizeKey.current !== sizeKey;
    prevSizeKey.current = sizeKey;
    // Snap immediately on first mount or live window resize so resizing never lags;
    // glide smoothly when stage membership or focus changes.
    frame({ immediate: !initializedRef.current || resized });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- objectsKey stands in for objects' identities
  }, [controlsReady, getThreeState, objectsKey, focusUuid, size.width, size.height]);

  // 🚩 NO BODY SLICED AT THE WINDOW EDGE (owner P0 2026-11-17: a stage showed a body cut in half).
  // The frame above is computed when the SET of bodies changes; a body placed, tweened, grown or
  // finished loading afterwards could stand outside it. Twice a second, while no button is held
  // (a drag owns the camera's frame of reference), a body whose projected box leaves the view
  // smoothly re-frames the stage so everything fits without snapping or jitter.
  useEffect(() => {
    const { controls } = getThreeState();
    const target = controls as unknown as { addEventListener?: (t: string, f: () => void) => void; removeEventListener?: (t: string, f: () => void) => void } | null;
    if (!target || typeof target.addEventListener !== 'function') return;
    const mark = () => {
      userCamera.current = true;
      desiredFramingRef.current = null;
    };
    target.addEventListener('start', mark);
    return () => target.removeEventListener?.('start', mark);
  }, [controlsReady, getThreeState]);
  const lastFitCheck = useRef(0);
  const fitBoxScratch = useRef(new THREE.Box3());
  const fitVecScratch = useRef(new THREE.Vector3());
  useFrame(({ camera, controls, clock, invalidate }, delta) => {
    // Advance any active smooth camera glide first.
    const desired = desiredFramingRef.current;
    if (desired && !pointerHeld && !userCamera.current && supportsTarget(controls)) {
      const settled = dampFraming(camera.position, controls.target, desired, delta, 12, 0.002);
      camera.lookAt(controls.target);
      camera.updateMatrixWorld();
      controls.update();
      if (settled) desiredFramingRef.current = null;
      else invalidate();
    }
    if (framed.length === 0 || pointerHeld || userCamera.current || desiredFramingRef.current) return;
    const t = clock.getElapsedTime();
    if (t - lastFitCheck.current < 0.5) return;
    lastFitCheck.current = t;
    const box = computeUnionBox(fitBoxScratch.current);
    if (box.isEmpty()) return;
    const corners: Array<{ x: number; y: number; z: number }> = [];
    const vec = fitVecScratch.current;
    for (const x of [box.min.x, box.max.x]) for (const y of [box.min.y, box.max.y]) for (const z of [box.min.z, box.max.z]) {
      const p = vec.set(x, y, z).project(camera);
      corners.push({ x: p.x, y: p.y, z: p.z });
    }
    // A 3% allowance: idle sway and depth padding must never trigger a re-frame jitter loop.
    if (outsideView(corners, -0.03)) frame({ immediate: false });
  });
  return null;
}

/** Frames per second the stage renders at. The display here runs rAF at ~95 Hz
 *  and R3F's default loop rendered (and ran every body's physics) at that rate
 *  whether or not anything moved: measured 2026-09-18 with three bodies, 5.5 s
 *  of script per 6 s. The loop is now on DEMAND and this governor asks for
 *  frames: 60 Hz while anyone is audible or the stage is being handled, 30 Hz
 *  otherwise -- idle animation and hair read the same at 30. */
const ACTIVE_FPS = 30;
const TAIL_FPS = 30;
/** 2026-11-13 (owner: "the overlay feels laggy"): 30 Hz forever while idle cost a GPU
 *  frame every 33 ms behind every app. Idle now steps down to 20 Hz, then 10 Hz once
 *  nothing has moved, spoken or been touched for a minute, and 0 while hidden. The same
 *  policy is electron/toolkit-core.cjs frameBudget (asserted there). */
// Owner 2026-11-16 ("they are lagging quite a bit now", renderer ~1.4 cores): 30 fps cap, 5 fps when
// nothing moves or is hovered, 2 fps after 20 s. Mirrors electron/toolkit-core.cjs FRAME.
// 2026-11-18 (S1): 5 fps was the second half of the lag — with Avatar.tsx's old 1/30 clamp the
// idle mixer advanced 33 ms per 200 ms frame, so every body swayed and blinked at ~16 % speed.
// The mixer now sub-steps (hooks/animationStep.ts), so 15 fps is the lowest rate that still
// reads as real motion; deep idle stays at 2 fps (nothing is happening to look at).
const IDLE_FPS = 15;
const DEEP_IDLE_FPS = 2;
const DEEP_IDLE_AFTER_MS = 20_000;
/** Keep full rate this long after the last pointer/wheel input (orbit damping, drags). */
const INTERACTION_TAIL_MS = 1500;

/** Pure: frames per second the governor wants right now (0 = none). */
function frameBudget(hidden: boolean, active: boolean, sinceInputMs: number): number {
  if (hidden) return 0;
  if (active) return ACTIVE_FPS;
  if (sinceInputMs < INTERACTION_TAIL_MS) return TAIL_FPS;
  return sinceInputMs < DEEP_IDLE_AFTER_MS ? IDLE_FPS : DEEP_IDLE_FPS;
}

function FrameGovernor() {
  const invalidate = useThree((state) => state.invalidate);
  const gl = useThree((state) => state.gl);
  useEffect(() => {
    // A timer at the budget's own interval, not a display-rate rAF that mostly says "not
    // yet": at 95 Hz the old loop woke the renderer ~95 times a second to draw 30.
    let timer: ReturnType<typeof setTimeout> | 0 = 0;
    let raf = 0;
    let lastInput = performance.now();
    const onInput = (e?: Event) => {
      // Forwarded mouse moves over empty click-through pixels (while working in another app
      // behind the transparent avatar window) must NOT bump the 3D stage up to 30 fps.
      if (e && e.type === 'pointermove') {
        const pe = e as PointerEvent;
        if (pe.buttons === 0 && !getPickState().hover) return;
      }
      const quiet = performance.now() - lastInput >= INTERACTION_TAIL_MS;
      lastInput = performance.now();
      // Waking from a slow idle tick: answer the pointer now, not up to 100 ms later.
      if (quiet) schedule(0);
    };
    const el = gl.domElement;
    const tick = () => {
      timer = 0;
      raf = requestAnimationFrame(() => {
        raf = 0;
        invalidate();
        schedule();
      });
    };
    let hibernated = false;
    const schedule = (delayMs?: number) => {
      if (timer) clearTimeout(timer);
      timer = 0;
      if (raf) return;
      const now = performance.now();
      const active = anyoneAudible() || anyVisemes() || orbitSuspend.depth > 0;
      const fps = frameBudget(document.hidden || hibernated, active, now - lastInput);
      if (fps <= 0) return; // hidden or hibernated: visibilitychange / desk:event restarts it
      timer = setTimeout(tick, delayMs ?? Math.max(1, 1000 / fps - 1));
    };
    const onVisibility = () => schedule(0);
    const unsubBridge = window.deskBridge?.subscribe?.((payload: unknown) => {
      const ev = payload as { type?: string; hidden?: boolean } | null;
      if (ev && ev.type === 'hibernation' && typeof ev.hidden === 'boolean') {
        hibernated = ev.hidden;
        if (hibernated) {
          if (timer) { clearTimeout(timer); timer = 0; }
          if (raf) { cancelAnimationFrame(raf); raf = 0; }
        } else {
          schedule(0);
        }
      }
    });
    el.addEventListener('pointerdown', onInput);
    el.addEventListener('pointermove', onInput);
    el.addEventListener('wheel', onInput, { passive: true });
    document.addEventListener('visibilitychange', onVisibility);
    schedule(0);
    return () => {
      if (timer) clearTimeout(timer);
      if (raf) cancelAnimationFrame(raf);
      if (typeof unsubBridge === 'function') unsubBridge();
      el.removeEventListener('pointerdown', onInput);
      el.removeEventListener('pointermove', onInput);
      el.removeEventListener('wheel', onInput);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [gl, invalidate]);
  return null;
}

/**
 * The renderer's own frame rate (S1, 2026-11-18). Nothing in src/ reported frame timing
 * before this: main.cjs had `mainLag`, and perf-gate.cjs was external and manual. This
 * pushes one sample per RENDERED frame into a rolling sampler (perf/frameGap.ts) and ships
 * `{fps, p95GapMs}` to main once a second; GET /health reports it as `stage.render`.
 */
const RENDER_STATS_EVERY_MS = 1000;

function WebGLContextGuard() {
  const gl = useThree((state) => state.gl);
  const invalidate = useThree((state) => state.invalidate);
  useEffect(() => {
    const canvas = gl?.domElement;
    if (!canvas) return;
    let recoverTimer: ReturnType<typeof setTimeout> | null = null;
    const onLost = (event: Event) => {
      event.preventDefault();
      if (recoverTimer) clearTimeout(recoverTimer);
      recoverTimer = setTimeout(() => {
        recoverTimer = null;
        try {
          (window as unknown as { deskBridge?: { reportWebglLost?: () => void } }).deskBridge
            ?.reportWebglLost?.();
        } catch { /* bridge optional */ }
      }, 3500);
    };
    const onRestored = () => {
      if (recoverTimer) {
        clearTimeout(recoverTimer);
        recoverTimer = null;
      }
      invalidate();
    };
    canvas.addEventListener('webglcontextlost', onLost, false);
    canvas.addEventListener('webglcontextrestored', onRestored, false);
    return () => {
      if (recoverTimer) clearTimeout(recoverTimer);
      canvas.removeEventListener('webglcontextlost', onLost, false);
      canvas.removeEventListener('webglcontextrestored', onRestored, false);
    };
  }, [gl, invalidate]);
  return null;
}

function RenderStatsReporter() {
  const sampler = useRef(createFrameGap(2000));
  const sentAt = useRef(0);
  useFrame(() => {
    const now = performance.now();
    sampler.current.push(now);
    if (now - sentAt.current < RENDER_STATS_EVERY_MS) return;
    sentAt.current = now;
    const stats = sampler.current.stats();
    try {
      (window as unknown as { deskBridge?: { reportFrame?: (s: unknown) => void } }).deskBridge
        ?.reportFrame?.(stats);
    } catch { /* window closing */ }
  });
  return null;
}

interface PlacedAvatarProps {
  slotId: string;
  transform: AvatarTransform;
  onDrag: (position: [number, number, number]) => void;
  /** While this body is dragged: where it is now (the drop cue). */
  onDragMove?: (slotId: string, x: number, z: number) => void;
  /** After this body was dropped: where it landed (stages by direct manipulation). */
  onDropped?: (slotId: string, x: number, z: number) => void;
  onScale: (scale: number) => void;
  /** Committed yaw after a ROT-mode drag on THIS avatar (radians). */
  onRotate: (yaw: number) => void;
  /** Clean LEFT-CLICK (no drag) on the avatar: the contextual "bring this one
   *  front and center" action — also the recovery move when an avatar got lost. */
  avatarProps: Omit<AvatarProps, 'onReady'>;
  onReady: (scene: THREE.Object3D) => void;
  bubble?: SpeechBubble;
  /** The owner's physics knobs for THIS body (cast.json `physics`, via a
   *  `tune-avatar` event). Multipliers over the model's authored springs. */
  physics?: DeskSpringTuning;
  /** A forked character's recipe (character.json `customise`, via a
   *  `customise-avatar` event): this body renders its BASE's mesh with these
   *  deltas applied. Absent for an ordinary character. */
  customise?: DeskCustomise;
  /** The body's injuries + the tier this desk's viewer may see them at (an `injuries-avatar`
   *  event; electron/injuries.cjs). Drawn on the RAW bones by injuries/injury-overlay.ts. */
  injuries?: DeskInjuries;
}

/** ALL avatars share ONE OrbitControls, so "disable on my drag start / enable on my drag
 *  end" from two avatars can race: A's drag-end re-enabled orbit while B was mid-drag,
 *  and the camera fought B's drag -- the measured "janky" half of the bug. Depth-count
 *  instead: orbit comes back only when the LAST active drag ends. Module-level is fine;
 *  one canvas per window (solo windows are separate processes with their own module). */
const orbitSuspend = { depth: 0 };
function suspendOrbit(orbit: { enabled?: boolean } | null) {
  if (orbit && orbitSuspend.depth++ === 0) orbit.enabled = false;
}
function resumeOrbit(orbit: { enabled?: boolean } | null) {
  orbitSuspend.depth = Math.max(0, orbitSuspend.depth - 1);
  if (orbit && orbitSuspend.depth === 0) orbit.enabled = true;
}

/** Wraps one Avatar in its OWN draggable/scalable group -- fixes "they just get put into
 *  the same box and rotate together, no individual movement or setting". Left-drag ON
 *  the avatar moves it across the ground plane; the shared OrbitControls camera still
 *  owns left-drag on EMPTY space (rotate). Scroll while hovering an avatar scales that
 *  one avatar only.
 *
 *  De-jank: during a drag the group is moved IMPERATIVELY via a ref every pointermove --
 *  the previous version setState'd per move, forcing a full React re-render between the
 *  pointer moving and the avatar following it (the "janky" stutter). The
 *  position is committed to persisted layout state ONCE, on pointerup. All live values
 *  (y, scale) are read through refs so a re-render mid-drag can never strand the drag on
 *  a stale closure. */
/** A body that cannot be animated at all is handed back to its fairy by main: never a T-pose on screen. */
function reportBodyBroken(slotId: string) {
  try { window.deskBridge?.bodyBroken?.(slotId); } catch { /* the bridge is optional */ }
}

/**
 * The body a right PRESS landed on: ONE for the window, not one per body (review of #118). The menu
 * opens on the RELEASE, by when the idle has swayed the body a few pixels: re-picking there missed the
 * edge of a shoulder, the deck was already silenced, and the right-click opened nothing (2026-11-16).
 * Every press clears it first (capture phase, before any body's handler), so it never goes stale.
 */
let rightPress: { slot: string; at: number } | null = null;
const RIGHT_PRESS_TTL_MS = 3000;
if (typeof window !== 'undefined') {
  window.addEventListener('pointerdown', () => { rightPress = null; }, true);
}

function PlacedAvatar({ slotId, transform, onDrag, onDragMove, onDropped, onScale, onRotate, avatarProps, onReady, bubble, physics, customise, injuries }: PlacedAvatarProps) {
  const getThreeState = useThree((state) => state.get);
  const groupRef = useRef<THREE.Group>(null);
  const transformRef = useRef(transform);
  transformRef.current = transform;
  const physicsRef = useRef(physics ?? DEFAULT_SPRING_TUNING);
  physicsRef.current = physics ?? DEFAULT_SPRING_TUNING;
  const customiseRef = useRef(customise);
  customiseRef.current = customise;
  const draggingRef = useRef(false);
  // Where the left button went down, so pointerup can tell a CLICK (focus the
  // avatar) from a DRAG (move/rotate) — the same 5-6px band the drag hook uses.
  const clickStartRef = useRef<{ x: number; y: number } | null>(null);
  // Plan: click/hold-to-talk on the avatar (owner 2026-09-22: "let you click
  // on the avatar... hold a button to talk"). Scoped to slot0 (Aither's own
  // resident body) -- the mic is ONE global stream, not per-avatar, so only
  // the body that answers by voice should trigger it; another session's
  // avatar is a future "steer that session" gesture, not this one.
  const holdTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const holdingTalkRef = useRef(false);
  // How far a right-button press travelled: a right-DRAG turns the body and
  // must not also open the menu on release; a right-CLICK (no travel) does.
  const rightTravelRef = useRef(0);

  // The VRM behind this slot, once loaded: the spring compensation below needs
  // it, and only the loader hangs it on the scene (scene.userData.vrm).
  const vrmRef = useRef<VRM | null>(null);
  const drawInjuries = useInjuryOverlay(vrmRef, injuries);
  // The head bone the caption is parented to. STATE, not a ref: the bubble has to
  // re-render into the bone the moment the model lands.
  const [headBone, setHeadBone] = useState<THREE.Object3D | null>(null);

  // The pick registry (hooks/avatarPick.ts): this body's group is what the id render draws as ITS
  // flat colour, so a click is decided by what is painted, not by the grab proxy's box.
  useLayoutEffect(() => {
    registerAvatarGroup(slotId, groupRef.current);
    return () => forgetSlot(slotId);
  }, [slotId]);
  /** Is the pixel under this event THIS body's? A gap is nobody's; where bodies overlap the
   *  front-most wins (the depth buffer decided). Without a picker the proxy box stands alone. */
  const isMine = (event: { nativeEvent: MouseEvent | PointerEvent }) =>
    !hasPicker() || pickNear(event.nativeEvent.clientX, event.nativeEvent.clientY, PICK_SLOP_PX) === slotId;


  // Committed transform -> group, EXCEPT while a drag owns the group imperatively.
  useLayoutEffect(() => {
    if (draggingRef.current) return;
    const group = groupRef.current;
    if (!group) return;
    group.position.set(...transform.position);
    group.scale.setScalar(clampBodyScale(transform.scale));
    group.rotation.y = transform.yaw ?? 0;
    // The layout scale is what the springs cannot see (applySpringScale): a
    // persisted 0.4 shoved every hair chain out over a 2.5x-too-big head
    // collider on every boot (owner, 2026-09-13). Re-derive the spring
    // constants from the SAME number that scaled the group, in the same effect.
    if (vrmRef.current) applySpringScale(vrmRef.current, clampBodyScale(transform.scale), physicsRef.current);
    // Keyed on the VALUES: a slot with no stored layout gets a fresh default
    // object every render, and an identity dep re-ran this (and the spring
    // rescale over every joint) on each one.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [transform.position[0], transform.position[1], transform.position[2], transform.scale, transform.yaw]);

  // The physics knobs change on their own clock (a fader in the Cast pane, a
  // cast.json edit): re-derive the springs from the SAME scale the group has,
  // without touching the layout. Keyed on the values for the same reason as above.
  const p = physics ?? DEFAULT_SPRING_TUNING;
  useEffect(() => {
    if (vrmRef.current) applySpringScale(vrmRef.current, clampBodyScale(transformRef.current.scale), physicsRef.current);
  }, [p.enabled, p.weight, p.stiffness, p.damping, p.jiggle]);

  // The recipe changes on its own clock (a fork edited while the desk runs).
  // applyCustomise is idempotent over the AUTHORED values, so re-applying a
  // changed recipe does not compound.
  const recipeKey = customise ? JSON.stringify(customise) : '';
  useEffect(() => {
    if (vrmRef.current) applyCustomise(vrmRef.current, customiseRef.current);
  }, [recipeKey]);

  const onDragMoveRef = useRef(onDragMove);
  onDragMoveRef.current = onDragMove;
  const onDroppedRef = useRef(onDropped);
  onDroppedRef.current = onDropped;
  const { beginDrag } = useAvatarDrag(
    (nx, nz) => {
      const group = groupRef.current;
      if (group) group.position.set(nx, transformRef.current.position[1], nz);
      onDragMoveRef.current?.(slotId, nx, nz);
    },
    // Where the avatar IS when the pointer goes down: the drag's start, so the
    // screen-space delta applies on top of the real position, never a jump.
    () => ({
      x: groupRef.current?.position.x ?? transformRef.current.position[0],
      z: groupRef.current?.position.z ?? transformRef.current.position[2],
    }),
  );

  // ALL pointer interaction (grab, scale, wheel) lives on ONE invisible proxy box,
  // never on the group itself. R3F raycasts its whole interaction list on every
  // pointermove whenever any object carries move/over/out handlers -- and a
  // VRM-bearing group in that list makes every pointermove recurse tens of
  // thousands of triangles: the measured "laggy when moving it around"
  // (2026-08-25). A box that approximates the body is one raycast per move; the
  // VRM stays OUT of the interaction layer entirely. The proxy mounts only once
  // the VRM reports ready, preserving the "no grab cursor = still loading" tell.
  // opacity-0 material rather than visible=false so the proxy is unambiguously
  // raycastable on every three.js version.
  const [ready, setReady] = useState(false);
  const onReadyRef = useRef(onReady);
  onReadyRef.current = onReady;
  const handleReady = useCallback(
    (scene: THREE.Object3D, vrm?: VRM) => {
      // The model usually lands AFTER the layout effect restored the scale, so
      // the compensation must also run here, with the scale the group already has.
      vrmRef.current = vrm ?? null;
      if (vrm) applySpringScale(vrm, clampBodyScale(transformRef.current.scale), physicsRef.current);
      // The fork's own look, on the shared mesh. Before onReady, so nothing
      // downstream measures the body at its un-customised proportions.
      if (vrm) applyCustomise(vrm, customiseRef.current);
      // Injuries after the recipe: a fork's bone scales are its own; the overlay measures the result.
      if (vrm) drawInjuries(vrm, true);
      setHeadBone(vrm?.humanoid?.getNormalizedBoneNode('head') ?? null);
      setReady(true);
      onReadyRef.current(scene);
    },
    [drawInjuries],
  );

  return (
    <group
      ref={groupRef}
      position={transform.position}
      scale={clampBodyScale(transform.scale)}
    >
      {ready ? (
        <mesh
          position={[0, 1.05, 0]}
          userData={{ pickProxy: true }}
          onPointerDown={(event) => {
            // Only the body actually painted under the pointer takes the press; the others let
            // it fall through to whatever is behind them (no stopPropagation).
            const mine = isMine(event);
            if (mine && event.button === 2) rightPress = { slot: slotId, at: Date.now() };
            if (!mine) return;
            if (event.button === 0) setSelected(slotId);
            // Tell the preload's window-level right-click handler this click hit an
            // AVATAR (dataset flag on the canvas) so it opens the per-avatar menu via
            // main instead of the deck. R3F delivers every button to this handler, so
            // non-right clicks clear any stale flag from a drag that ended elsewhere.
            const canvasTarget = event.nativeEvent.target as HTMLElement | null;
            if (canvasTarget?.dataset) {
              if (event.button === 2) canvasTarget.dataset.rightOnAvatar = slotId;
              else delete canvasTarget.dataset.rightOnAvatar;
            }
            if (event.button === 0) {
              clickStartRef.current = {
                x: event.nativeEvent.clientX,
                y: event.nativeEvent.clientY,
              };
            }
            if (event.button !== 0 && event.button !== 2) return;
            // Gestures v6 (owner 2026-12-07):
            //   left-drag          = pick up & MOVE the 3D Avatar window freely across monitors
            //   Shift + left-drag  = reposition body inside multi-avatar 3D stage
            //   right-drag         = TURN (yaw) this body
            //   wheel              = resize this body
            //   right-CLICK        = open the Orb Radial Menu at cursor
            // NEVER toggle Open Mic on body click/hold (caused accidental mic spam while dragging).
            const { controls } = getThreeState();
            const orbit = controls as { enabled?: boolean } | null;
            if (event.button === 2) {
              // Right-DRAG turns THIS avatar (yaw). A right-click that never
              // travels reaches onContextMenu below and opens the radial menu instead.
              event.stopPropagation();
              suspendOrbit(orbit);
              draggingRef.current = true;
              const startX = event.nativeEvent.clientX;
              const startYaw = groupRef.current?.rotation.y ?? transformRef.current.yaw ?? 0;
              rightTravelRef.current = 0;
              const prevCursor = document.body.style.cursor;
              const onMove = (move: PointerEvent) => {
                const travel = Math.abs(move.clientX - startX);
                rightTravelRef.current = Math.max(rightTravelRef.current, travel);
                if (travel >= 3) document.body.style.cursor = 'ew-resize';
                const group = groupRef.current;
                if (group) {
                  group.rotation.y = startYaw + (move.clientX - startX) * 0.012;
                  getThreeState().invalidate();
                }
              };
              let turned = false;
              let stopAbort: () => void = () => {};
              const onUp = () => {
                if (turned) return;
                turned = true;
                window.removeEventListener('pointermove', onMove);
                window.removeEventListener('pointerup', onUp);
                stopAbort();
                document.body.style.cursor = prevCursor === 'ew-resize' ? '' : prevCursor;
                draggingRef.current = false;
                resumeOrbit(orbit);
                const group = groupRef.current;
                if (group) onRotate(group.rotation.y);
              };
              window.addEventListener('pointermove', onMove);
              window.addEventListener('pointerup', onUp);
              stopAbort = onDragAbort(onUp);
              return;
            }
            event.stopPropagation();
            suspendOrbit(orbit);
            draggingRef.current = true;
            const bridge = window.deskBridge as unknown as {
              startWindowDrag?: (mode?: string) => void;
              moveWindowDrag?: () => void;
              endWindowDrag?: () => void;
            } | undefined;
            if (!event.nativeEvent.shiftKey && bridge?.startWindowDrag && bridge?.moveWindowDrag && bridge?.endWindowDrag) {
              // Pick up & move the whole 3D avatar window anywhere on screen (no invisible box wall).
              // Capture the pointer immediately on pointerdown so fast drags across Wayland/XWayland
              // boundaries never lose pointermove/pointerup or hand off to OrbitControls.
              event.nativeEvent.stopImmediatePropagation?.();
              const startX = event.nativeEvent.clientX;
              const startY = event.nativeEvent.clientY;
              const pointerId = event.nativeEvent.pointerId;
              const captureEl = event.nativeEvent.target instanceof Element ? event.nativeEvent.target : null;
              let captured = false;
              if (captureEl && typeof captureEl.setPointerCapture === 'function' && typeof pointerId === 'number') {
                try {
                  captureEl.setPointerCapture(pointerId);
                  captured = true;
                } catch { /* ignore */ }
              }
              let winDragActive = false;
              let ended = false;
              let moveRaf = 0;
              let stopAbort: () => void = () => {};
              const flushWinMove = () => {
                moveRaf = 0;
                if (!ended && winDragActive) bridge.moveWindowDrag?.();
              };
              const onWinMove = (move: PointerEvent) => {
                if (!winDragActive) {
                  if (Math.hypot(move.clientX - startX, move.clientY - startY) < 3) return;
                  winDragActive = true;
                  document.body.style.cursor = 'grabbing';
                  bridge.startWindowDrag?.('move');
                  bridge.moveWindowDrag?.();
                  return;
                }
                if (!moveRaf) moveRaf = window.requestAnimationFrame(flushWinMove);
              };
              const onWinUp = () => {
                if (ended) return;
                ended = true;
                if (moveRaf) {
                  window.cancelAnimationFrame(moveRaf);
                  moveRaf = 0;
                }
                window.removeEventListener('pointermove', onWinMove);
                window.removeEventListener('pointerup', onWinUp);
                stopAbort();
                if (captured && captureEl && typeof captureEl.releasePointerCapture === 'function' && typeof pointerId === 'number') {
                  try { captureEl.releasePointerCapture(pointerId); } catch { /* ignore */ }
                }
                if (winDragActive) {
                  bridge.moveWindowDrag?.();
                  bridge.endWindowDrag?.();
                }
                document.body.style.cursor = '';
                draggingRef.current = false;
                resumeOrbit(orbit);
              };
              window.addEventListener('pointermove', onWinMove);
              window.addEventListener('pointerup', onWinUp);
              stopAbort = onDragAbort(onWinUp, onWinMove);
              return;
            }
            beginDrag(event.nativeEvent.clientX, event.nativeEvent.clientY, () => {
              draggingRef.current = false;
              resumeOrbit(orbit);
              const group = groupRef.current;
              if (group) {
                // Single commit: persists the final spot (localStorage-backed)
                // without a re-render storm during the gesture.
                onDrag([group.position.x, transformRef.current.position[1], group.position.z]);
                onDroppedRef.current?.(slotId, group.position.x, group.position.z);
              }
            });
          }}
          onPointerOver={() => {
            // With the pick running, hover and the cursor come from the pixel (clickThrough.ts).
            if (hasPicker()) return;
            document.body.style.cursor = 'grab';
            avatarPointerOver();
          }}
          onPointerOut={() => {
            if (hasPicker()) return;
            document.body.style.cursor = '';
            avatarPointerOut();
          }}
          onWheel={(event) => {
            if (!isMine(event)) return;
            event.stopPropagation();
            const bridge = window.deskBridge as unknown as {
              zoomAvatarWindow?: (opts: { deltaY?: number; pinch?: boolean }) => void;
            } | undefined;
            if (!event.nativeEvent.shiftKey && bridge?.zoomAvatarWindow) {
              event.nativeEvent.preventDefault();
              bridge.zoomAvatarWindow({
                deltaY: event.nativeEvent.deltaY,
                pinch: event.nativeEvent.ctrlKey,
              });
              return;
            }
            onScale(clampScale(transformRef.current.scale - event.nativeEvent.deltaY * 0.001));
          }}
          onPointerUp={(event) => {
            if (event.button !== 0 || !clickStartRef.current) return;
            // Owner 2026-12-07: clicking or grabbing Aither's body never toggles Open Mic.
            // Voice lives cleanly on Ctrl+Shift+Space or the Radial Menu.
            if (holdTimerRef.current) {
              clearTimeout(holdTimerRef.current);
              holdTimerRef.current = null;
            }
            holdingTalkRef.current = false;
            clickStartRef.current = null;
          }}
          onContextMenu={(event) => {
            const press = rightPress && Date.now() - rightPress.at < RIGHT_PRESS_TTL_MS ? rightPress : null;
            if (press) {
              if (press.slot !== slotId) return;
              rightPress = null;
            } else if (!isMine(event)) return;
            event.stopPropagation();
            if (rightTravelRef.current >= 6) return;
            const bridge = window.deskBridge as unknown as {
              openRadialMenu?: () => void;
              avatarContextMenu?: (slot: string) => void;
            } | undefined;
            if (bridge?.openRadialMenu) bridge.openRadialMenu();
            else bridge?.avatarContextMenu?.(slotId);
          }}
        >
          {/* Generous on purpose: this box only DELIVERS the event to the body. WHICH body takes it is
              decided by the pixel pick (isMine), so the box must never be smaller than the body
              (arms out, a long skirt) -- a click on a painted pixel outside a tight box never
              arrived at all (measured 2026-11-16 with the pick proof). */}
          <boxGeometry args={[3.6, 2.8, 2.6]} />
          <meshBasicMaterial transparent opacity={0} depthWrite={false} />
        </mesh>
      ) : null}
      <Avatar {...avatarProps} onReady={handleReady} onBroken={reportBodyBroken} />
      {bubble && headBone ? createPortal(
        // pointer-events are off end to end: the caption sits right where the
        // owner grabs an avatar, and one that eats the drag would make a talking
        // agent impossible to move. Never render a disembodied bubble when no
        // headBone is loaded in this window.
        <Html
          key={bubble.seq}
          position={[0, BUBBLE_OVER_HEAD, 0]}
          center
          zIndexRange={[30, 0]}
          style={{ pointerEvents: 'none' }}
        >
          <SpeechBubbleView bubble={bubble} />
        </Html>,
        headBone,
      ) : null}
    </group>
  );
}

export function Scene(props: SceneProps) {
  const [avatarScene, setAvatarScene] = useState<THREE.Object3D | null>(null);
  const handleAvatarReady = useCallback((scene: THREE.Object3D) => {
    setAvatarScene(scene);
  }, []);

  const { extraSlots = [] } = props;

  // The live layout, readable from the placement default without a dependency
  // cycle (the hook that owns the layout takes the default as its input).
  const layoutRef = useRef<Record<string, AvatarTransform>>({});
  const defaultTransform = useCallback(
    (slotId: string): AvatarTransform => {
      if (slotId === 'slot0') return { position: [0, 0, 0], scale: 1 };
      // The nearest FREE spot, never an index: two spawned bodies used to land
      // on the same point after a removal (see stagePlacement.ts).
      //
      // A slot that has never been dragged has NO layout entry, and reading
      // only stored entries dropped it from `occupied` entirely -- so every
      // freshly spawned body computed the SAME first free spot and they landed
      // exactly on top of each other. Overlapping bodies share one raycast
      // target, so a click moves the front one and the rest read as having
      // disappeared (owner, 2026-09-19). Walking the roster in order and
      // assigning each unplaced slot the spot it WOULD take keeps the
      // computation deterministic and every body its own x.
      const occupied = [0];
      for (const slot of extraSlots) {
        if (slot.slotId === slotId) break;
        const stored = layoutRef.current[slot.slotId]?.position[0];
        occupied.push(typeof stored === 'number' ? stored : freeSpot(occupied, POSITION_BOUND));
      }
      for (const slot of extraSlots) {
        // Slots after this one in the roster can still hold a STORED position,
        // which this slot must not sit on; their defaults are decided above.
        if (slot.slotId === slotId) continue;
        const stored = layoutRef.current[slot.slotId]?.position[0];
        if (typeof stored === 'number' && !occupied.includes(stored)) occupied.push(stored);
      }
      return { position: [freeSpot(occupied, POSITION_BOUND), 0, 0], scale: 1 };
    },
    [extraSlots],
  );
  const { layout, getTransform, setPosition, setScale, setYaw, clearSlot } = useAvatarLayout(defaultTransform);
  layoutRef.current = layout;
  // Stages by direct manipulation (stage-direct.ts): main tells the renderer which bodies share
  // a stage (`stage-groups`); a body dropped on another joins it; a handle over the group moves it.
  const [stageGroups, setStageGroups] = useState<StageGroup[]>([]);
  const [dropCue, setDropCue] = useState<string | null>(null);
  const dropCueRef = useRef<string | null>(null);
  const slotIdsRef = useRef<string[]>([]);
  slotIdsRef.current = ['slot0', ...extraSlots.map((slot) => slot.slotId)];
  /** The other bodies on stage, where they stand now. */
  const otherSpots = useCallback(
    (slotId: string) => slotIdsRef.current
      .filter((id) => id !== slotId && !props.hiddenSlots?.[id])
      .map((id) => {
        const p = layoutRef.current[id]?.position ?? getTransform(id).position;
        return { slotId: id, x: p[0], z: p[2] };
      }),
    [getTransform, props.hiddenSlots],
  );
  const handleDragMove = useCallback((slotId: string, x: number, z: number) => {
    const target = dropTarget({ slotId, x, z }, otherSpots(slotId));
    if (target !== dropCueRef.current) {
      dropCueRef.current = target;
      setDropCue(target);
    }
  }, [otherSpots]);
  const handleDropped = useCallback((slotId: string, x: number, z: number) => {
    const target = dropTarget({ slotId, x, z }, otherSpots(slotId));
    dropCueRef.current = null;
    setDropCue(null);
    // Main's copy of where bodies stand only knows swarm placements: tell it where this drop left them,
    // so the stage is seated around where the owner is looking (review of #105), then join.
    if (target) {
      const here: Record<string, number> = { [slotId]: x };
      for (const spot of otherSpots(slotId)) here[spot.slotId] = spot.x;
      window.deskBridge?.stageSync?.(here);
      window.deskBridge?.stageDrop?.(slotId, target);
    }
  }, [otherSpots]);
  // An authored placement (`place-avatar`, the cast file via main) goes through the
  // SAME setters a drag does, one component at a time: an omitted or rejected field
  // leaves that component alone, so a defaulted slot keeps its free-spot placement
  // instead of having the default frozen into the stored layout. authoredFields()
  // has already dropped anything outside the stage bounds (drop, never clamp).
  const applyPlace = useCallback(
    (slotId: string, fields: ReturnType<typeof authoredFields>) => {
      if (fields.position) setPosition(slotId, fields.position);
      if (fields.scale !== undefined) setScale(slotId, fields.scale);
      if (fields.yaw !== undefined) setYaw(slotId, fields.yaw);
    },
    [setPosition, setScale, setYaw],
  );
  // 🚩 spawn-avatar is handled by App and reaches Scene as a PROP one render later,
  // so a place-avatar main sends right behind its spawn can arrive while the slot is
  // not yet in extraSlots. Dropping it would read as "the setting does nothing";
  // writing it straight into the layout would let a slot that never spawns leave a
  // spot for whatever later body reuses the id (the leak cleared just below). So it
  // waits here, briefly, and is applied the moment the slot goes live.
  const pendingPlaceRef = useRef(new Map<string, { fields: ReturnType<typeof authoredFields>; at: number }>());
  // Per-slot physics knobs (tune-avatar). Kept for slots that are not live yet
  // too -- main sends the tune right behind the spawn -- and dropped with the
  // slot below, so a reused id never inherits the last body's feel.
  const [physicsBySlot, setPhysicsBySlot] = useState<Record<string, DeskSpringTuning>>({});
  const [customiseBySlot, setCustomiseBySlot] = useState<Record<string, DeskCustomise>>({});
  const [injuriesBySlot, setInjuriesBySlot] = useState<Record<string, DeskInjuries>>({});
  // A removed slot's stored spot must not leak onto whatever LATER slot reuses that id
  // (nextFreeSlotId() reuses freed ids), so clear it the moment it drops out of extraSlots.
  const previousExtraIdsRef = useState(() => new Set<string>())[0];
  useLayoutEffect(() => {
    const liveIds = new Set(extraSlots.map((s) => s.slotId));
    for (const id of previousExtraIdsRef) {
      if (!liveIds.has(id)) {
        clearSlot(id);
        setPhysicsBySlot((current) => {
          if (!(id in current)) return current;
          const next = { ...current };
          delete next[id];
          return next;
        });
      }
    }
    previousExtraIdsRef.clear();
    liveIds.forEach((id) => previousExtraIdsRef.add(id));
    const now = Date.now();
    for (const [id, pending] of pendingPlaceRef.current) {
      if (now - pending.at > PLACE_PENDING_MS) pendingPlaceRef.current.delete(id);
      else if (liveIds.has(id)) {
        pendingPlaceRef.current.delete(id);
        applyPlace(id, pending.fields);
      }
    }
  }, [extraSlots, clearSlot, previousExtraIdsRef, applyPlace]);

  // Every avatar's ready scene object, slot 0 plus each spawned extra — this is what
  // FullBodyCamera unions to frame all of them, not just slot 0. A plain object keyed by
  // slotId (not an array pushed to) so a slot that unmounts (remove_avatar) cleanly drops
  // out rather than leaving a stale entry.
  const [extraScenes, setExtraScenes] = useState<Record<string, THREE.Object3D>>({});
  const handleExtraReady = useCallback((slotId: string, scene: THREE.Object3D) => {
    // BAIL OUT when nothing changed. This used to return a fresh object every
    // call, and it is called from a ready-effect that re-fired on every render
    // (the inline onReady below was a new closure each time): render -> effect
    // -> setState(new object) -> render, forever. Measured 2026-09-18 with three
    // stage bodies idle: R3F's commitUpdate/configure/deep-equal plus
    // applySpringScale burned ~1.4 s of every 6 s doing nothing.
    setExtraScenes((current) => (current[slotId] === scene ? current : { ...current, [slotId]: scene }));
  }, []);
  // Drop scenes for slots that no longer exist (remove_avatar) — otherwise a removed
  // avatar's LAST bounding box keeps being unioned into the camera framing forever.
  useLayoutEffect(() => {
    setExtraScenes((current) => {
      const liveIds = new Set(extraSlots.map((s) => s.slotId));
      const next: Record<string, THREE.Object3D> = {};
      let changed = false;
      for (const [id, scene] of Object.entries(current)) {
        if (liveIds.has(id)) next[id] = scene;
        else changed = true;
      }
      return changed ? next : current;
    });
  }, [extraSlots]);

  const allObjects = [
    ...(avatarScene ? [avatarScene] : []),
    ...Object.values(extraScenes),
  ];

  // Per-avatar context-menu actions, delivered by main over the same desk:event wire
  // spawn/remove use. Subscribing HERE (not App) keeps every camera/layout write next
  // to the state it mutates; App's own subscription handles the spawn/remove half and
  // both listeners coexist (the preload subscribe returns its own unsubscribe).
  const [focusUuid, setFocusUuid] = useState<string | null>(null);
  // The one focus entry point: the context menu's "Focus camera here" (main ->
  // desk:event). A left-click used to be a second one and it made bodies vanish.
  const focusSlot = useCallback(
    (slotId: string | null) => {
      if (!slotId) {
        setFocusUuid(null);
      } else if (slotId === 'slot0') {
        setFocusUuid(avatarScene?.uuid ?? null);
      } else {
        setFocusUuid(extraScenes[slotId]?.uuid ?? null);
      }
    },
    [avatarScene, extraScenes],
  );
  useEffect(() => {
    const bridge = window.deskBridge;
    if (!bridge) return;
    return bridge.subscribe((event) => {
      if (event.type === 'focus-avatar') {
        focusSlot(event.slotId);
      } else if (event.type === 'stage-groups') {
        setStageGroups(sanitizeGroups(event.groups, slotIdsRef.current));
      } else if (event.type === 'reset-avatar-layout') {
        clearSlot(event.slotId);
      } else if (event.type === 'stage-arrange') {
        // Plan 40 slice G. Main names an ARRANGEMENT; the geometry lives here,
        // beside the bounds it has to respect (src/stage/arrangements.ts).
        const name = event.arrangement;
        if (!isArrangement(name)) return;
        const ids = ['slot0', ...extraSlots.map((slot) => slot.slotId)];
        if (name === 'reset') {
          ids.forEach((id) => clearSlot(id));
          return;
        }
        const placed = arrange(name, ids, {
          focus: event.slotId ?? null,
          pair: Array.isArray(event.pair) ? event.pair : [],
        });
        for (const [id, transform] of Object.entries(placed)) {
          setPosition(id, transform.position);
          setScale(id, transform.scale);
          setYaw(id, transform.yaw ?? 0);
        }
      } else if (event.type === 'tune-avatar') {
        // The owner's physics knobs for one body (cast.json `physics`, resolved
        // by main). Sanitised here: a dropped field is "as authored", never 0.
        const id = event.slotId;
        if (typeof id !== 'string' || !id) return;
        const tuning = sanitizeSpringTuning(event.physics);
        setPhysicsBySlot((current) => ({ ...current, [id]: tuning }));
      } else if (event.type === 'customise-avatar') {
        const id = event.slotId;
        if (typeof id !== 'string' || !id) return;
        setCustomiseBySlot((current) => ({ ...current, [id]: event.customise || {} }));
      } else if (event.type === 'injuries-avatar') {
        const id = event.slotId;
        if (typeof id !== 'string' || !id) return;
        setInjuriesBySlot((current) => ({ ...current, [id]: sanitizeDeskInjuries(event) }));
      } else if (event.type === 'place-avatar') {
        // One AUTHORED body, from the cast file via main: an exact spot for a named
        // agent, which is what the single free lane per side cannot express (see
        // stagePlacement's STAGE_STEP note). Same bounds as every other write.
        const id = event.slotId;
        if (typeof id !== 'string' || !id) return;
        const fields = authoredFields(event);
        if (id === 'slot0' || extraSlots.some((slot) => slot.slotId === id)) {
          applyPlace(id, fields);
        } else {
          pendingPlaceRef.current.set(id, { fields, at: Date.now() });
        }
      }
    });
  }, [focusSlot, clearSlot, extraSlots, setPosition, setScale, setYaw, applyPlace]);

  // Solo floating avatar: left-click-and-drag anywhere on Aither's interactive canvas
  // moves her window smoothly across Wayland/XWayland monitors without pixel-pick misses
  // or OrbitControls hijacking. Multi-avatar stages and Shift+drag still use PlacedAvatar.
  useEffect(() => {
    const onPointerDown = (e: PointerEvent) => {
      if (e.button !== 0 || e.shiftKey || extraSlots.length > 0) return;
      const target = e.target instanceof Element ? e.target : null;
      if (!target || target.tagName !== 'CANVAS') return;
      if (target.closest('.beads, .speech-bubble, .gesture-hint, [data-no-drag="true"]')) return;
      const bridge = window.deskBridge as unknown as {
        startWindowDrag?: (mode?: string) => void;
        moveWindowDrag?: () => void;
        endWindowDrag?: () => void;
      } | undefined;
      if (!bridge?.startWindowDrag || !bridge?.moveWindowDrag || !bridge?.endWindowDrag) return;
      e.stopImmediatePropagation();
      setSelected('slot0');
      const startX = e.clientX;
      const startY = e.clientY;
      const pointerId = e.pointerId;
      let captured = false;
      if (typeof target.setPointerCapture === 'function' && typeof pointerId === 'number') {
        try {
          target.setPointerCapture(pointerId);
          captured = true;
        } catch { /* ignore */ }
      }
      let winDragActive = false;
      let ended = false;
      let moveRaf = 0;
      let stopAbort: () => void = () => {};
      const flushWinMove = () => {
        moveRaf = 0;
        if (!ended && winDragActive) bridge.moveWindowDrag?.();
      };
      const onWinMove = (move: PointerEvent) => {
        if (!winDragActive) {
          if (Math.hypot(move.clientX - startX, move.clientY - startY) < 3) return;
          winDragActive = true;
          document.body.style.cursor = 'grabbing';
          bridge.startWindowDrag?.('move');
          bridge.moveWindowDrag?.();
          return;
        }
        if (!moveRaf) moveRaf = window.requestAnimationFrame(flushWinMove);
      };
      const onWinUp = () => {
        if (ended) return;
        ended = true;
        if (moveRaf) {
          window.cancelAnimationFrame(moveRaf);
          moveRaf = 0;
        }
        window.removeEventListener('pointermove', onWinMove);
        window.removeEventListener('pointerup', onWinUp);
        stopAbort();
        if (captured && typeof target.releasePointerCapture === 'function' && typeof pointerId === 'number') {
          try { target.releasePointerCapture(pointerId); } catch { /* ignore */ }
        }
        if (winDragActive) {
          bridge.moveWindowDrag?.();
          bridge.endWindowDrag?.();
        }
        document.body.style.cursor = '';
      };
      window.addEventListener('pointermove', onWinMove);
      window.addEventListener('pointerup', onWinUp);
      stopAbort = onDragAbort(onWinUp, onWinMove);
    };
    const onWheel = (e: WheelEvent) => {
      if (e.shiftKey || extraSlots.length > 0) return;
      const target = e.target instanceof Element ? e.target : null;
      if (target && target.closest('.beads, .speech-bubble, .gesture-hint, [data-scrollable="true"]')) return;
      const bridge = window.deskBridge as unknown as {
        zoomAvatarWindow?: (opts: { deltaY?: number; pinch?: boolean }) => void;
      } | undefined;
      if (!bridge?.zoomAvatarWindow) return;
      e.preventDefault();
      e.stopPropagation();
      bridge.zoomAvatarWindow({ deltaY: e.deltaY, pinch: e.ctrlKey });
    };
    window.addEventListener('pointerdown', onPointerDown, { capture: true });
    window.addEventListener('wheel', onWheel, { capture: true, passive: false });
    return () => {
      window.removeEventListener('pointerdown', onPointerDown, { capture: true });
      window.removeEventListener('wheel', onWheel, { capture: true });
    };
  }, [extraSlots.length]);

  return (
    <Canvas
      camera={{ position: [0, 2, 4.8], fov: 20 }}
      frameloop="demand"
      // dpr capped at 1: this scene previously rendered at up to 1.5x device pixels,
      // i.e. ~2.25x the fill-rate, for an anti-aliased overlay nobody reads text in.
      // On a loaded box that supersampling is the difference between smooth and janky.
      dpr={1}
      gl={{
        // MSAA stays ON: off saves ~1.1 s of GL wait per 6 s under software present
        // (3.8 -> 2.65, measured 2026-09-18) and visibly staircases every outline.
        antialias: true,
        alpha: true,
        // NOT preserved (S1, 2026-11-18). It was kept for clickThrough.paintedAt, which reads
        // ONE pixel of the last frame — but that probe only runs when NO picker is mounted
        // (`if (hasPicker())` in clickThrough.ts), and this Canvas always mounts AvatarPicker.
        // Preserving the buffer costs a full-frame copy every frame and forbids partial
        // rendering, for a probe that can never run here. A window with no picker still needs
        // it; that is a different Canvas, not this one.
        preserveDrawingBuffer: false,
        // Use default adapter preference rather than forcing high-performance dGPU: on the
        // fleet host the RTX 5090 runs saturated CUDA workloads (28-32 GB VRAM / >90% util),
        // which triggered DXGI device resets and renderer crashes on the transparent overlay.
        powerPreference: 'default',
        toneMapping: THREE.NoToneMapping,
        outputColorSpace: THREE.SRGBColorSpace,
      }}
      style={{ background: 'transparent' }}
    >
      <directionalLight
        color={[1, 1, 1]}
        position={[-3, 3, 3]}
        intensity={Math.PI}
      />
      <ambientLight
        color={[
          0.0036765073221525194,
          0.0036765073221525194,
          0.0036765073221525194,
        ]}
        intensity={Math.PI}
      />
      <Environment files={dawnEnvironment} resolution={64} frames={1} />
      <FrameGovernor />
      <WebGLContextGuard />
      <RenderStatsReporter />
      <AvatarPicker />
      <FullBodyCamera objects={allObjects} focusUuid={focusUuid} />
      {/* Slot 0: default avatar, drives voice/animation/audio — unchanged. Now individually
          draggable/scalable like every other slot; camera framing unions ALL avatars. */}
      {props.hideResident ? null : (
      <PlacedAvatar
        slotId="slot0"
        transform={getTransform('slot0')}
        onDrag={(position) => setPosition('slot0', position)}
        onDragMove={handleDragMove}
        onDropped={handleDropped}
        onScale={(scale) => setScale('slot0', scale)}
        onRotate={(yaw) => setYaw('slot0', yaw)}
        avatarProps={props}
        onReady={handleAvatarReady}
        bubble={props.bubbles?.slot0}
        physics={physicsBySlot.slot0}
        customise={customiseBySlot.slot0}
        injuries={injuriesBySlot.slot0}
      />
      )}
      {/* Extra slots: spawned avatars, each independently draggable/scalable — no longer
          pinned to a fixed side-by-side offset once the owner has moved one. */}
      {extraSlots.filter((slot) => !props.hiddenSlots?.[slot.slotId]).map((slot) => {
        const mouth = props.slotVoices?.[slot.slotId];
        const avatarProps: Omit<AvatarProps, 'onReady'> = {
          animation: mouth?.speaking ? 'TALK' : 'IDLE',
          animationRequest: 0,
          audioLevel: mouth?.level ?? 0,
          onAnimationComplete: () => {},
          playback: 'loop',
          speaking: Boolean(mouth?.speaking),
          modelUrl: slot.modelUrl,
          slotId: slot.slotId,
        };
        return (
          <PlacedAvatar
            key={slot.slotId}
            slotId={slot.slotId}
            transform={getTransform(slot.slotId)}
            onDrag={(position) => setPosition(slot.slotId, position)}
            onDragMove={handleDragMove}
            onDropped={handleDropped}
            onScale={(scale) => setScale(slot.slotId, scale)}
            onRotate={(yaw) => setYaw(slot.slotId, yaw)}
            avatarProps={avatarProps}
            onReady={(scene) => handleExtraReady(slot.slotId, scene)}
            bubble={props.bubbles?.[slot.slotId]}
            physics={physicsBySlot[slot.slotId]}
            customise={customiseBySlot[slot.slotId]}
            injuries={injuriesBySlot[slot.slotId]}
          />
        );
      })}
      {/* The drop cue: the body a dragged one would join, ringed on the floor. */}
      {dropCue ? (() => {
        const p = layoutRef.current[dropCue]?.position ?? getTransform(dropCue).position;
        return (
          <mesh position={[p[0], 0.02, p[2]]} rotation={[-Math.PI / 2, 0, 0]}>
            <ringGeometry args={[0.5, 0.58, 48]} />
            <meshBasicMaterial color="#7dd3fc" transparent opacity={0.95} depthWrite={false} />
          </mesh>
        );
      })() : null}
      <StageHandles
        groups={stageGroups}
        positionOf={(id) => layoutRef.current[id]?.position ?? getTransform(id).position}
        setPosition={setPosition}
        onMoved={(positions) => window.deskBridge?.stageSync?.(positions)}
      />
      {/* The entity verbs main sends (walk-to / look-at): they run here, where the camera is. */}
      <EntityMotion
        positionOf={(id) => layoutRef.current[id]?.position ?? getTransform(id).position}
        setPosition={setPosition}
        setYaw={setYaw}
        knownSlots={() => slotIdsRef.current}
      />
      <OrbitControls
        makeDefault
        enableDamping
        dampingFactor={0.08}
        enablePan={false}
        enableRotate={extraSlots.length > 0}
        enableZoom={extraSlots.length > 0}
        mouseButtons={ORBIT_MOUSE_BUTTONS}
        minDistance={1.4}
        maxDistance={12}
        panSpeed={0.7}
        rotateSpeed={0.45}
        screenSpacePanning
        zoomSpeed={0.8}
      />
    </Canvas>
  );
}
