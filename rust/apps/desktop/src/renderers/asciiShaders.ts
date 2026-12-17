export const ASCII_CELL_W = 5;
export const ASCII_CELL_H = 7;
export const ASCII_BINS = 8;
export const ASCII_RAMP = " .:-+=o*#@";
export const ASCII_BITMAPS_5X7: Record<string, string[]> = {
  " ": [".....", ".....", ".....", ".....", ".....", ".....", "....."],
  ".": [".....", ".....", ".....", ".....", ".....", "..#..", "....."],
  ":": [".....", ".....", "..#..", ".....", ".....", "..#..", "....."],
  "-": [".....", ".....", ".....", ".###.", ".....", ".....", "....."],
  "+": [".....", ".....", "..#..", ".###.", "..#..", ".....", "....."],
  "=": [".....", ".....", ".###.", ".....", ".###.", ".....", "....."],
  "o": [".....", ".....", "..##.", ".#..#", ".#..#", "..##.", "....."],
  "*": [".....", "..#..", "#.#.#", ".###.", "#.#.#", "..#..", "....."],
  "#": [".....", ".#.#.", "#####", ".#.#.", "#####", ".#.#.", "....."],
  "@": ["..##.", ".#..#", ".#.##", ".#.##", ".#...", "..###", "....."]
};

export const KOI_GLYPH_CHARS = " .':;!toxX%S8#@W";

export const KOI_BODY_PROFILE = [
  [0.00, 0.000], [0.03, 0.022], [0.07, 0.037], [0.13, 0.050],
  [0.20, 0.059], [0.27, 0.062], [0.35, 0.059], [0.44, 0.053],
  [0.53, 0.044], [0.62, 0.034], [0.71, 0.025], [0.78, 0.017],
  [0.83, 0.011], [0.86, 0.003]
];

export const TAU = Math.PI * 2;

export const ASCII_QUAD_VERT = `#version 300 es
precision highp float;
in vec2 a_pos;
out vec2 v_uv;
void main() {
  v_uv = a_pos * 0.5 + 0.5;
  gl_Position = vec4(a_pos, 0.999, 1.0);
}`;

export const GRASS_COMMON_GLSL = `
      uniform sampler2D u_img, u_map;
      uniform vec2 u_res, u_wind, u_ptrUv;
      uniform vec3 u_sheen;
      uniform float u_t, u_light, u_amp, u_dark, u_ptrActive, u_aspect;
      const float TAU = 6.28318530718;
      float hash2(vec2 p) { p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
      float pnoise(vec2 p, vec2 per) {
        vec2 i = floor(p), f = fract(p), u = f * f * (3.0 - 2.0 * f);
        return mix(mix(hash2(mod(i, per)), hash2(mod(i + vec2(1.0, 0.0), per)), u.x),
                   mix(hash2(mod(i + vec2(0.0, 1.0), per)), hash2(mod(i + vec2(1.0, 1.0), per)), u.x), u.y);
      }
      float pfbm(vec2 p, vec2 per) {
        float s = 0.0, a = 0.5;
        for (int i = 0; i < 4; i++) { s += a * pnoise(p, per); p *= 2.0; per *= 2.0; a *= 0.5; }
        return s / 0.9375;
      }
      vec3 toLin(vec3 c) { return pow(max(c, 0.0), vec3(2.2)); }
      vec2 isoOf(vec2 uv) { return vec2(uv.x * u_aspect, uv.y); }
      vec2 windFrame(vec2 q) { return vec2(dot(q, u_wind), dot(q, vec2(-u_wind.y, u_wind.x))); }
      vec3 sunDir() {
        float az = u_light + 0.65 * sin(TAU * u_t) + 0.14 * sin(TAU * 2.0 * u_t + 1.3);
        float el = 0.8 + 0.22 * sin(TAU * u_t + 2.1);
        return normalize(vec3(cos(az), sin(az), el));
      }
      float sunPool(vec2 rq) {
        return smoothstep(0.32, 0.72, pfbm(rq * 1.3 + vec2(0.0, 5.1) - vec2(2.0 * u_t, 0.0), vec2(2.0, 1000.0)));
      }
      vec3 poolTint(float sun) {
        vec3 shade = u_dark > 0.5 ? vec3(0.24, 0.36, 0.31) : vec3(0.56, 0.72, 0.55);
        vec3 lit = u_dark > 0.5 ? vec3(0.90, 1.02, 0.86) : vec3(1.26, 1.24, 0.98);
        return mix(shade, lit, sun);
      }
      float relight(vec2 uv) {
        vec2 px = 5.0 / max(u_res, vec2(1.0));
        vec4 l = texture(u_map, uv - vec2(px.x, 0.0)), r = texture(u_map, uv + vec2(px.x, 0.0));
        vec4 d = texture(u_map, uv - vec2(0.0, px.y)), u = texture(u_map, uv + vec2(0.0, px.y));
        vec3 N = normalize(vec3((l.r - r.r) * 7.0 + (l.g - r.g) * 2.5, (d.r - u.r) * 7.0 + (d.g - u.g) * 2.5, 1.0));
        vec3 L0 = normalize(vec3(cos(u_light), sin(u_light), 0.75));
        return clamp((0.3 + max(dot(N, sunDir()), 0.0)) / (0.3 + max(dot(N, L0), 0.0)), 0.5, 2.0);
      }
    `;

export const GRASS_GROUND_FRAG = `#version 300 es
precision highp float;
${GRASS_COMMON_GLSL}
in vec2 v_uv;
layout(location = 0) out vec4 o_col;
layout(location = 1) out vec4 o_dir;
void main() {
  vec3 c = toLin(textureLod(u_img, v_uv, 1.5).rgb) * (u_dark > 0.5 ? 0.34 : 0.62);
  c *= poolTint(sunPool(windFrame(isoOf(v_uv))));
  o_col = vec4(clamp(c * 0.5, 0.0, 1.0), 1.0);
  o_dir = vec4(0.5, 0.5, 0.0, 0.0);
}`;

