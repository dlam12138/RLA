import { getCurrentWindow } from "@tauri-apps/api/window";
import { isTauriRuntime } from "../ipc";

type ResizeDir =
  | "East"
  | "North"
  | "NorthEast"
  | "NorthWest"
  | "South"
  | "SouthEast"
  | "SouthWest"
  | "West";

const ICON_MAXIMIZE =
  '<svg width="11" height="11" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.25"><rect x="2" y="2" width="8" height="8" rx="1"/></svg>';
const ICON_RESTORE =
  '<svg width="11" height="11" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.2"><rect x="1.8" y="3.4" width="6.8" height="6.8" rx="0.8"/><path d="M3.6 3.4V2.1c0-.2.1-.3.3-.3h6c.2 0 .3.1.3.3v6c0 .2-.1.3-.3.3H8.6"/></svg>';

function detectHostPlatform(): "macos" | "linux" | "windows" {
  const hint = `${navigator.platform || ""} ${navigator.userAgent || ""}`;
  if (/Mac|iPhone|iPad|iPod/i.test(hint)) return "macos";
  if (/Linux|X11/i.test(hint) && !/Android/i.test(hint)) return "linux";
  return "windows";
}

export async function initWindowChrome(): Promise<void> {
  const platform = detectHostPlatform();
  document.documentElement.dataset.platform = platform;
  const useNativeMacChrome = platform === "macos" && isTauriRuntime();
  document.documentElement.dataset.nativeWindowChrome = useNativeMacChrome ? "true" : "false";
  const dragEl = document.getElementById("window-drag-region");
  const minBtn = document.getElementById("win-min-btn");
  const maxBtn = document.getElementById("win-max-btn");
  const closeBtn = document.getElementById("win-close-btn");
  const handles = document.querySelectorAll<HTMLElement>(".window-resize-handle[data-resize-dir]");

  if (!isTauriRuntime()) {
    if (maxBtn) maxBtn.innerHTML = ICON_MAXIMIZE;
    return;
  }

  const win = getCurrentWindow();

  const syncMaxState = async (): Promise<void> => {
    try {
      const maximized = await win.isMaximized();
      document.documentElement.classList.toggle("window-maximized", maximized);
      if (maxBtn) {
        maxBtn.innerHTML = maximized ? ICON_RESTORE : ICON_MAXIMIZE;
        maxBtn.title = maximized ? "还原窗口" : "最大化";
      }
    } catch {
      // Ignore transient query failure on window teardown
    }
  };

  await syncMaxState();
  void win.onResized(() => {
    void syncMaxState();
  });

  dragEl?.addEventListener("mousedown", (e) => {
    if (e.button !== 0) return;
    if (e.detail === 2) {
      void win.toggleMaximize();
      return;
    }
    void win.startDragging();
  });

  if (!useNativeMacChrome) {
    minBtn?.addEventListener("click", () => {
      void win.minimize();
    });

    maxBtn?.addEventListener("click", () => {
      void win.toggleMaximize();
    });

    closeBtn?.addEventListener("click", () => {
      void win.close();
    });

    handles.forEach((h) => {
      h.addEventListener("mousedown", (e) => {
        if (e.button !== 0) return;
        const dir = h.dataset.resizeDir as ResizeDir | undefined;
        if (dir) {
          void win.startResizeDragging(dir);
        }
      });
    });
  }

  document.addEventListener("mousedown", (e) => {
    if (e.button !== 0) return;
    const target = e.target as HTMLElement | null;
    if (!target?.closest(".reading-topbar")) return;
    if (target.closest("button, a, input, select, textarea, .segmented, .no-drag")) return;
    if (e.detail === 2) {
      void win.toggleMaximize();
    } else {
      void win.startDragging();
    }
  });
}
