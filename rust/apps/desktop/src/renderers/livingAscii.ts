import { getState } from "../state/store";
import {
  ASCII_BINS,
  ASCII_BITMAPS_5X7,
  ASCII_CELL_H,
  ASCII_CELL_W,
  ASCII_DRAW_FRAG,
  ASCII_QUAD_VERT,
  ASCII_RAMP,
  ASCII_SMOOTH_FRAG,
  GRASS_GROUND_FRAG,
  GRASS_REDUCE_FRAG,
  GRASS_STRAND_FRAG,
  GRASS_STRAND_VERT,
  KOI_BLOOM_DOWN_FRAG,
  KOI_BLOOM_PRE_FRAG,
  KOI_BLOOM_UP_FRAG,
  KOI_BODY_PROFILE,
  KOI_COMPOSITE_FRAG,
  KOI_GLYPH_CHARS,
  KOI_MATRIX_FRAG,
  KOI_NODES,
  KOI_SOURCE_FRAG,
  OCEAN_CELL_FRAG,
  TAU,
} from "./asciiShaders";
import { drawCustomSceneToCtx } from "./customTheme";
import { drawGradientTheme2D, GRADIENT_THEME_KEYS } from "./livingGradient";
import { drawFlowingMeadow2D } from "./meadow";
import {
  canAnimateBackground,
  getBgFrameIntervalMs,
  isReducedMotion,
  isWebGLDeferred,
  isWindowFocused,
  isWindowVisible,
  releaseWebGLCanvas,
} from "./renderPower";

export const ASCII_THEME_KEYS = ["ascii-grass", "ascii-ocean", "ascii-koi"];

type UniformMap = Record<string, WebGLUniformLocation | null>;

interface AtlasMeta {
  data: Uint8Array;
  width: number;
  height: number;
  glyphW: number;
  glyphH: number;
  count: number;
  strokes: number;
}

interface KoiTrailPt {
  x: number;
  y: number;
}

interface KoiRipple {
  x: number;
  y: number;
  r: number;
  a: number;
}

const asciiRuntime = {
  mode: "none" as "none" | "webgl2" | "canvas2d",
  gl: null as WebGL2RenderingContext | null,
  quadBuf: null as WebGLBuffer | null,
  quadVao: null as WebGLVertexArrayObject | null,
  stripBuf: null as WebGLBuffer | null,
  rootBuf: null as WebGLBuffer | null,
  paramBuf: null as WebGLBuffer | null,
  depthBuf: null as WebGLBuffer | null,
  strandVao: null as WebGLVertexArrayObject | null,
  strandCount: 0,
  grassGroundProg: null as WebGLProgram | null,
  grassStrandProg: null as WebGLProgram | null,
  reduceProg: null as WebGLProgram | null,
  oceanCellProg: null as WebGLProgram | null,
  asciiSmoothProg: null as WebGLProgram | null,
  asciiDrawProg: null as WebGLProgram | null,
  koiSrcProg: null as WebGLProgram | null,
  koiMatrixProg: null as WebGLProgram | null,
  koiBloomPreProg: null as WebGLProgram | null,
  koiBloomDownProg: null as WebGLProgram | null,
  koiBloomUpProg: null as WebGLProgram | null,
  koiCompositeProg: null as WebGLProgram | null,
  grassGroundU: {} as UniformMap,
  grassStrandU: {} as UniformMap,
  reduceU: {} as UniformMap,
  oceanCellU: {} as UniformMap,
  asciiSmoothU: {} as UniformMap,
  asciiDrawU: {} as UniformMap,
  koiSrcU: {} as UniformMap,
  koiMatrixU: {} as UniformMap,
  koiBloomPreU: {} as UniformMap,
  koiBloomDownU: {} as UniformMap,
  koiBloomUpU: {} as UniformMap,
  koiCompositeU: {} as UniformMap,
  atlasTex: null as WebGLTexture | null,
  atlasMeta: null as AtlasMeta | null,
  koiAtlasTex: null as WebGLTexture | null,
  koiAtlasCount: 16,
  koiSpriteTex: null as WebGLTexture | null,
  koiSpriteCanvas: null as HTMLCanvasElement | null,
  koiSpriteImg: null as ImageData | null,
  grassImgTex: null as WebGLTexture | null,
  grassMapTex: null as WebGLTexture | null,
  grassFbo: null as WebGLFramebuffer | null,
  colorRT: null as WebGLTexture | null,
  dirRT: null as WebGLTexture | null,
  depthRB: null as WebGLRenderbuffer | null,
  cellRawFbo: null as WebGLFramebuffer | null,
  cellRawColRT: null as WebGLTexture | null,
  cellRawFlowRT: null as WebGLTexture | null,
  cellSmoothFbo0: null as WebGLFramebuffer | null,
  cellSmoothColRT0: null as WebGLTexture | null,
  cellSmoothFlowRT0: null as WebGLTexture | null,
  cellSmoothFbo1: null as WebGLFramebuffer | null,
  cellSmoothColRT1: null as WebGLTexture | null,
  cellSmoothFlowRT1: null as WebGLTexture | null,
  smoothIdx: 0,
  smoothReset: true,
  lastSmoothKey: "",
  rtCols: 0,
  rtRows: 0,
  koiSrcFbo: null as WebGLFramebuffer | null,
  koiSrcRT: null as WebGLTexture | null,
  koiAsciiFbo: null as WebGLFramebuffer | null,
  koiAsciiRT: null as WebGLTexture | null,
  koiB0Fbo: null as WebGLFramebuffer | null,
  koiB0RT: null as WebGLTexture | null,
  koiB1Fbo: null as WebGLFramebuffer | null,
  koiB1RT: null as WebGLTexture | null,
  koiB2Fbo: null as WebGLFramebuffer | null,
  koiB2RT: null as WebGLTexture | null,
  koiU1Fbo: null as WebGLFramebuffer | null,
  koiU1RT: null as WebGLTexture | null,
  koiU0Fbo: null as WebGLFramebuffer | null,
  koiU0RT: null as WebGLTexture | null,
  koiCw: 0,
  koiCh: 0,
  koiSrcW: 0,
  koiSrcH: 0,
  rafId: null as number | null,
  lastTimeSec: null as number | null,
  lastFrameMs: 0,
  lastStaticKey: "",
  clockSec: 0.0,
  calmCur: 0.0,
  ptrNorm: { x: 0.5, y: 0.5, active: 0 },
  koi: {
    initialized: false,
    lastAspect: 0,
    lastTotalLen: 0.52,
    x: 0,
    y: 0,
    heading: 0,
    turnRate: 0,
    wanderBias: 0,
    wanderTimer: 0,
    targetX: 0.5,
    targetY: 0.5,
    speedPhase: 0,
    swimPhase: 0.0,
    boost: 0.0,
    lastMoveRippleMs: 0,
    trail: [] as KoiTrailPt[],
    spine: new Float32Array(KOI_NODES * 2),
    ripples: [
      { x: 0.9, y: 0.22, r: 0.03, a: 0.0 },
      { x: 0.85, y: 0.2, r: 0.08, a: 0.0 },
      { x: 0.8, y: 0.18, r: 0.13, a: 0.0 },
      { x: 0.75, y: 0.16, r: 0.18, a: 0.0 },
    ] as KoiRipple[],
    nextRippleIdx: 0,
    emitTimer: 0.0,
  },
};

export function resetAsciiSmoothing(): void {
  asciiRuntime.smoothReset = true;
}

function wrapKoiAngle(a: number): number {
  return Math.atan2(Math.sin(a), Math.cos(a));
}

function pickKoiWaypoint(
  K: typeof asciiRuntime.koi,
  aspect: number,
  minTurnRadius: number,
  avoidX?: number,
  avoidY?: number,
): void {
  const mx = Math.min(aspect * 0.34, Math.max(0.14, minTurnRadius * 0.42));
  const my = Math.min(0.32, Math.max(0.16, minTurnRadius * 0.4));
  const spanX = Math.max(0.08, aspect - mx * 2);
  const spanY = Math.max(0.08, 1.0 - my * 2);
  const minDist = Math.min(0.55, Math.max(0.35, minTurnRadius * 1.4));
  let bestX = mx + Math.random() * spanX;
  let bestY = my + Math.random() * spanY;
  let bestScore = -1e9;
  for (let t = 0; t < 12; t++) {
    const cx = mx + Math.random() * spanX;
    const cy = my + Math.random() * spanY;
    const d = Math.hypot(cx - K.x, cy - K.y);
    const turnDelta = Math.abs(wrapKoiAngle(Math.atan2(cy - K.y, cx - K.x) - K.heading));
    const dAvoid =
      avoidX !== undefined && avoidY !== undefined ? Math.hypot(cx - avoidX, cy - avoidY) : 1.0;
    let score = Math.min(d, 0.95) - Math.max(0, turnDelta - 1.95) * 0.65;
    if (d < minDist) score -= 1.5;
    if (avoidX !== undefined && dAvoid < 0.32) score -= 1.2;
    if (score > bestScore) {
      bestScore = score;
      bestX = cx;
      bestY = cy;
    }
    if (d >= minDist && turnDelta < 1.95 && (avoidX === undefined || dAvoid >= 0.32)) {
      bestX = cx;
      bestY = cy;
      break;
    }
  }
  K.targetX = bestX;
  K.targetY = bestY;
  K.wanderBias = (Math.random() - 0.5) * 0.26;
  K.wanderTimer = 3.2 + Math.random() * 4.5;
}

function seedKoiTrail(K: typeof asciiRuntime.koi, totalLen: number, minTurnRadius: number): void {
  const count = 72;
  const step = (totalLen * 1.45) / (count - 1);
  const curv = (Math.random() - 0.5) * (0.45 / Math.max(minTurnRadius, 0.1));
  K.trail = [{ x: K.x, y: K.y }];
  let px = K.x;
  let py = K.y;
  let hd = K.heading;
  for (let i = 1; i < count; i++) {
    hd = wrapKoiAngle(hd - curv * step);
    px -= Math.cos(hd) * step;
    py -= Math.sin(hd) * step;
    K.trail.push({ x: px, y: py });
  }
}

export function updateAsciiPtr(x: number, y: number, stirBoost: boolean): void {
  const s = getState();
  const w = Math.max(1, window.innerWidth);
  const h = Math.max(1, window.innerHeight);
  const nx = Math.max(0, Math.min(1, x / w));
  const ny = Math.max(0, Math.min(1, y / h));
  asciiRuntime.ptrNorm.x = nx;
  asciiRuntime.ptrNorm.y = ny;
  asciiRuntime.ptrNorm.active = Math.max(asciiRuntime.ptrNorm.active, stirBoost ? 1.0 : 0.75);
  if (s.preferences.visual_theme === "ascii-koi") {
    const nowMs = performance.now();
    const aspect = w / h;
    if (stirBoost) {
      const K = asciiRuntime.koi;
      K.boost = Math.min(1.0, K.boost + 0.65);
      if (K.initialized) {
        const px = nx * aspect;
        const py = 1.0 - ny;
        const minR = Math.max(
          0.24,
          Math.min(0.38, K.lastTotalLen * 0.52, Math.max(0.18, aspect * 0.34)),
        );
        if (Math.hypot(px - K.x, py - K.y) >= 0.26) {
          K.targetX = Math.max(0.16 * aspect, Math.min(0.84 * aspect, px));
          K.targetY = Math.max(0.16, Math.min(0.84, py));
          K.wanderTimer = 4.5;
        } else {
          pickKoiWaypoint(K, aspect, minR, px, py);
        }
      }
    }
    if (stirBoost || nowMs - asciiRuntime.koi.lastMoveRippleMs > 380) {
      if (!stirBoost) asciiRuntime.koi.lastMoveRippleMs = nowMs;
      const rk = asciiRuntime.koi.ripples[asciiRuntime.koi.nextRippleIdx];
      rk.x = nx * aspect;
      rk.y = 1.0 - ny;
      rk.r = 0.01;
      rk.a = stirBoost ? 0.85 : 0.36;
      asciiRuntime.koi.nextRippleIdx = (asciiRuntime.koi.nextRippleIdx + 1) % 4;
    }
  }
}

