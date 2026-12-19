/**
 * Parametric Rose-curve Canvas2D agent loader (kubai-design-tips 031).
 * Uses a single shared requestAnimationFrame loop that stops when idle or offscreen,
 * arc-length resampled morphing between phase petals, and reduced-motion static fallback.
 */
export type AgentLoaderPhase = "thinking" | "working" | "waiting" | "done" | "error";

interface Point {
  x: number;
  y: number;
}

interface LoaderEntry {
  canvas: HTMLCanvasElement;
  ctx: CanvasRenderingContext2D;
  size: number;
  dpr: number;
  phase: AgentLoaderPhase;
  fromCurve: Point[];
  toCurve: Point[];
  morphStartMs: number;
  morphDurationMs: number;
  rotation: number;
  trailStart: number;
  errorShakeStartMs: number;
  offscreen: boolean;
}

const SAMPLE_COUNT = 240;
const BASE_RADIUS = 26;
const MORPH_MS = 520;

const PHASE_K: Record<"thinking" | "working" | "waiting", number> = {
  thinking: 3,
  working: 5,
  waiting: 2,
};

const curveCache = new Map<number, Point[]>();
const loaders = new Map<HTMLCanvasElement, LoaderEntry>();
let sharedRafId: number | null = null;
let lastTickMs = 0;
let observer: IntersectionObserver | null = null;

