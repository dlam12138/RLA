import { getState } from "../state/store";
import {
  canAnimateBackground,
  getBgFrameIntervalMs,
  isReducedMotion,
  isWebGLDeferred,
  isWindowFocused,
  isWindowVisible,
  releaseWebGLCanvas,
} from "./renderPower";
import {
  MEADOW_ATTR,
  MEADOW_CHALK_BLADES,
  MEADOW_CHALK_FRAG,
  MEADOW_CHALK_VERT,
  MEADOW_DRAW_FRAG,
  MEADOW_DRAW_VERT,
  MEADOW_MAX_BLADES,
  MEADOW_PALETTES,
  MEADOW_REF_ASPECT,
  MEADOW_REF_BLADES,
  MEADOW_SEGS,
  MEADOW_SIM_DT,
  MEADOW_SIM_FRAG,
  MEADOW_SIM_VERT,
  MEADOW_WASH_FRAG,
  MEADOW_WASH_VERT,
} from "./meadowShaders";

type UniformMap = Record<string, WebGLUniformLocation | null>;

interface MeadowBlade2D {
  x: number;
  y: number;
  r0: number;
  r1: number;
  r2: number;
  r3: number;
}

const meadowRuntime = {
  mode: "none" as "none" | "webgl2" | "canvas2d",
  gl: null as WebGL2RenderingContext | null,
  simProg: null as WebGLProgram | null,
  drawProg: null as WebGLProgram | null,
  chalkProg: null as WebGLProgram | null,
  washProg: null as WebGLProgram | null,
  simVao: [null, null] as [WebGLVertexArrayObject | null, WebGLVertexArrayObject | null],
  drawVao: [null, null] as [WebGLVertexArrayObject | null, WebGLVertexArrayObject | null],
  chalkVao: null as WebGLVertexArrayObject | null,
  washVao: null as WebGLVertexArrayObject | null,
  stripBuf: null as WebGLBuffer | null,
  bladeBuf: null as WebGLBuffer | null,
  chalkBuf: null as WebGLBuffer | null,
  washBuf: null as WebGLBuffer | null,
  stateBuf: [null, null] as [WebGLBuffer | null, WebGLBuffer | null],
  canopyTex: null as WebGLTexture | null,
  textTex: null as WebGLTexture | null,
  simU: {} as UniformMap,
  drawU: {} as UniformMap,
  chalkU: {} as UniformMap,
  washU: {} as UniformMap,
  curState: 0,
  simT: null as number | null,
  clockSec: 0.0,
  simAcc: 0.0,
  stir: 0.0,
  ampCur: 1.0,
  lastTimeSec: null as number | null,
  rafId: null as number | null,
  lastTitleRect: { left: 450, top: 126, width: 500, height: 144 },
  lastActiveBlades: 0,
  calmCur: 0.0,
  titleAlphaCur: 1.0,
  ptrNorm: { x: 0.5, y: 0.5, prevX: 0.5, prevY: 0.5, vx: 0, vy: 0, active: 0 },
  blades2d: null as MeadowBlade2D[] | null,
  softwareGl: false,
  lastDrawMs: 0,
  lastStaticKey: "",
};

export function updateMeadowPtr(x: number, y: number, stirBoost: boolean): void {
  const w = Math.max(1, window.innerWidth);
  const h = Math.max(1, window.innerHeight);
  const nx = Math.max(0, Math.min(1, x / w));
  const ny = Math.max(0, Math.min(1, y / h));
  const dt = 0.025;
  const p = meadowRuntime.ptrNorm;
  p.vx = Math.max(-2.2, Math.min(2.2, ((nx - p.x) / dt) * 0.38));
  p.vy = Math.max(-2.2, Math.min(2.2, ((ny - p.y) / dt) * 0.38));
  p.prevX = p.x;
  p.prevY = p.y;
  p.x = nx;
  p.y = ny;
  p.active = Math.max(p.active, stirBoost ? 1.0 : 0.72);
  if (stirBoost) meadowRuntime.stir = Math.min(1.4, meadowRuntime.stir + 0.35);
}

function createMeadowCanopyCanvas(): HTMLCanvasElement {
  const size = 256;
  const cv = document.createElement("canvas");
  cv.width = size;
  cv.height = size;
  const ctx = cv.getContext("2d");
  if (!ctx) return cv;

  ctx.fillStyle = "#f2f1af";
  ctx.fillRect(0, 0, size, size);

  let s = 20261215;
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

  for (let i = 0; i < 42; i++) {
    const x = rnd() * size;
    const y = (rnd() * 0.72 + 0.04) * size;
    const r = 24 + rnd() * 44;
    wrapBlob(x, y, r, [
      [0, "rgba(28, 86, 38, 0.52)"],
      [0.6, "rgba(56, 122, 48, 0.24)"],
      [1, "rgba(56, 122, 48, 0)"],
    ]);
  }
  for (let i = 0; i < 24; i++) {
    const x = (0.18 + rnd() * 0.78) * size;
    const y = rnd() * 0.42 * size;
    const r = 22 + rnd() * 38;
    wrapBlob(x, y, r, [
      [0, "rgba(10, 46, 22, 0.68)"],
      [0.65, "rgba(22, 74, 34, 0.30)"],
      [1, "rgba(22, 74, 34, 0)"],
    ]);
  }
  for (let i = 0; i < 18; i++) {
    const x = rnd() * size;
    const y = rnd() * size;
    const r = 12 + rnd() * 24;
    wrapBlob(x, y, r, [
      [0, "rgba(255, 252, 206, 0.62)"],
      [0.55, "rgba(232, 240, 146, 0.25)"],
      [1, "rgba(232, 240, 146, 0)"],
    ]);
  }
  return cv;
}