function stepKoiState(dt: number, aspect: number, calm: number, totalLen = 0.52): void {
  const K = asciiRuntime.koi;
  K.lastTotalLen = totalLen;
  const minTurnRadius = Math.max(
    0.24,
    Math.min(0.38, totalLen * 0.52, Math.max(0.18, aspect * 0.34)),
  );

  if (!K.initialized) {
    K.x = aspect * (0.24 + Math.random() * 0.52);
    K.y = Math.random() < 0.55 ? 0.18 + Math.random() * 0.18 : 0.66 + Math.random() * 0.16;
    const acrossX = K.x < aspect * 0.5 ? aspect * 0.82 : aspect * 0.18;
    const acrossY = K.y < 0.5 ? 0.68 : 0.3;
    K.heading = wrapKoiAngle(
      Math.atan2(acrossY - K.y, acrossX - K.x) + (Math.random() - 0.5) * 0.75,
    );
    K.turnRate = 0;
    K.speedPhase = Math.random() * Math.PI * 2;
    K.swimPhase = Math.random() * Math.PI * 2;
    K.lastAspect = aspect;
    seedKoiTrail(K, totalLen, minTurnRadius);
    pickKoiWaypoint(K, aspect, minTurnRadius);
    K.initialized = true;
  } else if (K.lastAspect > 0 && Math.abs(aspect - K.lastAspect) > 0.015) {
    const padR = Math.min(0.24 * aspect, Math.max(0.14, minTurnRadius * 0.52));
    const clampedX = Math.max(padR, Math.min(aspect - padR, K.x));
    const dx = clampedX - K.x;
    K.x = clampedX;
    for (let i = 0; i < K.trail.length; i++) K.trail[i].x += dx;
    K.targetX = Math.max(
      0.12 * aspect,
      Math.min(0.88 * aspect, K.targetX * (aspect / K.lastAspect)),
    );
    K.lastAspect = aspect;
  }

  K.boost *= Math.exp(-dt * 1.4);
  K.speedPhase += dt * 0.42;
  const speedBreath =
    0.9 + 0.16 * Math.sin(K.speedPhase) + 0.08 * Math.sin(K.speedPhase * 0.37 + 1.3);
  const speedScale = (1.0 - calm * 0.45) * (1.0 + K.boost * 0.85);
  const baseSpeed = Math.max(0.115, Math.min(0.185, totalLen * 0.24));
  const curSpeed = baseSpeed * speedBreath * speedScale;
  K.swimPhase += dt * (2.15 + K.boost * 1.8) * speedScale;

  K.wanderTimer -= dt;
  if (
    K.wanderTimer <= 0 ||
    Math.hypot(K.targetX - K.x, K.targetY - K.y) < Math.max(0.2, minTurnRadius * 0.85)
  ) {
    pickKoiWaypoint(K, aspect, minTurnRadius);
  }

  const targetErr = wrapKoiAngle(Math.atan2(K.targetY - K.y, K.targetX - K.x) - K.heading);
  let desiredTurn = targetErr * 0.75 + K.wanderBias;

  const lookAhead = Math.min(0.42, minTurnRadius * 1.25);
  const fx = K.x + Math.cos(K.heading) * lookAhead;
  const fy = K.y + Math.sin(K.heading) * lookAhead;
  const padX = Math.min(0.24 * aspect, Math.max(0.14, minTurnRadius * 0.52));
  const padY = Math.min(0.24, Math.max(0.14, minTurnRadius * 0.52));
  let repX = 0;
  let repY = 0;
  const wallPush = (px: number, py: number, w: number) => {
    if (px < padX) repX += ((padX - px) / Math.max(padX, 0.05)) * w;
    else if (px > aspect - padX) repX -= ((px - (aspect - padX)) / Math.max(padX, 0.05)) * w;
    if (py < padY) repY += ((padY - py) / Math.max(padY, 0.05)) * w;
    else if (py > 1.0 - padY) repY -= ((py - (1.0 - padY)) / Math.max(padY, 0.05)) * w;
  };
  wallPush(fx, fy, 1.0);
  wallPush(K.x, K.y, 1.35);
  const repMag = Math.hypot(repX, repY);
  if (repMag > 0.001) {
    let wallErr = wrapKoiAngle(Math.atan2(repY, repX) - K.heading);
    if (Math.abs(wallErr) > 2.88) {
      const centerErr = wrapKoiAngle(Math.atan2(0.5 - K.y, aspect * 0.5 - K.x) - K.heading);
      const sign =
        Math.abs(centerErr) > 0.08
          ? Math.sign(centerErr)
          : Math.abs(K.turnRate) > 0.02
            ? Math.sign(K.turnRate)
            : 1;
      wallErr = sign * 2.95;
    }
    const wallWeight = Math.min(1.0, repMag * 0.85);
    desiredTurn = desiredTurn * (1.0 - wallWeight) + wallErr * 2.1 * wallWeight;
    if (fx < 0.05 * aspect || fx > 0.95 * aspect || fy < 0.05 || fy > 0.95) {
      K.wanderTimer = Math.min(K.wanderTimer, 0.4);
    }
  }

  const maxTurnRate = curSpeed / Math.max(minTurnRadius, 0.1);
  desiredTurn = Math.max(-maxTurnRate, Math.min(maxTurnRate, desiredTurn));
  const turnLerp = 1.0 - Math.exp(-Math.max(dt, 0.001) * 3.8);
  K.turnRate += (desiredTurn - K.turnRate) * turnLerp;
  K.turnRate = Math.max(-maxTurnRate, Math.min(maxTurnRate, K.turnRate));
  K.heading = wrapKoiAngle(K.heading + K.turnRate * dt);

  K.x += Math.cos(K.heading) * curSpeed * dt;
  K.y += Math.sin(K.heading) * curSpeed * dt;

  if (
    !Number.isFinite(K.x) ||
    !Number.isFinite(K.y) ||
    K.x < -totalLen ||
    K.x > aspect + totalLen ||
    K.y < -totalLen ||
    K.y > 1.0 + totalLen
  ) {
    K.x = aspect * 0.5;
    K.y = 0.32;
    K.heading = wrapKoiAngle(K.heading + Math.PI);
    K.turnRate = 0;
    seedKoiTrail(K, totalLen, minTurnRadius);
    pickKoiWaypoint(K, aspect, minTurnRadius);
  } else {
    if (!K.trail.length) seedKoiTrail(K, totalLen, minTurnRadius);
    if (K.trail.length > 1) {
      const dSeg = Math.hypot(K.x - K.trail[1].x, K.y - K.trail[1].y);
      if (dSeg >= totalLen / 70) {
        K.trail.unshift({ x: K.x, y: K.y });
      } else {
        K.trail[0].x = K.x;
        K.trail[0].y = K.y;
      }
    } else {
      K.trail.unshift({ x: K.x, y: K.y });
    }
    let cum = 0;
    const keepLen = totalLen * 1.45;
    for (let i = 1; i < K.trail.length; i++) {
      cum += Math.hypot(K.trail[i].x - K.trail[i - 1].x, K.trail[i].y - K.trail[i - 1].y);
      if (cum > keepLen && i > 26) {
        K.trail.length = i + 1;
        break;
      }
    }
  }

  const rawX = new Float32Array(KOI_NODES);
  const rawY = new Float32Array(KOI_NODES);
  const segLen = totalLen / (KOI_NODES - 1);
  rawX[0] = K.trail[0].x;
  rawY[0] = K.trail[0].y;
  let trIdx = 0;
  let segDone = 0;
  for (let i = 1; i < KOI_NODES; i++) {
    const targetArc = i * segLen;
    let found = false;
    while (trIdx < K.trail.length - 1) {
      const a = K.trail[trIdx];
      const b = K.trail[trIdx + 1];
      const segL = Math.hypot(b.x - a.x, b.y - a.y);
      if (segL < 1e-6) {
        trIdx++;
        continue;
      }
      if (segDone + segL >= targetArc) {
        const t = (targetArc - segDone) / segL;
        rawX[i] = a.x + (b.x - a.x) * t;
        rawY[i] = a.y + (b.y - a.y) * t;
        found = true;
        break;
      }
      segDone += segL;
      trIdx++;
    }
    if (!found) {
      const n = K.trail.length;
      const a = n >= 2 ? K.trail[n - 2] : K.trail[0];
      const b = K.trail[n - 1];
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const l = Math.hypot(dx, dy) || 1.0;
      const rem = targetArc - segDone;
      rawX[i] = b.x + (dx / l) * rem;
      rawY[i] = b.y + (dy / l) * rem;
    }
  }
  const turnCalm =
    1.0 - 0.3 * Math.min(1.0, Math.abs(K.turnRate) / Math.max(maxTurnRate, 1e-4));
  for (let i = 0; i < KOI_NODES; i++) {
    const pPrev = i > 0 ? i - 1 : 0;
    const pNext = i < KOI_NODES - 1 ? i + 1 : KOI_NODES - 1;
    let tx = rawX[pPrev] - rawX[pNext];
    let ty = rawY[pPrev] - rawY[pNext];
    const tl = Math.hypot(tx, ty) || 1.0;
    tx /= tl;
    ty /= tl;
    const nx = -ty;
    const ny = tx;
    const s = i / (KOI_NODES - 1);
    const waveAmp = totalLen * 0.044 * Math.pow(s, 1.85) * turnCalm;
    const sway = Math.sin(K.swimPhase - s * 4.0) * waveAmp;
    K.spine[i * 2] = rawX[i] + nx * sway;
    K.spine[i * 2 + 1] = rawY[i] + ny * sway;
  }

  K.emitTimer += dt * speedScale;
  if (K.emitTimer > 1.35) {
    K.emitTimer = 0;
    const rk = K.ripples[K.nextRippleIdx];
    rk.x = K.spine[(KOI_NODES - 3) * 2];
    rk.y = K.spine[(KOI_NODES - 3) * 2 + 1];
    rk.r = 0.012;
    rk.a = 0.48;
    K.nextRippleIdx = (K.nextRippleIdx + 1) % 4;
  }
  for (let i = 0; i < 4; i++) {
    const r = K.ripples[i];
    if (r.a > 0.002) {
      r.r += dt * 0.095;
      r.a *= Math.exp(-dt * 0.85);
    } else {
      r.a = 0;
    }
  }
}

function buildLivingAsciiAtlas(): AtlasMeta {
  const SS = 4;
  const gw = ASCII_CELL_W * SS;
  const gh = ASCII_CELL_H * SS;
  const clamp01 = (v: number) => (v < 0 ? 0 : v > 1 ? 1 : v);
  const borderFade = (x: number, y: number) =>
    x === 0 || x === gw - 1 || y === 0 || y === gh - 1 ? 0 : 1;

  const rampGlyph = (rows: string[]) => {
    const cov = new Float32Array(gw * gh);
    for (let y = 0; y < gh; y++) {
      const v = (y + 0.5) / SS;
      for (let x = 0; x < gw; x++) {
        const u = (x + 0.5) / SS;
        let best = 0;
        for (let gy = 0; gy < ASCII_CELL_H; gy++) {
          for (let gx = 0; gx < ASCII_CELL_W; gx++) {
            if (rows[gy][gx] !== "#") continue;
            const dx = Math.max(0, Math.abs(u - (gx + 0.5)) - 0.24);
            const dy = Math.max(0, Math.abs(v - (gy + 0.5)) - 0.24);
            const dist = Math.hypot(dx, dy) - 0.26;
            const c = clamp01(0.5 - dist / 0.24);
            if (c > best) best = c;
          }
        }
        cov[y * gw + x] = best * borderFade(x, y);
      }
    }
    return cov;
  };

  const strokeGlyph = (theta: number, halfLen: number, halfThick: number) => {
    const cov = new Float32Array(gw * gh);
    const dx = Math.cos(theta);
    const dy = Math.sin(theta);
    const cx = 2.0;
    const cy = 3.5;
    const innerLen = Math.max(0.25, halfLen - halfThick);
    for (let y = 0; y < gh; y++) {
      const py = (y + 0.5) / SS - cy;
      for (let x = 0; x < gw; x++) {
        const px = (x + 0.5) / SS - cx;
        const proj = px * dx + py * dy;
        const clAlong = Math.max(-innerLen, Math.min(innerLen, proj));
        const uT = clAlong / Math.max(innerLen, 0.01);
        const bow = 0.22 * (1.0 - uT * uT);
        const along = Math.max(0, Math.abs(proj) - innerLen);
        const across = Math.abs(-px * dy + py * dx - bow);
        const localThick = halfThick * (1.06 - 0.24 * (uT * 0.5 + 0.5));
        const dist = Math.hypot(along, across) - localThick;
        cov[y * gw + x] = clamp01(0.5 - dist / 0.24) * borderFade(x, y);
      }
    }
    return cov;
  };

  const glyphs: Float32Array[] = [];
  const flip = (g: string[]) => g.slice().reverse();
  for (const ch of ASCII_RAMP) glyphs.push(rampGlyph(flip(ASCII_BITMAPS_5X7[ch])));
  const STROKE_SPECS: Array<[number, number]> = [
    [1.35, 0.34],
    [2.1, 0.42],
    [2.5, 0.56],
    [2.75, 0.74],
  ];
  for (let w = 0; w < STROKE_SPECS.length; w++) {
    for (let b = 0; b < ASCII_BINS; b++) {
      glyphs.push(strokeGlyph((b / ASCII_BINS) * Math.PI, STROKE_SPECS[w][0], STROKE_SPECS[w][1]));
    }
  }
  const W = gw * glyphs.length;
  const data = new Uint8Array(W * gh * 4);
  glyphs.forEach((g, gi) => {
    for (let y = 0; y < gh; y++) {
      for (let x = 0; x < gw; x++) {
        const byte = Math.round(g[y * gw + x] * 255);
        const o = (y * W + gi * gw + x) * 4;
        data[o] = data[o + 1] = data[o + 2] = data[o + 3] = byte;
      }
    }
  });
  return {
    data,
    width: W,
    height: gh,
    glyphW: gw,
    glyphH: gh,
    count: glyphs.length,
    strokes: ASCII_RAMP.length,
  };
}

function buildKoiHdGlyphAtlas(): { canvas: HTMLCanvasElement; count: number; glyphSize: number } {
  const count = KOI_GLYPH_CHARS.length;
  const gs = 24;
  const cv = document.createElement("canvas");
  cv.width = count * gs;
  cv.height = gs;
  const ctx = cv.getContext("2d");
  if (ctx) {
    ctx.clearRect(0, 0, cv.width, cv.height);
    ctx.fillStyle = "#ffffff";
    ctx.font = '600 15px "JetBrains Mono Variable", "JetBrains Mono", monospace';
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (let i = 0; i < count; i++) {
      const ch = KOI_GLYPH_CHARS[i];
      if (ch !== " ") ctx.fillText(ch, i * gs + gs * 0.5, gs * 0.52);
    }
  }
  return { canvas: cv, count, glyphSize: gs };
}

