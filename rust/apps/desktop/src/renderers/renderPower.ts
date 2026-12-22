export type BgRendererKind =
  | "meadow"
  | "ascii-grass"
  | "ascii-ocean"
  | "ascii-koi"
  | "gradient"
  | "custom-video"
  | "custom-static";

let windowFocused =
  typeof document !== "undefined" ? document.hasFocus() : true;
let reducedMotion =
  typeof window !== "undefined" && typeof window.matchMedia === "function"
    ? window.matchMedia("(prefers-reduced-motion: reduce)").matches
    : false;
let webglDeferred = true;

export function isWebGLDeferred(): boolean {
  return webglDeferred;
}

export function enableWebGLBackgrounds(): void {
  webglDeferred = false;
}

export function isWindowVisible(): boolean {
  return typeof document === "undefined" || !document.hidden;
}

export function isWindowFocused(): boolean {
  return windowFocused;
}

export function setWindowFocused(focused: boolean): boolean {
  if (windowFocused === focused) return false;
  windowFocused = focused;
  return true;
}

export function isReducedMotion(): boolean {
  return reducedMotion;
}

export function setReducedMotion(reduced: boolean): boolean {
  if (reducedMotion === reduced) return false;
  reducedMotion = reduced;
  return true;
}

export function canAnimateBackground(bgMotion: number, view: string): boolean {
  return (
    isWindowVisible() &&
    windowFocused &&
    !reducedMotion &&
    bgMotion > 0 &&
    view !== "reading"
  );
}

export function getBgFrameIntervalMs(
  kind: BgRendererKind,
  opts: { isHome: boolean; pointerActive: boolean },
): number {
  if (!opts.isHome) {
    return kind === "custom-video" ? 42 : 66;
  }
  switch (kind) {
    case "meadow":
    case "ascii-koi":
    case "custom-video":
      return 33;
    case "ascii-grass":
    case "ascii-ocean":
      return opts.pointerActive ? 33 : 42;
    case "gradient":
    case "custom-static":
      return 42;
  }
}

export function releaseWebGLCanvas(
  canvas: HTMLCanvasElement,
  gl: WebGL2RenderingContext | null,
): HTMLCanvasElement {
  if (gl) {
    try {
      gl.getExtension("WEBGL_lose_context")?.loseContext();
    } catch {
      // Ignore context loss errors in restricted WebViews
    }
  }
  canvas.width = 0;
  canvas.height = 0;
  if (!gl) return canvas;

  const next = document.createElement("canvas");
  if (canvas.id) next.id = canvas.id;
  if (canvas.className) next.className = canvas.className;
  const ariaHidden = canvas.getAttribute("aria-hidden");
  if (ariaHidden !== null) next.setAttribute("aria-hidden", ariaHidden);
  canvas.replaceWith(next);
  return next;
}
