import { getState } from "../state/store";
import { GRADIENT_OPTICAL_FRAG, GRADIENT_QUAD_VERT } from "./gradientShaders";
import {
  canAnimateBackground,
  getBgFrameIntervalMs,
  isReducedMotion,
  isWebGLDeferred,
  isWindowFocused,
  isWindowVisible,
  releaseWebGLCanvas,
} from "./renderPower";

export const GRADIENT_THEME_KEYS = [
  "grad-blue-leak",
  "grad-fractal-glass",
  "grad-amber-satin",
];

declare global {
  interface Window {
    __gradientMode?: string;
    __meadowMode?: string;
    __asciiMode?: string;
  }
}

type GradientUniformMap = {
  u_res: WebGLUniformLocation | null;
  u_ptrUv: WebGLUniformLocation | null;
  u_timeSec: WebGLUniformLocation | null;
  u_dark: WebGLUniformLocation | null;
  u_calm: WebGLUniformLocation | null;
  u_ptrActive: WebGLUniformLocation | null;
  u_mode: WebGLUniformLocation | null;
};

const gradientRuntime = {
  gl: null as WebGL2RenderingContext | null,
  mode: "pending" as "pending" | "webgl2" | "canvas2d",
  prog: null as WebGLProgram | null,
  quadBuf: null as WebGLBuffer | null,
  quadVao: null as WebGLVertexArrayObject | null,
  u: {} as Partial<GradientUniformMap>,
  rafId: null as number | null,
  lastTimeSec: null as number | null,
  lastFrameMs: 0,
  lastStaticKey: "",
  clockSec: 0,
  calmCur: 0,
  ptrNorm: { x: 0.5, y: 0.5, active: 0 },
};

export function updateGradientPtr(clientX: number, clientY: number, boost = false): void {
  const w = Math.max(1, window.innerWidth);
  const h = Math.max(1, window.innerHeight);
  gradientRuntime.ptrNorm.x = Math.max(0, Math.min(1, clientX / w));
  gradientRuntime.ptrNorm.y = Math.max(0, Math.min(1, clientY / h));
  gradientRuntime.ptrNorm.active = Math.max(gradientRuntime.ptrNorm.active, boost ? 1.0 : 0.72);
}

function initGradientWebGL(canvas: HTMLCanvasElement): boolean {
  if (gradientRuntime.mode === "webgl2") return true;
  if (gradientRuntime.mode === "canvas2d") return false;
  const gl = canvas.getContext("webgl2", {
    alpha: false,
    antialias: false,
    depth: false,
    stencil: false,
    preserveDrawingBuffer: true,
    powerPreference: "low-power",
  });
  if (!gl) {
    gradientRuntime.mode = "canvas2d";
    window.__gradientMode = "canvas2d";
    return false;
  }
  const mkShader = (type: number, src: string): WebGLShader | null => {
    const s = gl.createShader(type);
    if (!s) return null;
    gl.shaderSource(s, src);
    gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
      console.warn("Living-Gradient shader:", gl.getShaderInfoLog(s));
      gl.deleteShader(s);
      return null;
    }
    return s;
  };
  const vs = mkShader(gl.VERTEX_SHADER, GRADIENT_QUAD_VERT);
  const fs = mkShader(gl.FRAGMENT_SHADER, GRADIENT_OPTICAL_FRAG);
  if (!vs || !fs) {
    gradientRuntime.mode = "canvas2d";
    window.__gradientMode = "canvas2d";
    return false;
  }
  const prog = gl.createProgram();
  if (!prog) return false;
  gl.attachShader(prog, vs);
  gl.attachShader(prog, fs);
  gl.bindAttribLocation(prog, 0, "a_pos");
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
    console.warn("Living-Gradient link:", gl.getProgramInfoLog(prog));
    gradientRuntime.mode = "canvas2d";
    window.__gradientMode = "canvas2d";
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

  gradientRuntime.gl = gl;
  gradientRuntime.prog = prog;
  gradientRuntime.quadBuf = quadBuf;
  gradientRuntime.quadVao = quadVao;
  gradientRuntime.u = {
    u_res: gl.getUniformLocation(prog, "u_res"),
    u_ptrUv: gl.getUniformLocation(prog, "u_ptrUv"),
    u_timeSec: gl.getUniformLocation(prog, "u_timeSec"),
    u_dark: gl.getUniformLocation(prog, "u_dark"),
    u_calm: gl.getUniformLocation(prog, "u_calm"),
    u_ptrActive: gl.getUniformLocation(prog, "u_ptrActive"),
    u_mode: gl.getUniformLocation(prog, "u_mode"),
  };
  gradientRuntime.mode = "webgl2";
  window.__gradientMode = "webgl2";
  return true;
}