export const GRASS_STRAND_VERT = `#version 300 es
precision highp float;
${GRASS_COMMON_GLSL}
in vec2 a_strand;
in vec2 a_root;
in vec4 a_param;
in float a_depth;
out vec2 v_restUv;
out vec2 v_dir;
out float v_s, v_side, v_gust, v_ptrProx;
const int SEG = 6;
void main() {
  vec4 m = texture(u_map, a_root);
  vec2 q = isoOf(a_root), rq = windFrame(q);
  vec2 sv = m.ba * 2.0 - 1.0;
  float th = 0.5 * atan(sv.y, sv.x);
  vec2 d = vec2(cos(th), sin(th));
  if (dot(d, u_wind) < -0.25) d = -d;
  float windAng = atan(u_wind.y, u_wind.x);
  float combed = length(sv) > 1e-4 ? atan(d.y, d.x) : windAng;
  float rosette = (fract(a_param.z * 1.731) - 0.5) * 1.35 + (fract(a_param.w * 2.41) - 0.5) * 0.65;
  float base = mix(windAng + rosette, combed + rosette * 0.35, smoothstep(0.04, 0.32, length(sv)));

  float swirl = (pfbm(q * 1.65 + vec2(u_t * 1.8, -u_t * 1.3), vec2(4.0, 4.0)) - 0.5) * 1.35;
  float sub = pfbm(rq * 2.2 - vec2(6.0 * u_t, 0.0), vec2(4.0, 1000.0)) * 2.0 - 1.0;
  float lean = 0.26 * sin(TAU * u_t);
  float wave2 = sin(TAU * (0.95 * rq.y - 0.65 * rq.x) - TAU * 1.6 * u_t + sub * 1.4);
  float gust = smoothstep(0.22, 0.90, (0.5 + 0.5 * sin(TAU * 1.6 * rq.x - TAU * 2.0 * u_t + swirl * 0.7))
               * (0.5 + 0.9 * pfbm(rq * 4.0 - vec2(6.0 * u_t, 0.0), vec2(8.0, 1000.0))));
  float amp = (1.0 + 0.58 * gust) * u_amp;
  float own = 0.14 * sin(TAU * 4.0 * u_t + a_param.z) + 0.07 * sin(TAU * 7.0 * u_t + a_param.z * 1.7);

  // Gentle cursor breeze bend
  float ptrBend = 0.0;
  float ptrProx = 0.0;
  if (u_ptrActive > 0.01) {
    vec2 dv = q - isoOf(u_ptrUv);
    float dist = length(dv);
    if (dist < 0.18) ptrBend = (1.0 - smoothstep(0.0, 0.18, dist)) * u_ptrActive * 0.75 * sign(dv.x + 0.001);
    if (dist < 0.22) ptrProx = (1.0 - smoothstep(0.0, 0.22, dist)) * u_ptrActive;
  }

  float varKind = fract(a_param.z * 7.13 + a_param.x * 13.7);
  float lenScale = mix(0.65, 1.55, varKind);
  float L = a_param.x * 1.32 * lenScale * (0.78 + 0.52 * m.g);
  float W = max(a_param.y * (2.35 - 0.55 * varKind), 2.2 / max(u_res.y, 1.0));
  int seg = int(a_strand.y + 0.5);
  float sHere = a_strand.y / float(SEG);
  vec2 posUv = a_root, restUv = a_root;
  float angHere = base, restHere = base;
  for (int i = 0; i <= SEG; i++) {
    float s = i == seg ? sHere : (float(i) + 0.5) / float(SEG);
    float wave = sin(TAU * (1.25 * rq.x + 0.3 * rq.y) - TAU * 2.0 * (u_t - 0.03 * s) + 2.0 * sub);
    float heading = 0.46 * wave + 0.26 * wave2 + 0.28 * sub + swirl + lean;
    float bend = clamp(heading * amp * 0.78 + own * 0.80 + ptrBend, -1.35, 1.35) * pow(max(s, 1e-4), 1.15);
    float ra = base + a_param.w * 1.65 * s;
    if (i == seg) { angHere = ra + bend; restHere = ra; break; }
    posUv += vec2(cos(ra + bend) / u_aspect, sin(ra + bend)) * (L / float(SEG));
    restUv += vec2(cos(ra) / u_aspect, sin(ra)) * (L / float(SEG));
  }
  vec2 dir = vec2(cos(angHere), sin(angHere)), rdir = vec2(cos(restHere), sin(restHere));
  float side = 0.5 * W * (1.0 - 0.68 * sHere) * a_strand.x;
  posUv += vec2(-dir.y / u_aspect, dir.x) * side;
  restUv += vec2(-rdir.y / u_aspect, rdir.x) * side;
  v_restUv = restUv;
  v_dir = dir;
  v_s = sHere;
  v_side = a_strand.x;
  v_gust = gust;
  v_ptrProx = ptrProx;
  float z = 0.9 - 0.85 * (0.65 * m.g + 0.35 * a_depth);
  gl_Position = vec4(posUv * 2.0 - 1.0, z, 1.0);
}`;

