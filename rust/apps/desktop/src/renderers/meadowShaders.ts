export const MEADOW_PALETTES = {
      light: {
        clearRgb: [0.988, 0.992, 0.973],
        d: [0.06, 0.38, 0.21],
        m: [0.33, 0.68, 0.26],
        l: [0.97, 0.91, 0.42],
        chalkRgb: [0.992, 0.996, 0.974],
        veilRgb: [0.974, 0.984, 0.954],
        paperRgb: [252, 253, 248],
        stops: ["#0f6136", "#2c8c3c", "#5cb347", "#b5de4d", "#f7e66b"],
        rimColor: "#fcfdf8",
        calmWash: [0.974, 0.984, 0.954]
      },
      dark: {
        clearRgb: [0.043, 0.068, 0.050],
        d: [0.035, 0.125, 0.078],
        m: [0.125, 0.310, 0.188],
        l: [0.440, 0.665, 0.435],
        chalkRgb: [0.905, 0.962, 0.882],
        veilRgb: [0.052, 0.080, 0.058],
        paperRgb: [14, 21, 16],
        stops: ["#092014", "#153b25", "#265a36", "#488649", "#78b572"],
        rimColor: "#e6f4e1",
        calmWash: [0.052, 0.080, 0.058]
      }
    };

export const MEADOW_REF_ASPECT = 0.53;
export const MEADOW_REF_BLADES = 82000;
export const MEADOW_MAX_BLADES = 200000;
export const MEADOW_CHALK_BLADES = 12800;
export const MEADOW_SEGS = 6;
export const MEADOW_SIM_DT = 1 / 60;
export const MEADOW_ATTR = { a_sv: 0, a_root: 1, a_rand: 2, a_state: 3 };

export const MEADOW_WIND_GLSL = `
      float hash2(vec2 p) {
        p = fract(p * vec2(123.34, 456.21));
        p += dot(p, p + 45.32);
        return fract(p.x * p.y);
      }
      float noise2(vec2 p) {
        vec2 i = floor(p);
        vec2 f = fract(p);
        f = f * f * (3.0 - 2.0 * f);
        return mix(
          mix(hash2(i), hash2(i + vec2(1.0, 0.0)), f.x),
          mix(hash2(i + vec2(0.0, 1.0)), hash2(i + vec2(1.0, 1.0)), f.x),
          f.y
        );
      }
      vec2 noiseVec2(vec2 p) {
        return vec2(noise2(p), noise2(p + vec2(31.7, 11.3))) - 0.5;
      }
      float gust01(vec2 p, float t) {
        float wa = 0.22 + 0.72 * sin(t * 0.11) + 0.38 * cos(t * 0.047 + 1.3);
        vec2 wdir = vec2(cos(wa), sin(wa));
        float al = dot(p, wdir);
        float ac = dot(p, vec2(-wdir.y, wdir.x));
        float g1 = noise2(vec2(al * 1.45 - t * 0.15, ac * 0.88 + t * 0.012));
        float g2 = noise2(vec2(al * 3.40 - t * 0.36, ac * 2.10 - t * 0.025) + 17.0);
        return smoothstep(0.24, 0.86, g1 * 0.68 + g2 * 0.32);
      }
      vec2 windAt(vec2 p, float t) {
        float wa = 0.22 + 0.72 * sin(t * 0.11) + 0.38 * cos(t * 0.047 + 1.3);
        vec2 wdir = vec2(cos(wa), sin(wa));
        float lull = 0.82 + 0.18 * sin(t * 0.07 + 1.3 * sin(t * 0.025));
        float sp = (0.18 + 0.56 * gust01(p, t)) * lull;
        float veer = (noise2(p * 1.1 + vec2(-t * 0.06, t * 0.016) + 40.0) - 0.5) * 2.30;
        float cv = cos(veer);
        float sv = sin(veer);
        vec2 d = vec2(wdir.x * cv - wdir.y * sv, wdir.x * sv + wdir.y * cv);
        vec2 e = noiseVec2(p * 12.0 - wdir * t * 0.68 + vec2(0.0, t * 0.10))
               + 0.50 * noiseVec2(p * 26.0 - wdir * t * 1.35 - vec2(t * 0.14, 0.0));
        vec2 curl = vec2(-e.y, e.x) * 0.42;
        return (d + e * 0.28 + curl) * sp;
      }
    `;