function disposeGradientWebGL(canvas: HTMLCanvasElement): void {
  const gl = gradientRuntime.gl;
  if (gl) {
    if (gradientRuntime.quadBuf) gl.deleteBuffer(gradientRuntime.quadBuf);
    if (gradientRuntime.quadVao) gl.deleteVertexArray(gradientRuntime.quadVao);
    if (gradientRuntime.prog) gl.deleteProgram(gradientRuntime.prog);
  }
  releaseWebGLCanvas(canvas, gl);
  gradientRuntime.gl = null;
  gradientRuntime.prog = null;
  gradientRuntime.quadBuf = null;
  gradientRuntime.quadVao = null;
  gradientRuntime.u = {};
  gradientRuntime.mode = "pending";
  gradientRuntime.lastTimeSec = null;
  gradientRuntime.lastFrameMs = 0;
  gradientRuntime.lastStaticKey = "";
  window.__gradientMode = undefined;
}

export function drawGradientTheme2D(
  canvas: HTMLCanvasElement,
  themeKey: string,
  polarity: "light" | "dark",
  ts: number,
  isPreview = false,
): void {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = canvas.clientWidth || (isPreview ? 320 : window.innerWidth);
  const h = canvas.clientHeight || (isPreview ? 180 : window.innerHeight);
  if (w <= 0 || h <= 0) return;
  if (canvas.width !== Math.floor(w * dpr) || canvas.height !== Math.floor(h * dpr)) {
    canvas.width = Math.floor(w * dpr);
    canvas.height = Math.floor(h * dpr);
  }
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const dark = polarity === "dark";
  const t = (ts || performance.now()) * 0.001;
  const dx = Math.sin(t * 0.65) * w * 0.025;
  const dy = Math.cos(t * 0.55) * h * 0.02;

  ctx.save();
  ctx.scale(dpr, dpr);

  const paintRadial = (
    cx: number,
    cy: number,
    r: number,
    c0: string,
    c1: string | null,
    c2 = "rgba(0,0,0,0)",
  ) => {
    const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, r);
    g.addColorStop(0, c0);
    if (c1) g.addColorStop(0.48, c1);
    g.addColorStop(1, c2);
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
  };

  if (themeKey === "grad-fractal-glass") {
    ctx.fillStyle = dark ? "#040610" : "#eef2fc";
    ctx.fillRect(0, 0, w, h);
    paintRadial(
      w * 0.5 + dx,
      h * 0.84 + dy,
      Math.max(w, h) * 0.62,
      dark ? "rgba(42, 74, 232, 0.92)" : "rgba(104, 128, 240, 0.58)",
      dark ? "rgba(130, 114, 255, 0.44)" : "rgba(170, 162, 248, 0.32)",
    );
    paintRadial(
      w * 0.5 - dx,
      h * 0.08,
      Math.max(w, h) * 0.38,
      dark ? "rgba(26, 134, 178, 0.64)" : "rgba(142, 206, 238, 0.46)",
      null,
    );
    const flutes = isPreview ? 16 : 26;
    const fw = w / flutes;
    for (let i = 0; i < flutes; i++) {
      const x = i * fw;
      const fg = ctx.createLinearGradient(x, 0, x + fw, 0);
      fg.addColorStop(0, dark ? "rgba(255,255,255,0.09)" : "rgba(255,255,255,0.22)");
      fg.addColorStop(0.28, "rgba(255,255,255,0.0)");
      fg.addColorStop(0.75, dark ? "rgba(0,0,0,0.22)" : "rgba(30,45,95,0.08)");
      fg.addColorStop(1, dark ? "rgba(255,255,255,0.07)" : "rgba(255,255,255,0.16)");
      ctx.fillStyle = fg;
      ctx.fillRect(x, 0, fw + 0.5, h);
    }
  } else if (themeKey === "grad-amber-satin") {
    ctx.fillStyle = dark ? "#160807" : "#fbf4ea";
    ctx.fillRect(0, 0, w, h);
    paintRadial(
      w * 0.18 + dx,
      h * 0.24 + dy,
      Math.max(w, h) * 0.72,
      dark ? "rgba(246, 114, 38, 0.90)" : "rgba(244, 178, 126, 0.70)",
      dark ? "rgba(166, 52, 18, 0.46)" : "rgba(232, 152, 114, 0.34)",
    );
    paintRadial(
      w * 0.82 - dx,
      h * 0.20,
      Math.max(w, h) * 0.52,
      dark ? "rgba(148, 46, 26, 0.55)" : "rgba(236, 174, 140, 0.44)",
      null,
    );
    if (dark) {
      paintRadial(
        w * 0.56,
        h * 0.88,
        Math.max(w, h) * 0.58,
        "rgba(8, 3, 4, 0.86)",
        "rgba(16, 6, 7, 0.45)",
      );
    }
  } else {
    ctx.fillStyle = dark ? "#02060b" : "#eaf4fb";
    ctx.fillRect(0, 0, w, h);
    paintRadial(
      w * 0.75 + dx,
      h * 0.14 + dy,
      Math.max(w, h) * 0.65,
      dark ? "rgba(116, 204, 246, 0.90)" : "rgba(114, 198, 240, 0.62)",
      dark ? "rgba(16, 116, 166, 0.55)" : "rgba(168, 218, 246, 0.34)",
    );
    paintRadial(
      w * 0.15 - dx * 0.6,
      h * 0.14,
      Math.max(w, h) * 0.45,
      dark ? "rgba(12, 108, 148, 0.72)" : "rgba(96, 178, 224, 0.42)",
      null,
    );
    paintRadial(
      w * 0.10,
      h * 0.86,
      Math.max(w, h) * 0.42,
      dark ? "rgba(18, 128, 172, 0.78)" : "rgba(82, 168, 216, 0.44)",
      null,
    );
    if (dark) {
      paintRadial(
        w * 0.15,
        h * 0.50,
        Math.max(w, h) * 0.34,
        "rgba(1, 4, 8, 0.96)",
        "rgba(1, 4, 8, 0.78)",
      );
      paintRadial(
        w * 0.58,
        h * 0.86,
        Math.max(w, h) * 0.46,
        "rgba(1, 4, 8, 0.98)",
        "rgba(2, 6, 12, 0.75)",
      );
    }
    ctx.save();
    ctx.globalCompositeOperation = "screen";
    paintRadial(
      w * 0.845 + dx * 0.5,
      h * 0.565 + dy * 0.5,
      Math.max(w, h) * 0.26,
      dark ? "rgba(242, 250, 255, 0.90)" : "rgba(255, 255, 255, 0.90)",
      dark ? "rgba(116, 204, 246, 0.44)" : "rgba(176, 226, 250, 0.44)",
    );
    const hg = ctx.createLinearGradient(w * 0.25, h * 0.565, w, h * 0.565);
    hg.addColorStop(0, "rgba(180, 232, 255, 0)");
    hg.addColorStop(0.62, dark ? "rgba(148, 222, 255, 0.30)" : "rgba(255, 255, 255, 0.42)");
    hg.addColorStop(1, dark ? "rgba(245, 252, 255, 0.72)" : "rgba(255, 255, 255, 0.82)");
    ctx.fillStyle = hg;
    ctx.fillRect(0, h * 0.52, w, h * 0.09);
    ctx.restore();

    const stepY = isPreview ? 3 : 3.2;
    ctx.fillStyle = dark ? "rgba(255,255,255,0.055)" : "rgba(255,255,255,0.12)";
    for (let y = 0; y < h; y += stepY) {
      ctx.fillRect(0, y, w, 1);
    }
  }

  ctx.restore();
}

