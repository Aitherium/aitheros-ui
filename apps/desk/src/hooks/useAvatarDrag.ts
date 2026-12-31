import { useCallback, useRef } from 'react';
import { useThree } from '@react-three/fiber';
import * as THREE from 'three';

import { POSITION_BOUND as DRAG_BOUND } from './useAvatarLayout';
import { onDragAbort } from './dragSafety';
import {
  activated as dragActivated,
  dampPoint,
  dragTarget,
  worldPerPixel,
} from './avatarDragMath';

function prefersReducedMotion(): boolean {
  try {
    return (
      document.documentElement.dataset.reduceMotion === 'true'
      || Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)
    );
  } catch {
    return false;
  }
}

/**
 * Drag an avatar across the ground (X/Z) plane.
 *
 * Not drei's PivotControls (a gizmo with its own controlled-matrix API) -- the shared
 * OrbitControls camera owns rotation, so this only needs to (a) grab ONE avatar on
 * pointerdown when the pointer is actually over it, (b) suspend orbit for the duration,
 * and (c) release everything on pointerup even if the pointer leaves the canvas or the
 * avatar mid-drag. Window-level listeners guarantee (c) -- a plain r3f onPointerMove
 * bound to the mesh does not: the pointer can outrun a small/fast-moving mesh and simply
 * stop delivering events, leaving the drag "stuck on".
 *
 * De-jank rework: `onMove` is expected to mutate the THREE object IMPERATIVELY (a ref),
 * not setState -- a setState per pointermove forces a React re-render between the
 * pointer moving and the avatar following it, which is the measured "janky"
 * stutter. Commit to persisted state ONCE, in `onEnd`.
 *
 * SCREEN-SPACE rework (the fly-away fix, 2026-08-25): every earlier version moved the
 * avatar by raycasting the pointer against the world ground plane. With the desk camera
 * nearly horizontal, the ground ray's intersection distance is wildly nonlinear -- a
 * fast flick swings the hit point from a few units to the horizon, so a "click too
 * fast" teleported the avatar meters away (reported twice: the bare-click teleport, and
 * again after the delta rework, because delta-of-ray-hit inherits the same singularity).
 * Screen-space mapping has no singularity: convert the pointer's PIXEL delta to world
 * units at the avatar's own depth (world-per-pixel is linear there by definition). A
 * fast flick can only ever move the avatar as far as its pixels say -- no ray, no
 * horizon, no fly-away -- and a sub-5px click still moves nothing at all.
 */
export function useAvatarDrag(
  onMove: (x: number, z: number) => void,
  getStart: () => { x: number; z: number },
) {
  const { camera, gl, invalidate } = useThree();
  const draggingRef = useRef(false);

  /** Call from onPointerDown with the native event's clientX/clientY. `onEnd` fires
   *  exactly once, on pointerup, wherever it happens -- re-enable orbit AND commit the
   *  final position to persisted state there. */
  const beginDrag = useCallback(
    (clientX: number, clientY: number, onEnd: () => void) => {
      if (draggingRef.current) return;
      draggingRef.current = true;
      const start = getStart();
      const startClientX = clientX;
      const startClientY = clientY;
      let isActive = false;

      // World units per pixel AT THE AVATAR'S DEPTH (pure math lives in
      // avatarDragMath.ts — the module the fly-away test hammers, so what the
      // test pins is exactly what runs). Camera is PerspectiveCamera (fov 20
      // in the desk scene); square pixels mean one wpp serves both axes.
      const rect = gl.domElement.getBoundingClientRect();
      const fov = camera instanceof THREE.PerspectiveCamera ? camera.fov : 45;
      const depth = camera.position.distanceTo(
        new THREE.Vector3(start.x, 1, start.z),
      );
      const wpp = worldPerPixel(depth, fov, Math.max(1, rect.height));
      const frame = {
        start,
        startClient: { x: startClientX, y: startClientY },
        wpp,
        bound: DRAG_BOUND,
      };
      const instant = prefersReducedMotion();
      let current = { x: start.x, z: start.z };
      let desired = { x: start.x, z: start.z };
      let raf = 0;
      let lastTs = 0;
      const prevCursor = document.body.style.cursor;

      const stepFollow = (ts: number) => {
        raf = 0;
        const dt = lastTs ? Math.max(0.004, (ts - lastTs) / 1000) : 1 / 60;
        lastTs = ts;
        const next = dampPoint(current, desired, dt, 30, 0.0008);
        current = { x: next.x, z: next.z };
        onMove(current.x, current.z);
        invalidate();
        if (!next.settled && draggingRef.current) {
          raf = window.requestAnimationFrame(stepFollow);
        }
      };

      const handleMove = (event: PointerEvent) => {
        if (!isActive) {
          const travelled = Math.hypot(
            event.clientX - startClientX,
            event.clientY - startClientY,
          );
          if (!dragActivated(travelled)) return; // click-sized wiggle: not a drag
          isActive = true;
          document.body.style.cursor = 'grabbing';
        }
        desired = dragTarget(frame, event.clientX, event.clientY);
        if (instant) {
          current = desired;
          onMove(current.x, current.z);
          invalidate();
          return;
        }
        if (!raf) {
          lastTs = performance.now();
          raf = window.requestAnimationFrame(stepFollow);
        }
      };
      let released = false;
      let stopAbort: () => void = () => {};
      const handleUp = () => {
        if (released) return; // the release can arrive twice (pointerup then mouseup): end once
        released = true;
        draggingRef.current = false;
        if (raf) {
          window.cancelAnimationFrame(raf);
          raf = 0;
        }
        window.removeEventListener('pointermove', handleMove);
        window.removeEventListener('pointerup', handleUp);
        stopAbort();
        // Snap cleanly to the exact final pointer target so persisted layout never lags.
        if (isActive && (current.x !== desired.x || current.z !== desired.z)) {
          current = desired;
          onMove(current.x, current.z);
          invalidate();
        }
        document.body.style.cursor = prevCursor === 'grabbing' ? '' : prevCursor;
        onEnd();
      };
      window.addEventListener('pointermove', handleMove);
      window.addEventListener('pointerup', handleUp);
      // STUCK DRAG (owner 2026-11-16: "the avatar keeps following the cursor after the mouse is
      // released"): the release can be lost when the window flips click-through or the pointer
      // leaves it. Every other way a drag can end ends it too: pointercancel, a mouseup on the
      // window, blur, the window hiding, Escape -- and a move that arrives with NO button held.
      stopAbort = onDragAbort(handleUp, handleMove);
    },
    [camera, getStart, gl, invalidate, onMove],
  );

  return { beginDrag, isDragging: () => draggingRef.current };
}