export const GRASS_STRAND_FRAG = `#version 300 es
precision highp float;
${GRASS_COMMON_GLSL}
in vec2 v_restUv;
in vec2 v_dir;
in float v_s, v_side, v_gust, v_ptrProx;
layout(location = 0) out vec4 o_col;
layout(location = 1) out vec4 o_dir;
void main() {
  float s = clamp(v_s, 0.0, 1.0);
  vec3 c = toLin(texture(u_img, v_restUv).rgb);
  if (u_dark > 0.5) c *= vec3(0.46, 0.62, 0.52);
  c *= mix(0.72, 1.18, pow(max(s, 1e-4), 0.6)) * (1.0 - 0.22 * v_side * v_side);
  vec2 uv = gl_FragCoord.xy / max(u_res, vec2(1.0));
  float sun = sunPool(windFrame(isoOf(uv)));
  c *= mix(1.0, relight(v_restUv), 0.7) * poolTint(sun);

  vec3 T = normalize(vec3(v_dir, 0.55));
  vec3 H = normalize(sunDir() + vec3(0.0, 0.0, 1.0));
  float th = dot(T, H);
  float glint = pow(sqrt(max(0.0, 1.0 - th * th)), 70.0) * smoothstep(0.2, 1.0, s);
  vec3 lightCol = (u_dark > 0.5 ? vec3(0.68, 0.88, 0.72) : vec3(0.96, 0.92, 0.72)) * (0.35 + 0.65 * sun);
  c += lightCol * glint * (0.10 + 0.24 * v_gust) * (0.24 + dot(c, vec3(1.5)));
  c += u_sheen * v_gust * sun * s * (u_dark > 0.5 ? 0.16 : 0.30);

  vec2 d = normalize(v_dir + vec2(1e-5, 0.0));
  float w = 0.4 + s;
  float reveal = clamp(sun * 0.74 + v_gust * 0.40 + smoothstep(0.40, 1.0, s) * 0.22 + v_ptrProx * 0.65, 0.0, 1.0);
  o_col = vec4(clamp(c * 0.5, 0.0, 1.0), 1.0);
  o_dir = vec4(0.5 + 0.5 * (d.x * d.x - d.y * d.y), 0.5 + 0.5 * (2.0 * d.x * d.y), clamp(w * 0.5, 0.0, 1.0), reveal);
}`;

export const GRASS_REDUCE_FRAG = `#version 300 es
precision highp float;
uniform sampler2D u_colTex, u_dirTex;
layout(location = 0) out vec4 o_col;
layout(location = 1) out vec4 o_flow;
void main() {
  ivec2 base = ivec2(floor(gl_FragCoord.xy)) * 3;
  vec3 sum = vec3(0.0), mx = vec3(0.0);
  vec2 dSum = vec2(0.0);
  float wSum = 0.0, revSum = 0.0;
  for (int y = 0; y < 3; y++) for (int x = 0; x < 3; x++) {
    ivec2 p = base + ivec2(x, y);
    vec3 c = texelFetch(u_colTex, p, 0).rgb * 2.0;
    vec4 dr = texelFetch(u_dirTex, p, 0);
    float w = dr.b * 2.0;
    sum += c;
    mx = max(mx, c);
    dSum += (dr.rg * 2.0 - 1.0) * w;
    revSum += dr.a * w;
    wSum += w;
  }
  float coh = wSum > 1e-4 ? length(dSum) / wSum : 0.0;
  float cover = wSum / 9.0;
  vec2 dirUnit = length(dSum) > 1e-4 ? normalize(dSum) : vec2(1.0, 0.0);
  float conf = clamp(coh * smoothstep(0.15, 0.60, cover), 0.0, 1.0);
  float avgRev = wSum > 1e-4 ? revSum / wSum : 0.0;
  float presence = smoothstep(0.24, 0.78, avgRev * (0.55 + 0.45 * smoothstep(0.12, 0.55, cover)));
  vec3 col = mix(sum / 9.0, mx, 0.06);
  o_col = vec4(clamp(col * 0.5, 0.0, 1.0), 1.0);
  o_flow = vec4(dirUnit * 0.5 + 0.5, conf, presence);
}`;