function createMeadowTextMaskCanvas(): HTMLCanvasElement {
  const cw = 1024;
  const ch = 300;
  const mc = document.createElement("canvas");
  mc.width = cw;
  mc.height = ch;
  const ctx = mc.getContext("2d");
  if (!ctx) return mc;

  ctx.clearRect(0, 0, cw, ch);
  const drawWord = (blurPx: number, lineW: number, color: string) => {
    ctx.save();
    ctx.filter = blurPx ? `blur(${blurPx}px)` : "none";
    ctx.font = '800 184px "Geist Variable", "Geist", "Segoe UI", sans-serif';
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    const letters = ["R", "L", "A"];
    const gap = 64;
    const archDy = [11, -8, 11];
    const archRot = [-0.131, 0, 0.131];
    const widths = letters.map((c) => ctx.measureText(c).width);
    const tot = widths.reduce((a, b) => a + b, 0) + gap * 2;
    let cx = cw * 0.5 - tot * 0.5;
    letters.forEach((l, i) => {
      const x = cx + widths[i] * 0.5;
      const y = ch * 0.52 + archDy[i];
      ctx.save();
      ctx.translate(x, y);
      ctx.rotate(archRot[i]);
      if (lineW > 0) {
        ctx.lineWidth = lineW;
        ctx.strokeStyle = color;
        ctx.strokeText(l, 0, 0);
      }
      ctx.fillStyle = color;
      ctx.fillText(l, 0, 0);
      ctx.restore();
      cx += widths[i] + gap;
    });
    ctx.restore();
  };

  ctx.globalCompositeOperation = "source-over";
  drawWord(2.4, 3, "rgba(255, 0, 0, 0.96)");
  ctx.globalCompositeOperation = "lighter";
  drawWord(0, 0, "rgba(0, 255, 0, 1.0)");
  ctx.globalCompositeOperation = "source-over";
  return mc;
}