function createKoiSpriteCanvas(): HTMLCanvasElement {
  const W = 512;
  const H = 256;
  const cv = document.createElement("canvas");
  cv.width = W;
  cv.height = H;
  const ctx = cv.getContext("2d");
  if (!ctx) return cv;
  ctx.clearRect(0, 0, W, H);

  const padX = 16;
  const spanX = 480;
  const cy = H * 0.5;
  const uScale = (H * 0.45) / 0.15;
  const sx = (s: number) => padX + s * spanX;
  const sy = (u: number) => cy + u * uScale;

  for (const sgn of [-1, 1]) {
    ctx.save();
    ctx.beginPath();
    ctx.moveTo(sx(0.205), sy(sgn * 0.05));
    ctx.bezierCurveTo(
      sx(0.245),
      sy(sgn * 0.104),
      sx(0.3),
      sy(sgn * 0.108),
      sx(0.355),
      sy(sgn * 0.082),
    );
    ctx.quadraticCurveTo(sx(0.368), sy(sgn * 0.065), sx(0.36), sy(sgn * 0.048));
    ctx.closePath();
    const fg = ctx.createRadialGradient(
      sx(0.265),
      sy(sgn * 0.056),
      2,
      sx(0.295),
      sy(sgn * 0.082),
      0.075 * spanX,
    );
    fg.addColorStop(0.0, "rgba(226, 240, 255, 0.78)");
    fg.addColorStop(0.55, "rgba(204, 226, 250, 0.46)");
    fg.addColorStop(1.0, "rgba(170, 206, 245, 0.16)");
    ctx.fillStyle = fg;
    ctx.fill();
    ctx.clip();
    ctx.strokeStyle = "rgba(236, 246, 255, 0.30)";
    ctx.lineWidth = 1.1;
    for (let r = 0; r < 5; r++) {
      const rf = r / 4;
      ctx.beginPath();
      ctx.moveTo(sx(0.23 + rf * 0.085), sy(sgn * 0.052));
      ctx.lineTo(
        sx(0.258 + rf * 0.078),
        sy(sgn * (0.095 + (1 - Math.abs(rf - 0.5) * 2) * 0.012)),
      );
      ctx.stroke();
    }
    ctx.restore();
  }

  ctx.save();
  ctx.beginPath();
  ctx.moveTo(sx(0.79), sy(-0.014));
  ctx.bezierCurveTo(sx(0.86), sy(-0.021), sx(0.94), sy(-0.027), sx(1.0), sy(-0.015));
  ctx.quadraticCurveTo(sx(0.968), sy(0.0), sx(1.0), sy(0.015));
  ctx.bezierCurveTo(sx(0.94), sy(0.027), sx(0.86), sy(0.021), sx(0.79), sy(0.014));
  ctx.closePath();
  const tg = ctx.createLinearGradient(sx(0.79), cy, sx(1.0), cy);
  tg.addColorStop(0.0, "rgba(255, 118, 36, 0.84)");
  tg.addColorStop(0.48, "rgba(255, 178, 92, 0.56)");
  tg.addColorStop(1.0, "rgba(218, 232, 248, 0.24)");
  ctx.fillStyle = tg;
  ctx.fill();
  ctx.clip();
  ctx.strokeStyle = "rgba(255, 224, 190, 0.28)";
  ctx.lineWidth = 1.0;
  for (const rayU of [-0.014, -0.007, 0, 0.007, 0.014]) {
    ctx.beginPath();
    ctx.moveTo(sx(0.8), sy(rayU * 0.5));
    ctx.lineTo(sx(0.99), sy(rayU * 1.15));
    ctx.stroke();
  }
  ctx.restore();

  const traceSmoothBody = () => {
    const pts: Array<[number, number]> = [];
    for (let i = 0; i < KOI_BODY_PROFILE.length; i++) {
      pts.push([sx(KOI_BODY_PROFILE[i][0]), sy(-KOI_BODY_PROFILE[i][1])]);
    }
    for (let i = KOI_BODY_PROFILE.length - 2; i >= 1; i--) {
      pts.push([sx(KOI_BODY_PROFILE[i][0]), sy(KOI_BODY_PROFILE[i][1])]);
    }
    ctx.beginPath();
    const n = pts.length;
    const m0x = (pts[n - 1][0] + pts[0][0]) * 0.5;
    const m0y = (pts[n - 1][1] + pts[0][1]) * 0.5;
    ctx.moveTo(m0x, m0y);
    for (let i = 0; i < n; i++) {
      const next = pts[(i + 1) % n];
      const mx = (pts[i][0] + next[0]) * 0.5;
      const my = (pts[i][1] + next[1]) * 0.5;
      ctx.quadraticCurveTo(pts[i][0], pts[i][1], mx, my);
    }
    ctx.closePath();
  };

  ctx.save();
  traceSmoothBody();
  ctx.clip();

  const bodyGrad = ctx.createLinearGradient(0, sy(-0.065), 0, sy(0.065));
  bodyGrad.addColorStop(0.0, "#8a0a02");
  bodyGrad.addColorStop(0.22, "#d91e04");
  bodyGrad.addColorStop(0.42, "#ff6410");
  bodyGrad.addColorStop(0.5, "#ffca52");
  bodyGrad.addColorStop(0.58, "#ff6410");
  bodyGrad.addColorStop(0.78, "#d91e04");
  bodyGrad.addColorStop(1.0, "#8a0a02");
  ctx.fillStyle = bodyGrad;
  ctx.fillRect(0, 0, W, H);

  const headGrad = ctx.createRadialGradient(sx(0.11), cy, 2, sx(0.1), cy, 0.135 * spanX);
  headGrad.addColorStop(0.0, "rgba(255, 58, 10, 0.88)");
  headGrad.addColorStop(0.65, "rgba(216, 22, 4, 0.86)");
  headGrad.addColorStop(1.0, "rgba(180, 14, 2, 0.0)");
  ctx.fillStyle = headGrad;
  ctx.fillRect(0, 0, sx(0.26), H);

  const noseShade = ctx.createLinearGradient(sx(0.0), cy, sx(0.15), cy);
  noseShade.addColorStop(0.0, "rgba(130, 8, 2, 0.82)");
  noseShade.addColorStop(0.55, "rgba(180, 14, 2, 0.28)");
  noseShade.addColorStop(1.0, "rgba(180, 14, 2, 0.0)");
  ctx.fillStyle = noseShade;
  ctx.fillRect(0, 0, sx(0.15), H);

  ctx.save();
  ctx.translate(sx(0.265), cy - 0.012 * uScale);
  ctx.scale(0.056 * spanX, 0.042 * uScale);
  const shg = ctx.createRadialGradient(0, 0, 0.08, 0, 0, 1.0);
  shg.addColorStop(0.0, "rgba(244, 250, 255, 0.96)");
  shg.addColorStop(0.52, "rgba(220, 236, 254, 0.78)");
  shg.addColorStop(0.84, "rgba(196, 218, 246, 0.34)");
  shg.addColorStop(1.0, "rgba(180, 206, 240, 0.0)");
  ctx.fillStyle = shg;
  ctx.beginPath();
  ctx.arc(0, 0, 1.0, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();

  for (const [gc, gsR, guR] of [
    [0.48, 0.048, 0.016],
    [0.74, 0.032, 0.012],
  ] as const) {
    ctx.save();
    ctx.translate(sx(gc), cy);
    ctx.scale(gsR * spanX, guR * uScale);
    const dg = ctx.createRadialGradient(0, 0, 0.1, 0, 0, 1.0);
    dg.addColorStop(0.0, "rgba(255, 248, 236, 0.82)");
    dg.addColorStop(0.6, "rgba(255, 226, 172, 0.36)");
    dg.addColorStop(1.0, "rgba(255, 190, 96, 0.0)");
    ctx.fillStyle = dg;
    ctx.beginPath();
    ctx.arc(0, 0, 1.0, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  const dorsalG = ctx.createLinearGradient(0, sy(-0.01), 0, sy(0.01));
  dorsalG.addColorStop(0.0, "rgba(240, 246, 255, 0.0)");
  dorsalG.addColorStop(0.5, "rgba(245, 250, 255, 0.56)");
  dorsalG.addColorStop(1.0, "rgba(240, 246, 255, 0.0)");
  ctx.fillStyle = dorsalG;
  ctx.beginPath();
  ctx.ellipse(sx(0.56), cy, 0.14 * spanX, 0.01 * uScale, 0, 0, Math.PI * 2);
  ctx.fill();

  const pedShade = ctx.createLinearGradient(sx(0.72), cy, sx(0.87), cy);
  pedShade.addColorStop(0.0, "rgba(0, 0, 0, 0.0)");
  pedShade.addColorStop(1.0, "rgba(40, 4, 0, 0.34)");
  ctx.fillStyle = pedShade;
  ctx.fillRect(sx(0.72), 0, spanX * 0.16, H);

  ctx.restore();
  return cv;
}

function createGrassPhotoCanvas(): HTMLCanvasElement {
  const size = 256;
  const cv = document.createElement("canvas");
  cv.width = size;
  cv.height = size;
  const ctx = cv.getContext("2d");
  if (!ctx) return cv;

  const bgGrad = ctx.createLinearGradient(0, size, size, 0);
  bgGrad.addColorStop(0.0, "#3d6a22");
  bgGrad.addColorStop(0.45, "#51822a");
  bgGrad.addColorStop(0.75, "#649634");
  bgGrad.addColorStop(1.0, "#75a640");
  ctx.fillStyle = bgGrad;
  ctx.fillRect(0, 0, size, size);

  let s = 774211;
  const rnd = () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296);
  const wrapBlob = (cx: number, cy: number, r: number, stops: Array<[number, string]>) => {
    for (let ox = -1; ox <= 1; ox++) {
      for (let oy = -1; oy <= 1; oy++) {
        const x = cx + ox * size;
        const y = cy + oy * size;
        const g = ctx.createRadialGradient(x, y, r * 0.08, x, y, r);
        stops.forEach(([pos, col]) => g.addColorStop(pos, col));
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.arc(x, y, r, 0, Math.PI * 2);
        ctx.fill();
      }
    }
  };

  for (let i = 0; i < 28; i++) {
    wrapBlob(rnd() * size, rnd() * size, 24 + rnd() * 44, [
      [0, "rgba(24, 54, 12, 0.72)"],
      [0.62, "rgba(42, 84, 20, 0.28)"],
      [1, "rgba(42, 84, 20, 0)"],
    ]);
  }
  for (let i = 0; i < 24; i++) {
    wrapBlob(rnd() * size, rnd() * size, 20 + rnd() * 40, [
      [0, "rgba(154, 194, 86, 0.46)"],
      [0.58, "rgba(116, 162, 58, 0.22)"],
      [1, "rgba(116, 162, 58, 0)"],
    ]);
  }
  ctx.lineCap = "round";
  for (let i = 0; i < 650; i++) {
    const x = rnd() * size;
    const y = rnd() * size;
    const ang = -0.82 + (rnd() - 0.5) * 0.42;
    const len = 10 + rnd() * 20;
    const bright = rnd() > 0.45;
    ctx.strokeStyle = bright ? "rgba(190, 214, 134, 0.18)" : "rgba(20, 46, 10, 0.24)";
    ctx.lineWidth = 1.0 + rnd() * 1.4;
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x + Math.cos(ang) * len, y + Math.sin(ang) * len);
    ctx.stroke();
  }
  return cv;
}

function createGrassMapCanvas(): HTMLCanvasElement {
  const size = 256;
  const cv = document.createElement("canvas");
  cv.width = size;
  cv.height = size;
  const ctx = cv.getContext("2d");
  if (!ctx) return cv;
  const img = ctx.createImageData(size, size);
  const d = img.data;
  for (let y = 0; y < size; y++) {
    const v = y / size;
    for (let x = 0; x < size; x++) {
      const u = x / size;
      const ridge =
        0.5 +
        0.3 * Math.sin(TAU * (u * 2.0 + v * 1.0)) +
        0.18 * Math.cos(TAU * (u * 1.0 - v * 2.0 + 0.3));
      const tuft =
        0.5 +
        0.28 * Math.sin(TAU * (u * 7.0 - v * 5.0)) +
        0.2 * Math.cos(TAU * (u * 5.0 + v * 8.0));
      const ang =
        0.65 +
        0.85 * Math.sin(TAU * (u * 2.0 - v * 1.0)) +
        0.58 * Math.cos(TAU * (u * 1.0 + v * 2.0)) +
        0.35 * Math.sin(TAU * (u * 3.0 + v * 2.0) + 1.1);
      const vx = Math.cos(2 * ang);
      const vy = Math.sin(2 * ang);
      const idx = (y * size + x) * 4;
      d[idx] = Math.round(Math.max(0, Math.min(1, ridge)) * 255);
      d[idx + 1] = Math.round(Math.max(0, Math.min(1, tuft)) * 255);
      d[idx + 2] = Math.round((vx * 0.5 + 0.5) * 255);
      d[idx + 3] = Math.round((vy * 0.5 + 0.5) * 255);
    }
  }
  ctx.putImageData(img, 0, 0);
  return cv;
}

function linkAsciiProgram(
  gl: WebGL2RenderingContext,
  vsSrc: string,
  fsSrc: string,
  attrLocs: Record<string, number>,
): WebGLProgram | null {
  const compile = (type: number, src: string): WebGLShader | null => {
    const s = gl.createShader(type);
    if (!s) return null;
    gl.shaderSource(s, src);
    gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
      console.warn("Living-ASCII shader compile:", gl.getShaderInfoLog(s));
      gl.deleteShader(s);
      return null;
    }
    return s;
  };
  const vs = compile(gl.VERTEX_SHADER, vsSrc);
  const fs = compile(gl.FRAGMENT_SHADER, fsSrc);
  if (!vs || !fs) {
    if (vs) gl.deleteShader(vs);
    if (fs) gl.deleteShader(fs);
    return null;
  }
  const p = gl.createProgram();
  if (!p) {
    gl.deleteShader(vs);
    gl.deleteShader(fs);
    return null;
  }
  gl.attachShader(p, vs);
  gl.attachShader(p, fs);
  Object.entries(attrLocs).forEach(([k, loc]) => gl.bindAttribLocation(p, loc, k));
  gl.linkProgram(p);
  gl.deleteShader(vs);
  gl.deleteShader(fs);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) {
    console.warn("Living-ASCII link:", gl.getProgramInfoLog(p));
    gl.deleteProgram(p);
    return null;
  }
  return p;
}

