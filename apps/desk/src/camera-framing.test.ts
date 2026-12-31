import { describe, expect, it } from 'vitest';
import * as THREE from 'three';
import {
  calculateFullBodyFraming,
  dampFraming,
  FRAMING_DEADBAND,
  framingDelta,
  shouldReframe,
} from './camera-framing';

describe('calculateFullBodyFraming', () => {
  it('centers and fits a full-height avatar in a portrait window', () => {
    const box = new THREE.Box3(
      new THREE.Vector3(-0.4, 0, -0.2),
      new THREE.Vector3(0.4, 2, 0.2),
    );
    const framing = calculateFullBodyFraming(box, 20, 430 / 680);

    expect(framing.target.toArray()).toEqual([0, 1, 0]);
    // Chest-to-eye height, never below the body's centre (owner 2026-11-15: no camera
    // looking up a skirt), aimed at the centre so the whole body stays framed.
    expect(framing.position.y).toBeCloseTo(2 * 0.82, 6);
    expect(framing.position.y).toBeGreaterThan(framing.target.y);

    const nearestDepth = framing.distance - 0.2;
    const visibleHalfHeight =
      nearestDepth * Math.tan(THREE.MathUtils.degToRad(10));
    expect(visibleHalfHeight).toBeGreaterThanOrEqual(1.12);
  });

  it('moves farther back when model width is the limiting dimension', () => {
    const box = new THREE.Box3(
      new THREE.Vector3(-2, 0, -0.1),
      new THREE.Vector3(2, 1, 0.1),
    );
    const framing = calculateFullBodyFraming(box, 20, 430 / 680);
    const halfHorizontalFov = Math.atan(
      Math.tan(THREE.MathUtils.degToRad(10)) * (430 / 680),
    );
    const nearestDepth = framing.distance - 0.1;
    const visibleHalfWidth = nearestDepth * Math.tan(halfHorizontalFov);

    expect(visibleHalfWidth).toBeGreaterThanOrEqual(2 * 1.12);
  });

  it('supports a closer initial framing without scaling the avatar', () => {
    const box = new THREE.Box3(
      new THREE.Vector3(-0.4, 0, -0.2),
      new THREE.Vector3(0.4, 2, 0.2),
    );
    const normal = calculateFullBodyFraming(box, 20, 430 / 680);
    const zoomed = calculateFullBodyFraming(box, 20, 430 / 680, 1.22, 1.5);

    expect((normal.distance - 0.2) / (zoomed.distance - 0.2)).toBeCloseTo(
      1.5,
    );
    expect(zoomed.target.toArray()).toEqual(normal.target.toArray());
  });

  it('guards degenerate FOV, aspect, and zoom without returning NaN', () => {
    const box = new THREE.Box3(
      new THREE.Vector3(-0.4, 0, -0.2),
      new THREE.Vector3(0.4, 2, 0.2),
    );
    const framing = calculateFullBodyFraming(box, Number.NaN, 0, -1, 0);
    expect(Number.isFinite(framing.distance)).toBe(true);
    expect(framing.position.toArray().every(Number.isFinite)).toBe(true);
    expect(framing.target.toArray().every(Number.isFinite)).toBe(true);
  });

  it('applies hysteresis deadband to suppress idle micro-jitter and glides smoothly when reframing', () => {
    const box = new THREE.Box3(
      new THREE.Vector3(-0.4, 0, -0.2),
      new THREE.Vector3(0.4, 2, 0.2),
    );
    const desired = calculateFullBodyFraming(box, 20, 430 / 680);
    const tinyShiftPos = desired.position.clone().add(new THREE.Vector3(0.004, 0, 0));
    const tinyShiftTarget = desired.target.clone();
    expect(framingDelta(tinyShiftPos, tinyShiftTarget, desired)).toBeLessThan(FRAMING_DEADBAND);
    expect(shouldReframe(tinyShiftPos, tinyShiftTarget, desired)).toBe(false);

    const pos = desired.position.clone().add(new THREE.Vector3(1.0, 0.4, 0.8));
    const tgt = desired.target.clone().add(new THREE.Vector3(0.6, 0, 0));
    expect(shouldReframe(pos, tgt, desired)).toBe(true);

    let settled = false;
    for (let i = 0; i < 90; i += 1) {
      if (dampFraming(pos, tgt, desired, 1 / 60, 12, 0.002)) {
        settled = true;
        break;
      }
    }
    expect(settled).toBe(true);
    expect(pos.distanceTo(desired.position)).toBeLessThan(1e-6);
    expect(tgt.distanceTo(desired.target)).toBeLessThan(1e-6);
  });
});