export const MEADOW_SIM_VERT = `#version 300 es
precision highp float;
in vec2 a_root;
in vec4 a_rand;
in vec4 a_state;
uniform float u_t, u_dt, u_amp, u_aspect;
uniform vec2 u_ptrPos, u_ptrVel;
uniform float u_ptrActive;
out vec4 o_state;
${MEADOW_WIND_GLSL}
void main() {
  vec2 rootM = vec2(a_root.x * u_aspect, a_root.y);
  vec2 x = a_state.xy;
  vec2 v = a_state.zw;
  float om = 6.2832 * mix(1.45, 0.75, a_rand.z) * (0.88 + 0.24 * a_rand.w);
  vec2 rel = windAt(rootM, u_t) * u_amp - v * 0.03;
  vec2 brushForce = vec2(0.0);
  if (u_ptrActive > 0.01) {
    vec2 dv = rootM - u_ptrPos;
    float dist = length(dv);
    if (dist < 0.14) {
      float fall = (1.0 - smoothstep(0.0, 0.14, dist)) * u_ptrActive;
      vec2 radial = dv / max(dist, 0.008);
      brushForce = (u_ptrVel * 1.55 + radial * 1.15) * fall;
    }
  }
  vec2 acc = 22.0 * rel * length(rel)
           + 34.0 * brushForce
           - om * om * x * (1.0 + 1.4 * dot(x, x))
           - 0.62 * om * v;
  v += acc * u_dt;
  x += v * u_dt;
  float lenX = length(x);
  if (lenX > 2.8) x *= 2.8 / lenX;
  o_state = vec4(x, v);
}`;

export const MEADOW_SIM_FRAG = `#version 300 es
precision highp float;
out vec4 o;
void main() { o = vec4(0.0); }`;