export const OCEAN_CELL_FRAG = `#version 300 es
precision highp float;
uniform vec2 u_grid, u_res, u_ptrUv;
uniform float u_timeSec, u_dark, u_ptrActive;
layout(location = 0) out vec4 o_col;
layout(location = 1) out vec4 o_flow;

float hashO(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123); }
float noiseO(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(hashO(i), hashO(i + vec2(1.0, 0.0)), f.x),
             mix(hashO(i + vec2(0.0, 1.0)), hashO(i + vec2(1.0, 1.0)), f.x), f.y);
}

vec3 evalWave(vec2 q, float t) {
  float h = 0.0, dx = 0.0, dy = 0.0;
  vec2 qw = q + vec2(
    noiseO(q * 2.1 + vec2(t * 0.045, -t * 0.030)),
    noiseO(q * 2.1 + vec2(7.4 - t * 0.035, 3.1 + t * 0.040))
  ) * 0.24 - 0.12;
  // 5 coherent prevailing ocean swells + subtle cross-chop & capillary wave trains
  for (int i = 0; i < 5; i++) {
    vec2 dir; float freq, amp, spd;
    if (i == 0) { dir = vec2(0.84, 0.54); freq = 5.2; amp = 0.048; spd = 0.20; }
    else if (i == 1) { dir = vec2(0.94, 0.34); freq = 8.4; amp = 0.032; spd = 0.24; }
    else if (i == 2) { dir = vec2(0.62, 0.78); freq = 12.8; amp = 0.020; spd = 0.28; }
    else if (i == 3) { dir = vec2(0.36, -0.93); freq = 17.5; amp = 0.0075; spd = 0.32; }
    else { dir = vec2(0.88, 0.47); freq = 28.0; amp = 0.0038; spd = 0.38; }
    float ph = dot(qw, dir) * freq - t * spd;
    float s = sin(ph), c = cos(ph);
    float crest = pow(0.5 + 0.5 * s, 1.4);
    h += amp * (s + 0.24 * sin(ph * 2.0));
    float df = amp * freq * (c + 0.48 * cos(ph * 2.0));
    dx += dir.x * df;
    dy += dir.y * df;
    if (crest > 0.76) h += 0.0038 * crest;
  }
  if (u_ptrActive > 0.01) {
    vec2 pq = vec2(u_ptrUv.x * u_res.x / max(u_res.y, 1.0), u_ptrUv.y);
    vec2 dv = q - pq;
    float r = length(dv);
    if (r < 0.26) {
      float env = (1.0 - smoothstep(0.0, 0.26, r)) * u_ptrActive;
      float rph = r * 48.0 - t * 2.4;
      float rDeriv = cos(rph) * 0.25 * env;
      h += sin(rph) * 0.010 * env;
      vec2 rn = dv / max(r, 0.004);
      dx += rn.x * rDeriv;
      dy += rn.y * rDeriv;
    }
  }
  return vec3(h, dx, dy);
}

void main() {
  vec2 cell = floor(gl_FragCoord.xy);
  float aspect = u_res.x / max(u_res.y, 1.0);
  vec3 sum = vec3(0.0), mx = vec3(0.0);
  vec2 dSum = vec2(0.0);
  float wSum = 0.0, revSum = 0.0;
  vec3 sun = normalize(vec3(0.55, 0.65, 0.52));
  vec3 view = vec3(0.0, 0.0, 1.0);
  vec3 H = normalize(sun + view);
  vec2 pq = vec2(u_ptrUv.x * aspect, u_ptrUv.y);

  for (int sy = 0; sy < 3; sy++) for (int sx = 0; sx < 3; sx++) {
    vec2 uv = (cell + (vec2(sx, sy) + 0.5) / 3.0) / u_grid;
    vec2 q = vec2(uv.x * aspect, uv.y);
    vec3 w = evalWave(q, u_timeSec);
    vec3 N = normalize(vec3(-w.y * 0.76, -w.z * 0.76, 1.0));
    float slope = length(w.yz);
    float diff = clamp(dot(N, sun), 0.0, 1.0);
    float fres = pow(1.0 - max(N.z, 0.0), 2.8);
    float spec = pow(max(dot(N, H), 0.0), 48.0);
    float crest = smoothstep(0.038, 0.095, w.x);
    vec2 qStretch = vec2(q.x * 14.0 - q.y * 8.0, q.x * 5.0 + q.y * 9.0);
    float rippleNoise = noiseO(qStretch + vec2(u_timeSec * 0.08, -u_timeSec * 0.06)) * 0.65
                      + noiseO(q * 36.0 - vec2(u_timeSec * 0.06, u_timeSec * 0.05)) * 0.35;
    float foam = crest * smoothstep(0.24, 0.68, slope * 0.24 + rippleNoise * 0.36);

    vec3 deepCol = u_dark > 0.5 ? vec3(0.012, 0.036, 0.072) : vec3(0.015, 0.115, 0.245);
    vec3 midCol = u_dark > 0.5 ? vec3(0.026, 0.105, 0.185) : vec3(0.038, 0.285, 0.445);
    vec3 litCol = u_dark > 0.5 ? vec3(0.072, 0.240, 0.355) : vec3(0.115, 0.515, 0.665);
    vec3 foamCol = u_dark > 0.5 ? vec3(0.38, 0.58, 0.70) : vec3(0.82, 0.94, 0.98);
    vec3 c = mix(deepCol, midCol, smoothstep(-0.065, 0.042, w.x));
    c = mix(c, litCol, diff * 0.64 + fres * 0.34);
    c += (u_dark > 0.5 ? vec3(0.34, 0.56, 0.70) : vec3(0.84, 0.90, 0.86)) * spec * (u_dark > 0.5 ? 0.13 : 0.17);
    c = mix(c, foamCol, clamp(foam * 0.38, 0.0, 0.44));

    float ptrRip = u_ptrActive > 0.01 ? (1.0 - smoothstep(0.0, 0.26, length(q - pq))) * u_ptrActive : 0.0;
    float sampleRev = clamp(smoothstep(-0.042, 0.058, w.x) * 0.56 + diff * 0.24 + fres * 0.22 + crest * 0.44 + foam * 0.48 + ptrRip * 0.75, 0.0, 1.0);
    revSum += sampleRev;

    sum += c;
    mx = max(mx, c);
    vec2 tang = normalize(vec2(-w.z, w.y) + vec2(0.10, -0.06));
    float tw = 0.55 + 0.45 * clamp(slope * 0.60 + foam * 0.65, 0.0, 1.0);
    dSum += vec2(tang.x * tang.x - tang.y * tang.y, 2.0 * tang.x * tang.y) * tw;
    wSum += tw;
  }
  float coh = wSum > 1e-4 ? length(dSum) / wSum : 0.0;
  vec2 dirUnit = length(dSum) > 1e-4 ? normalize(dSum) : vec2(1.0, 0.0);
  float conf = clamp(coh * 1.10, 0.0, 1.0);
  vec3 col = mix(sum / 9.0, mx, 0.20);
  float presence = smoothstep(0.26, 0.78, revSum / 9.0);
  o_col = vec4(clamp(col * 0.5, 0.0, 1.0), 1.0);
  o_flow = vec4(dirUnit * 0.5 + 0.5, conf, presence);
}`;

export const ASCII_SMOOTH_FRAG = `#version 300 es
precision highp float;
uniform sampler2D u_rawCol, u_rawFlow, u_prevCol, u_prevFlow;
uniform float u_alpha;
layout(location = 0) out vec4 o_col;
layout(location = 1) out vec4 o_flow;
void main() {
  ivec2 p = ivec2(floor(gl_FragCoord.xy));
  vec4 rc = texelFetch(u_rawCol, p, 0);
  vec4 rf = texelFetch(u_rawFlow, p, 0);
  if (u_alpha >= 0.999) {
    o_col = rc;
    o_flow = rf;
    return;
  }
  vec4 pc = texelFetch(u_prevCol, p, 0);
  vec4 pf = texelFetch(u_prevFlow, p, 0);
  vec3 mCol = mix(pc.rgb, rc.rgb, u_alpha);
  vec2 pVec = (pf.rg * 2.0 - 1.0) * pf.b;
  vec2 rVec = (rf.rg * 2.0 - 1.0) * rf.b;
  vec2 mVec = mix(pVec, rVec, u_alpha * 0.78);
  float mConf = length(mVec);
  vec2 mDir = mConf > 1e-4 ? mVec / mConf : (rf.rg * 2.0 - 1.0);
  float mPres = mix(pf.a, rf.a, u_alpha * 0.85);
  o_col = vec4(mCol, 1.0);
  o_flow = vec4(mDir * 0.5 + 0.5, clamp(mConf, 0.0, 1.0), clamp(mPres, 0.0, 1.0));
}`;