function initMeadowWebGL(canvas: HTMLCanvasElement): boolean {
  if (meadowRuntime.mode !== "none") return meadowRuntime.mode === "webgl2";
  const gl = canvas.getContext("webgl2", {
    alpha: false,
    antialias: false,
    preserveDrawingBuffer: true,
    powerPreference: "low-power",
  });
  if (!gl) {
    meadowRuntime.mode = "canvas2d";
    window.__meadowMode = "canvas2d";
    return false;
  }
  const dbg = gl.getExtension("WEBGL_debug_renderer_info");
  if (dbg) {
    const ren = String(gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) || "");
    meadowRuntime.softwareGl = /SwiftShader|llvmpipe|Microsoft Basic Render/i.test(ren);
  }

  const compile = (type: number, src: string): WebGLShader | null => {
    const s = gl.createShader(type);
    if (!s) return null;
    gl.shaderSource(s, src);
    gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
      console.warn("Meadow WebGL2 shader compile:", gl.getShaderInfoLog(s));
      gl.deleteShader(s);
      return null;
    }
    return s;
  };

  const linkProg = (
    vsSrc: string,
    fsSrc: string,
    attrMap: Record<string, number>,
    feedback: string[] | null,
  ): WebGLProgram | null => {
    const vs = compile(gl.VERTEX_SHADER, vsSrc);
    const fs = compile(gl.FRAGMENT_SHADER, fsSrc);
    if (!vs || !fs) return null;
    const p = gl.createProgram();
    if (!p) return null;
    gl.attachShader(p, vs);
    gl.attachShader(p, fs);
    Object.entries(attrMap).forEach(([name, loc]) => gl.bindAttribLocation(p, loc, name));
    if (feedback) gl.transformFeedbackVaryings(p, feedback, gl.SEPARATE_ATTRIBS);
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) {
      console.warn("Meadow WebGL2 link:", gl.getProgramInfoLog(p));
      return null;
    }
    return p;
  };

  const simProg = linkProg(
    MEADOW_SIM_VERT,
    MEADOW_SIM_FRAG,
    { a_root: MEADOW_ATTR.a_root, a_rand: MEADOW_ATTR.a_rand, a_state: MEADOW_ATTR.a_state },
    ["o_state"],
  );
  const drawProg = linkProg(MEADOW_DRAW_VERT, MEADOW_DRAW_FRAG, MEADOW_ATTR, null);
  const chalkProg = linkProg(
    MEADOW_CHALK_VERT,
    MEADOW_CHALK_FRAG,
    { a_sv: MEADOW_ATTR.a_sv, a_root: MEADOW_ATTR.a_root, a_rand: MEADOW_ATTR.a_rand },
    null,
  );
  const washProg = linkProg(MEADOW_WASH_VERT, MEADOW_WASH_FRAG, { a_pos: 0 }, null);

  if (!simProg || !drawProg || !chalkProg || !washProg) {
    meadowRuntime.mode = "canvas2d";
    window.__meadowMode = "canvas2d";
    return false;
  }

  const strip: number[] = [];
  for (let i = 0; i <= MEADOW_SEGS; i++) strip.push(i / MEADOW_SEGS, -1, i / MEADOW_SEGS, 1);
  const stripBuf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, stripBuf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(strip), gl.STATIC_DRAW);

  let seed = 20261203;
  const rnd = () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296);
  const blades = new Float32Array(MEADOW_MAX_BLADES * 6);
  for (let i = 0; i < MEADOW_MAX_BLADES; i++) {
    blades.set([-0.08 + rnd() * 1.16, -0.08 + rnd() * 1.16, rnd(), rnd(), rnd(), rnd()], i * 6);
  }
  const bladeBuf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, bladeBuf);
  gl.bufferData(gl.ARRAY_BUFFER, blades, gl.STATIC_DRAW);

  const chalkData = new Float32Array(MEADOW_CHALK_BLADES * 6);
  for (let i = 0; i < MEADOW_CHALK_BLADES; i++) {
    chalkData.set([rnd(), rnd(), rnd(), rnd(), rnd(), rnd()], i * 6);
  }
  const chalkBuf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, chalkBuf);
  gl.bufferData(gl.ARRAY_BUFFER, chalkData, gl.STATIC_DRAW);

  const washBuf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, washBuf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);

  const stateBuf: [WebGLBuffer | null, WebGLBuffer | null] = [0, 1].map(() => {
    const b = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, b);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(MEADOW_MAX_BLADES * 4), gl.DYNAMIC_COPY);
    return b;
  }) as [WebGLBuffer | null, WebGLBuffer | null];

  const makeMeadowVao = (stBuf: WebGLBuffer | null, perBladeDiv: number) => {
    const v = gl.createVertexArray();
    gl.bindVertexArray(v);
    const setAttr = (
      loc: number,
      buf: WebGLBuffer | null,
      size: number,
      stride: number,
      offset: number,
      div: number,
    ) => {
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.enableVertexAttribArray(loc);
      gl.vertexAttribPointer(loc, size, gl.FLOAT, false, stride, offset);
      gl.vertexAttribDivisor(loc, div);
    };
    if (perBladeDiv > 0) setAttr(MEADOW_ATTR.a_sv, stripBuf, 2, 0, 0, 0);
    setAttr(MEADOW_ATTR.a_root, bladeBuf, 2, 24, 0, perBladeDiv);
    setAttr(MEADOW_ATTR.a_rand, bladeBuf, 4, 24, 8, perBladeDiv);
    setAttr(MEADOW_ATTR.a_state, stBuf, 4, 0, 0, perBladeDiv);
    return v;
  };

  const simVao: [WebGLVertexArrayObject | null, WebGLVertexArrayObject | null] = [
    makeMeadowVao(stateBuf[0], 0),
    makeMeadowVao(stateBuf[1], 0),
  ];
  const drawVao: [WebGLVertexArrayObject | null, WebGLVertexArrayObject | null] = [
    makeMeadowVao(stateBuf[0], 1),
    makeMeadowVao(stateBuf[1], 1),
  ];

  const chalkVao = gl.createVertexArray();
  gl.bindVertexArray(chalkVao);
  gl.bindBuffer(gl.ARRAY_BUFFER, stripBuf);
  gl.enableVertexAttribArray(MEADOW_ATTR.a_sv);
  gl.vertexAttribPointer(MEADOW_ATTR.a_sv, 2, gl.FLOAT, false, 0, 0);
  gl.vertexAttribDivisor(MEADOW_ATTR.a_sv, 0);
  gl.bindBuffer(gl.ARRAY_BUFFER, chalkBuf);
  gl.enableVertexAttribArray(MEADOW_ATTR.a_root);
  gl.vertexAttribPointer(MEADOW_ATTR.a_root, 2, gl.FLOAT, false, 24, 0);
  gl.vertexAttribDivisor(MEADOW_ATTR.a_root, 1);
  gl.enableVertexAttribArray(MEADOW_ATTR.a_rand);
  gl.vertexAttribPointer(MEADOW_ATTR.a_rand, 4, gl.FLOAT, false, 24, 8);
  gl.vertexAttribDivisor(MEADOW_ATTR.a_rand, 1);

  const washVao = gl.createVertexArray();
  gl.bindVertexArray(washVao);
  gl.bindBuffer(gl.ARRAY_BUFFER, washBuf);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
  gl.bindVertexArray(null);
  gl.bindBuffer(gl.ARRAY_BUFFER, null);

  const uploadTex = (unit: number, srcCanvas: HTMLCanvasElement, repeat: boolean) => {
    const tex = gl.createTexture();
    gl.activeTexture(gl.TEXTURE0 + unit);
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, repeat ? gl.REPEAT : gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, repeat ? gl.REPEAT : gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, srcCanvas);
    return tex;
  };

  const canopyTex = uploadTex(0, createMeadowCanopyCanvas(), true);
  const textTex = uploadTex(1, createMeadowTextMaskCanvas(), false);
  const U = (prog: WebGLProgram, names: string[]): UniformMap =>
    Object.fromEntries(names.map((n) => [n, gl.getUniformLocation(prog, n)]));

  meadowRuntime.gl = gl;
  meadowRuntime.simProg = simProg;
  meadowRuntime.drawProg = drawProg;
  meadowRuntime.chalkProg = chalkProg;
  meadowRuntime.washProg = washProg;
  meadowRuntime.simVao = simVao;
  meadowRuntime.drawVao = drawVao;
  meadowRuntime.chalkVao = chalkVao;
  meadowRuntime.washVao = washVao;
  meadowRuntime.stripBuf = stripBuf;
  meadowRuntime.bladeBuf = bladeBuf;
  meadowRuntime.chalkBuf = chalkBuf;
  meadowRuntime.washBuf = washBuf;
  meadowRuntime.stateBuf = stateBuf;
  meadowRuntime.canopyTex = canopyTex;
  meadowRuntime.textTex = textTex;
  meadowRuntime.simU = U(simProg, [
    "u_t",
    "u_dt",
    "u_amp",
    "u_aspect",
    "u_ptrPos",
    "u_ptrVel",
    "u_ptrActive",
  ]);
  meadowRuntime.drawU = U(drawProg, [
    "u_canopy",
    "u_textMask",
    "u_t",
    "u_amp",
    "u_aspect",
    "u_pxH",
    "u_titleAlpha",
    "u_titleRect",
    "u_d",
    "u_m",
    "u_l",
    "u_ptrPos",
    "u_ptrActive",
    "u_dpr",
    "u_densityComp",
  ]);
  meadowRuntime.chalkU = U(chalkProg, [
    "u_textMask",
    "u_titleRect",
    "u_chalk",
    "u_t",
    "u_aspect",
    "u_pxH",
    "u_titleAlpha",
    "u_ptrPos",
    "u_ptrActive",
    "u_dpr",
  ]);
  meadowRuntime.washU = U(washProg, ["u_veil", "u_veilAlpha"]);

  gl.enable(gl.BLEND);
  gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
  meadowRuntime.mode = "webgl2";
  window.__meadowMode = "webgl2";
  return true;
}

