export const GRADIENT_QUAD_VERT = `#version 300 es
in vec2 a_pos;
void main() {
  gl_Position = vec4(a_pos, 0.0, 1.0);
}`;

export const GRADIENT_OPTICAL_FRAG = `#version 300 es
precision highp float;
uniform vec2 u_res, u_ptrUv;
uniform float u_timeSec, u_dark, u_calm, u_ptrActive;
uniform int u_mode;
out vec4 o;

float hashG(vec2 p) {
  return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123);
}

float noiseG(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  return mix(
    mix(hashG(i), hashG(i + vec2(1.0, 0.0)), f.x),
    mix(hashG(i + vec2(0.0, 1.0)), hashG(i + vec2(1.0, 1.0)), f.x),
    f.y
  );
}

float ellBlob(vec2 p, vec2 c, vec2 rad) {
  vec2 d = (p - c) / max(rad, vec2(0.001));
  return exp(-dot(d, d));
}

vec3 evalBlueLeak(vec2 p, vec2 fc, float t, float dark, float calm, vec2 ptr) {
  float ribPitch = clamp(u_res.y / 290.0, 2.0, 3.8);
  float ribPhase = fc.y / ribPitch * 6.2831853;
  float ribWave = sin(ribPhase);
  float ribSharp = pow(0.5 + 0.5 * ribWave, 1.55) - 0.5;
  vec2 pr = vec2(p.x, clamp(p.y + ribWave * 0.0020, 0.0, 1.0));

  vec2 drift = vec2(sin(t * 0.68) * 0.026, cos(t * 0.54) * 0.020) + ptr * 0.032;
  vec2 drift2 = vec2(cos(t * 0.52) * 0.022, sin(t * 0.62) * 0.018);

  if (dark > 0.5) {
    vec3 col = vec3(0.006, 0.018, 0.034);
    // Upper azure & cerulean sweep
    float topRight = ellBlob(pr, vec2(0.76, 0.14) + drift * 0.85, vec2(0.60, 0.34));
    float topCenter = ellBlob(pr, vec2(0.50, 0.18) + drift2 * 0.7, vec2(0.54, 0.28));
    float topLeft = ellBlob(pr, vec2(0.16, 0.14) - drift2 * 0.6, vec2(0.46, 0.27));
    col += vec3(0.03, 0.28, 0.44) * topLeft * 0.82;
    col += vec3(0.14, 0.48, 0.70) * topCenter * 0.66;
    col += vec3(0.32, 0.68, 0.88) * pow(topRight, 0.96) * 0.82;

    // Lower-left teal reflection pool
    float botLeft = ellBlob(pr, vec2(0.08, 0.88) + drift2 * 0.6, vec2(0.42, 0.28));
    col += vec3(0.05, 0.40, 0.58) * botLeft * 0.88;
    col += vec3(0.24, 0.62, 0.78) * ellBlob(pr, vec2(0.11, 0.70) + drift2 * 0.5, vec2(0.26, 0.13)) * 0.30;

    // Dramatic obsidian chiaroscuro pockets carving depth
    float darkLeft = ellBlob(pr, vec2(0.15, 0.50) + drift2 * 0.25, vec2(0.32, 0.20));
    float darkBotRight = ellBlob(pr, vec2(0.58, 0.86) - drift * 0.20, vec2(0.48, 0.28));
    float shadowMask = (1.0 - 0.94 * smoothstep(0.08, 0.88, darkLeft))
                     * (1.0 - 0.96 * smoothstep(0.08, 0.88, darkBotRight));
    col *= shadowMask;

    // Right-side anamorphic cross light-leak flare
    vec2 fC = vec2(0.845 + drift.x * 0.45, 0.565 + drift.y * 0.45);
    float breath = 0.92 + 0.08 * sin(t * 1.15);
    float vBeam = exp(-pow((pr.x - fC.x) / 0.028, 2.0)) * exp(-pow((pr.y - fC.y) / 0.26, 2.0));
    float vCore = exp(-pow((pr.x - fC.x) / 0.010, 2.0)) * exp(-pow((pr.y - fC.y) / 0.17, 2.0));

    float hReach = exp(-max(0.0, 0.88 - pr.x) * 2.05) * smoothstep(0.04, 0.84, pr.x);
    float hBand = exp(-pow((pr.y - fC.y) / 0.088, 2.0)) * hReach;
    float hStreak1 = exp(-pow((pr.y - (fC.y - 0.018)) / 0.020, 2.0)) * exp(-max(0.0, 0.92 - pr.x) * 2.7);
    float hStreak2 = exp(-pow((pr.y - (fC.y + 0.034)) / 0.014, 2.0)) * exp(-max(0.0, 0.92 - pr.x) * 3.1);

    float leftGlint = exp(-pow((pr.x - 0.02) / 0.035, 2.0)) * exp(-pow((pr.y - 0.68) / 0.11, 2.0))
                    + exp(-pow((pr.y - 0.68) / 0.026, 2.0)) * exp(-pr.x * 5.0) * 0.65;

    vec3 flareCol = vec3(0.46, 0.80, 0.96) * (vBeam * 0.66 + hBand * 0.72 + leftGlint * 0.34)
                  + vec3(0.92, 0.97, 1.00) * (vCore * 0.78 + hStreak1 * 0.72 + hStreak2 * 0.48);
    col += flareCol * breath;

    float lum = dot(col, vec3(0.2126, 0.7152, 0.0722));
    col *= 1.0 + ribSharp * (0.045 + 0.155 * smoothstep(0.04, 0.72, lum));
    col = mix(col, vec3(0.018, 0.045, 0.074), calm * 0.18);
    float grain = (hashG(fc + fract(t) * 61.0) - 0.5) * 0.022;
    return clamp(col + grain, 0.0, 1.0);
  }

  // Light daylight frosted blue-leak
  vec3 col = mix(vec3(0.90, 0.955, 0.992), vec3(0.81, 0.915, 0.975), pr.y * 0.65 + (1.0 - pr.x) * 0.35);
  float lTop = ellBlob(pr, vec2(0.76, 0.14) + drift * 0.8, vec2(0.60, 0.38));
  float lBot = ellBlob(pr, vec2(0.10, 0.86) + drift2 * 0.6, vec2(0.46, 0.30));
  float lLeft = ellBlob(pr, vec2(0.16, 0.46) - drift2 * 0.4, vec2(0.36, 0.24));
  col = mix(col, vec3(0.44, 0.76, 0.93), lTop * 0.52);
  col = mix(col, vec3(0.32, 0.67, 0.86), lBot * 0.42);
  col = mix(col, vec3(0.82, 0.91, 0.97), lLeft * 0.35);

  vec2 fC = vec2(0.89 + drift.x * 0.45, 0.51 + drift.y * 0.45);
  float hFlare = exp(-pow((pr.y - fC.y) / 0.095, 2.0)) * exp(-max(0.0, 0.92 - pr.x) * 2.2);
  float vFlare = exp(-pow((pr.x - fC.x) / 0.035, 2.0)) * exp(-pow((pr.y - fC.y) / 0.24, 2.0));
  col = mix(col, vec3(0.985, 0.996, 1.0), clamp(hFlare * 0.76 + vFlare * 0.70, 0.0, 0.88));
  col *= 1.0 + ribSharp * 0.036;
  col = mix(col, vec3(0.929, 0.961, 0.980), calm * 0.20);
  float grain = (hashG(fc + fract(t) * 61.0) - 0.5) * 0.012;
  return clamp(col + grain, 0.0, 1.0);
}

vec3 evalFractalGlass(vec2 p, vec2 fc, float t, float dark, float calm, vec2 ptr) {
  float flutes = clamp(floor(u_res.x / 44.0), 18.0, 38.0);
  float fluteCoord = p.x * flutes;
  float fx = fract(fluteCoord) - 0.5;
  float fCenter = (floor(fluteCoord) + 0.5) / flutes;
  float fIdx = floor(fluteCoord);
  float refractShift = sin(fx * 3.14159) * 0.022 + (hashG(vec2(fIdx, 3.7)) - 0.5) * 0.008;

  vec2 drift = vec2(sin(t * 0.55) * 0.022, cos(t * 0.48) * 0.018) + ptr * 0.025;
  vec2 sR = vec2(mix(p.x, fCenter, 0.56) + refractShift + fx * 0.005, p.y);
  vec2 sG = vec2(mix(p.x, fCenter, 0.56) + refractShift, p.y);
  vec2 sB = vec2(mix(p.x, fCenter, 0.56) + refractShift - fx * 0.005, p.y);

  vec3 col = vec3(0.0);
  for (int ch = 0; ch < 3; ch++) {
    vec2 sp = ch == 0 ? sR : (ch == 1 ? sG : sB);
    float dome = ellBlob(sp, vec2(0.50, 0.84) + drift, vec2(0.46, 0.52));
    float ring = exp(-pow((length((sp - vec2(0.50, 0.86) - drift * 0.6) * vec2(1.0, 1.15)) - 0.42) / 0.14, 2.0));
    float crown = ellBlob(sp, vec2(0.50, 0.05) - drift * 0.5, vec2(0.38, 0.20));
    float val;
    if (dark > 0.5) {
      vec3 base = vec3(0.012, 0.016, 0.036);
      vec3 arch = vec3(0.09, 0.18, 0.86) * dome * 0.92
                + vec3(0.56, 0.48, 0.98) * ring * 0.62
                + vec3(0.06, 0.48, 0.66) * crown * 0.66;
      val = (ch == 0 ? (base.r + arch.r) : (ch == 1 ? (base.g + arch.g) : (base.b + arch.b)));
    } else {
      vec3 base = vec3(0.935, 0.948, 0.992);
      vec3 arch = mix(base, vec3(0.36, 0.46, 0.88), dome * 0.48);
      arch = mix(arch, vec3(0.68, 0.64, 0.96), ring * 0.42);
      arch = mix(arch, vec3(0.52, 0.82, 0.92), crown * 0.34);
      val = (ch == 0 ? arch.r : (ch == 1 ? arch.g : arch.b));
    }
    if (ch == 0) col.r = val;
    else if (ch == 1) col.g = val;
    else col.b = val;
  }

  float edgeSheen = pow(abs(fx * 2.0), 3.4);
  float glassShade = (fx * 0.09) + edgeSheen * (dark > 0.5 ? 0.11 : 0.06);
  col += glassShade * (dark > 0.5 ? vec3(0.70, 0.80, 1.0) : vec3(1.0));
  col = mix(col, dark > 0.5 ? vec3(0.02, 0.03, 0.07) : vec3(0.94, 0.95, 0.99), calm * 0.20);
  float grain = (hashG(fc + fract(t) * 43.0) - 0.5) * (dark > 0.5 ? 0.018 : 0.010);
  return clamp(col + grain, 0.0, 1.0);
}

vec3 evalAmberSatin(vec2 p, vec2 fc, float t, float dark, float calm, vec2 ptr) {
  float n = noiseG(p * 2.4 + vec2(t * 0.12, -t * 0.09));
  vec2 wp = p + vec2(sin(p.y * 3.2 + t * 0.45), cos(p.x * 2.8 - t * 0.38)) * 0.035 + ptr * 0.028;
  wp += (n - 0.5) * 0.04;

  if (dark > 0.5) {
    vec3 col = mix(vec3(0.09, 0.035, 0.035), vec3(0.18, 0.055, 0.04), wp.x);
    float glowMain = ellBlob(wp, vec2(0.16, 0.22), vec2(0.62, 0.48));
    float glowBand = exp(-pow((wp.y - 0.46 + sin(wp.x * 3.0 + t * 0.5) * 0.04) / 0.22, 2.0));
    float glowRight = ellBlob(wp, vec2(0.84, 0.18), vec2(0.48, 0.38));
    col += vec3(0.96, 0.42, 0.14) * glowMain * 0.88;
    col += vec3(0.76, 0.24, 0.09) * glowBand * 0.45;
    col += vec3(0.58, 0.19, 0.12) * glowRight * 0.42;
    float deepBot = ellBlob(wp, vec2(0.60, 0.90), vec2(0.65, 0.34));
    col *= (1.0 - 0.62 * deepBot);
    col = mix(col, vec3(0.07, 0.04, 0.035), calm * 0.18);
    float grain = (hashG(fc + fract(t) * 53.0) - 0.5) * 0.020;
    return clamp(col + grain, 0.0, 1.0);
  }

  vec3 col = mix(vec3(0.985, 0.955, 0.918), vec3(0.955, 0.895, 0.835), wp.y);
  float lGlow = ellBlob(wp, vec2(0.18, 0.24), vec2(0.62, 0.46));
  float lMist = ellBlob(wp, vec2(0.76, 0.66), vec2(0.56, 0.44));
  col = mix(col, vec3(0.95, 0.72, 0.52), lGlow * 0.56);
  col = mix(col, vec3(0.88, 0.61, 0.46), lMist * 0.42);
  col = mix(col, vec3(0.98, 0.95, 0.91), calm * 0.20);
  float grain = (hashG(fc + fract(t) * 53.0) - 0.5) * 0.012;
  return clamp(col + grain, 0.0, 1.0);
}

void main() {
  vec2 fc = gl_FragCoord.xy;
  vec2 uv = fc / max(u_res, vec2(1.0));
  vec2 p = vec2(uv.x, 1.0 - uv.y);
  vec2 ptr = (vec2(u_ptrUv.x, 1.0 - u_ptrUv.y) - 0.5) * u_ptrActive;

  vec3 col = vec3(0.0);
  if (u_mode == 0) col = evalBlueLeak(p, fc, u_timeSec, u_dark, u_calm, ptr);
  else if (u_mode == 1) col = evalFractalGlass(p, fc, u_timeSec, u_dark, u_calm, ptr);
  else col = evalAmberSatin(p, fc, u_timeSec, u_dark, u_calm, ptr);

  o = vec4(col, 1.0);
}`;