export const MEADOW_DRAW_VERT = `#version 300 es
precision highp float;
in vec2 a_sv;
in vec2 a_root;
in vec4 a_rand;
in vec4 a_state;
uniform sampler2D u_canopy;
uniform float u_t, u_amp, u_aspect, u_pxH, u_titleAlpha, u_densityComp;
uniform vec4 u_titleRect;
uniform vec3 u_d, u_m, u_l;
uniform vec2 u_ptrPos;
uniform float u_ptrActive;
out vec3 v_col;
out vec3 v_svr;
out vec2 v_screenUv;
out float v_ptrBrush;
${MEADOW_WIND_GLSL}
float gustAt(vec2 p, float seed) { return 0.70 + 0.30 * gust01(p + seed * vec2(0.9, 0.5), u_t); }
float swayAt(vec2 p, float seed) {
  float ph = noise2(p * 0.9 + seed * 3.0) * 4.0;
  return sin(u_t * 0.30 + ph) + 0.5 * sin(u_t * 0.62 + ph * 1.7 + seed) + 0.25 * sin(u_t * 0.95 + ph * 2.3);
}
vec2 drift(vec2 p, float seed) {
  vec2 sway = vec2(1.0, 0.35) * swayAt(p, seed) * mix(1.22, 0.72, clamp(p.x / max(u_aspect, 0.5), 0.0, 1.0));
  vec2 flut = noiseVec2(p * 3.6 + vec2(u_t * 0.15, -u_t * 0.11) + seed * 7.0)
            + 0.5 * noiseVec2(p * 8.2 - vec2(u_t * 0.24, u_t * 0.18) + seed * 13.0);
  return (sway * 0.015 + flut * 0.022) * gustAt(p, seed) * (0.6 + 0.4 * u_amp);
}
void main() {
  vec2 rootM = vec2(a_root.x * u_aspect, a_root.y);
  vec2 uvBase = vec2(a_root.x * 0.85, a_root.y * 0.85);
  vec2 d1 = drift(rootM, 0.0);
  vec2 d2 = drift(rootM, 1.0);
  d1.x /= max(u_aspect, 0.5);
  d2.x /= max(u_aspect, 0.5);
  vec3 ca = textureLod(u_canopy, uvBase + d1, 0.0).rgb;
  vec3 cb = textureLod(u_canopy, uvBase + d2, 0.0).rgb;
  float open = smoothstep(0.25, 0.75, noise2(rootM * 2.7 + vec2(u_t * 0.08, u_t * 0.06)));
  vec3 shade = mix(min(ca, cb), max(ca, cb), mix(0.30, 0.70, open));
  float L = smoothstep(0.08, 0.78, dot(shade, vec3(0.30, 0.60, 0.10)));

  // Lower meadow sun warmth + windward sunlit wing opening
  L += smoothstep(0.60, 0.96, a_root.y) * 0.18 + smoothstep(0.45, 0.04, a_root.x) * 0.08;

  // Organic deep-emerald canopy pocket behind resting RLA & tagline so crisp chalk pops cleanly
  if (u_titleAlpha > 0.01 && u_titleRect.z > 0.01) {
    vec2 zoneCenter = vec2(u_titleRect.x + u_titleRect.z * 0.5, u_titleRect.y + u_titleRect.w * 0.92);
    float edgeScallop = (noise2(rootM * 2.4 + vec2(u_t * 0.03, 0.0)) - 0.5) * 0.44;
    float dZone = length((a_root - zoneCenter) / vec2(0.30, 0.24));
    float pocket = (1.0 - smoothstep(0.34, 1.32, dZone + edgeScallop)) * u_titleAlpha;
    L = mix(L, min(L, 0.33 + (a_rand.x - 0.5) * 0.15), pocket * 0.86);
  }

  float kind = fract(a_rand.x * 7.31 + a_rand.w * 3.17);
  float lenMul, widMul, archMul, bendMul;
  if (kind < 0.44) {
    lenMul = 0.68; widMul = 0.76; archMul = 0.85; bendMul = 0.88;
  } else if (kind < 0.74) {
    lenMul = 1.04; widMul = 1.00; archMul = 1.35; bendMul = 1.05;
  } else if (kind < 0.91) {
    lenMul = 1.14; widMul = 1.42; archMul = 1.85; bendMul = 0.92;
    L = clamp(L + 0.08 * a_sv.x, 0.0, 1.0);
  } else {
    lenMul = 1.58; widMul = 0.66; archMul = 2.10; bendMul = 1.45;
  }

  vec2 lean = a_state.xy;
  float bend = 0.013;
  L = clamp(L + (a_rand.x - 0.5) * 0.16 + 0.06 * min(length(lean), 1.0), 0.0, 1.0);
  // 6 finely dithered colored-pencil / crayon pigments
  L = clamp((floor(L * 6.0 + (a_rand.y - 0.5) * 0.58) + 0.5) / 6.0, 0.0, 1.0);
  v_col = (L < 0.5 ? mix(u_d, u_m, L * 2.0) : mix(u_m, u_l, L * 2.0 - 1.0)) * (0.93 + 0.14 * a_rand.z);

  float clump = (noise2(rootM * 7.5 + 3.1) - 0.5) * 1.45;
  float ang = 0.76 + clump + (a_rand.y - 0.5) * 1.15 + (noise2(rootM * 2.1 + 5.0) - 0.5) * 0.72;
  vec2 dir = vec2(sin(ang), -cos(ang));
  vec2 nrm = vec2(dir.y, -dir.x);
  float s = a_sv.x;
  float sc = s - 0.5;
  float comp = max(1.0, u_densityComp);
  float lenComp = pow(comp, 0.36);
  float widComp = pow(comp, 0.52);
  float len = 0.082 * lenMul * lenComp * (0.54 + 0.82 * a_rand.z);
  vec2 posM = rootM + dir * sc * len + nrm * (a_rand.w - 0.5) * 2.0 * 0.095 * archMul * len * (sc * sc * 4.0);
  vec2 bent = lean * bend * bendMul * 2.6 * (0.58 + 0.84 * a_rand.z) * s * s * (3.0 - s) * 0.5;
  posM += bent - dir * 0.6 * dot(bent, bent) / max(len, 0.001);
  float taper = (0.28 + 0.72 * smoothstep(0.0, 0.18, s)) * pow(max(1.0 - s, 0.001), 0.78);
  float wid = max(0.0052 * widMul * widComp * (0.55 + 0.75 * a_rand.x), 1.15 / max(u_pxH, 1.0)) * taper;
  posM += nrm * a_sv.y * wid * 0.5;

  vec2 scrUv = vec2(posM.x / max(u_aspect, 0.1), posM.y);
  v_svr = vec3(s, a_sv.y, a_rand.w);
  v_screenUv = scrUv;
  float pDist = length(rootM - u_ptrPos);
  v_ptrBrush = u_ptrActive > 0.01 ? (1.0 - smoothstep(0.0, 0.09, pDist)) * u_ptrActive : 0.0;
  gl_Position = vec4(scrUv.x * 2.0 - 1.0, 1.0 - scrUv.y * 2.0, 0.0, 1.0);
}`;

