import * as THREE from 'three';

export interface FullBodyFraming {
  position: THREE.Vector3;
  target: THREE.Vector3;
  distance: number;
}

/**
 * Where the camera's eye sits on the body: a share of its height from the feet.
 * Owner 2026-11-15: the desk looked UP at the avatar (camera at hip height, so a
 * skirt read from below). Chest-to-eye height looks level-to-slightly-down, the
 * way you see someone standing on your desk. The target stays the body's centre,
 * so the whole body is still framed.
 */
export const EYE_SHARE = 0.82;

/** Minimum world-unit shift in position or target before re-framing triggers.
 *  Prevents sub-millimeter idle-sway / floating-point camera micro-jitter. */
export const FRAMING_DEADBAND = 0.015;

export function calculateFullBodyFraming(
  box: THREE.Box3,
  verticalFovDegrees: number,
  aspect: number,
  margin = 1.22,
  zoom = 1,
): FullBodyFraming {
  const safeFov = Number.isFinite(verticalFovDegrees) && verticalFovDegrees > 1 && verticalFovDegrees < 179
    ? verticalFovDegrees
    : 20;
  const safeAspect = Number.isFinite(aspect) && aspect > 0.05 ? aspect : 1;
  const safeMargin = Number.isFinite(margin) && margin > 0 ? margin : 1.22;
  const safeZoom = Number.isFinite(zoom) && zoom > 0 ? zoom : 1;

  const size = box.getSize(new THREE.Vector3());
  const target = box.getCenter(new THREE.Vector3());
  const halfVerticalFov = THREE.MathUtils.degToRad(safeFov) / 2;
  const halfHorizontalFov = Math.atan(Math.tan(halfVerticalFov) * safeAspect);
  const depthPadding = size.z / 2;
  const heightDistance = size.y / 2 / Math.tan(halfVerticalFov);
  const widthDistance = size.x / 2 / Math.tan(halfHorizontalFov);
  const distance =
    Math.max(heightDistance, widthDistance) * safeMargin / safeZoom + depthPadding;

  const eyeY = box.min.y + size.y * EYE_SHARE;
  return {
    position: new THREE.Vector3(target.x, eyeY, target.z + distance),
    target,
    distance,
  };
}

/** Max Euclidean deviation between the current camera pose and a desired framing. */
export function framingDelta(
  currentPosition: THREE.Vector3,
  currentTarget: THREE.Vector3,
  desired: FullBodyFraming,
): number {
  return Math.max(
    currentPosition.distanceTo(desired.position),
    currentTarget.distanceTo(desired.target),
  );
}

/** Hysteresis gate: ignore tiny bounding-box ripples from idle breathing/sway so the
 *  camera never jitters while a companion stands still. */
export function shouldReframe(
  currentPosition: THREE.Vector3,
  currentTarget: THREE.Vector3,
  desired: FullBodyFraming,
  deadband = FRAMING_DEADBAND,
): boolean {
  return framingDelta(currentPosition, currentTarget, desired) > Math.max(0, deadband);
}

/** Smoothly advance a camera's position and OrbitControls target toward `desired` using
 *  frame-rate-independent exponential damping. Returns true once settled. */
export function dampFraming(
  currentPosition: THREE.Vector3,
  currentTarget: THREE.Vector3,
  desired: FullBodyFraming,
  dtSeconds: number,
  lambda = 12,
  epsilon = 0.002,
): boolean {
  const delta = framingDelta(currentPosition, currentTarget, desired);
  if (!Number.isFinite(delta) || delta <= epsilon || !Number.isFinite(dtSeconds) || dtSeconds <= 0) {
    currentPosition.copy(desired.position);
    currentTarget.copy(desired.target);
    return true;
  }
  const alpha = 1 - Math.exp(-Math.max(1, lambda) * Math.min(dtSeconds, 0.1));
  currentPosition.lerp(desired.position, alpha);
  currentTarget.lerp(desired.target, alpha);
  if (framingDelta(currentPosition, currentTarget, desired) <= epsilon) {
    currentPosition.copy(desired.position);
    currentTarget.copy(desired.target);
    return true;
  }
  return false;
}