export const ASCII_DRAW_FRAG = `#version 300 es
precision highp float;
uniform sampler2D u_cells, u_flow, u_atlas;
uniform vec2 u_cellPx, u_res;
uniform float u_count, u_strokes, u_sat, u_lift;
uniform vec3 u_veil;
uniform float u_veilAlpha, u_dark, u_centerCalm;
out vec4 o;
float luma(vec3 c) { return dot(c, vec3(0.2126, 0.7152, 0.0722)); }
float sampleGlyph(float idx, vec2 local) {
  float lx = clamp(local.x, 0.5 / 20.0, 1.0 - 0.5 / 20.0);
  float ly = clamp(local.y, 0.5 / 28.0, 1.0 - 0.5 / 28.0);
  return texture(u_atlas, vec2((idx + lx) / u_count, ly)).r;
}
vec3 sampleCellLin(ivec2 ic) {
  ivec2 sz = textureSize(u_cells, 0);
  ivec2 cl = clamp(ic, ivec2(0), sz - ivec2(1));
  return pow(max(texelFetch(u_cells, cl, 0).rgb * 2.0, 0.0), vec3(1.0 / 2.2));
}
void main() {
  vec2 fc = gl_FragCoord.xy;
  vec2 cell = floor(fc / u_cellPx);
  vec2 local = fract(fc / u_cellPx);
  vec2 cellF = fc / u_cellPx - 0.5;
  ivec2 c0 = ivec2(floor(cellF));
  vec2 ct = fract(cellF);
  ct = ct * ct * (3.0 - 2.0 * ct);
  vec3 cSmooth = mix(
    mix(sampleCellLin(c0), sampleCellLin(c0 + ivec2(1, 0)), ct.x),
    mix(sampleCellLin(c0 + ivec2(0, 1)), sampleCellLin(c0 + ivec2(1, 1)), ct.x),
    ct.y
  );
  vec3 c = mix(sampleCellLin(ivec2(cell)), cSmooth, 0.85);
  vec4 flow = texelFetch(u_flow, ivec2(cell), 0);
  c = mix(vec3(luma(c)), c, u_sat);
  float l = luma(c);
  float v = smoothstep(0.02, 0.80, l);

  vec2 d2 = flow.rg * 2.0 - 1.0;
  float conf = flow.b;
  float presence = flow.a;
  float theta = length(d2) > 1e-4 ? mod(0.5 * atan(d2.y, d2.x), 3.14159265) : 0.0;

  float binF = mod(theta / (3.14159265 / 8.0), 8.0);
  float b0 = floor(binF);
  float b1 = mod(b0 + 1.0, 8.0);
  float bf = smoothstep(0.20, 0.80, fract(binF));

  float wF = clamp(smoothstep(0.08, 0.74, v) * 3.0, 0.0, 3.0);
  float w0 = floor(wF);
  float w1 = min(w0 + 1.0, 3.0);
  float wf = smoothstep(0.20, 0.80, fract(wF));

  float m00 = sampleGlyph(u_strokes + w0 * 8.0 + b0, local);
  float m01 = sampleGlyph(u_strokes + w0 * 8.0 + b1, local);
  float m10 = sampleGlyph(u_strokes + w1 * 8.0 + b0, local);
  float m11 = sampleGlyph(u_strokes + w1 * 8.0 + b1, local);
  float mDir = mix(mix(m00, m01, bf), mix(m10, m11, bf), wf);

  float rF = clamp(pow(max(v, 1e-4), 1.15) * (u_strokes - 1.0), 0.0, u_strokes - 1.0);
  float r0 = floor(rF);
  float r1 = min(r0 + 1.0, u_strokes - 1.0);
  float rf = smoothstep(0.20, 0.80, fract(rF));
  float mRamp = mix(sampleGlyph(r0, local), sampleGlyph(r1, local), rf);

  float m = mix(mRamp, mDir, smoothstep(0.20, 0.48, conf) * smoothstep(0.03, 0.14, v));

  vec3 cSoft = c / (1.0 + max(c - (u_dark > 0.5 ? 0.48 : 0.72), 0.0) * (u_dark > 0.5 ? 1.15 : 0.55));
  cSoft *= u_lift;

  vec2 uv = fc / max(u_res, vec2(1.0));
  float cZone = 1.0 - smoothstep(0.10, 0.56, length((uv - vec2(0.5, 0.44)) * vec2(0.72, 1.0)));
  float strokeAmt = mix(0.09, 0.92, presence) * mix(1.0, 0.34, cZone * u_centerCalm);

  vec3 floorCol = cSoft * (u_dark > 0.5 ? 0.84 : 0.82);
  vec3 inkCol = min(
    cSoft * (u_dark > 0.5 ? 1.28 : 1.26) + (u_dark > 0.5 ? vec3(0.016, 0.024, 0.024) : vec3(0.018, 0.024, 0.016)),
    vec3(u_dark > 0.5 ? 0.72 : 0.92)
  );
  vec3 col = mix(mix(cSoft, floorCol, strokeAmt), mix(cSoft, inkCol, strokeAmt), m);

  vec2 vg = (uv - 0.5) * vec2(1.15, 0.85);
  col *= 1.0 - (u_dark > 0.5 ? 0.18 : 0.10) * pow(clamp(dot(vg, vg) * 2.4, 0.0, 1.0), 1.6);
  if (u_centerCalm > 0.005) {
    col = u_dark > 0.5
      ? col * (1.0 - cZone * u_centerCalm * 0.20)
      : mix(col, u_veil, cZone * u_centerCalm * 0.06);
  }
  if (u_veilAlpha > 0.005) col = mix(col, u_veil, u_veilAlpha);
  o = vec4(clamp(col, 0.0, 1.0), 1.0);
}`;