export const MEADOW_DRAW_FRAG = `#version 300 es
precision highp float;
in vec3 v_col;
in vec3 v_svr;
in vec2 v_screenUv;
in float v_ptrBrush;
uniform sampler2D u_textMask;
uniform vec4 u_titleRect;
uniform float u_titleAlpha, u_dpr, u_densityComp;
out vec4 o;
float hash2(vec2 p) {
  p = fract(p * vec2(123.34, 456.21));
  p += dot(p, p + 45.32);
  return fract(p.x * p.y);
}
float noise2(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  return mix(
    mix(hash2(i), hash2(i + vec2(1.0, 0.0)), f.x),
    mix(hash2(i + vec2(0.0, 1.0)), hash2(i + vec2(1.0, 1.0)), f.x),
    f.y
  );
}
void main() {
  float comp = max(1.0, u_densityComp);
  float baseAlpha = clamp(0.84 + (comp - 1.0) * 0.12, 0.84, 0.96);
  float alpha = baseAlpha * smoothstep(1.0, 0.48, abs(v_svr.y));
  // Fixed screen-space fine cotton paper tooth + 2-octave along-stroke colored-pencil bristle streaks
  vec2 tp = gl_FragCoord.xy / max(u_dpr, 1.0);
  float bumps = noise2(tp * 0.82) * 0.54 + noise2(tp * 1.95) * 0.46;
  float streak = noise2(vec2(v_svr.y * 4.2 + v_svr.z * 53.0, v_svr.x * 7.5)) * 0.68
               + noise2(vec2(v_svr.y * 9.0 + v_svr.z * 19.0, v_svr.x * 16.0)) * 0.32;
  float tooth = smoothstep(0.24, 0.60, bumps * 0.56 + streak * 0.44);
  float toothFloor = mix(0.08, 0.20, clamp((comp - 1.0) * 0.8, 0.0, 1.0));
  alpha *= mix(toothFloor, 1.0, tooth);

  // Stroke-space RLA letter carving with crayon tooth fringe & interactive cursor brush flicks
  if (u_titleAlpha > 0.01 && u_titleRect.z > 0.01) {
    vec2 tUv = (v_screenUv - u_titleRect.xy) / u_titleRect.zw;
    if (tUv.x > -0.02 && tUv.x < 1.02 && tUv.y > -0.02 && tUv.y < 1.02) {
      vec4 tm = texture(u_textMask, clamp(tUv, 0.0, 1.0));
      float rimNoise = (streak - 0.5) * 0.18 + (bumps - 0.5) * 0.10;
      float brushAllow = v_ptrBrush * 0.90;
      float carveMask = smoothstep(0.28 + rimNoise + brushAllow, 0.72 + rimNoise, tm.r * 0.36 + tm.g * 0.90) * u_titleAlpha;
      alpha *= (1.0 - carveMask * 0.96);
    }
  }

  if (alpha < 0.015) discard;
  o = vec4(v_col, alpha);
}`;