function cacheUniforms(
  gl: WebGL2RenderingContext,
  prog: WebGLProgram,
  names: string[],
): UniformMap {
  return Object.fromEntries(names.map((n) => [n, gl.getUniformLocation(prog, n)]));
}

function uploadDataTex(
  gl: WebGL2RenderingContext,
  unit: number,
  data: Uint8Array,
  w: number,
  h: number,
  nearest: boolean,
): WebGLTexture | null {
  const tex = gl.createTexture();
  gl.activeTexture(gl.TEXTURE0 + unit);
  gl.bindTexture(gl.TEXTURE_2D, tex);
  gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, nearest ? gl.NEAREST : gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, nearest ? gl.NEAREST : gl.LINEAR);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, data);
  return tex;
}

function uploadCanvasTex(
  gl: WebGL2RenderingContext,
  unit: number,
  cv: HTMLCanvasElement,
  repeat = true,
): WebGLTexture | null {
  const tex = gl.createTexture();
  gl.activeTexture(gl.TEXTURE0 + unit);
  gl.bindTexture(gl.TEXTURE_2D, tex);
  gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, repeat ? gl.REPEAT : gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, repeat ? gl.REPEAT : gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, cv);
  gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
  return tex;
}

function initAsciiWebGL(canvas: HTMLCanvasElement): boolean {
  if (asciiRuntime.mode !== "none") return asciiRuntime.mode === "webgl2";
  const gl = canvas.getContext("webgl2", {
    alpha: false,
    antialias: false,
    preserveDrawingBuffer: true,
    powerPreference: "low-power",
  });
  if (!gl) {
    asciiRuntime.mode = "canvas2d";
    window.__asciiMode = "canvas2d";
    return false;
  }

  const quadBuf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, quadBuf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
  const quadVao = gl.createVertexArray();
  gl.bindVertexArray(quadVao);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
  gl.bindVertexArray(null);
  gl.bindBuffer(gl.ARRAY_BUFFER, null);

  asciiRuntime.gl = gl;
  asciiRuntime.quadBuf = quadBuf;
  asciiRuntime.quadVao = quadVao;
  asciiRuntime.mode = "webgl2";
  window.__asciiMode = "webgl2";
  return true;
}

function ensureAsciiSharedDraw(gl: WebGL2RenderingContext): boolean {
  if (asciiRuntime.asciiSmoothProg && asciiRuntime.asciiDrawProg && asciiRuntime.atlasTex && asciiRuntime.atlasMeta) {
    return true;
  }
  const asciiSmoothProg = linkAsciiProgram(gl, ASCII_QUAD_VERT, ASCII_SMOOTH_FRAG, { a_pos: 0 });
  const asciiDrawProg = linkAsciiProgram(gl, ASCII_QUAD_VERT, ASCII_DRAW_FRAG, { a_pos: 0 });
  if (!asciiSmoothProg || !asciiDrawProg) return false;
  const atlasMeta = buildLivingAsciiAtlas();
  asciiRuntime.asciiSmoothProg = asciiSmoothProg;
  asciiRuntime.asciiDrawProg = asciiDrawProg;
  asciiRuntime.asciiSmoothU = cacheUniforms(gl, asciiSmoothProg, [
    "u_rawCol",
    "u_rawFlow",
    "u_prevCol",
    "u_prevFlow",
    "u_alpha",
  ]);
  asciiRuntime.asciiDrawU = cacheUniforms(gl, asciiDrawProg, [
    "u_cells",
    "u_flow",
    "u_atlas",
    "u_cellPx",
    "u_res",
    "u_count",
    "u_strokes",
    "u_sat",
    "u_lift",
    "u_veil",
    "u_veilAlpha",
    "u_dark",
    "u_centerCalm",
  ]);
  asciiRuntime.atlasMeta = atlasMeta;
  asciiRuntime.atlasTex = uploadDataTex(gl, 0, atlasMeta.data, atlasMeta.width, atlasMeta.height, false);
  return Boolean(asciiRuntime.atlasTex);
}

const GRASS_COMMON_UNIFORMS = [
  "u_img",
  "u_map",
  "u_res",
  "u_wind",
  "u_sheen",
  "u_t",
  "u_light",
  "u_amp",
  "u_dark",
  "u_ptrUv",
  "u_ptrActive",
  "u_aspect",
];

function ensureGrassAssets(gl: WebGL2RenderingContext): boolean {
  if (!ensureAsciiSharedDraw(gl)) return false;
  if (
    asciiRuntime.grassGroundProg &&
    asciiRuntime.grassStrandProg &&
    asciiRuntime.reduceProg &&
    asciiRuntime.strandVao
  ) {
    return true;
  }
  const grassGroundProg = linkAsciiProgram(gl, ASCII_QUAD_VERT, GRASS_GROUND_FRAG, { a_pos: 0 });
  const grassStrandProg = linkAsciiProgram(gl, GRASS_STRAND_VERT, GRASS_STRAND_FRAG, {
    a_strand: 0,
    a_root: 1,
    a_param: 2,
    a_depth: 3,
  });
  const reduceProg = linkAsciiProgram(gl, ASCII_QUAD_VERT, GRASS_REDUCE_FRAG, { a_pos: 0 });
  if (!grassGroundProg || !grassStrandProg || !reduceProg) return false;

  const count = 36000;
  const SEG = 6;
  const strip: number[] = [];
  for (let i = 0; i <= SEG; i++) strip.push(-1, i, 1, i);
  const stripBuf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, stripBuf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(strip), gl.STATIC_DRAW);

  let seed = 6402026;
  const rnd = () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296);
  const cols = Math.ceil(Math.sqrt(count * 1.6));
  const rows = Math.ceil(count / cols);
  const rootArr = new Float32Array(count * 2);
  const paramArr = new Float32Array(count * 4);
  const depthArr = new Float32Array(count);
  for (let i = 0; i < count; i++) {
    const cx = i % cols;
    const cy = Math.floor(i / cols) % rows;
    rootArr[i * 2] = -0.04 + ((cx + rnd()) / cols) * 1.08;
    rootArr[i * 2 + 1] = -0.04 + ((cy + rnd()) / rows) * 1.08;
    paramArr.set(
      [0.044 + 0.046 * rnd(), 0.0026 + 0.0018 * rnd(), rnd() * TAU, (rnd() - 0.5) * 0.48],
      i * 4,
    );
    depthArr[i] = rnd();
  }
  const rootBuf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, rootBuf);
  gl.bufferData(gl.ARRAY_BUFFER, rootArr, gl.STATIC_DRAW);
  const paramBuf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, paramBuf);
  gl.bufferData(gl.ARRAY_BUFFER, paramArr, gl.STATIC_DRAW);
  const depthBuf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, depthBuf);
  gl.bufferData(gl.ARRAY_BUFFER, depthArr, gl.STATIC_DRAW);

  const strandVao = gl.createVertexArray();
  gl.bindVertexArray(strandVao);
  const bindAttr = (loc: number, buf: WebGLBuffer | null, size: number, div: number) => {
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, size, gl.FLOAT, false, 0, 0);
    gl.vertexAttribDivisor(loc, div);
  };
  bindAttr(0, stripBuf, 2, 0);
  bindAttr(1, rootBuf, 2, 1);
  bindAttr(2, paramBuf, 4, 1);
  bindAttr(3, depthBuf, 1, 1);
  gl.bindVertexArray(null);
  gl.bindBuffer(gl.ARRAY_BUFFER, null);

  asciiRuntime.stripBuf = stripBuf;
  asciiRuntime.rootBuf = rootBuf;
  asciiRuntime.paramBuf = paramBuf;
  asciiRuntime.depthBuf = depthBuf;
  asciiRuntime.strandVao = strandVao;
  asciiRuntime.strandCount = count;
  asciiRuntime.grassGroundProg = grassGroundProg;
  asciiRuntime.grassStrandProg = grassStrandProg;
  asciiRuntime.reduceProg = reduceProg;
  asciiRuntime.grassGroundU = cacheUniforms(gl, grassGroundProg, GRASS_COMMON_UNIFORMS);
  asciiRuntime.grassStrandU = cacheUniforms(gl, grassStrandProg, GRASS_COMMON_UNIFORMS);
  asciiRuntime.reduceU = cacheUniforms(gl, reduceProg, ["u_colTex", "u_dirTex"]);
  asciiRuntime.grassImgTex = uploadCanvasTex(gl, 2, createGrassPhotoCanvas(), true);
  asciiRuntime.grassMapTex = uploadCanvasTex(gl, 3, createGrassMapCanvas(), true);
  return true;
}

function ensureOceanAssets(gl: WebGL2RenderingContext): boolean {
  if (!ensureAsciiSharedDraw(gl)) return false;
  if (asciiRuntime.oceanCellProg) return true;
  const oceanCellProg = linkAsciiProgram(gl, ASCII_QUAD_VERT, OCEAN_CELL_FRAG, { a_pos: 0 });
  if (!oceanCellProg) return false;
  asciiRuntime.oceanCellProg = oceanCellProg;
  asciiRuntime.oceanCellU = cacheUniforms(gl, oceanCellProg, [
    "u_grid",
    "u_res",
    "u_ptrUv",
    "u_timeSec",
    "u_dark",
    "u_ptrActive",
  ]);
  return true;
}

function ensureKoiAssets(gl: WebGL2RenderingContext): boolean {
  if (
    asciiRuntime.koiSrcProg &&
    asciiRuntime.koiMatrixProg &&
    asciiRuntime.koiBloomPreProg &&
    asciiRuntime.koiBloomDownProg &&
    asciiRuntime.koiBloomUpProg &&
    asciiRuntime.koiCompositeProg &&
    asciiRuntime.koiAtlasTex &&
    asciiRuntime.koiSpriteTex
  ) {
    return true;
  }
  const koiSrcProg = linkAsciiProgram(gl, ASCII_QUAD_VERT, KOI_SOURCE_FRAG, { a_pos: 0 });
  const koiMatrixProg = linkAsciiProgram(gl, ASCII_QUAD_VERT, KOI_MATRIX_FRAG, { a_pos: 0 });
  const koiBloomPreProg = linkAsciiProgram(gl, ASCII_QUAD_VERT, KOI_BLOOM_PRE_FRAG, { a_pos: 0 });
  const koiBloomDownProg = linkAsciiProgram(gl, ASCII_QUAD_VERT, KOI_BLOOM_DOWN_FRAG, { a_pos: 0 });
  const koiBloomUpProg = linkAsciiProgram(gl, ASCII_QUAD_VERT, KOI_BLOOM_UP_FRAG, { a_pos: 0 });
  const koiCompositeProg = linkAsciiProgram(gl, ASCII_QUAD_VERT, KOI_COMPOSITE_FRAG, { a_pos: 0 });
  if (
    !koiSrcProg ||
    !koiMatrixProg ||
    !koiBloomPreProg ||
    !koiBloomDownProg ||
    !koiBloomUpProg ||
    !koiCompositeProg
  ) {
    return false;
  }
  const koiAtlas = buildKoiHdGlyphAtlas();
  const koiSprite = createKoiSpriteCanvas();
  asciiRuntime.koiSrcProg = koiSrcProg;
  asciiRuntime.koiMatrixProg = koiMatrixProg;
  asciiRuntime.koiBloomPreProg = koiBloomPreProg;
  asciiRuntime.koiBloomDownProg = koiBloomDownProg;
  asciiRuntime.koiBloomUpProg = koiBloomUpProg;
  asciiRuntime.koiCompositeProg = koiCompositeProg;
  asciiRuntime.koiSrcU = cacheUniforms(gl, koiSrcProg, [
    "u_koiSprite",
    "u_res",
    "u_gridPx",
    "u_totalLen",
    "u_spine",
    "u_ripples",
    "u_rippleMeta",
    "u_timeSec",
  ]);
  asciiRuntime.koiMatrixU = cacheUniforms(gl, koiMatrixProg, [
    "u_srcTex",
    "u_koiAtlas",
    "u_res",
    "u_gridCells",
    "u_cellPx",
    "u_atlasCount",
    "u_dark",
  ]);
  asciiRuntime.koiBloomPreU = cacheUniforms(gl, koiBloomPreProg, ["u_tex", "u_texel"]);
  asciiRuntime.koiBloomDownU = cacheUniforms(gl, koiBloomDownProg, ["u_tex", "u_texel"]);
  asciiRuntime.koiBloomUpU = cacheUniforms(gl, koiBloomUpProg, [
    "u_lowTex",
    "u_highTex",
    "u_texel",
    "u_highMix",
  ]);
  asciiRuntime.koiCompositeU = cacheUniforms(gl, koiCompositeProg, [
    "u_asciiTex",
    "u_bloomTex",
    "u_res",
    "u_dark",
    "u_veil",
    "u_veilAlpha",
  ]);
  asciiRuntime.koiAtlasCount = koiAtlas.count;
  asciiRuntime.koiAtlasTex = uploadCanvasTex(gl, 1, koiAtlas.canvas, false);
  asciiRuntime.koiSpriteCanvas = koiSprite;
  asciiRuntime.koiSpriteTex = uploadCanvasTex(gl, 9, koiSprite, false);
  return true;
}