function tickGlobalGradient(ts: number): void {
  const s = getState();
  const vt = s.preferences.visual_theme;
  if (!GRADIENT_THEME_KEYS.includes(vt) || !isWindowVisible()) {
    gradientRuntime.rafId = null;
    return;
  }
  const canvas = document.getElementById("living-gradient-canvas") as HTMLCanvasElement | null;
  if (!canvas) {
    gradientRuntime.rafId = null;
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
    Math.abs(gradientRuntime.calmCur - targetCalm) > 0.015;

  if (continuous || settling) {
    const intervalMs = getBgFrameIntervalMs("gradient", {
      isHome,
      pointerActive: gradientRuntime.ptrNorm.active > 0.15,
    });
    if (gradientRuntime.lastFrameMs > 0 && ts - gradientRuntime.lastFrameMs < intervalMs) {
      gradientRuntime.rafId = requestAnimationFrame(tickGlobalGradient);
      return;
    }
    gradientRuntime.lastFrameMs = ts;
  }

  const viewW = Math.max(1, canvas.clientWidth || window.innerWidth);
  const viewH = Math.max(1, canvas.clientHeight || window.innerHeight);
  const dpr = Math.min(window.devicePixelRatio || 1, 1.25);
  const cw = Math.max(1, Math.floor(viewW * dpr));
  const ch = Math.max(1, Math.floor(viewH * dpr));

  const nowSec = ts * 0.001;
  const fdt =
    gradientRuntime.lastTimeSec === null
      ? 0.016
      : Math.min(0.06, Math.max(0.0, nowSec - gradientRuntime.lastTimeSec));
  gradientRuntime.lastTimeSec = nowSec;
  if (continuous || settling) {
    gradientRuntime.clockSec += fdt;
    const uiLerp = 1 - Math.exp(-Math.max(fdt, 0.016) / 0.14);
    gradientRuntime.calmCur += (targetCalm - gradientRuntime.calmCur) * uiLerp;
    if (Math.abs(gradientRuntime.calmCur - targetCalm) < 0.01) gradientRuntime.calmCur = targetCalm;
    gradientRuntime.ptrNorm.active *= Math.exp(-fdt / 0.65);
  } else {
    gradientRuntime.calmCur = targetCalm;
  }

  const polarity = s.preferences.theme === "dark" ? "dark" : "light";
  const staticKey = `${vt}:${polarity}:${s.view}:${s.fieldMode}:${s.preferences.bg_motion}:${cw}x${ch}`;

  if (initGradientWebGL(canvas) && gradientRuntime.gl && gradientRuntime.prog) {
    const gl = gradientRuntime.gl;
    if (canvas.width !== cw || canvas.height !== ch) {
      canvas.width = cw;
      canvas.height = ch;
    }
    gl.disable(gl.DEPTH_TEST);
    gl.disable(gl.BLEND);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, cw, ch);
    const p = gradientRuntime.prog;
    const U = gradientRuntime.u;
    gl.useProgram(p);
    gl.uniform2f(U.u_res ?? null, cw, ch);
    gl.uniform2f(
      U.u_ptrUv ?? null,
      gradientRuntime.ptrNorm.x,
      gradientRuntime.ptrNorm.y,
    );
    gl.uniform1f(U.u_timeSec ?? null, gradientRuntime.clockSec);
    gl.uniform1f(U.u_dark ?? null, polarity === "dark" ? 1.0 : 0.0);
    gl.uniform1f(U.u_calm ?? null, gradientRuntime.calmCur);
    gl.uniform1f(U.u_ptrActive ?? null, gradientRuntime.ptrNorm.active);
    const modeIdx = vt === "grad-fractal-glass" ? 1 : vt === "grad-amber-satin" ? 2 : 0;
    gl.uniform1i(U.u_mode ?? null, modeIdx);
    gl.bindVertexArray(gradientRuntime.quadVao);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    gl.bindVertexArray(null);
  } else {
    window.__gradientMode = "canvas2d";
    drawGradientTheme2D(canvas, vt, polarity, ts, false);
  }
  gradientRuntime.lastStaticKey = staticKey;

  if (continuous || settling) {
    gradientRuntime.rafId = requestAnimationFrame(tickGlobalGradient);
  } else {
    gradientRuntime.rafId = null;
  }
}