function isReducedMotion(): boolean {
  return (
    typeof window !== "undefined" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

function buildRoseCurve(k: number): Point[] {
  const cached = curveCache.get(k);
  if (cached) return cached;

  // Dense sampling then arc-length resample to SAMPLE_COUNT evenly spaced vertices
  const denseN = 1200;
  const maxTheta = k % 2 === 1 ? Math.PI : Math.PI * 2;
  const dense: Point[] = [];
  const cumLen: number[] = [0];
  let total = 0;

  for (let i = 0; i <= denseN; i += 1) {
    const theta = (i / denseN) * maxTheta;
    const r = BASE_RADIUS * Math.cos(k * theta);
    const x = r * Math.cos(theta);
    const y = r * Math.sin(theta);
    if (i > 0) {
      const prev = dense[i - 1];
      total += Math.hypot(x - prev.x, y - prev.y);
      cumLen.push(total);
    }
    dense.push({ x, y });
  }

  const out: Point[] = [];
  let cursor = 0;
  for (let i = 0; i < SAMPLE_COUNT; i += 1) {
    const target = (i / SAMPLE_COUNT) * total;
    while (cursor < denseN - 1 && cumLen[cursor + 1] < target) {
      cursor += 1;
    }
    const segLen = Math.max(1e-6, cumLen[cursor + 1] - cumLen[cursor]);
    const t = (target - cumLen[cursor]) / segLen;
    const a = dense[cursor];
    const b = dense[cursor + 1];
    out.push({ x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t });
  }
  curveCache.set(k, out);
  return out;
}

function easeOutCubic(t: number): number {
  return 1 - Math.pow(1 - Math.max(0, Math.min(1, t)), 3);
}

function getStrokePalette(canvas: HTMLCanvasElement, phase: AgentLoaderPhase): {
  stroke: string;
  track: string;
} {
  const cs = getComputedStyle(canvas);
  const accent = cs.getPropertyValue("--accent").trim() || "#b55d35";
  const sage = cs.getPropertyValue("--sage").trim() || "#3f7659";
  const border = cs.getPropertyValue("--border-strong").trim() || "rgba(128,120,108,0.35)";
  if (phase === "done") return { stroke: sage, track: border };
  if (phase === "error") return { stroke: "#c43f31", track: border };
  return { stroke: accent, track: border };
}

function drawEntry(entry: LoaderEntry, nowMs: number): void {
  const { ctx, size, dpr, phase } = entry;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, size, size);

  const cx = size / 2;
  const cy = size / 2;
  const scale = (size * 0.42) / BASE_RADIUS;
  const { stroke, track } = getStrokePalette(entry.canvas, phase);

  ctx.save();
  ctx.translate(cx, cy);
  ctx.lineCap = "round";
  ctx.lineJoin = "round";

  if (phase === "done") {
    ctx.strokeStyle = stroke;
    ctx.lineWidth = Math.max(1.8, size * 0.11);
    const r = size * 0.36;
    ctx.beginPath();
    ctx.arc(0, 0, r, 0, Math.PI * 2);
    ctx.globalAlpha = 0.22;
    ctx.stroke();
    ctx.globalAlpha = 1;
    ctx.beginPath();
    ctx.moveTo(-r * 0.42, r * 0.04);
    ctx.lineTo(-r * 0.1, r * 0.36);
    ctx.lineTo(r * 0.46, -r * 0.28);
    ctx.stroke();
    ctx.restore();
    return;
  }

  if (phase === "error") {
    const dt = nowMs - entry.errorShakeStartMs;
    const shakeX =
      !isReducedMotion() && dt >= 0 && dt < 360
        ? Math.sin((dt / 360) * Math.PI * 5) * (1 - dt / 360) * 2.2
        : 0;
    ctx.translate(shakeX, 0);
    ctx.strokeStyle = stroke;
    ctx.lineWidth = Math.max(1.8, size * 0.11);
    const r = size * 0.3;
    ctx.beginPath();
    ctx.moveTo(-r, -r);
    ctx.lineTo(r, r);
    ctx.moveTo(r, -r);
    ctx.lineTo(-r, r);
    ctx.stroke();
    ctx.restore();
    return;
  }

  const morphT = isReducedMotion()
    ? 1
    : easeOutCubic((nowMs - entry.morphStartMs) / entry.morphDurationMs);
  ctx.rotate(isReducedMotion() ? 0 : entry.rotation);

  const pts: Point[] = [];
  for (let i = 0; i < SAMPLE_COUNT; i += 1) {
    const a = entry.fromCurve[i];
    const b = entry.toCurve[i];
    pts.push({
      x: (a.x + (b.x - a.x) * morphT) * scale,
      y: (a.y + (b.y - a.y) * morphT) * scale,
    });
  }

  // Soft opaque base track
  ctx.strokeStyle = track;
  ctx.lineWidth = Math.max(1.3, size * 0.085);
  ctx.globalAlpha = 0.42;
  ctx.beginPath();
  for (let i = 0; i < SAMPLE_COUNT; i += 1) {
    if (i === 0) ctx.moveTo(pts[i].x, pts[i].y);
    else ctx.lineTo(pts[i].x, pts[i].y);
  }
  ctx.closePath();
  ctx.stroke();

  // Animated bright trail
  const trailLen = Math.round(SAMPLE_COUNT * (phase === "working" ? 0.34 : 0.28));
  const head = Math.floor(entry.trailStart) % SAMPLE_COUNT;
  ctx.strokeStyle = stroke;
  ctx.lineWidth = Math.max(1.6, size * 0.115);
  ctx.globalAlpha = 1;
  ctx.beginPath();
  for (let i = 0; i <= trailLen; i += 1) {
    const p = pts[(head + i) % SAMPLE_COUNT];
    if (i === 0) ctx.moveTo(p.x, p.y);
    else ctx.lineTo(p.x, p.y);
  }
  ctx.stroke();

  ctx.restore();
}

function ensureObserver(): IntersectionObserver | null {
  if (typeof IntersectionObserver === "undefined") return null;
  if (observer) return observer;
  observer = new IntersectionObserver(
    (entries) => {
      for (const item of entries) {
        const entry = loaders.get(item.target as HTMLCanvasElement);
        if (entry) entry.offscreen = !item.isIntersecting;
      }
      if (hasActiveAnimation()) ensureLoop();
    },
    { threshold: 0 },
  );
  return observer;
}

function hasActiveAnimation(): boolean {
  if (document.hidden || isReducedMotion()) return false;
  const now = performance.now();
  for (const entry of loaders.values()) {
    if (!entry.canvas.isConnected || entry.offscreen) continue;
    if (entry.phase === "thinking" || entry.phase === "working" || entry.phase === "waiting") {
      return true;
    }
    if (entry.phase === "error" && now - entry.errorShakeStartMs < 380) {
      return true;
    }
  }
  return false;
}

function tick(nowMs: number): void {
  sharedRafId = null;
  const dtSec = Math.min(0.064, Math.max(0, (nowMs - (lastTickMs || nowMs - 16)) / 1000));
  lastTickMs = nowMs;

  let anyActive = false;
  for (const [canvas, entry] of Array.from(loaders.entries())) {
    if (!canvas.isConnected) {
      observer?.unobserve(canvas);
      loaders.delete(canvas);
      continue;
    }
    if (entry.offscreen) continue;

    if (entry.phase === "thinking" || entry.phase === "working" || entry.phase === "waiting") {
      const speed = entry.phase === "working" ? 132 : entry.phase === "thinking" ? 86 : 46;
      const rotSpeed = entry.phase === "working" ? 0.55 : entry.phase === "thinking" ? 0.28 : 0.12;
      entry.trailStart = (entry.trailStart + speed * dtSec) % SAMPLE_COUNT;
      entry.rotation += rotSpeed * dtSec;
      anyActive = true;
    } else if (entry.phase === "error" && nowMs - entry.errorShakeStartMs < 380) {
      anyActive = true;
    }
    drawEntry(entry, nowMs);
  }

  if (anyActive && !document.hidden && !isReducedMotion()) {
    sharedRafId = window.requestAnimationFrame(tick);
  }
}

function ensureLoop(): void {
  if (sharedRafId !== null) return;
  if (!hasActiveAnimation()) return;
  lastTickMs = performance.now();
  sharedRafId = window.requestAnimationFrame(tick);
}

export function mountAgentLoader(
  canvas: HTMLCanvasElement,
  phase: AgentLoaderPhase,
  size = 18,
): void {
  const existing = loaders.get(canvas);
  if (existing) {
    setAgentLoaderState(canvas, phase);
    return;
  }
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const dpr = Math.max(1, Math.min(2, window.devicePixelRatio || 1));
  canvas.width = Math.round(size * dpr);
  canvas.height = Math.round(size * dpr);
  canvas.style.width = `${size}px`;
  canvas.style.height = `${size}px`;

  const initK = phase === "working" ? PHASE_K.working : phase === "waiting" ? PHASE_K.waiting : PHASE_K.thinking;
  const curve = buildRoseCurve(initK);
  const now = performance.now();
  const entry: LoaderEntry = {
    canvas,
    ctx,
    size,
    dpr,
    phase,
    fromCurve: curve,
    toCurve: curve,
    morphStartMs: now,
    morphDurationMs: MORPH_MS,
    rotation: 0,
    trailStart: 0,
    errorShakeStartMs: phase === "error" ? now : -1000,
    offscreen: false,
  };
  loaders.set(canvas, entry);
  ensureObserver()?.observe(canvas);
  drawEntry(entry, now);
  ensureLoop();
}

export function setAgentLoaderState(canvas: HTMLCanvasElement, phase: AgentLoaderPhase): void {
  const entry = loaders.get(canvas);
  if (!entry) {
    mountAgentLoader(canvas, phase);
    return;
  }
  if (entry.phase === phase) return;
  const now = performance.now();
  if (phase === "thinking" || phase === "working" || phase === "waiting") {
    const morphT = easeOutCubic((now - entry.morphStartMs) / entry.morphDurationMs);
    const snapshot: Point[] = [];
    for (let i = 0; i < SAMPLE_COUNT; i += 1) {
      const a = entry.fromCurve[i];
      const b = entry.toCurve[i];
      snapshot.push({ x: a.x + (b.x - a.x) * morphT, y: a.y + (b.y - a.y) * morphT });
    }
    entry.fromCurve = snapshot;
    entry.toCurve = buildRoseCurve(PHASE_K[phase]);
    entry.morphStartMs = now;
  } else if (phase === "error") {
    entry.errorShakeStartMs = now;
  }
  entry.phase = phase;
  drawEntry(entry, now);
  ensureLoop();
}

export function disposeAgentLoader(canvas: HTMLCanvasElement): void {
  observer?.unobserve(canvas);
  loaders.delete(canvas);
}

/** Syncs all `.agent-loader-canvas[data-loader-phase]` elements inside a root node. */
export function syncMountedAgentLoaders(root: ParentNode = document): void {
  for (const canvas of Array.from(loaders.keys())) {
    if (!canvas.isConnected) {
      observer?.unobserve(canvas);
      loaders.delete(canvas);
    }
  }
  root.querySelectorAll<HTMLCanvasElement>(".agent-loader-canvas[data-loader-phase]").forEach((canvas) => {
    const raw = canvas.dataset.loaderPhase as AgentLoaderPhase | undefined;
    const phase: AgentLoaderPhase =
      raw === "working" || raw === "waiting" || raw === "done" || raw === "error"
        ? raw
        : "thinking";
    const size = Math.max(14, Number(canvas.dataset.loaderSize) || 18);
    if (loaders.has(canvas)) {
      setAgentLoaderState(canvas, phase);
    } else {
      mountAgentLoader(canvas, phase, size);
    }
  });
}

if (typeof document !== "undefined") {
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) ensureLoop();
  });
}