function deleteKoiFbos(gl: WebGL2RenderingContext): void {
  for (const t of [
    asciiRuntime.koiSrcRT,
    asciiRuntime.koiAsciiRT,
    asciiRuntime.koiB0RT,
    asciiRuntime.koiB1RT,
    asciiRuntime.koiB2RT,
    asciiRuntime.koiU1RT,
    asciiRuntime.koiU0RT,
  ]) {
    if (t) gl.deleteTexture(t);
  }
  for (const f of [
    asciiRuntime.koiSrcFbo,
    asciiRuntime.koiAsciiFbo,
    asciiRuntime.koiB0Fbo,
    asciiRuntime.koiB1Fbo,
    asciiRuntime.koiB2Fbo,
    asciiRuntime.koiU1Fbo,
    asciiRuntime.koiU0Fbo,
  ]) {
    if (f) gl.deleteFramebuffer(f);
  }
  asciiRuntime.koiSrcRT =
    asciiRuntime.koiAsciiRT =
    asciiRuntime.koiB0RT =
    asciiRuntime.koiB1RT =
    asciiRuntime.koiB2RT =
    asciiRuntime.koiU1RT =
    asciiRuntime.koiU0RT =
      null;
  asciiRuntime.koiSrcFbo =
    asciiRuntime.koiAsciiFbo =
    asciiRuntime.koiB0Fbo =
    asciiRuntime.koiB1Fbo =
    asciiRuntime.koiB2Fbo =
    asciiRuntime.koiU1Fbo =
    asciiRuntime.koiU0Fbo =
      null;
  asciiRuntime.koiCw = 0;
  asciiRuntime.koiCh = 0;
  asciiRuntime.koiSrcW = 0;
  asciiRuntime.koiSrcH = 0;
}

function deleteGrassOceanFbos(gl: WebGL2RenderingContext): void {
  for (const t of [
    asciiRuntime.colorRT,
    asciiRuntime.dirRT,
    asciiRuntime.cellRawColRT,
    asciiRuntime.cellRawFlowRT,
    asciiRuntime.cellSmoothColRT0,
    asciiRuntime.cellSmoothFlowRT0,
    asciiRuntime.cellSmoothColRT1,
    asciiRuntime.cellSmoothFlowRT1,
  ]) {
    if (t) gl.deleteTexture(t);
  }
  if (asciiRuntime.depthRB) gl.deleteRenderbuffer(asciiRuntime.depthRB);
  for (const f of [
    asciiRuntime.grassFbo,
    asciiRuntime.cellRawFbo,
    asciiRuntime.cellSmoothFbo0,
    asciiRuntime.cellSmoothFbo1,
  ]) {
    if (f) gl.deleteFramebuffer(f);
  }
  asciiRuntime.colorRT = null;
  asciiRuntime.dirRT = null;
  asciiRuntime.depthRB = null;
  asciiRuntime.grassFbo = null;
  asciiRuntime.cellRawFbo = null;
  asciiRuntime.cellRawColRT = null;
  asciiRuntime.cellRawFlowRT = null;
  asciiRuntime.cellSmoothFbo0 = null;
  asciiRuntime.cellSmoothColRT0 = null;
  asciiRuntime.cellSmoothFlowRT0 = null;
  asciiRuntime.cellSmoothFbo1 = null;
  asciiRuntime.cellSmoothColRT1 = null;
  asciiRuntime.cellSmoothFlowRT1 = null;
  asciiRuntime.rtCols = 0;
  asciiRuntime.rtRows = 0;
  asciiRuntime.smoothIdx = 0;
  asciiRuntime.smoothReset = true;
}

function disposeAsciiWebGL(canvas: HTMLCanvasElement): void {
  const gl = asciiRuntime.gl;
  if (gl) {
    deleteKoiFbos(gl);
    deleteGrassOceanFbos(gl);
    for (const tex of [
      asciiRuntime.atlasTex,
      asciiRuntime.koiAtlasTex,
      asciiRuntime.koiSpriteTex,
      asciiRuntime.grassImgTex,
      asciiRuntime.grassMapTex,
    ]) {
      if (tex) gl.deleteTexture(tex);
    }
    for (const buf of [
      asciiRuntime.quadBuf,
      asciiRuntime.stripBuf,
      asciiRuntime.rootBuf,
      asciiRuntime.paramBuf,
      asciiRuntime.depthBuf,
    ]) {
      if (buf) gl.deleteBuffer(buf);
    }
    for (const vao of [asciiRuntime.quadVao, asciiRuntime.strandVao]) {
      if (vao) gl.deleteVertexArray(vao);
    }
    for (const prog of [
      asciiRuntime.grassGroundProg,
      asciiRuntime.grassStrandProg,
      asciiRuntime.reduceProg,
      asciiRuntime.oceanCellProg,
      asciiRuntime.asciiSmoothProg,
      asciiRuntime.asciiDrawProg,
      asciiRuntime.koiSrcProg,
      asciiRuntime.koiMatrixProg,
      asciiRuntime.koiBloomPreProg,
      asciiRuntime.koiBloomDownProg,
      asciiRuntime.koiBloomUpProg,
      asciiRuntime.koiCompositeProg,
    ]) {
      if (prog) gl.deleteProgram(prog);
    }
  }
  releaseWebGLCanvas(canvas, gl);
  asciiRuntime.gl = null;
  asciiRuntime.quadBuf = null;
  asciiRuntime.quadVao = null;
  asciiRuntime.stripBuf = null;
  asciiRuntime.rootBuf = null;
  asciiRuntime.paramBuf = null;
  asciiRuntime.depthBuf = null;
  asciiRuntime.strandVao = null;
  asciiRuntime.strandCount = 0;
  asciiRuntime.grassGroundProg = null;
  asciiRuntime.grassStrandProg = null;
  asciiRuntime.reduceProg = null;
  asciiRuntime.oceanCellProg = null;
  asciiRuntime.asciiSmoothProg = null;
  asciiRuntime.asciiDrawProg = null;
  asciiRuntime.koiSrcProg = null;
  asciiRuntime.koiMatrixProg = null;
  asciiRuntime.koiBloomPreProg = null;
  asciiRuntime.koiBloomDownProg = null;
  asciiRuntime.koiBloomUpProg = null;
  asciiRuntime.koiCompositeProg = null;
  asciiRuntime.grassGroundU = {};
  asciiRuntime.grassStrandU = {};
  asciiRuntime.reduceU = {};
  asciiRuntime.oceanCellU = {};
  asciiRuntime.asciiSmoothU = {};
  asciiRuntime.asciiDrawU = {};
  asciiRuntime.koiSrcU = {};
  asciiRuntime.koiMatrixU = {};
  asciiRuntime.koiBloomPreU = {};
  asciiRuntime.koiBloomDownU = {};
  asciiRuntime.koiBloomUpU = {};
  asciiRuntime.koiCompositeU = {};
  asciiRuntime.atlasTex = null;
  asciiRuntime.atlasMeta = null;
  asciiRuntime.koiAtlasTex = null;
  asciiRuntime.koiSpriteTex = null;
  asciiRuntime.koiSpriteCanvas = null;
  asciiRuntime.koiSpriteImg = null;
  asciiRuntime.grassImgTex = null;
  asciiRuntime.grassMapTex = null;
  asciiRuntime.rtCols = 0;
  asciiRuntime.rtRows = 0;
  asciiRuntime.koiCw = 0;
  asciiRuntime.koiCh = 0;
  asciiRuntime.smoothIdx = 0;
  asciiRuntime.smoothReset = true;
  asciiRuntime.lastSmoothKey = "";
  asciiRuntime.lastTimeSec = null;
  asciiRuntime.lastFrameMs = 0;
  asciiRuntime.lastStaticKey = "";
  asciiRuntime.mode = "none";
  window.__asciiMode = undefined;
}

function ensureKoiFbos(
  gl: WebGL2RenderingContext,
  cw: number,
  ch: number,
  srcW: number,
  srcH: number,
): boolean {
  if (
    asciiRuntime.koiCw === cw &&
    asciiRuntime.koiCh === ch &&
    asciiRuntime.koiSrcW === srcW &&
    asciiRuntime.koiSrcH === srcH &&
    asciiRuntime.koiU0Fbo
  ) {
    return true;
  }

  deleteKoiFbos(gl);

  const makeRT = (w: number, h: number) => {
    const tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    const fbo = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
    gl.drawBuffers([gl.COLOR_ATTACHMENT0]);
    if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) return null;
    return { tex, fbo };
  };

  const w0 = Math.max(1, Math.ceil(cw / 2));
  const h0 = Math.max(1, Math.ceil(ch / 2));
  const w1 = Math.max(1, Math.ceil(w0 / 2));
  const h1 = Math.max(1, Math.ceil(h0 / 2));
  const w2 = Math.max(1, Math.ceil(w1 / 2));
  const h2 = Math.max(1, Math.ceil(h1 / 2));

  const src = makeRT(srcW, srcH);
  const ascii = makeRT(cw, ch);
  const b0 = makeRT(w0, h0);
  const b1 = makeRT(w1, h1);
  const b2 = makeRT(w2, h2);
  const u1 = makeRT(w1, h1);
  const u0 = makeRT(w0, h0);
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  gl.bindTexture(gl.TEXTURE_2D, null);
  if (!src || !ascii || !b0 || !b1 || !b2 || !u1 || !u0) return false;

  asciiRuntime.koiSrcRT = src.tex;
  asciiRuntime.koiSrcFbo = src.fbo;
  asciiRuntime.koiAsciiRT = ascii.tex;
  asciiRuntime.koiAsciiFbo = ascii.fbo;
  asciiRuntime.koiB0RT = b0.tex;
  asciiRuntime.koiB0Fbo = b0.fbo;
  asciiRuntime.koiB1RT = b1.tex;
  asciiRuntime.koiB1Fbo = b1.fbo;
  asciiRuntime.koiB2RT = b2.tex;
  asciiRuntime.koiB2Fbo = b2.fbo;
  asciiRuntime.koiU1RT = u1.tex;
  asciiRuntime.koiU1Fbo = u1.fbo;
  asciiRuntime.koiU0RT = u0.tex;
  asciiRuntime.koiU0Fbo = u0.fbo;
  asciiRuntime.koiCw = cw;
  asciiRuntime.koiCh = ch;
  asciiRuntime.koiSrcW = srcW;
  asciiRuntime.koiSrcH = srcH;
  return true;
}

function ensureAsciiFbos(gl: WebGL2RenderingContext, cols: number, rows: number): boolean {
  if (
    asciiRuntime.rtCols === cols &&
    asciiRuntime.rtRows === rows &&
    asciiRuntime.grassFbo &&
    asciiRuntime.cellRawFbo &&
    asciiRuntime.cellSmoothFbo0 &&
    asciiRuntime.cellSmoothFbo1
  ) {
    return true;
  }
  const makeTex = (w: number, h: number) => {
    const t = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, t);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    return t;
  };
  deleteGrassOceanFbos(gl);

  const gw = cols * 3;
  const gh = rows * 3;
  const colorRT = makeTex(gw, gh);
  const dirRT = makeTex(gw, gh);
  const depthRB = gl.createRenderbuffer();
  gl.bindRenderbuffer(gl.RENDERBUFFER, depthRB);
  gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT16, gw, gh);

  const grassFbo = gl.createFramebuffer();
  gl.bindFramebuffer(gl.FRAMEBUFFER, grassFbo);
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, colorRT, 0);
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT1, gl.TEXTURE_2D, dirRT, 0);
  gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, depthRB);
  gl.drawBuffers([gl.COLOR_ATTACHMENT0, gl.COLOR_ATTACHMENT1]);
  if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) {
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    return false;
  }

  const makeMrtPair = () => {
    const colRT = makeTex(cols, rows);
    const flowRT = makeTex(cols, rows);
    const fbo = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, colRT, 0);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT1, gl.TEXTURE_2D, flowRT, 0);
    gl.drawBuffers([gl.COLOR_ATTACHMENT0, gl.COLOR_ATTACHMENT1]);
    if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) {
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      return null;
    }
    return { fbo, colRT, flowRT };
  };

  const raw = makeMrtPair();
  const s0 = makeMrtPair();
  const s1 = makeMrtPair();
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  gl.bindTexture(gl.TEXTURE_2D, null);
  if (!raw || !s0 || !s1) return false;

  asciiRuntime.colorRT = colorRT;
  asciiRuntime.dirRT = dirRT;
  asciiRuntime.depthRB = depthRB;
  asciiRuntime.grassFbo = grassFbo;
  asciiRuntime.cellRawFbo = raw.fbo;
  asciiRuntime.cellRawColRT = raw.colRT;
  asciiRuntime.cellRawFlowRT = raw.flowRT;
  asciiRuntime.cellSmoothFbo0 = s0.fbo;
  asciiRuntime.cellSmoothColRT0 = s0.colRT;
  asciiRuntime.cellSmoothFlowRT0 = s0.flowRT;
  asciiRuntime.cellSmoothFbo1 = s1.fbo;
  asciiRuntime.cellSmoothColRT1 = s1.colRT;
  asciiRuntime.cellSmoothFlowRT1 = s1.flowRT;
  asciiRuntime.smoothIdx = 0;
  asciiRuntime.smoothReset = true;
  asciiRuntime.rtCols = cols;
  asciiRuntime.rtRows = rows;
  return true;
}