export const KOI_NODES = 24;
    // Pass 1: Photo-measured Kohaku koi dorsal sprite warped along 24-node swimming spine
export const KOI_SOURCE_FRAG = `#version 300 es
precision highp float;
uniform sampler2D u_koiSprite;
uniform vec2 u_res, u_gridPx, u_spine[24], u_ripples[4];
uniform vec4 u_rippleMeta[4];
uniform float u_timeSec, u_totalLen;
in vec2 v_uv;
out vec4 o;

float hash2(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123); }

vec2 safeNorm(vec2 v) {
  float l = length(v);
  return l > 1e-5 ? v / l : vec2(1.0, 0.0);
}

float sdSegment(vec2 p, vec2 a, vec2 b, out float segT, out float signedU) {
  vec2 ab = b - a;
  float len2 = max(dot(ab, ab), 1e-6);
  segT = clamp(dot(p - a, ab) / len2, 0.0, 1.0);
  vec2 proj = a + ab * segT;
  vec2 dir = ab / sqrt(len2);
  vec2 nrm = vec2(-dir.y, dir.x);
  vec2 d = p - proj;
  signedU = dot(d, nrm);
  return length(d);
}

vec4 sampleKoi(float sNorm, float uFrac) {
  if (sNorm < -0.032 || sNorm > 1.032 || abs(uFrac) > 0.155) return vec4(0.0);
  float uPx = clamp((16.0 + sNorm * 480.0) / 512.0, 0.002, 0.998);
  float vPx = clamp(0.5 + (uFrac / 0.15) * 0.45, 0.004, 0.996);
  return texture(u_koiSprite, vec2(uPx, vPx));
}

void main() {
  vec2 pM = (v_uv * u_gridPx) / max(u_res.y, 1.0);

  float bestD = 99.0, bestS = 0.0, bestU = 0.0;
  int bestIdx = 0;
  float bestSegT = 0.0;
  for (int i = 0; i < 23; i++) {
    float segT = 0.0, sU = 0.0;
    float d = sdSegment(pM, u_spine[i], u_spine[i + 1], segT, sU);
    if (d < bestD) {
      bestD = d;
      bestS = (float(i) + segT) / 23.0;
      bestU = sU;
      bestIdx = i;
      bestSegT = segT;
    }
  }

  float sNorm = bestS;
  float uSigned = bestU;
  if (bestIdx == 0 && bestSegT < 0.0001) {
    vec2 t0 = safeNorm(u_spine[1] - u_spine[0]);
    vec2 n0 = vec2(-t0.y, t0.x);
    vec2 dv0 = pM - u_spine[0];
    sNorm = dot(dv0, t0) / max(u_totalLen, 0.01);
    uSigned = dot(dv0, n0);
  } else if (bestIdx == 22 && bestSegT > 0.9999) {
    vec2 tE = safeNorm(u_spine[23] - u_spine[22]);
    vec2 nE = vec2(-tE.y, tE.x);
    vec2 dvE = pM - u_spine[23];
    sNorm = 1.0 + dot(dvE, tE) / max(u_totalLen, 0.01);
    uSigned = dot(dvE, nE);
  }

  float uFrac = uSigned / max(u_totalLen, 0.01);
  float pecZone = smoothstep(0.20, 0.25, sNorm) * (1.0 - smoothstep(0.36, 0.40, sNorm));
  float flankDist = smoothstep(0.055, 0.095, abs(uFrac));
  float finWave = sin(u_timeSec * 2.4 + (uFrac > 0.0 ? 0.55 : -0.55)) * 0.008;

  vec2 segTail = safeNorm(u_spine[23] - u_spine[19]);
  vec2 segBody = safeNorm(u_spine[19] - u_spine[15]);
  float tailTurn = segBody.x * segTail.y - segBody.y * segTail.x;
  float tailZone = smoothstep(0.80, 0.98, sNorm);

  float uSamp = uFrac
    + finWave * pecZone * flankDist
    + (tailTurn * 0.036 + sin(u_timeSec * 2.5 - sNorm * 6.0) * 0.007) * tailZone;

  vec4 sp = sampleKoi(sNorm, uSamp);
  vec4 spHalo = (
    sampleKoi(sNorm - 0.018, uSamp) +
    sampleKoi(sNorm + 0.018, uSamp) +
    sampleKoi(sNorm, uSamp - 0.010) +
    sampleKoi(sNorm, uSamp + 0.010)
  ) * 0.25;

  float haloGlow = max(0.0, spHalo.a - sp.a * 0.45) * 0.50;
  vec3 radiance = max(sp.rgb * sp.a, vec3(0.78, 0.14, 0.02) * haloGlow);
  float alpha = max(sp.a, haloGlow);

  float rippleLit = 0.0;
  for (int i = 0; i < 4; i++) {
    vec4 rm = u_rippleMeta[i];
    if (rm.z > 0.005) {
      float dr = abs(length(pM - u_ripples[i]) - rm.x);
      rippleLit = max(rippleLit, (1.0 - smoothstep(0.001, 0.014, dr)) * rm.z);
    }
  }
  vec2 sparkleCell = floor(v_uv * vec2(120.0, 76.0));
  float sparkleSeed = hash2(sparkleCell + vec2(19.7, 43.1));
  vec2 spLocal = fract(v_uv * vec2(120.0, 76.0)) - 0.5;
  float spPin = sparkleSeed > 0.9992 ? (1.0 - smoothstep(0.08, 0.36, length(spLocal))) * (0.35 + 0.45 * sin(u_timeSec * 1.2 + sparkleSeed * 70.0)) : 0.0;

  if (alpha < 0.06) {
    radiance += vec3(0.28, 0.34, 0.44) * rippleLit * 0.30;
    radiance += vec3(0.40, 0.44, 0.52) * spPin * 0.45;
    alpha = max(alpha, max(rippleLit * 0.25, spPin * 0.35));
  }
  o = vec4(clamp(radiance, 0.0, 1.0), clamp(alpha, 0.0, 1.0));
}`;

    // Pass 2: General-purpose Source Texture -> Illuminated LED/Keycap ASCII Matrix