function disposeMeadowWebGL(canvas: HTMLCanvasElement): void {
  const gl = meadowRuntime.gl;
  if (gl) {
    for (const tex of [meadowRuntime.canopyTex, meadowRuntime.textTex]) {
      if (tex) gl.deleteTexture(tex);
    }
    for (const buf of [
      meadowRuntime.stripBuf,
      meadowRuntime.bladeBuf,
      meadowRuntime.chalkBuf,
      meadowRuntime.washBuf,
      meadowRuntime.stateBuf[0],
      meadowRuntime.stateBuf[1],
    ]) {
      if (buf) gl.deleteBuffer(buf);
    }
    for (const vao of [
      meadowRuntime.simVao[0],
      meadowRuntime.simVao[1],
      meadowRuntime.drawVao[0],
      meadowRuntime.drawVao[1],
      meadowRuntime.chalkVao,
      meadowRuntime.washVao,
    ]) {
      if (vao) gl.deleteVertexArray(vao);
    }
    for (const prog of [
      meadowRuntime.simProg,
      meadowRuntime.drawProg,
      meadowRuntime.chalkProg,
      meadowRuntime.washProg,
    ]) {
      if (prog) gl.deleteProgram(prog);
    }
  }
  releaseWebGLCanvas(canvas, gl);
  meadowRuntime.gl = null;
  meadowRuntime.simProg = null;
  meadowRuntime.drawProg = null;
  meadowRuntime.chalkProg = null;
  meadowRuntime.washProg = null;
  meadowRuntime.simVao = [null, null];
  meadowRuntime.drawVao = [null, null];
  meadowRuntime.chalkVao = null;
  meadowRuntime.washVao = null;
  meadowRuntime.stripBuf = null;
  meadowRuntime.bladeBuf = null;
  meadowRuntime.chalkBuf = null;
  meadowRuntime.washBuf = null;
  meadowRuntime.stateBuf = [null, null];
  meadowRuntime.canopyTex = null;
  meadowRuntime.textTex = null;
  meadowRuntime.simU = {};
  meadowRuntime.drawU = {};
  meadowRuntime.chalkU = {};
  meadowRuntime.washU = {};
  meadowRuntime.curState = 0;
  meadowRuntime.simT = null;
  meadowRuntime.simAcc = 0;
  meadowRuntime.lastTimeSec = null;
  meadowRuntime.lastActiveBlades = 0;
  meadowRuntime.lastDrawMs = 0;
  meadowRuntime.lastStaticKey = "";
  meadowRuntime.blades2d = null;
  meadowRuntime.softwareGl = false;
  meadowRuntime.mode = "none";
  window.__meadowMode = undefined;
}

