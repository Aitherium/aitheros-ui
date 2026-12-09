import React, { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { VRM, VRMLoaderPlugin } from '@pixiv/three-vrm';
import {
  VRMAnimationLoaderPlugin,
  VRMLookAtQuaternionProxy,
  createVRMAnimationClip,
  type VRMAnimation,
} from '@pixiv/three-vrm-animation';
import { buildProceduralIdle } from '../animation/procedural-idle';
import { advanceSubStepped } from '../hooks/animationStep';
import type { VrmModelInfo } from './types';

interface VrmStageProps {
  selectedVrm: string;
  models: VrmModelInfo[];
  speaking?: boolean;
  onSelectVrm: (vrmId: string) => void;
  onFallbackOrb: () => void;
  onWindowDragStart?: (screenX: number, screenY: number) => void;
}

const TARGET_FPS = 30;
const FRAME_INTERVAL_MS = 1000 / TARGET_FPS;
const IDLE_PAUSE_MS = 45_000;

const EMOTE_ACTIONS: ReadonlyArray<{ id: string; label: string; file: string; loop: boolean }> = [
  { id: 'idle', label: 'Idle', file: 'idle.vrma', loop: true },
  { id: 'greeting', label: 'Wave', file: 'greeting.vrma', loop: false },
  { id: 'happy', label: 'Happy', file: 'happy.vrma', loop: false },
  { id: 'dance', label: 'Dance', file: 'dance.vrma', loop: true },
  { id: 'finger-gun', label: 'Pose', file: 'finger-gun.vrma', loop: false },
];

/**
 * Animated, movable, auto-framed 3D VRM renderer for Unified AitherBrowser.
 *
 * Ported from legacy Avatar.tsx / Scene.tsx / useVrmAnimation.ts:
 *   - NEVER T-poses: applies buildProceduralIdle(vrm) immediately on frame 1,
 *     then cross-fades smoothly into real `.vrma` clips (`idle.vrma`, `greeting.vrma`,
 *     `happy.vrma`, `dance.vrma`, `talk1.vrma`, `finger-gun.vrma`).
 *   - Natural eye blinking + sub-stepped spring-bone physics (advanceSubStepped)
 *     so hair/clothing never overshoot or smear.
 *   - Movable & interactive:
 *       * Left-drag on avatar -> moves the Avatar window smoothly across the desktop
 *       * Right-drag (or Alt+left-drag) -> orbits/rotates the 3D character
 *       * Shift+left-drag -> pans character offset inside viewport
 *       * Scroll wheel -> zooms/scales avatar smoothly
 *       * Double-click -> resets view and waves hello
 *   - Zero gl.readPixels stalls; 30fps active cap; 0fps pause when hidden/idle;
 *     full WebGLRenderer.dispose() on unmount.
 */
export const VrmStage: React.FC<VrmStageProps> = ({
  selectedVrm,
  models,
  speaking = false,
  onSelectVrm,
  onFallbackOrb,
  onWindowDragStart,
}) => {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const [status, setStatus] = useState<'loading' | 'ready' | 'paused' | 'error'>('loading');
  const [errorMsg, setErrorMsg] = useState('');
  const [activeAnim, setActiveAnim] = useState<string>('idle');

  const speakingRef = useRef(speaking);
  speakingRef.current = speaking;
  const onWindowDragRef = useRef(onWindowDragStart);
  onWindowDragRef.current = onWindowDragStart;

  const playAnimRef = useRef<((file: string, opts?: { loop?: boolean; id?: string }) => void) | null>(null);
  const resetViewRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    if (speaking) {
      playAnimRef.current?.('talk1.vrma', { loop: true, id: 'talk' });
    } else if (activeAnim === 'talk') {
      playAnimRef.current?.('idle.vrma', { loop: true, id: 'idle' });
    }
  }, [speaking, activeAnim]);

  useEffect(() => {
    const container = hostRef.current;
    if (!container) return;

    let disposed = false;
    let rafId = 0;
    let currentVrm: VRM | null = null;
    let mixer: THREE.AnimationMixer | null = null;
    let currentAction: THREE.AnimationAction | null = null;
    let currentAnimFile = '';
    const vrmaCache = new Map<string, VRMAnimation>();
    const clipCache = new Map<string, THREE.AnimationClip>();
    let playGen = 0;

    let lastFrameAt = 0;
    let lastActivityAt = Date.now();
    let isVisible = !document.hidden;
    let isFocused = document.hasFocus();

    // Orbit, zoom, pan state (user-manipulable!)
    let baseCenter = new THREE.Vector3(0, 0.9, 0);
    let baseDist = 2.4;
    let baseHeight = 1.6;
    let yaw = 0;
    let pitch = 0.03;
    let zoom = 1.0;
    let panX = 0;
    let panY = 0;

    // Pointer interaction mode on canvas
    let pointerMode: 'none' | 'orbit' | 'pan' = 'none';
    let lastPtrX = 0;
    let lastPtrY = 0;

    // Natural blink timer (ported from src/hooks/useBlink.ts)
    let blinkNext = 2 + Math.random() * 4;
    let blinkProgress = 0;
    let mouthPhase = 0;

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(28, 1, 0.05, 50);
    const renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: true,
      powerPreference: 'default',
      preserveDrawingBuffer: false,
    });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    container.innerHTML = '';
    container.appendChild(renderer.domElement);

    const hemi = new THREE.HemisphereLight(0xdce6ff, 0x1b1e2e, 1.3);
    const key = new THREE.DirectionalLight(0xffffff, 1.4);
    key.position.set(1.5, 2.2, 2.5);
    const rim = new THREE.DirectionalLight(0x7c8cff, 0.75);
    rim.position.set(-1.8, 1.4, -2.0);
    scene.add(hemi, key, rim);

    const applyCamera = () => {
      const dist = baseDist / Math.max(0.55, Math.min(2.4, zoom));
      const targetX = baseCenter.x + panX;
      const targetY = baseCenter.y + panY;
      const targetZ = baseCenter.z;
      const cosP = Math.cos(pitch);
      camera.position.set(
        targetX + Math.sin(yaw) * cosP * dist,
        targetY + Math.sin(pitch) * dist + baseHeight * 0.02,
        targetZ + Math.cos(yaw) * cosP * dist,
      );
      camera.lookAt(targetX, targetY, targetZ);
      camera.updateProjectionMatrix();
    };

    const fitCameraToVrm = (vrm: VRM) => {
      vrm.scene.updateMatrixWorld(true);
      const box = new THREE.Box3().setFromObject(vrm.scene);
      if (box.isEmpty()) return;
      const size = new THREE.Vector3();
      const center = new THREE.Vector3();
      box.getSize(size);
      box.getCenter(center);

      const width = Math.max(1, container.clientWidth);
      const height = Math.max(1, container.clientHeight);
      const aspect = width / height;
      camera.aspect = aspect;

      const vFovRad = THREE.MathUtils.degToRad(camera.fov);
      const hFovRad = 2 * Math.atan(Math.tan(vFovRad / 2) * aspect);
      const pad = 1.14;
      const distV = (size.y * pad) / (2 * Math.tan(vFovRad / 2));
      const distH = (size.x * pad) / (2 * Math.tan(hFovRad / 2));

      baseCenter = center;
      baseHeight = Math.max(0.5, size.y);
      baseDist = Math.max(distV, distH, 0.85);
      applyCamera();
    };

    const syncSize = () => {
      if (disposed) return;
      const w = Math.max(1, container.clientWidth);
      const h = Math.max(1, container.clientHeight);
      renderer.setSize(w, h, false);
      if (currentVrm) {
        fitCameraToVrm(currentVrm);
        renderer.render(scene, camera);
      }
    };

    const ro = new ResizeObserver(() => syncSize());
    ro.observe(container);

    const wake = () => {
      lastActivityAt = Date.now();
      if (!rafId && currentVrm && !disposed) {
        setStatus('ready');
        rafId = requestAnimationFrame(tick);
      }
    };

    const loadVrma = async (file: string): Promise<VRMAnimation | null> => {
      const cached = vrmaCache.get(file);
      if (cached) return cached;
      const loader = new GLTFLoader();
      loader.register((parser) => new VRMAnimationLoaderPlugin(parser));

      // Prefer Electron IPC byte loader (works identically in dev, packaged dist, and worktrees)
      const api = window.aitherUnified;
      if (api?.loadVrmAnimationBytes) {
        const res = await api.loadVrmAnimationBytes(file).catch(() => null);
        if (res?.bytes && res.bytes.byteLength > 0) {
          const copy = new Uint8Array(res.bytes).buffer;
          const gltf = await new Promise<{ userData?: { vrmAnimations?: VRMAnimation[] } }>((resolve, reject) => {
            loader.parse(copy, '', resolve, reject);
          });
          const anim = gltf.userData?.vrmAnimations?.[0] || null;
          if (anim) {
            vrmaCache.set(file, anim);
            return anim;
          }
        }
      }

      // Fallback HTTP fetch for Vite dev server
      try {
        const gltf = await loader.loadAsync(`./assets/animations/${file}`);
        const anim = (gltf.userData?.vrmAnimations?.[0] as VRMAnimation | undefined) || null;
        if (anim) {
          vrmaCache.set(file, anim);
          return anim;
        }
      } catch {
        /* procedural idle stays active */
      }
      return null;
    };

    const playAnimationFile = async (file: string, { loop = true, id = '' }: { loop?: boolean; id?: string } = {}) => {
      if (!currentVrm || !mixer || disposed) return;
      if (loop && currentAnimFile === file && currentAction?.isRunning()) return;
      const gen = ++playGen;
      const anim = await loadVrma(file);
      if (disposed || gen !== playGen || !currentVrm || !mixer || !anim) return;

      let clip = clipCache.get(file);
      if (!clip) {
        clip = createVRMAnimationClip(anim, currentVrm);
        clipCache.set(file, clip);
      }
      const nextAction = mixer.clipAction(clip);
      nextAction.reset();
      nextAction.setLoop(loop ? THREE.LoopRepeat : THREE.LoopOnce, loop ? Infinity : 1);
      nextAction.clampWhenFinished = !loop;
      nextAction.enabled = true;
      nextAction.setEffectiveTimeScale(1);
      nextAction.setEffectiveWeight(1);
      nextAction.play();

      if (currentAction && currentAction !== nextAction) {
        currentAction.crossFadeTo(nextAction, 0.45, false);
      }
      currentAction = nextAction;
      currentAnimFile = file;
      if (id) setActiveAnim(id);
      wake();
    };

    playAnimRef.current = (file, opts) => {
      void playAnimationFile(file, opts);
    };

    resetViewRef.current = () => {
      yaw = 0;
      pitch = 0.03;
      zoom = 1.0;
      panX = 0;
      panY = 0;
      applyCamera();
      wake();
    };

    const tickBlink = (step: number) => {
      if (!currentVrm?.expressionManager) return;
      if (blinkProgress > 0) {
        blinkProgress += step / 0.24;
        if (blinkProgress >= 1) {
          blinkProgress = 0;
          blinkNext = 2 + Math.random() * 4;
          currentVrm.expressionManager.setValue('blink', 0);
        } else {
          currentVrm.expressionManager.setValue('blink', Math.sin(blinkProgress * Math.PI));
        }
        return;
      }
      blinkNext -= step;
      if (blinkNext <= 0) blinkProgress = Number.EPSILON;
    };

    const tickMouth = (step: number) => {
      if (!currentVrm?.expressionManager) return;
      if (speakingRef.current) {
        mouthPhase += step * 11;
        const level = Math.max(0, Math.min(0.85, (Math.sin(mouthPhase) * 0.5 + 0.5) * 0.72));
        currentVrm.expressionManager.setValue('aa', level);
      } else if (mouthPhase !== 0) {
        mouthPhase = 0;
        currentVrm.expressionManager.setValue('aa', 0);
      }
    };

    // Interactive pointer controls on the 3D canvas
    const onPointerDown = (e: PointerEvent) => {
      wake();
      if (e.button === 2 || (e.button === 0 && e.altKey)) {
        e.preventDefault();
        pointerMode = 'orbit';
        lastPtrX = e.clientX;
        lastPtrY = e.clientY;
        container.setPointerCapture?.(e.pointerId);
      } else if (e.button === 0 && e.shiftKey) {
        e.preventDefault();
        pointerMode = 'pan';
        lastPtrX = e.clientX;
        lastPtrY = e.clientY;
        container.setPointerCapture?.(e.pointerId);
      } else if (e.button === 0) {
        // Left-drag directly on the avatar moves the Avatar window smoothly across the desktop!
        onWindowDragRef.current?.(e.screenX, e.screenY);
      }
    };

    const onPointerMove = (e: PointerEvent) => {
      if (pointerMode === 'none') return;
      const dx = e.clientX - lastPtrX;
      const dy = e.clientY - lastPtrY;
      lastPtrX = e.clientX;
      lastPtrY = e.clientY;
      if (pointerMode === 'orbit') {
        yaw -= dx * 0.012;
        pitch = Math.max(-0.45, Math.min(0.45, pitch + dy * 0.009));
      } else if (pointerMode === 'pan') {
        panX -= dx * 0.0025;
        panY += dy * 0.0025;
      }
      applyCamera();
      wake();
    };

    const onPointerUp = (e: PointerEvent) => {
      if (pointerMode !== 'none') {
        pointerMode = 'none';
        try {
          container.releasePointerCapture?.(e.pointerId);
        } catch {
          /* ignore */
        }
      }
    };

    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.09 : 0.92;
      zoom = Math.max(0.55, Math.min(2.4, zoom * factor));
      applyCamera();
      wake();
    };

    const onContextMenu = (e: MouseEvent) => {
      e.preventDefault();
    };

    const onDoubleClick = () => {
      resetViewRef.current?.();
      void playAnimationFile('greeting.vrma', { loop: false, id: 'greeting' });
    };

    const onVis = () => {
      isVisible = !document.hidden;
      if (isVisible) wake();
    };
    const onFocus = () => {
      isFocused = true;
      wake();
    };
    const onBlur = () => {
      isFocused = false;
      pointerMode = 'none';
    };

    document.addEventListener('visibilitychange', onVis);
    window.addEventListener('focus', onFocus);
    window.addEventListener('blur', onBlur);
    container.addEventListener('pointerenter', wake);
    container.addEventListener('pointerdown', onPointerDown);
    container.addEventListener('pointermove', onPointerMove);
    container.addEventListener('pointerup', onPointerUp);
    container.addEventListener('pointercancel', onPointerUp);
    container.addEventListener('wheel', onWheel, { passive: false });
    container.addEventListener('contextmenu', onContextMenu);
    container.addEventListener('dblclick', onDoubleClick);

    const clock = new THREE.Clock();

    const tick = (now: number) => {
      rafId = 0;
      if (disposed || !currentVrm) return;
      const idleTooLong = !isFocused && !speakingRef.current && Date.now() - lastActivityAt > IDLE_PAUSE_MS;
      if (!isVisible || idleTooLong) {
        setStatus('paused');
        return;
      }
      if (now - lastFrameAt >= FRAME_INTERVAL_MS) {
        const dt = clock.getDelta();
        lastFrameAt = now;
        advanceSubStepped(dt, (step) => {
          mixer?.update(step);
          tickBlink(step);
          tickMouth(step);
          currentVrm?.update(step);
        });
        renderer.render(scene, camera);
      }
      rafId = requestAnimationFrame(tick);
    };

    const loadVrm = async () => {
      setStatus('loading');
      setErrorMsg('');
      const api = window.aitherUnified;
      if (!api?.loadVrmBytes) {
        setStatus('error');
        setErrorMsg('VRM loader requires Electron unified shell.');
        return;
      }
      const payload = await api.loadVrmBytes(selectedVrm);
      if (disposed) return;
      if (!payload || !payload.bytes || payload.bytes.byteLength === 0) {
        setStatus('error');
        setErrorMsg(`No local VRM found (${selectedVrm}).`);
        return;
      }
      const loader = new GLTFLoader();
      loader.register((parser) => new VRMLoaderPlugin(parser));
      const copy = new Uint8Array(payload.bytes).buffer;
      loader.parse(
        copy,
        '',
        (gltf) => {
          if (disposed) return;
          const vrm = gltf.userData.vrm as VRM | undefined;
          if (!vrm) {
            setStatus('error');
            setErrorMsg('File parsed without a VRM payload.');
            return;
          }
          // Face camera cleanly (VRM 0.x vs 1.0 handled by rotateVRM0 or standard +Z facing)
          vrm.scene.rotation.y = Math.PI;
          if (vrm.lookAt && !vrm.scene.children.some((o) => o instanceof VRMLookAtQuaternionProxy)) {
            const proxy = new VRMLookAtQuaternionProxy(vrm.lookAt);
            proxy.name = 'VRMLookAtQuaternionProxy';
            vrm.scene.add(proxy);
          }

          const animationMixer = new THREE.AnimationMixer(vrm.scene);
          animationMixer.addEventListener('finished', () => {
            if (!disposed) {
              void playAnimationFile('idle.vrma', { loop: true, id: 'idle' });
            }
          });

          // NEVER T-POSE: start procedural arms-down breathing idle on frame 1!
          const proceduralClip = buildProceduralIdle(vrm);
          if (proceduralClip) {
            const floorAction = animationMixer.clipAction(proceduralClip);
            floorAction.setLoop(THREE.LoopRepeat, Infinity);
            floorAction.play();
            currentAction = floorAction;
            animationMixer.update(0.016);
            vrm.update(0.016);
          }

          currentVrm = vrm;
          mixer = animationMixer;
          scene.add(vrm.scene);
          syncSize();
          setStatus('ready');
          setActiveAnim('idle');
          lastActivityAt = Date.now();
          clock.getDelta();
          rafId = requestAnimationFrame(tick);

          // Immediately cross-fade into real idle.vrma clip!
          void playAnimationFile(speakingRef.current ? 'talk1.vrma' : 'idle.vrma', {
            loop: true,
            id: speakingRef.current ? 'talk' : 'idle',
          });
        },
        (err) => {
          if (disposed) return;
          setStatus('error');
          setErrorMsg(String(err instanceof Error ? err.message : err));
        },
      );
    };

    loadVrm();

    return () => {
      disposed = true;
      playAnimRef.current = null;
      resetViewRef.current = null;
      if (rafId) cancelAnimationFrame(rafId);
      ro.disconnect();
      document.removeEventListener('visibilitychange', onVis);
      window.removeEventListener('focus', onFocus);
      window.removeEventListener('blur', onBlur);
      container.removeEventListener('pointerenter', wake);
      container.removeEventListener('pointerdown', onPointerDown);
      container.removeEventListener('pointermove', onPointerMove);
      container.removeEventListener('pointerup', onPointerUp);
      container.removeEventListener('pointercancel', onPointerUp);
      container.removeEventListener('wheel', onWheel);
      container.removeEventListener('contextmenu', onContextMenu);
      container.removeEventListener('dblclick', onDoubleClick);
      if (mixer && currentVrm) {
        mixer.stopAllAction();
        mixer.uncacheRoot(currentVrm.scene);
      }
      renderer.dispose();
    };
  }, [selectedVrm]);

  return (
    <div className="ab-vrm-stage" data-status={status}>
      <div
        ref={hostRef}
        className="ab-vrm-stage__canvas"
        title="Left-drag: move window · Right-drag: orbit · Shift+drag: pan · Wheel: zoom · Double-click: wave & reset"
      />
      {status === 'loading' && <div className="ab-vrm-stage__overlay">Loading 3D VRM…</div>}
      {status === 'paused' && (
        <div className="ab-vrm-stage__badge" title="Paused at 0fps to save GPU — hover to resume">
          0fps idle
        </div>
      )}
      {status === 'error' && (
        <div className="ab-vrm-stage__overlay ab-vrm-stage__overlay--err">
          <div>{errorMsg}</div>
          <button type="button" className="ab-chip" onClick={onFallbackOrb}>
            Switch to Fairy Orb
          </button>
        </div>
      )}
      <div className="ab-vrm-stage__emotes" role="group" aria-label="Avatar animations">
        {EMOTE_ACTIONS.map((a) => (
          <button
            key={a.id}
            type="button"
            className={`ab-chip ab-chip--xs ${activeAnim === a.id ? 'is-active' : ''}`}
            onClick={() => playAnimRef.current?.(a.file, { loop: a.loop, id: a.id })}
            title={`Play ${a.label}`}
          >
            {a.label}
          </button>
        ))}
        <button
          type="button"
          className="ab-chip ab-chip--xs"
          onClick={() => resetViewRef.current?.()}
          title="Reset camera angle & zoom"
        >
          ↺
        </button>
      </div>
      <div className="ab-vrm-stage__controls">
        {models.length > 0 && (
          <select
            className="ab-composer__model"
            value={selectedVrm}
            onChange={(e) => onSelectVrm(e.target.value)}
            aria-label="Select 3D Avatar VRM"
          >
            {models.map((m) => (
              <option key={m.id} value={m.id}>
                {m.label}
              </option>
            ))}
          </select>
        )}
        <button type="button" className="ab-chip" onClick={onFallbackOrb} title="Switch back to 0% GPU Fairy Orb">
          Orb
        </button>
      </div>
    </div>
  );
};