function getAsciiVeilParams() {
  const s = getState();
  const dark = s.preferences.theme === "dark";
  const vt = s.preferences.visual_theme;
  const intenFactor = Math.max(0, Math.min(1, s.preferences.bg_motion / 0.4));
  let veilAlpha = Math.max(0, Math.min(0.64, asciiRuntime.calmCur * (0.58 - 0.24 * intenFactor)));
  let veilRgb: [number, number, number] = [0.96, 0.98, 0.94];
  if (vt === "ascii-grass") {
    veilRgb = dark ? [0.032, 0.058, 0.04] : [0.92, 0.95, 0.88];
    const baseHomeVeil = dark ? 0.1 + (1.0 - intenFactor) * 0.22 : (1.0 - intenFactor) * 0.16;
    const subViewVeil =
      asciiRuntime.calmCur * (dark ? 0.64 - 0.18 * intenFactor : 0.5 - 0.16 * intenFactor);
    veilAlpha = Math.max(baseHomeVeil, Math.min(0.7, subViewVeil));
  } else if (vt === "ascii-ocean") {
    veilRgb = dark ? [0.024, 0.058, 0.094] : [0.91, 0.955, 0.975];
    const baseHomeVeil = dark ? 0.12 + (1.0 - intenFactor) * 0.24 : (1.0 - intenFactor) * 0.18;
    const subViewVeil =
      asciiRuntime.calmCur * (dark ? 0.66 - 0.18 * intenFactor : 0.52 - 0.16 * intenFactor);
    veilAlpha = Math.max(baseHomeVeil, Math.min(0.72, subViewVeil));
  } else if (vt === "ascii-koi") {
    veilRgb = dark ? [0.025, 0.028, 0.04] : [0.965, 0.949, 0.918];
  }
  return { veilRgb, veilAlpha };
}

export function renderAsciiCanvas(
  canvas: HTMLCanvasElement,
  visualTheme: string,
  polarity: "light" | "dark",
  ts: number,
  isPreview = false,
): void {
  if (GRADIENT_THEME_KEYS.includes(visualTheme)) {
    drawGradientTheme2D(canvas, visualTheme, polarity, ts, true);
    return;
  }
  if (visualTheme === "custom") {
    const s = getState();
    const cfg =
      s.view === "studio" && s.fieldMode === "settings"
        ? s.draftAppearance.custom_theme
        : s.preferences.custom_theme;
    drawCustomSceneToCtx(canvas, cfg, polarity, ts, isPreview);
    return;
  }
  if (visualTheme === "meadow") {
    drawFlowingMeadow2D(canvas, polarity, ts, 0.0, true);
    return;
  }

  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = canvas.clientWidth || window.innerWidth;
  const h = canvas.clientHeight || window.innerHeight;
  if (w <= 0 || h <= 0) return;
  if (canvas.width !== Math.floor(w * dpr) || canvas.height !== Math.floor(h * dpr)) {
    canvas.width = Math.floor(w * dpr);
    canvas.height = Math.floor(h * dpr);
  }
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const dark = polarity === "dark";
  const t = ts * 0.001;
  ctx.save();
  ctx.scale(dpr, dpr);

  if (visualTheme === "ascii-koi") {
    ctx.fillStyle = dark ? "#030406" : "#f6f2ea";
    ctx.fillRect(0, 0, w, h);
    const small = h < 360;
    const cell = small ? 10 : Math.max(10, Math.min(12, Math.round(Math.min(w, h) * 0.03)));
    const cols = Math.ceil(w / cell);
    const rows = Math.ceil(h / cell);
    ctx.strokeStyle = dark ? "rgba(255,255,255,0.032)" : "rgba(150,130,110,0.16)";
    ctx.lineWidth = 1;
    for (let c = 0; c <= cols; c++) {
      ctx.beginPath();
      ctx.moveTo(c * cell, 0);
      ctx.lineTo(c * cell, h);
      ctx.stroke();
    }
    for (let r = 0; r <= rows; r++) {
      ctx.beginPath();
      ctx.moveTo(0, r * cell);
      ctx.lineTo(w, r * cell);
      ctx.stroke();
    }

    const glyphs = KOI_GLYPH_CHARS;
    ctx.font = `500 ${Math.max(6, cell - 3)}px "JetBrains Mono Variable", "JetBrains Mono", monospace`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    if (!asciiRuntime.koiSpriteImg) {
      const spCv = asciiRuntime.koiSpriteCanvas || createKoiSpriteCanvas();
      asciiRuntime.koiSpriteCanvas = spCv;
      const spCtx = spCv.getContext("2d");
      if (spCtx) asciiRuntime.koiSpriteImg = spCtx.getImageData(0, 0, spCv.width, spCv.height);
    }
    const spImg = asciiRuntime.koiSpriteImg;
    const ph = t * 0.42;
    const lenPx = small ? Math.min(w * 0.54, 185) : Math.min(w, h) * 0.56;
    const spine = Array.from({ length: 16 }, (_, i) => {
      const s = i / 15;
      if (small) {
        const hx = w * (0.56 + 0.22 * Math.sin(ph));
        const dirX = Math.cos(ph) >= 0 ? 1 : -1;
        const sx = hx - dirX * s * lenPx;
        const sy = 38 + Math.sin(t * 2.4 - s * 4.0) * cell * 0.52 * Math.pow(s, 1.85);
        return { x: sx, y: sy };
      }
      const p = ph - s * 0.95;
      return {
        x: w * (0.5 + 0.36 * Math.cos(p + 0.4)),
        y:
          h * (0.52 + 0.24 * Math.sin(p * 1.5 - 1.2)) +
          Math.sin(t * 2.2 - s * 4.0) * cell * 0.8 * Math.pow(s, 1.85),
      };
    });
    const segDist = (px: number, py: number, ax: number, ay: number, bx: number, by: number) => {
      const abx = bx - ax;
      const aby = by - ay;
      const len2 = Math.max(1e-5, abx * abx + aby * aby);
      const u = Math.max(0, Math.min(1, ((px - ax) * abx + (py - ay) * aby) / len2));
      const len = Math.sqrt(len2);
      const nx = -aby / len;
      const ny = abx / len;
      const dx = px - (ax + abx * u);
      const dy = py - (ay + aby * u);
      return [Math.hypot(dx, dy), u, dx * nx + dy * ny] as const;
    };

    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        const px = (c + 0.5) * cell;
        const py = (r + 0.5) * cell;
        let minD = 9999;
        let bestS = 0;
        let signedU = 0;
        for (let i = 0; i < 15; i++) {
          const [d, u, su] = segDist(px, py, spine[i].x, spine[i].y, spine[i + 1].x, spine[i + 1].y);
          if (d < minD) {
            minD = d;
            bestS = (i + u) / 15;
            signedU = su;
          }
        }
        const uFrac = signedU / Math.max(lenPx, 1);
        if (!spImg || bestS < 0 || bestS > 1 || Math.abs(uFrac) > 0.152) continue;
        const sx = Math.max(0, Math.min(spImg.width - 1, Math.round(16 + bestS * 480)));
        const sy = Math.max(
          0,
          Math.min(spImg.height - 1, Math.round(spImg.height * (0.5 + (uFrac / 0.15) * 0.45))),
        );
        const idx = (sy * spImg.width + sx) * 4;
        const rC = spImg.data[idx] / 255;
        const gC = spImg.data[idx + 1] / 255;
        const bC = spImg.data[idx + 2] / 255;
        const aC = spImg.data[idx + 3] / 255;
        const lit = Math.max(rC, gC, bC) * aC;
        if (lit < 0.08) continue;
        const minC = Math.min(rC, gC, bC);
        const isWhite = minC > 0.58;
        const tileX = c * cell + 0.75;
        const tileY = r * cell + 0.75;
        const tileS = cell - 1.5;
        ctx.save();
        ctx.shadowBlur = dark ? 8 : 3;
        ctx.shadowColor = isWhite ? "rgba(225,240,255,0.65)" : "rgba(255,105,24,0.75)";
        ctx.fillStyle = isWhite
          ? dark
            ? `rgba(232,244,255,${(lit * 0.82).toFixed(2)})`
            : `rgba(255,248,236,${(lit * 0.86).toFixed(2)})`
          : lit > 0.62
            ? `rgba(255,148,38,${(lit * 0.86).toFixed(2)})`
            : `rgba(232,48,10,${(lit * 0.76).toFixed(2)})`;
        ctx.beginPath();
        if (ctx.roundRect) ctx.roundRect(tileX, tileY, tileS, tileS, 2);
        else ctx.rect(tileX, tileY, tileS, tileS);
        ctx.fill();
        ctx.restore();

        if (dark) {
          ctx.fillStyle =
            lit < 0.48
              ? "rgba(255,148,72,0.92)"
              : isWhite
                ? "rgba(115,132,158,0.92)"
                : "rgba(88,42,16,0.92)";
        } else {
          ctx.fillStyle = isWhite ? "#c74d1a" : lit > 0.5 ? "#7a1604" : "#b83412";
        }
        const gCh = glyphs[Math.min(glyphs.length - 1, Math.max(1, Math.floor(lit * (glyphs.length - 1))))];
        ctx.fillText(gCh, px, py);
      }
    }
    ctx.restore();
    return;
  }

  const isOcean = visualTheme === "ascii-ocean";
  ctx.fillStyle = isOcean ? (dark ? "#091826" : "#15526d") : dark ? "#0e1810" : "#3d6a24";
  ctx.fillRect(0, 0, w, h);
  const cw = 11;
  const ch = 15;
  const cols = Math.ceil(w / cw);
  const rows = Math.ceil(h / ch);
  ctx.font = '600 10px "JetBrains Mono Variable", "JetBrains Mono", monospace';
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      const u = c / cols;
      const v = r / rows;
      const wv = isOcean
        ? 0.5 + 0.28 * Math.sin(u * 8.0 + v * 4.5 - t * 0.34) + 0.18 * Math.cos(u * 11.0 - v * 6.0 + t * 0.26)
        : 0.5 + 0.26 * Math.sin((u + v) * 7.0 - t * 0.28) + 0.2 * Math.cos((u - v * 1.4) * 5.0 + t * 0.22);
      const dirCh = isOcean
        ? wv > 0.72
          ? "*"
          : wv > 0.52
            ? "~"
            : wv > 0.34
              ? "-"
              : ":"
        : wv > 0.66
          ? "/"
          : wv > 0.42
            ? "|"
            : wv > 0.24
              ? "\\"
              : ".";
      if (isOcean) {
        ctx.fillStyle =
          wv > 0.76
            ? dark
              ? "#8ec4d8"
              : "#d8eff6"
            : dark
              ? `rgba(68,142,176,${(0.38 + wv * 0.36).toFixed(2)})`
              : `rgba(118,194,216,${(0.38 + wv * 0.38).toFixed(2)})`;
      } else {
        ctx.fillStyle =
          wv > 0.68
            ? dark
              ? "#9eca86"
              : "#c7df8d"
            : dark
              ? `rgba(98,158,72,${(0.38 + wv * 0.38).toFixed(2)})`
              : `rgba(140,186,68,${(0.4 + wv * 0.38).toFixed(2)})`;
      }
      ctx.fillText(dirCh, (c + 0.5) * cw, (r + 0.5) * ch);
    }
  }
  ctx.restore();
}