function stepMeadowSim(
  steps: number,
  aspect: number,
  amp: number,
  ptrM: { x: number; y: number },
  ptrVelM: { x: number; y: number },
  ptrActive: number,
  bladeCount: number,
  simDt = MEADOW_SIM_DT,
): void {
  const gl = meadowRuntime.gl;
  if (!gl || steps <= 0) return;
  const count = Math.max(1, Math.min(MEADOW_MAX_BLADES, bladeCount || MEADOW_MAX_BLADES));
  gl.useProgram(meadowRuntime.simProg);
  const S = meadowRuntime.simU;
  gl.uniform1f(S.u_dt, simDt);
  gl.uniform1f(S.u_amp, amp);
  gl.uniform1f(S.u_aspect, aspect);
  gl.uniform2f(S.u_ptrPos, ptrM.x, ptrM.y);
  gl.uniform2f(S.u_ptrVel, ptrVelM.x, ptrVelM.y);
  gl.uniform1f(S.u_ptrActive, ptrActive);
  gl.enable(gl.RASTERIZER_DISCARD);
  for (let i = 0; i < steps; i++) {
    gl.uniform1f(S.u_t, meadowRuntime.simT ?? 0);
    gl.bindVertexArray(meadowRuntime.simVao[meadowRuntime.curState]);
    gl.bindBufferBase(
      gl.TRANSFORM_FEEDBACK_BUFFER,
      0,
      meadowRuntime.stateBuf[1 - meadowRuntime.curState],
    );
    gl.beginTransformFeedback(gl.POINTS);
    gl.drawArrays(gl.POINTS, 0, count);
    gl.endTransformFeedback();
    gl.bindBufferBase(gl.TRANSFORM_FEEDBACK_BUFFER, 0, null);
    meadowRuntime.curState = 1 - meadowRuntime.curState;
    meadowRuntime.simT = (meadowRuntime.simT ?? 0) + simDt;
  }
  gl.bindVertexArray(null);
  gl.disable(gl.RASTERIZER_DISCARD);
}

export function drawFlowingMeadow2D(
  canvas: HTMLCanvasElement,
  polarity: "light" | "dark",
  ts: number,
  calm: number,
  withTitle: boolean,
): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
  const w = canvas.clientWidth || window.innerWidth;
  const h = canvas.clientHeight || window.innerHeight;
  if (w <= 0 || h <= 0) return;
  if (canvas.width !== Math.floor(w * dpr) || canvas.height !== Math.floor(h * dpr)) {
    canvas.width = Math.floor(w * dpr);
    canvas.height = Math.floor(h * dpr);
  }

  if (!meadowRuntime.blades2d) {
    let s = 918273;
    const rnd = () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296);
    meadowRuntime.blades2d = Array.from({ length: 7200 }, () => ({
      x: rnd(),
      y: rnd(),
      r0: rnd(),
      r1: rnd(),
      r2: rnd(),
      r3: rnd(),
    }));
  }

  const pal = MEADOW_PALETTES[polarity];
  const t = ts * 0.0004 * (1 - calm * 0.55);
  ctx.save();
  ctx.scale(dpr, dpr);

  ctx.fillStyle = `rgb(${pal.paperRgb.join(",")})`;
  ctx.fillRect(0, 0, w, h);

  const blades = meadowRuntime.blades2d;
  const active2dCount = Math.max(
    2400,
    Math.min(blades.length, Math.round(3600 * (w / h / MEADOW_REF_ASPECT))),
  );
  const diagLen = Math.max(12, Math.min(w, h) * 0.095);
  ctx.lineCap = "round";
  for (let i = 0; i < active2dCount; i++) {
    const b = blades[i];
    const bx = b.x * w;
    const by = b.y * h;
    const canopy =
      0.5 +
      0.24 * Math.sin(b.x * 4.2 + b.y * 2.1 - t * 0.45) +
      0.2 * Math.cos(b.x * 2.6 - b.y * 5.0 + t * 0.35) +
      (b.y - 0.35) * 0.36 +
      (b.r0 - 0.5) * 0.24;
    const qIdx = Math.min(3, Math.max(0, Math.floor(Math.max(0, Math.min(0.999, canopy)) * 4)));
    const colorIdx = Math.min(4, qIdx + (b.r2 > 0.68 ? 1 : 0));
    const sway = Math.sin(t * 1.45 + b.x * 5.4 + b.y * 2.2) * 0.11;
    const ang = -0.82 + (b.r1 - 0.5) * 0.44 + sway;
    const len = diagLen * (0.62 + 0.72 * b.r3);
    const mx = bx + Math.cos(ang - 0.12 * (b.r2 - 0.5)) * (len * 0.5);
    const my = by + Math.sin(ang - 0.12 * (b.r2 - 0.5)) * (len * 0.5);
    ctx.strokeStyle = pal.stops[colorIdx];
    ctx.lineWidth = 1.2 + b.r0 * 1.4;
    ctx.globalAlpha = 0.76 + b.r3 * 0.14;
    ctx.beginPath();
    ctx.moveTo(bx - Math.cos(ang) * len * 0.48, by - Math.sin(ang) * len * 0.48);
    ctx.quadraticCurveTo(mx, my, bx + Math.cos(ang) * len * 0.48, by + Math.sin(ang) * len * 0.48);
    ctx.stroke();
  }

  ctx.fillStyle = `rgb(${pal.paperRgb.join(",")})`;
  const dots = Math.min(320, Math.floor((w * h) / 340));
  for (let i = 0; i < dots; i++) {
    const dx = (i * 733) % Math.max(1, Math.floor(w));
    const dy = (i * 491) % Math.max(1, Math.floor(h));
    ctx.globalAlpha = 0.18 + (i % 4) * 0.07;
    ctx.fillRect(dx, dy, 1.0, 1.0);
  }

  if (withTitle) {
    const isPreview = h < 360;
    const fontSize = isPreview
      ? Math.max(22, Math.min(34, Math.floor(w * 0.11)))
      : Math.max(26, Math.min(58, Math.floor(Math.min(w * 0.22, h * 0.42))));
    ctx.globalAlpha = 0.94;
    ctx.font = `800 ${fontSize}px "Geist Variable", "Geist", sans-serif`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillStyle = pal.rimColor;
    const letters = ["R", "L", "A"];
    const gap = fontSize * 0.34;
    const archDy = [fontSize * 0.065, -fontSize * 0.045, fontSize * 0.065];
    const archRot = [-0.131, 0, 0.131];
    const widths = letters.map((c) => ctx.measureText(c).width);
    const tot = widths.reduce((a, b) => a + b, 0) + gap * 2;
    let cx = w * 0.5 - tot * 0.5;
    const baseY = isPreview ? 38 : h * 0.52;
    letters.forEach((l, i) => {
      const lx = cx + widths[i] * 0.5;
      const ly = baseY + archDy[i];
      ctx.save();
      ctx.translate(lx, ly);
      ctx.rotate(archRot[i]);
      ctx.fillText(l, 0, 0);
      ctx.restore();
      cx += widths[i] + gap;
    });
  }

  if (calm > 0.01) {
    const cw = pal.calmWash.map((v: number) => Math.round(v * 255)).join(",");
    ctx.globalAlpha = Math.min(0.52, calm * 0.45);
    ctx.fillStyle = `rgb(${cw})`;
    ctx.fillRect(0, 0, w, h);
  }
  ctx.restore();
}