export const KOI_MATRIX_FRAG = `#version 300 es
precision highp float;
uniform sampler2D u_srcTex, u_koiAtlas;
uniform vec2 u_res, u_gridCells;
uniform float u_cellPx, u_atlasCount, u_dark;
out vec4 o;

vec4 sampleSrcSafe(vec2 uv) {
  if (uv.x <= 0.0 || uv.x >= 1.0 || uv.y <= 0.0 || uv.y >= 1.0) return vec4(0.0);
  return texture(u_srcTex, uv);
}

void main() {
  vec2 fc = gl_FragCoord.xy;
  vec2 cell = floor(fc / u_cellPx);
  vec2 local = fract(fc / u_cellPx);
  vec2 localPx = mod(fc, u_cellPx);
  vec2 p = local - 0.5;

  vec2 gCells = max(u_gridCells, vec2(1.0));
  vec4 s00 = sampleSrcSafe((cell + vec2(0.25, 0.25)) / gCells);
  vec4 s10 = sampleSrcSafe((cell + vec2(0.75, 0.25)) / gCells);
  vec4 s01 = sampleSrcSafe((cell + vec2(0.25, 0.75)) / gCells);
  vec4 s11 = sampleSrcSafe((cell + vec2(0.75, 0.75)) / gCells);
  vec4 srcSample = (s00 + s10 + s01 + s11) * 0.25;

  float luma = clamp(max(dot(srcSample.rgb, vec3(0.2126, 0.7152, 0.0722)), max(srcSample.r, max(srcSample.g, srcSample.b)) * 0.84), 0.0, 1.0);

  vec2 gridCells = floor(u_res / u_cellPx);
  float isGutter = (localPx.x < 1.0 || localPx.y < 1.0) ? 1.0 : 0.0;
  float isCrossX = (abs(cell.x - floor(gridCells.x * 0.5)) < 0.5 || mod(cell.x, 32.0) < 0.5) && localPx.x < 1.0 ? 1.0 : 0.0;
  float isCrossY = (abs(cell.y - floor(gridCells.y * 0.5)) < 0.5 || mod(cell.y, 32.0) < 0.5) && localPx.y < 1.0 ? 1.0 : 0.0;
  float isCross = max(isCrossX, isCrossY);

  vec3 pondBg = u_dark > 0.5 ? vec3(0.008, 0.010, 0.014) : vec3(0.965, 0.949, 0.918);
  vec3 gridLine = u_dark > 0.5 ? vec3(0.026, 0.030, 0.040) : vec3(0.875, 0.848, 0.802);
  vec3 crossLine = u_dark > 0.5 ? vec3(0.048, 0.055, 0.070) : vec3(0.820, 0.785, 0.730);

  vec3 col = pondBg;
  float emissive = 0.0;

  if (luma > 0.025) {
    vec2 q = abs(p) - vec2(0.37);
    float dTile = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - 0.05;
    float tileMask = 1.0 - smoothstep(-0.05, 0.05, dTile);
    float innerGlow = 0.86 + 0.18 * clamp(1.0 - length(p) * 1.6, 0.0, 1.0);

    float gIdx = clamp(floor(pow(luma, 0.88) * (u_atlasCount - 1.0) + 0.5), 1.0, u_atlasCount - 1.0);
    float lx = clamp(local.x, 0.06, 0.94);
    float ly = clamp(local.y, 0.06, 0.94);
    float dx = 0.52 / (24.0 * u_atlasCount);
    float dy = 0.52 / 24.0;
    float ga0 = texture(u_koiAtlas, vec2((gIdx + lx) / u_atlasCount - dx, ly - dy)).a;
    float ga1 = texture(u_koiAtlas, vec2((gIdx + lx) / u_atlasCount + dx, ly - dy)).a;
    float ga2 = texture(u_koiAtlas, vec2((gIdx + lx) / u_atlasCount - dx, ly + dy)).a;
    float ga3 = texture(u_koiAtlas, vec2((gIdx + lx) / u_atlasCount + dx, ly + dy)).a;
    float glyphA = smoothstep(0.14, 0.56, (ga0 + ga1 + ga2 + ga3) * 0.25);

    float minC = min(srcSample.r, min(srcSample.g, srcSample.b));
    float whiteness = smoothstep(0.58, 0.88, minC);

    if (u_dark > 0.5) {
      vec3 tileFill = srcSample.rgb * innerGlow * mix(0.28, 0.96, smoothstep(0.04, 0.72, luma));
      col = mix(pondBg, tileFill, tileMask);
      vec3 dimGlyph = srcSample.rgb * 1.50 + vec3(0.12, 0.04, 0.01);
      vec3 brightGlyph = mix(srcSample.rgb * 0.34, vec3(0.26, 0.12, 0.04), 0.62);
      brightGlyph = mix(brightGlyph, vec3(0.32, 0.40, 0.52), whiteness);
      vec3 glyphCol = mix(dimGlyph, brightGlyph, smoothstep(0.36, 0.60, luma));
      col = mix(col, glyphCol, glyphA * tileMask);
    } else {
      vec3 emberL = vec3(0.94, 0.76, 0.68);
      vec3 vermL = vec3(0.84, 0.20, 0.06);
      vec3 tangL = vec3(0.94, 0.40, 0.09);
      vec3 goldL = vec3(0.97, 0.66, 0.18);
      vec3 pearlL = vec3(0.99, 0.96, 0.90);
      vec3 lightBase = mix(emberL, vermL, smoothstep(0.06, 0.34, luma));
      lightBase = mix(lightBase, tangL, smoothstep(0.32, 0.62, luma));
      lightBase = mix(lightBase, goldL, smoothstep(0.58, 0.86, luma));
      lightBase = mix(lightBase, pearlL, whiteness * 0.88);
      col = mix(pondBg, lightBase * innerGlow, tileMask * clamp(pow(luma, 0.95) * 0.86, 0.0, 0.90));
      vec3 glyphCol = mix(vec3(0.84, 0.26, 0.09), vec3(0.50, 0.09, 0.02), smoothstep(0.20, 0.85, luma));
      glyphCol = mix(glyphCol, vec3(0.78, 0.30, 0.10), whiteness * 0.85);
      col = mix(col, glyphCol, glyphA * tileMask * 0.92);
    }
    emissive = clamp(smoothstep(0.06, 0.78, luma) * srcSample.a, 0.0, 1.0);
  }

  float gridFade = 1.0 - smoothstep(0.08, 0.45, luma) * 0.65;
  float crossFade = 1.0 - smoothstep(0.08, 0.45, luma) * 0.75;
  col = mix(col, gridLine, isGutter * gridFade);
  col = mix(col, crossLine, isCross * crossFade);
  o = vec4(clamp(col, 0.0, 1.0), emissive);
}`;

    // Pass 3: Emissive pre-filter + 5-tap downsample (cw/2 x ch/2)