export const MEADOW_CHALK_VERT = `#version 300 es
precision highp float;
in vec2 a_sv;
in vec2 a_root;
in vec4 a_rand;
uniform sampler2D u_textMask;
uniform vec4 u_titleRect;
uniform vec3 u_chalk;
uniform float u_t, u_aspect, u_pxH, u_titleAlpha;
uniform vec2 u_ptrPos;
uniform float u_ptrActive;
out vec3 v_col;
out vec3 v_svr;
out vec2 v_titleUv;
void main() {
  vec4 tm = textureLod(u_textMask, a_root, 0.0);
  if (u_titleAlpha <= 0.01 || tm.g < 0.28) {
    gl_Position = vec4(2.5, 2.5, 0.0, 1.0);
    v_col = u_chalk;
    v_svr = vec3(0.0);
    v_titleUv = vec2(0.0);
    return;
  }
  vec2 rootUv = u_titleRect.xy + a_root * u_titleRect.zw;
  vec2 rootM = vec2(rootUv.x * u_aspect, rootUv.y);
  float edgeCore = smoothstep(0.42, 0.90, tm.g);
  float ang = 0.74 + (a_rand.y - 0.5) * 1.10;
  vec2 dir = vec2(sin(ang), -cos(ang));
  vec2 nrm = vec2(dir.y, -dir.x);
  float s = a_sv.x;
  float sc = s - 0.5;
  float len = 0.0125 * (0.62 + 0.68 * a_rand.z) * (0.80 + 0.24 * edgeCore);
  vec2 posM = rootM + dir * sc * len + nrm * (a_rand.w - 0.5) * 0.14 * len * (sc * sc * 4.0);
  if (u_ptrActive > 0.01) {
    float pDist = length(rootM - u_ptrPos);
    if (pDist < 0.08) {
      float quiver = smoothstep(0.08, 0.0, pDist) * u_ptrActive;
      posM += vec2(sin(u_t * 3.4 + a_rand.x * 6.28), cos(u_t * 2.8 + a_rand.y * 6.28)) * 0.0035 * quiver * (1.0 - edgeCore * 0.55);
    }
  }
  float wid = max(0.0044 * (0.65 + 0.62 * a_rand.x), 1.1 / max(u_pxH, 1.0)) * (1.0 - pow(abs(sc * 2.0), 1.9));
  posM += nrm * a_sv.y * wid * 0.5;
  vec2 scrUv = vec2(posM.x / max(u_aspect, 0.1), posM.y);
  v_col = u_chalk * (0.96 + 0.04 * a_rand.z);
  v_svr = vec3(s, a_sv.y, a_rand.w);
  v_titleUv = (scrUv - u_titleRect.xy) / u_titleRect.zw;
  gl_Position = vec4(scrUv.x * 2.0 - 1.0, 1.0 - scrUv.y * 2.0, 0.0, 1.0);
}`;

export const MEADOW_CHALK_FRAG = `#version 300 es
precision highp float;
in vec3 v_col;
in vec3 v_svr;
in vec2 v_titleUv;
uniform sampler2D u_textMask;
uniform float u_titleAlpha, u_dpr;
out vec4 o;
float hash2(vec2 p) {
  p = fract(p * vec2(123.34, 456.21));
  p += dot(p, p + 45.32);
  return fract(p.x * p.y);
}
float noise2(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  return mix(
    mix(hash2(i), hash2(i + vec2(1.0, 0.0)), f.x),
    mix(hash2(i + vec2(0.0, 1.0)), hash2(i + vec2(1.0, 1.0)), f.x),
    f.y
  );
}
void main() {
  if (v_titleUv.x < 0.0 || v_titleUv.x > 1.0 || v_titleUv.y < 0.0 || v_titleUv.y > 1.0) discard;
  float mCore = texture(u_textMask, v_titleUv).g;
  float alpha = 0.96 * u_titleAlpha * smoothstep(1.0, 0.45, abs(v_svr.y));
  vec2 tp = gl_FragCoord.xy / max(u_dpr, 1.0);
  float bumps = noise2(tp * 0.85) * 0.55 + noise2(tp * 2.05) * 0.45;
  float streak = noise2(vec2(v_svr.y * 4.0 + v_svr.z * 40.0, v_svr.x * 7.0));
  float toothRim = (streak - 0.5) * 0.14 + (bumps - 0.5) * 0.09;
  alpha *= smoothstep(0.18 + toothRim, 0.56 + toothRim, mCore);
  alpha *= mix(1.0, smoothstep(0.20, 0.48, bumps * 0.65 + streak * 0.35), 0.20);
  if (alpha < 0.02) discard;
  o = vec4(v_col, alpha);
}`;

export const MEADOW_WASH_VERT = `#version 300 es
precision highp float;
in vec2 a_pos;
void main() { gl_Position = vec4(a_pos, 0.0, 1.0); }`;

export const MEADOW_WASH_FRAG = `#version 300 es
precision highp float;
uniform vec3 u_veil;
uniform float u_veilAlpha;
out vec4 o;
void main() { o = vec4(u_veil, u_veilAlpha); }`;