function tickMeadowFull(ts: number): void {
  const s = getState();
  const canvas = document.getElementById("living-meadow-canvas") as HTMLCanvasElement | null;
  if (!canvas || s.preferences.visual_theme !== "meadow" || !isWindowVisible()) {
    meadowRuntime.rafId = null;
    return;
  }

  const isHome = s.view === "studio" && s.fieldMode === "home" && !s.search.trim();
  const isField = s.view === "studio" && !isHome;
  const targetCalm = s.view === "reading" ? 0.65 : isField ? 0.55 : 0.0;
  const targetTitleAlpha = s.view === "studio" && !isField ? 1.0 : 0.0;
  const continuous = canAnimateBackground(s.preferences.bg_motion, s.view);
  const settling =
    s.view === "reading" &&
    isWindowFocused() &&
    !isReducedMotion() &&
    (Math.abs(meadowRuntime.calmCur - targetCalm) > 0.015 ||
      Math.abs(meadowRuntime.titleAlphaCur - targetTitleAlpha) > 0.015);

  if (continuous || settling) {
    const baseInterval = getBgFrameIntervalMs("meadow", {
      isHome,
      pointerActive: meadowRuntime.ptrNorm.active > 0.15,
    });
    const minInterval = meadowRuntime.softwareGl ? Math.max(95, baseInterval) : baseInterval;
    if (meadowRuntime.lastDrawMs > 0 && ts - meadowRuntime.lastDrawMs < minInterval) {
      meadowRuntime.rafId = requestAnimationFrame(tickMeadowFull);
      return;
    }
    meadowRuntime.lastDrawMs = ts;
  }

  const viewW = Math.max(1, canvas.clientWidth || window.innerWidth);
  const viewH = Math.max(1, canvas.clientHeight || window.innerHeight);
  const dpr = Math.min(window.devicePixelRatio || 1, 1.25);
  const cw = Math.max(1, Math.floor(viewW * dpr));
  const ch = Math.max(1, Math.floor(viewH * dpr));
  const aspect = viewW / viewH;

  const nowSec = ts * 0.001;
  const fdt =
    meadowRuntime.lastTimeSec === null
      ? MEADOW_SIM_DT
      : Math.min(0.08, Math.max(0.0, nowSec - meadowRuntime.lastTimeSec));
  meadowRuntime.lastTimeSec = nowSec;

  if (continuous || settling) {
    const uiLerp = 1 - Math.exp(-Math.max(fdt, 0.016) / 0.1);
    meadowRuntime.calmCur += (targetCalm - meadowRuntime.calmCur) * uiLerp;
    meadowRuntime.titleAlphaCur += (targetTitleAlpha - meadowRuntime.titleAlphaCur) * uiLerp;
    if (Math.abs(meadowRuntime.calmCur - targetCalm) < 0.01) meadowRuntime.calmCur = targetCalm;
    if (Math.abs(meadowRuntime.titleAlphaCur - targetTitleAlpha) < 0.01) {
      meadowRuntime.titleAlphaCur = targetTitleAlpha;
    }
  } else {
    meadowRuntime.calmCur = targetCalm;
    meadowRuntime.titleAlphaCur = targetTitleAlpha;
  }

  const spacer = document.getElementById("meadow-title-spacer");
  if (spacer && targetTitleAlpha > 0.5) {
    const rect = spacer.getBoundingClientRect();
    if (rect.width > 40 && rect.height > 20) {
      meadowRuntime.lastTitleRect = {
        left: rect.left,
        top: rect.top,
        width: rect.width,
        height: rect.height,
      };
    }
  }
  meadowRuntime.stir *= Math.exp(-fdt / 5.0);
  const targetAmp = (1.0 + meadowRuntime.stir) * (1.0 - 0.62 * meadowRuntime.calmCur);
  meadowRuntime.ampCur += (targetAmp - meadowRuntime.ampCur) * (1 - Math.exp(-fdt / 0.45));

  const ptr = meadowRuntime.ptrNorm;
  ptr.active *= Math.exp(-fdt / 0.36);
  const ptrM = { x: ptr.x * aspect, y: ptr.y };
  const ptrVelM = { x: ptr.vx * aspect, y: ptr.vy };
  ptr.vx *= 0.8;
  ptr.vy *= 0.8;

  const polarity = s.preferences.theme === "dark" ? "dark" : "light";
  const staticKey = `meadow:${polarity}:${s.view}:${s.fieldMode}:${s.preferences.bg_motion}:${cw}x${ch}`;

  if (initMeadowWebGL(canvas) && meadowRuntime.gl) {
    const gl = meadowRuntime.gl;
    if (canvas.width !== cw || canvas.height !== ch) {
      canvas.width = cw;
      canvas.height = ch;
    }
    gl.viewport(0, 0, cw, ch);

    const idealBlades = Math.round(MEADOW_REF_BLADES * (aspect / MEADOW_REF_ASPECT));
    let activeBlades = Math.max(48000, Math.min(MEADOW_MAX_BLADES, idealBlades));
    if (meadowRuntime.softwareGl) {
      activeBlades = Math.min(activeBlades, 32000);
    }
    const densityComp = Math.max(1.0, Math.min(2.6, idealBlades / activeBlades));

    if (meadowRuntime.simT === null) {
      meadowRuntime.simT = 0;
      meadowRuntime.clockSec = 0;
      meadowRuntime.simAcc = 0;
      stepMeadowSim(38, aspect, meadowRuntime.ampCur, ptrM, ptrVelM, ptr.active, MEADOW_MAX_BLADES);
      meadowRuntime.clockSec = meadowRuntime.simT;
    } else if (continuous || settling) {
      if (
        meadowRuntime.lastActiveBlades > 0 &&
        activeBlades > meadowRuntime.lastActiveBlades * 1.1
      ) {
        stepMeadowSim(12, aspect, meadowRuntime.ampCur, ptrM, ptrVelM, ptr.active, activeBlades);
      }
      const stepFdt = Math.min(0.05, fdt);
      const simDt = Math.min(0.034, Math.max(0.008, stepFdt));
      meadowRuntime.clockSec += simDt;
      stepMeadowSim(1, aspect, meadowRuntime.ampCur, ptrM, ptrVelM, ptr.active, activeBlades, simDt);
    }
    meadowRuntime.lastActiveBlades = activeBlades;

    const pal = MEADOW_PALETTES[polarity];
    gl.clearColor(pal.clearRgb[0], pal.clearRgb[1], pal.clearRgb[2], 1.0);
    gl.clear(gl.COLOR_BUFFER_BIT);

    const tr = meadowRuntime.lastTitleRect;
    const trNorm = [tr.left / viewW, tr.top / viewH, tr.width / viewW, tr.height / viewH];

    gl.useProgram(meadowRuntime.drawProg);
    const D = meadowRuntime.drawU;
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, meadowRuntime.canopyTex);
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, meadowRuntime.textTex);
    gl.uniform1i(D.u_canopy, 0);
    gl.uniform1i(D.u_textMask, 1);
    gl.uniform1f(D.u_t, meadowRuntime.clockSec);
    gl.uniform1f(D.u_amp, meadowRuntime.ampCur);
    gl.uniform1f(D.u_aspect, aspect);
    gl.uniform1f(D.u_pxH, ch);
    gl.uniform1f(D.u_dpr, dpr);
    gl.uniform1f(D.u_densityComp, densityComp);
    gl.uniform1f(D.u_titleAlpha, meadowRuntime.titleAlphaCur);
    gl.uniform4f(D.u_titleRect, trNorm[0], trNorm[1], trNorm[2], trNorm[3]);
    gl.uniform3fv(D.u_d, pal.d);
    gl.uniform3fv(D.u_m, pal.m);
    gl.uniform3fv(D.u_l, pal.l);
    gl.uniform2f(D.u_ptrPos, ptrM.x, ptrM.y);
    gl.uniform1f(D.u_ptrActive, ptr.active);
    gl.bindVertexArray(meadowRuntime.drawVao[meadowRuntime.curState]);
    gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, (MEADOW_SEGS + 1) * 2, activeBlades);

    if (meadowRuntime.titleAlphaCur > 0.01) {
      gl.useProgram(meadowRuntime.chalkProg);
      const C = meadowRuntime.chalkU;
      gl.activeTexture(gl.TEXTURE1);
      gl.bindTexture(gl.TEXTURE_2D, meadowRuntime.textTex);
      gl.uniform1i(C.u_textMask, 1);
      gl.uniform4f(C.u_titleRect, trNorm[0], trNorm[1], trNorm[2], trNorm[3]);
      gl.uniform3fv(C.u_chalk, pal.chalkRgb);
      gl.uniform1f(C.u_t, meadowRuntime.clockSec);
      gl.uniform1f(C.u_aspect, aspect);
      gl.uniform1f(C.u_pxH, ch);
      gl.uniform1f(C.u_dpr, dpr);
      gl.uniform1f(C.u_titleAlpha, meadowRuntime.titleAlphaCur);
      gl.uniform2f(C.u_ptrPos, ptrM.x, ptrM.y);
      gl.uniform1f(C.u_ptrActive, ptr.active);
      gl.bindVertexArray(meadowRuntime.chalkVao);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, (MEADOW_SEGS + 1) * 2, MEADOW_CHALK_BLADES);
    }

    if (meadowRuntime.calmCur > 0.01) {
      const intenFactor = Math.max(0, Math.min(1, s.preferences.bg_motion / 0.4));
      const veilAlpha = Math.max(
        0,
        Math.min(0.52, meadowRuntime.calmCur * (0.46 - 0.24 * intenFactor)),
      );
      gl.useProgram(meadowRuntime.washProg);
      gl.uniform3fv(meadowRuntime.washU.u_veil, pal.veilRgb);
      gl.uniform1f(meadowRuntime.washU.u_veilAlpha, veilAlpha);
      gl.bindVertexArray(meadowRuntime.washVao);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }
    gl.bindVertexArray(null);
  } else {
    drawFlowingMeadow2D(canvas, polarity, ts, meadowRuntime.calmCur, meadowRuntime.titleAlphaCur > 0.35);
  }
  meadowRuntime.lastStaticKey = staticKey;

  if (continuous || settling) {
    meadowRuntime.rafId = requestAnimationFrame(tickMeadowFull);
  } else {
    meadowRuntime.rafId = null;
  }
}