export const KOI_BLOOM_PRE_FRAG = `#version 300 es
precision highp float;
uniform sampler2D u_tex;
uniform vec2 u_texel;
in vec2 v_uv;
out vec4 o;
vec3 sampleEm(vec2 uv) {
  if (uv.x < 0.0 || uv.x > 1.0 || uv.y < 0.0 || uv.y > 1.0) return vec3(0.0);
  vec4 s = texture(u_tex, uv);
  return s.rgb * smoothstep(0.05, 0.70, s.a);
}
void main() {
  vec3 acc = sampleEm(v_uv) * 4.0;
  acc += sampleEm(v_uv + vec2(-u_texel.x, -u_texel.y));
  acc += sampleEm(v_uv + vec2( u_texel.x, -u_texel.y));
  acc += sampleEm(v_uv + vec2(-u_texel.x,  u_texel.y));
  acc += sampleEm(v_uv + vec2( u_texel.x,  u_texel.y));
  o = vec4(acc * 0.125, 1.0);
}`;

    // Pass 4: Dual Kawase 5-tap downsample
export const KOI_BLOOM_DOWN_FRAG = `#version 300 es
precision highp float;
uniform sampler2D u_tex;
uniform vec2 u_texel;
in vec2 v_uv;
out vec4 o;
void main() {
  vec3 acc = texture(u_tex, v_uv).rgb * 4.0;
  acc += texture(u_tex, v_uv + vec2(-u_texel.x, -u_texel.y)).rgb;
  acc += texture(u_tex, v_uv + vec2( u_texel.x, -u_texel.y)).rgb;
  acc += texture(u_tex, v_uv + vec2(-u_texel.x,  u_texel.y)).rgb;
  acc += texture(u_tex, v_uv + vec2( u_texel.x,  u_texel.y)).rgb;
  o = vec4(acc * 0.125, 1.0);
}`;

    // Pass 5: Dual Kawase 8-tap tent upsample + mip accumulation
export const KOI_BLOOM_UP_FRAG = `#version 300 es
precision highp float;
uniform sampler2D u_lowTex, u_highTex;
uniform vec2 u_texel;
uniform float u_highMix;
in vec2 v_uv;
out vec4 o;
void main() {
  vec3 up = texture(u_lowTex, v_uv + vec2(-u_texel.x * 2.0, 0.0)).rgb;
  up += texture(u_lowTex, v_uv + vec2( u_texel.x * 2.0, 0.0)).rgb;
  up += texture(u_lowTex, v_uv + vec2(0.0, -u_texel.y * 2.0)).rgb;
  up += texture(u_lowTex, v_uv + vec2(0.0,  u_texel.y * 2.0)).rgb;
  up += texture(u_lowTex, v_uv + vec2(-u_texel.x, -u_texel.y)).rgb * 2.0;
  up += texture(u_lowTex, v_uv + vec2( u_texel.x, -u_texel.y)).rgb * 2.0;
  up += texture(u_lowTex, v_uv + vec2(-u_texel.x,  u_texel.y)).rgb * 2.0;
  up += texture(u_lowTex, v_uv + vec2( u_texel.x,  u_texel.y)).rgb * 2.0;
  vec3 hi = texture(u_highTex, v_uv).rgb * u_highMix;
  o = vec4(clamp(up / 12.0 + hi, 0.0, 1.0), 1.0);
}`;

    // Pass 6: Final full-screen optical composite
export const KOI_COMPOSITE_FRAG = `#version 300 es
precision highp float;
uniform sampler2D u_asciiTex, u_bloomTex;
uniform vec2 u_res;
uniform float u_dark, u_veilAlpha;
uniform vec3 u_veil;
in vec2 v_uv;
out vec4 o;
void main() {
  vec3 base = texture(u_asciiTex, v_uv).rgb;
  vec3 bloom = texture(u_bloomTex, v_uv).rgb;
  vec3 col;
  if (u_dark > 0.5) {
    float lumBase = dot(base, vec3(0.2126, 0.7152, 0.0722));
    float haloAtten = mix(1.0, 0.26, smoothstep(0.22, 0.82, lumBase));
    col = base + bloom * vec3(1.05, 0.62, 0.36) * 0.78 * haloAtten;
    col = col / (1.0 + max(col - 0.90, 0.0) * 0.28);
  } else {
    col = mix(base, clamp(base + bloom * vec3(0.20, 0.05, 0.00) - bloom * vec3(0.0, 0.05, 0.09), 0.0, 1.0), 0.45);
  }
  vec2 vg = (gl_FragCoord.xy / max(u_res, vec2(1.0)) - 0.5) * vec2(1.15, 0.85);
  col *= 1.0 - (u_dark > 0.5 ? 0.18 : 0.05) * pow(clamp(dot(vg, vg) * 2.4, 0.0, 1.0), 1.6);
  if (u_veilAlpha > 0.005) col = mix(col, u_veil, u_veilAlpha);
  o = vec4(clamp(col, 0.0, 1.0), 1.0);
}`;