function tickGlobalAscii(ts: number): void {
  const s = getState();
  const vt = s.preferences.visual_theme;
  if (!ASCII_THEME_KEYS.includes(vt) || !isWindowVisible()) {
    asciiRuntime.rafId = null;
    return;
  }
  const canvas = document.getElementById("living-ascii-canvas") as HTMLCanvasElement | null;
  if (!canvas) {
    asciiRuntime.rafId = null;
    return;
  }

  const isHome = s.view === "studio" && s.fieldMode === "home" && !s.search.trim();
  const isField = s.view === "studio" && !isHome;
  const targetCalm = s.view === "reading" ? 0.68 : isField ? 0.56 : 0.0;
  const continuous = canAnimateBackground(s.preferences.bg_motion, s.view);
  const settling =
    s.view === "reading" &&
    isWindowFocused() &&
    !isReducedMotion() &&
    Math.abs(asciiRuntime.calmCur - targetCalm) > 0.015;

  if (continuous || settling) {
    const kind =
      vt === "ascii-koi" ? "ascii-koi" : vt === "ascii-ocean" ? "ascii-ocean" : "ascii-grass";
    const intervalMs = getBgFrameIntervalMs(kind, {
      isHome,
      pointerActive: asciiRuntime.ptrNorm.active > 0.15,
    });
    if (asciiRuntime.lastFrameMs > 0 && ts - asciiRuntime.lastFrameMs < intervalMs) {
      asciiRuntime.rafId = requestAnimationFrame(tickGlobalAscii);
      return;
    }
    asciiRuntime.lastFrameMs = ts;
  }

  const viewW = Math.max(1, canvas.clientWidth || window.innerWidth);
  const viewH = Math.max(1, canvas.clientHeight || window.innerHeight);
  const dpr =
    vt === "ascii-koi"
      ? Math.min(window.devicePixelRatio || 1, 1.5)
      : Math.min(window.devicePixelRatio || 1, 1.25);
  const cw = Math.max(1, Math.floor(viewW * dpr));
  const ch = Math.max(1, Math.floor(viewH * dpr));
  const aspect = viewW / viewH;

  const nowSec = ts * 0.001;
  const fdt =
    asciiRuntime.lastTimeSec === null
      ? 0.016
      : Math.min(0.06, Math.max(0.0, nowSec - asciiRuntime.lastTimeSec));
  asciiRuntime.lastTimeSec = nowSec;
  if (continuous || settling) {
    asciiRuntime.clockSec += fdt;
    const uiLerp = 1 - Math.exp(-Math.max(fdt, 0.016) / 0.12);
    asciiRuntime.calmCur += (targetCalm - asciiRuntime.calmCur) * uiLerp;
    if (Math.abs(asciiRuntime.calmCur - targetCalm) < 0.01) asciiRuntime.calmCur = targetCalm;
    asciiRuntime.ptrNorm.active *= Math.exp(-fdt / 0.55);
  } else {
    asciiRuntime.calmCur = targetCalm;
  }
  const ptrUv = { x: asciiRuntime.ptrNorm.x, y: 1.0 - asciiRuntime.ptrNorm.y };

  let koiTotalLen = 0.52;
  if (vt === "ascii-koi") {
    const cellPx = Math.round(11 * dpr);
    const targetKoiPx = Math.max(38 * cellPx, Math.min(44 * cellPx, ch * 0.56));
    koiTotalLen = Math.min(targetKoiPx / Math.max(ch, 1), aspect * 0.54);
    if (continuous || settling || !asciiRuntime.koi.initialized) {
      stepKoiState(fdt, aspect, asciiRuntime.calmCur, koiTotalLen);
    }
  }

  const polarity = s.preferences.theme === "dark" ? "dark" : "light";
  const staticKey = `${vt}:${polarity}:${s.view}:${s.fieldMode}:${s.preferences.bg_motion}:${cw}x${ch}`;

  if (initAsciiWebGL(canvas) && asciiRuntime.gl) {
    const gl = asciiRuntime.gl;
    if (canvas.width !== cw || canvas.height !== ch) {
      canvas.width = cw;
      canvas.height = ch;
    }
    const darkF = polarity === "dark" ? 1.0 : 0.0;
    const { veilRgb, veilAlpha } = getAsciiVeilParams();

    if (vt === "ascii-koi") {
      if (asciiRuntime.grassFbo || asciiRuntime.cellRawFbo) deleteGrassOceanFbos(gl);
      if (!ensureKoiAssets(gl)) {
        asciiRuntime.mode = "canvas2d";
        window.__asciiMode = "canvas2d";
        renderAsciiCanvas(canvas, vt, polarity, ts, false);
        asciiRuntime.lastStaticKey = staticKey;
        asciiRuntime.rafId = continuous || settling ? requestAnimationFrame(tickGlobalAscii) : null;
        return;
      }
      const cellPx = Math.round(11 * dpr);
      const cols = Math.max(1, Math.ceil(cw / cellPx));
      const rows = Math.max(1, Math.ceil(ch / cellPx));
      const srcW = cols * 2;
      const srcH = rows * 2;
      if (!ensureKoiFbos(gl, cw, ch, srcW, srcH)) {
        asciiRuntime.mode = "canvas2d";
        window.__asciiMode = "canvas2d";
        renderAsciiCanvas(canvas, vt, polarity, ts, false);
        asciiRuntime.lastStaticKey = staticKey;
        asciiRuntime.rafId = continuous || settling ? requestAnimationFrame(tickGlobalAscii) : null;
        return;
      }

      gl.disable(gl.DEPTH_TEST);
      gl.disable(gl.BLEND);
      gl.bindVertexArray(asciiRuntime.quadVao);

      gl.bindFramebuffer(gl.FRAMEBUFFER, asciiRuntime.koiSrcFbo);
      gl.viewport(0, 0, srcW, srcH);
      const spU = asciiRuntime.koiSrcU;
      gl.useProgram(asciiRuntime.koiSrcProg!);
      gl.activeTexture(gl.TEXTURE9);
      gl.bindTexture(gl.TEXTURE_2D, asciiRuntime.koiSpriteTex);
      gl.uniform1i(spU.u_koiSprite, 9);
      gl.uniform2f(spU.u_res, cw, ch);
      gl.uniform2f(spU.u_gridPx, cols * cellPx, rows * cellPx);
      gl.uniform1f(spU.u_totalLen, koiTotalLen);
      gl.uniform2fv(spU.u_spine, asciiRuntime.koi.spine);
      const rp = new Float32Array(8);
      const rm = new Float32Array(16);
      for (let i = 0; i < 4; i++) {
        const r = asciiRuntime.koi.ripples[i];
        rp[i * 2] = r.x;
        rp[i * 2 + 1] = r.y;
        rm[i * 4] = r.r;
        rm[i * 4 + 2] = r.a;
      }
      gl.uniform2fv(spU.u_ripples, rp);
      gl.uniform4fv(spU.u_rippleMeta, rm);
      gl.uniform1f(spU.u_timeSec, asciiRuntime.clockSec);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);

      gl.bindFramebuffer(gl.FRAMEBUFFER, asciiRuntime.koiAsciiFbo);
      gl.viewport(0, 0, cw, ch);
      const mpU = asciiRuntime.koiMatrixU;
      gl.useProgram(asciiRuntime.koiMatrixProg!);
      gl.activeTexture(gl.TEXTURE7);
      gl.bindTexture(gl.TEXTURE_2D, asciiRuntime.koiSrcRT);
      gl.uniform1i(mpU.u_srcTex, 7);
      gl.activeTexture(gl.TEXTURE1);
      gl.bindTexture(gl.TEXTURE_2D, asciiRuntime.koiAtlasTex);
      gl.uniform1i(mpU.u_koiAtlas, 1);
      gl.uniform2f(mpU.u_res, cw, ch);
      gl.uniform2f(mpU.u_gridCells, cols, rows);
      gl.uniform1f(mpU.u_cellPx, cellPx);
      gl.uniform1f(mpU.u_atlasCount, asciiRuntime.koiAtlasCount);
      gl.uniform1f(mpU.u_dark, darkF);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);

      const w0 = Math.max(1, Math.ceil(cw / 2));
      const h0 = Math.max(1, Math.ceil(ch / 2));
      const w1 = Math.max(1, Math.ceil(w0 / 2));
      const h1 = Math.max(1, Math.ceil(h0 / 2));
      const w2 = Math.max(1, Math.ceil(w1 / 2));
      const h2 = Math.max(1, Math.ceil(h1 / 2));

      gl.bindFramebuffer(gl.FRAMEBUFFER, asciiRuntime.koiB0Fbo);
      gl.viewport(0, 0, w0, h0);
      const bpU = asciiRuntime.koiBloomPreU;
      gl.useProgram(asciiRuntime.koiBloomPreProg!);
      gl.activeTexture(gl.TEXTURE7);
      gl.bindTexture(gl.TEXTURE_2D, asciiRuntime.koiAsciiRT);
      gl.uniform1i(bpU.u_tex, 7);
      gl.uniform2f(bpU.u_texel, 1.0 / cw, 1.0 / ch);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);

      const dpBloomU = asciiRuntime.koiBloomDownU;
      gl.useProgram(asciiRuntime.koiBloomDownProg!);
      gl.bindFramebuffer(gl.FRAMEBUFFER, asciiRuntime.koiB1Fbo);
      gl.viewport(0, 0, w1, h1);
      gl.activeTexture(gl.TEXTURE7);
      gl.bindTexture(gl.TEXTURE_2D, asciiRuntime.koiB0RT);
      gl.uniform1i(dpBloomU.u_tex, 7);
      gl.uniform2f(dpBloomU.u_texel, 1.0 / w0, 1.0 / h0);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);

      gl.bindFramebuffer(gl.FRAMEBUFFER, asciiRuntime.koiB2Fbo);
      gl.viewport(0, 0, w2, h2);
      gl.activeTexture(gl.TEXTURE7);
      gl.bindTexture(gl.TEXTURE_2D, asciiRuntime.koiB1RT);
      gl.uniform1i(dpBloomU.u_tex, 7);
      gl.uniform2f(dpBloomU.u_texel, 1.0 / w1, 1.0 / h1);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);

      const upBloomU = asciiRuntime.koiBloomUpU;
      gl.useProgram(asciiRuntime.koiBloomUpProg!);
      gl.bindFramebuffer(gl.FRAMEBUFFER, asciiRuntime.koiU1Fbo);
      gl.viewport(0, 0, w1, h1);
      gl.activeTexture(gl.TEXTURE7);
      gl.bindTexture(gl.TEXTURE_2D, asciiRuntime.koiB2RT);
      gl.uniform1i(upBloomU.u_lowTex, 7);
      gl.activeTexture(gl.TEXTURE8);
      gl.bindTexture(gl.TEXTURE_2D, asciiRuntime.koiB1RT);
      gl.uniform1i(upBloomU.u_highTex, 8);
      gl.uniform2f(upBloomU.u_texel, 1.0 / w2, 1.0 / h2);
      gl.uniform1f(upBloomU.u_highMix, 0.52);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);

      gl.bindFramebuffer(gl.FRAMEBUFFER, asciiRuntime.koiU0Fbo);
      gl.viewport(0, 0, w0, h0);
      gl.activeTexture(gl.TEXTURE7);
      gl.bindTexture(gl.TEXTURE_2D, asciiRuntime.koiU1RT);
      gl.uniform1i(upBloomU.u_lowTex, 7);
      gl.activeTexture(gl.TEXTURE8);
      gl.bindTexture(gl.TEXTURE_2D, asciiRuntime.koiB0RT);
      gl.uniform1i(upBloomU.u_highTex, 8);
      gl.uniform2f(upBloomU.u_texel, 1.0 / w1, 1.0 / h1);
      gl.uniform1f(upBloomU.u_highMix, 0.42);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);

      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.viewport(0, 0, cw, ch);
      const cpU = asciiRuntime.koiCompositeU;
      gl.useProgram(asciiRuntime.koiCompositeProg!);
      gl.activeTexture(gl.TEXTURE7);
      gl.bindTexture(gl.TEXTURE_2D, asciiRuntime.koiAsciiRT);
      gl.uniform1i(cpU.u_asciiTex, 7);
      gl.activeTexture(gl.TEXTURE8);
      gl.bindTexture(gl.TEXTURE_2D, asciiRuntime.koiU0RT);
      gl.uniform1i(cpU.u_bloomTex, 8);
      gl.uniform2f(cpU.u_res, cw, ch);
      gl.uniform1f(cpU.u_dark, darkF);
      gl.uniform3fv(cpU.u_veil, veilRgb);
      gl.uniform1f(cpU.u_veilAlpha, veilAlpha);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      gl.bindVertexArray(null);
    } else {
      if (asciiRuntime.koiSrcFbo) deleteKoiFbos(gl);
      const subOk = vt === "ascii-grass" ? ensureGrassAssets(gl) : ensureOceanAssets(gl);
      if (!subOk || !asciiRuntime.atlasMeta) {
        asciiRuntime.mode = "canvas2d";
        window.__asciiMode = "canvas2d";
        renderAsciiCanvas(canvas, vt, polarity, ts, false);
        asciiRuntime.lastStaticKey = staticKey;
        asciiRuntime.rafId = continuous || settling ? requestAnimationFrame(tickGlobalAscii) : null;
        return;
      }

      const pxScale = Math.max(2, Math.round(dpr * 1.5));
      const cellPxW = ASCII_CELL_W * pxScale;
      const cellPxH = ASCII_CELL_H * pxScale;
      const cols = Math.max(1, Math.ceil(cw / cellPxW));
      const rows = Math.max(1, Math.ceil(ch / cellPxH));

      if (!ensureAsciiFbos(gl, cols, rows)) {
        asciiRuntime.mode = "canvas2d";
        window.__asciiMode = "canvas2d";
        renderAsciiCanvas(canvas, vt, polarity, ts, false);
        asciiRuntime.lastStaticKey = staticKey;
        asciiRuntime.rafId = continuous || settling ? requestAnimationFrame(tickGlobalAscii) : null;
        return;
      }

      if (vt === "ascii-grass") {
        const gw = cols * 3;
        const gh = rows * 3;
        gl.bindFramebuffer(gl.FRAMEBUFFER, asciiRuntime.grassFbo);
        gl.viewport(0, 0, gw, gh);
        gl.depthMask(true);
        gl.clearColor(0, 0, 0, 1);
        gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
        const tLoop = (asciiRuntime.clockSec * (1.0 - asciiRuntime.calmCur * 0.45)) / 42.0;
        const wAng =
          0.78 +
          0.65 * Math.sin(asciiRuntime.clockSec * 0.14) +
          0.32 * Math.cos(asciiRuntime.clockSec * 0.062 + 1.1);
        const bindCommon = (prog: WebGLProgram, U: UniformMap) => {
          gl.useProgram(prog);
          gl.activeTexture(gl.TEXTURE2);
          gl.bindTexture(gl.TEXTURE_2D, asciiRuntime.grassImgTex);
          gl.uniform1i(U.u_img, 2);
          gl.activeTexture(gl.TEXTURE3);
          gl.bindTexture(gl.TEXTURE_2D, asciiRuntime.grassMapTex);
          gl.uniform1i(U.u_map, 3);
          gl.uniform2f(U.u_res, gw, gh);
          gl.uniform2f(U.u_wind, Math.cos(wAng), Math.sin(wAng));
          gl.uniform3f(U.u_sheen, 0.16, 0.22, 0.11);
          gl.uniform1f(U.u_t, tLoop);
          gl.uniform1f(U.u_light, 2.27);
          gl.uniform1f(U.u_amp, 0.92 * (1.0 - asciiRuntime.calmCur * 0.45));
          gl.uniform1f(U.u_dark, darkF);
          gl.uniform2f(U.u_ptrUv, ptrUv.x, ptrUv.y);
          gl.uniform1f(U.u_ptrActive, asciiRuntime.ptrNorm.active);
          gl.uniform1f(U.u_aspect, cw / Math.max(ch, 1));
        };
        gl.disable(gl.DEPTH_TEST);
        gl.depthMask(false);
        bindCommon(asciiRuntime.grassGroundProg!, asciiRuntime.grassGroundU);
        gl.bindVertexArray(asciiRuntime.quadVao);
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);

        gl.enable(gl.DEPTH_TEST);
        gl.depthMask(true);
        bindCommon(asciiRuntime.grassStrandProg!, asciiRuntime.grassStrandU);
        gl.bindVertexArray(asciiRuntime.strandVao);
        gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 14, asciiRuntime.strandCount);
        gl.disable(gl.DEPTH_TEST);
        gl.depthMask(false);

        gl.bindFramebuffer(gl.FRAMEBUFFER, asciiRuntime.cellRawFbo);
        gl.viewport(0, 0, cols, rows);
        const rpU = asciiRuntime.reduceU;
        gl.useProgram(asciiRuntime.reduceProg!);
        gl.activeTexture(gl.TEXTURE4);
        gl.bindTexture(gl.TEXTURE_2D, asciiRuntime.colorRT);
        gl.uniform1i(rpU.u_colTex, 4);
        gl.activeTexture(gl.TEXTURE5);
        gl.bindTexture(gl.TEXTURE_2D, asciiRuntime.dirRT);
        gl.uniform1i(rpU.u_dirTex, 5);
        gl.bindVertexArray(asciiRuntime.quadVao);
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      } else {
        gl.disable(gl.DEPTH_TEST);
        gl.bindFramebuffer(gl.FRAMEBUFFER, asciiRuntime.cellRawFbo);
        gl.viewport(0, 0, cols, rows);
        const oU = asciiRuntime.oceanCellU;
        gl.useProgram(asciiRuntime.oceanCellProg!);
        gl.uniform2f(oU.u_grid, cols, rows);
        gl.uniform2f(oU.u_res, cw, ch);
        gl.uniform2f(oU.u_ptrUv, ptrUv.x, ptrUv.y);
        gl.uniform1f(
          oU.u_timeSec,
          asciiRuntime.clockSec * 0.85 * (1.0 - asciiRuntime.calmCur * 0.45),
        );
        gl.uniform1f(oU.u_dark, darkF);
        gl.uniform1f(oU.u_ptrActive, asciiRuntime.ptrNorm.active);
        gl.bindVertexArray(asciiRuntime.quadVao);
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      }

      const smoothKey = `${vt}:${polarity}`;
      if (asciiRuntime.lastSmoothKey !== smoothKey) {
        asciiRuntime.smoothReset = true;
        asciiRuntime.lastSmoothKey = smoothKey;
      }
      const prevIdx = asciiRuntime.smoothIdx;
      const dstIdx = 1 - prevIdx;
      const dstFbo = dstIdx === 0 ? asciiRuntime.cellSmoothFbo0 : asciiRuntime.cellSmoothFbo1;
      const prevColRT =
        prevIdx === 0 ? asciiRuntime.cellSmoothColRT0 : asciiRuntime.cellSmoothColRT1;
      const prevFlowRT =
        prevIdx === 0 ? asciiRuntime.cellSmoothFlowRT0 : asciiRuntime.cellSmoothFlowRT1;
      const dstColRT = dstIdx === 0 ? asciiRuntime.cellSmoothColRT0 : asciiRuntime.cellSmoothColRT1;
      const dstFlowRT =
        dstIdx === 0 ? asciiRuntime.cellSmoothFlowRT0 : asciiRuntime.cellSmoothFlowRT1;
      const alpha = asciiRuntime.smoothReset
        ? 1.0
        : Math.max(0.06, Math.min(0.45, 1.0 - Math.exp(-fdt * 6.0)));

      gl.disable(gl.DEPTH_TEST);
      gl.bindFramebuffer(gl.FRAMEBUFFER, dstFbo);
      gl.viewport(0, 0, cols, rows);
      const smU = asciiRuntime.asciiSmoothU;
      gl.useProgram(asciiRuntime.asciiSmoothProg!);
      gl.activeTexture(gl.TEXTURE4);
      gl.bindTexture(gl.TEXTURE_2D, asciiRuntime.cellRawColRT);
      gl.uniform1i(smU.u_rawCol, 4);
      gl.activeTexture(gl.TEXTURE5);
      gl.bindTexture(gl.TEXTURE_2D, asciiRuntime.cellRawFlowRT);
      gl.uniform1i(smU.u_rawFlow, 5);
      gl.activeTexture(gl.TEXTURE8);
      gl.bindTexture(gl.TEXTURE_2D, prevColRT);
      gl.uniform1i(smU.u_prevCol, 8);
      gl.activeTexture(gl.TEXTURE9);
      gl.bindTexture(gl.TEXTURE_2D, prevFlowRT);
      gl.uniform1i(smU.u_prevFlow, 9);
      gl.uniform1f(smU.u_alpha, alpha);
      gl.bindVertexArray(asciiRuntime.quadVao);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      asciiRuntime.smoothReset = false;
      asciiRuntime.smoothIdx = dstIdx;

      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.viewport(0, 0, cw, ch);
      const dU = asciiRuntime.asciiDrawU;
      gl.useProgram(asciiRuntime.asciiDrawProg!);
      gl.activeTexture(gl.TEXTURE6);
      gl.bindTexture(gl.TEXTURE_2D, dstColRT);
      gl.uniform1i(dU.u_cells, 6);
      gl.activeTexture(gl.TEXTURE7);
      gl.bindTexture(gl.TEXTURE_2D, dstFlowRT);
      gl.uniform1i(dU.u_flow, 7);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, asciiRuntime.atlasTex);
      gl.uniform1i(dU.u_atlas, 0);
      gl.uniform2f(dU.u_cellPx, cellPxW, cellPxH);
      gl.uniform2f(dU.u_res, cw, ch);
      gl.uniform1f(dU.u_count, asciiRuntime.atlasMeta.count);
      gl.uniform1f(dU.u_strokes, asciiRuntime.atlasMeta.strokes);
      gl.uniform1f(
        dU.u_sat,
        vt === "ascii-ocean" ? (darkF > 0.5 ? 0.76 : 0.94) : darkF > 0.5 ? 0.8 : 0.95,
      );
      gl.uniform1f(
        dU.u_lift,
        vt === "ascii-ocean" ? (darkF > 0.5 ? 0.86 : 0.98) : darkF > 0.5 ? 0.88 : 0.98,
      );
      gl.uniform3fv(dU.u_veil, veilRgb);
      gl.uniform1f(dU.u_veilAlpha, veilAlpha);
      gl.uniform1f(dU.u_dark, darkF);
      gl.uniform1f(dU.u_centerCalm, 0.24 * (1.0 - asciiRuntime.calmCur));
      gl.bindVertexArray(asciiRuntime.quadVao);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      gl.bindVertexArray(null);
    }
  } else {
    renderAsciiCanvas(canvas, vt, polarity, ts, false);
  }
  asciiRuntime.lastStaticKey = staticKey;

  if (continuous || settling) {
    asciiRuntime.rafId = requestAnimationFrame(tickGlobalAscii);
  } else {
    asciiRuntime.rafId = null;
  }
}