export function syncLivingGradient(): void {
  const canvas = document.getElementById("living-gradient-canvas") as HTMLCanvasElement | null;
  if (!canvas) return;
  const s = getState();
  const vt = s.preferences.visual_theme;
  if (!GRADIENT_THEME_KEYS.includes(vt)) {
    if (gradientRuntime.rafId !== null) {
      cancelAnimationFrame(gradientRuntime.rafId);
      gradientRuntime.rafId = null;
    }
    disposeGradientWebGL(canvas);
    return;
  }
  if (!isWindowVisible() || isWebGLDeferred()) {
    if (gradientRuntime.rafId !== null) {
      cancelAnimationFrame(gradientRuntime.rafId);
      gradientRuntime.rafId = null;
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
    Math.abs(gradientRuntime.calmCur - targetCalm) > 0.015;

  if (continuous || settling) {
    if (gradientRuntime.rafId === null) {
      gradientRuntime.lastTimeSec = null;
      gradientRuntime.rafId = requestAnimationFrame(tickGlobalGradient);
    }
    return;
  }

  if (gradientRuntime.rafId !== null) {
    cancelAnimationFrame(gradientRuntime.rafId);
    gradientRuntime.rafId = null;
  }
  const viewW = Math.max(1, canvas.clientWidth || window.innerWidth);
  const viewH = Math.max(1, canvas.clientHeight || window.innerHeight);
  const dpr = Math.min(window.devicePixelRatio || 1, 1.25);
  const cw = Math.max(1, Math.floor(viewW * dpr));
  const ch = Math.max(1, Math.floor(viewH * dpr));
  const polarity = s.preferences.theme === "dark" ? "dark" : "light";
  const staticKey = `${vt}:${polarity}:${s.view}:${s.fieldMode}:${s.preferences.bg_motion}:${cw}x${ch}`;
  if (gradientRuntime.lastStaticKey !== staticKey) {
    tickGlobalGradient(performance.now());
  }
}