export function syncMeadowHero(): void {
  const canvas = document.getElementById("living-meadow-canvas") as HTMLCanvasElement | null;
  if (!canvas) return;
  const s = getState();
  if (s.preferences.visual_theme !== "meadow") {
    if (meadowRuntime.rafId !== null) {
      cancelAnimationFrame(meadowRuntime.rafId);
      meadowRuntime.rafId = null;
    }
    disposeMeadowWebGL(canvas);
    return;
  }
  if (!isWindowVisible() || isWebGLDeferred()) {
    if (meadowRuntime.rafId !== null) {
      cancelAnimationFrame(meadowRuntime.rafId);
      meadowRuntime.rafId = null;
    }
    return;
  }
  canvas.style.removeProperty("opacity");

  const isHome = s.view === "studio" && s.fieldMode === "home" && !s.search.trim();
  const isField = s.view === "studio" && !isHome;
  const targetCalm = s.view === "reading" ? 0.65 : isField ? 0.55 : 0.0;
  const targetTitleAlpha = s.view === "studio" && !isField ? 1.0 : 0.0;
  const continuous = canAnimateBackground(s.preferences.bg_motion, s.view);
  const settling =
    s.view === "reading" &&
    isWindowFocused() &&
    !isReducedMotion() &&
    (Math.abs(meadowRuntime.calmCur - targetCalm) > 0.015 ||
      Math.abs(meadowRuntime.titleAlphaCur - targetTitleAlpha) > 0.015);

  if (continuous || settling) {
    if (meadowRuntime.rafId === null) {
      meadowRuntime.lastTimeSec = null;
      meadowRuntime.rafId = requestAnimationFrame(tickMeadowFull);
    }
    return;
  }

  if (meadowRuntime.rafId !== null) {
    cancelAnimationFrame(meadowRuntime.rafId);
    meadowRuntime.rafId = null;
  }
  const viewW = Math.max(1, canvas.clientWidth || window.innerWidth);
  const viewH = Math.max(1, canvas.clientHeight || window.innerHeight);
  const dpr = Math.min(window.devicePixelRatio || 1, 1.25);
  const cw = Math.max(1, Math.floor(viewW * dpr));
  const ch = Math.max(1, Math.floor(viewH * dpr));
  const polarity = s.preferences.theme === "dark" ? "dark" : "light";
  const staticKey = `meadow:${polarity}:${s.view}:${s.fieldMode}:${s.preferences.bg_motion}:${cw}x${ch}`;
  if (meadowRuntime.lastStaticKey !== staticKey) {
    tickMeadowFull(performance.now());
  }
}