export function syncLivingAscii(): void {
  const canvas = document.getElementById("living-ascii-canvas") as HTMLCanvasElement | null;
  if (!canvas) return;
  const s = getState();
  const vt = s.preferences.visual_theme;
  if (!ASCII_THEME_KEYS.includes(vt)) {
    if (asciiRuntime.rafId !== null) {
      cancelAnimationFrame(asciiRuntime.rafId);
      asciiRuntime.rafId = null;
    }
    disposeAsciiWebGL(canvas);
    return;
  }
  if (!isWindowVisible() || isWebGLDeferred()) {
    if (asciiRuntime.rafId !== null) {
      cancelAnimationFrame(asciiRuntime.rafId);
      asciiRuntime.rafId = null;
    }
    return;
  }
  canvas.style.opacity = "1";

  const isHome = s.view === "studio" && s.fieldMode === "home" && !s.search.trim();
  const isField = s.view === "studio" && !isHome;
  const targetCalm = s.view === "reading" ? 0.68 : isField ? 0.56 : 0.0;
  const continuous = canAnimateBackground(s.preferences.bg_motion, s.view);
  const settling =
    s.view === "reading" &&
    isWindowFocused() &&
    !isReducedMotion() &&
    Math.abs(asciiRuntime.calmCur - targetCalm) > 0.015;

  if (continuous || settling) {
    if (asciiRuntime.rafId === null) {
      asciiRuntime.lastTimeSec = null;
      asciiRuntime.rafId = requestAnimationFrame(tickGlobalAscii);
    }
    return;
  }

  if (asciiRuntime.rafId !== null) {
    cancelAnimationFrame(asciiRuntime.rafId);
    asciiRuntime.rafId = null;
  }
  const viewW = Math.max(1, canvas.clientWidth || window.innerWidth);
  const viewH = Math.max(1, canvas.clientHeight || window.innerHeight);
  const dpr =
    vt === "ascii-koi"
      ? Math.min(window.devicePixelRatio || 1, 1.5)
      : Math.min(window.devicePixelRatio || 1, 1.25);
  const cw = Math.max(1, Math.floor(viewW * dpr));
  const ch = Math.max(1, Math.floor(viewH * dpr));
  const polarity = s.preferences.theme === "dark" ? "dark" : "light";
  const staticKey = `${vt}:${polarity}:${s.view}:${s.fieldMode}:${s.preferences.bg_motion}:${cw}x${ch}`;
  if (asciiRuntime.lastStaticKey !== staticKey) {
    tickGlobalAscii(performance.now());
  }
}

let previewRafId: number | null = null;
let previewLastFrameMs = 0;

function tickPreviewAscii(ts: number): void {
  const s = getState();
  const active =
    s.view === "studio" && s.fieldMode === "settings" && s.settingsTab === "appearance";
  const d = s.draftAppearance;
  if (
    !active ||
    d.visual_theme === "paper" ||
    d.bg_motion <= 0 ||
    !isWindowVisible() ||
    !isWindowFocused() ||
    isReducedMotion()
  ) {
    previewRafId = null;
    return;
  }
  if (ts - previewLastFrameMs >= 66) {
    previewLastFrameMs = ts;
    const canvas = document.getElementById("preview-ascii-canvas") as HTMLCanvasElement | null;
    if (canvas) {
      renderAsciiCanvas(canvas, d.visual_theme, d.theme, ts, true);
    }
  }
  previewRafId = requestAnimationFrame(tickPreviewAscii);
}

export function syncPreviewAscii(): void {
  const s = getState();
  const active =
    s.view === "studio" && s.fieldMode === "settings" && s.settingsTab === "appearance";
  const d = s.draftAppearance;
  const canvas = document.getElementById("preview-ascii-canvas") as HTMLCanvasElement | null;
  if (!active || !canvas || d.visual_theme === "paper" || d.bg_motion <= 0) {
    if (previewRafId !== null) {
      cancelAnimationFrame(previewRafId);
      previewRafId = null;
    }
    if (canvas) {
      canvas.style.opacity = "0";
      const ctx = canvas.getContext("2d");
      if (ctx) ctx.clearRect(0, 0, canvas.width, canvas.height);
    }
    return;
  }
  canvas.style.opacity = String(Math.min(0.98, Math.max(0.72, d.bg_motion * 2.8)));
  const canAnimate = isWindowVisible() && isWindowFocused() && !isReducedMotion();
  if (!canAnimate) {
    if (previewRafId !== null) {
      cancelAnimationFrame(previewRafId);
      previewRafId = null;
    }
    if (isWindowVisible()) {
      renderAsciiCanvas(canvas, d.visual_theme, d.theme, performance.now(), true);
    }
    return;
  }
  if (previewRafId === null) {
    previewLastFrameMs = 0;
    previewRafId = requestAnimationFrame(tickPreviewAscii);
  }
}
