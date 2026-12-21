import { getVersion } from "@tauri-apps/api/app";
import { relaunch } from "@tauri-apps/plugin-process";
import { check, type Update } from "@tauri-apps/plugin-updater";
import { isTauriRuntime, recordFrontendDiagnostic } from "./ipc";
import { getState, showToast } from "./state/store";

let pendingUpdate: Update | null = null;

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatUpdaterProgressText(downloaded: number, total: number | null): string {
  if (total && total > 0) {
    const pct = Math.min(100, Math.round((downloaded / total) * 100));
    return `正在下载并校验更新包… ${pct}%（${formatBytes(downloaded)} / ${formatBytes(total)}）`;
  }
  if (downloaded > 0) {
    return `正在下载并校验更新包…（已下载 ${formatBytes(downloaded)}）`;
  }
  return "正在连接更新源并准备下载…";
}

export function formatUpdaterError(err: unknown): string {
  const raw =
    err instanceof Error
      ? err.message
      : typeof err === "string"
        ? err
        : JSON.stringify(err ?? "unknown error");
  const lower = raw.toLowerCase();
  if (lower.includes("404") || lower.includes("not found") || lower.includes("could not fetch a valid release json")) {
    return "尚未在 GitHub Releases 检测到带签名的 latest.json 清单，请先发布启用更新签名的版本。";
  }
  if (lower.includes("signature") || lower.includes("minisign") || lower.includes("pubkey")) {
    return `更新包签名校验失败，已拒绝安装（${raw.slice(0, 140)}）。`;
  }
  if (lower.includes("permission") || lower.includes("not allowed")) {
    return `更新权限受限，无法执行更新操作（${raw.slice(0, 140)}）。`;
  }
  if (lower.includes("timeout") || lower.includes("timed out")) {
    return "连接更新源超时，请检查网络或代理设置后重试。";
  }
  if (lower.includes("connect") || lower.includes("dns") || lower.includes("network") || lower.includes("send request")) {
    return "无法连接 GitHub Releases 更新源，请检查网络或代理设置。";
  }
  return `检查或安装更新失败：${raw.slice(0, 180)}`;
}

async function closePendingUpdate(): Promise<void> {
  if (!pendingUpdate) return;
  const old = pendingUpdate;
  pendingUpdate = null;
  try {
    await old.close();
  } catch {
    // Ignore close errors on stale update handle
  }
}

export async function initAppVersion(): Promise<string> {
  const st = getState();
  if (!isTauriRuntime()) {
    return st.appVersion;
  }
  try {
    const version = await getVersion();
    if (version && version.trim()) {
      st.appVersion = version.trim();
    }
  } catch {
    // Keep fallback version when app version API is unavailable
  }
  return st.appVersion;
}

export interface CheckUpdateOptions {
  silent?: boolean;
  onStateChange?: () => void;
  onOpenUpdater?: () => void;
}

export async function checkForAppUpdate(opts: CheckUpdateOptions = {}): Promise<void> {
  const silent = Boolean(opts.silent);
  const st = getState();
  if (st.updaterStatus === "checking" || st.updaterStatus === "downloading") {
    return;
  }

  if (!isTauriRuntime()) {
    if (!silent) {
      st.updaterStatus = "error";
      st.updaterMessage = "浏览器预览模式不支持应用内更新，请在桌面端使用。";
      opts.onStateChange?.();
      showToast(st.updaterMessage);
    }
    return;
  }

  st.updaterStatus = "checking";
  st.updaterMessage = "正在检查 GitHub Releases 更新…";
  opts.onStateChange?.();

  try {
    const update = await check({ timeout: 15_000 });
    await closePendingUpdate();

    if (update) {
      pendingUpdate = update;
      st.updaterStatus = "available";
      st.updaterVersion = update.version;
      st.updaterDate = update.date ?? null;
      st.updaterNotes = update.body ?? null;
      st.updaterDownloadedBytes = 0;
      st.updaterTotalBytes = null;
      st.updaterMessage = `发现新版本 v${update.version}（当前 v${st.appVersion}）`;
      void recordFrontendDiagnostic("app", "info", st.updaterMessage, update.date ?? null).catch(() => {});
      opts.onStateChange?.();
      if (silent && opts.onOpenUpdater) {
        showToast(`发现 RLA 新版本 v${update.version}`, opts.onOpenUpdater, "查看更新");
      } else {
        showToast(st.updaterMessage);
      }
      return;
    }

    st.updaterStatus = "up-to-date";
    st.updaterVersion = null;
    st.updaterDate = null;
    st.updaterNotes = null;
    st.updaterDownloadedBytes = 0;
    st.updaterTotalBytes = null;
    st.updaterMessage = `当前已是最新版本（v${st.appVersion}）`;
    opts.onStateChange?.();
    if (!silent) {
      showToast(st.updaterMessage);
    }
  } catch (err) {
    const msg = formatUpdaterError(err);
    void recordFrontendDiagnostic("app", "warn", silent ? "启动自动检查更新失败（已静默忽略）" : msg, String(err ?? "")).catch(() => {});
    if (silent) {
      st.updaterStatus = "idle";
      st.updaterMessage = "";
      opts.onStateChange?.();
      return;
    }
    st.updaterStatus = "error";
    st.updaterMessage = msg;
    opts.onStateChange?.();
    showToast(msg);
  }
}

export async function downloadAndInstallPendingUpdate(onStateChange?: () => void): Promise<void> {
  const st = getState();
  if (st.updaterStatus === "downloading") {
    return;
  }
  if (!pendingUpdate) {
    showToast("当前没有待安装的更新，请先检查更新");
    return;
  }

  const targetVersion = pendingUpdate.version;
  let downloaded = 0;
  let total: number | null = null;
  st.updaterStatus = "downloading";
  st.updaterDownloadedBytes = 0;
  st.updaterTotalBytes = null;
  st.updaterMessage = formatUpdaterProgressText(0, null);
  onStateChange?.();

  try {
    await pendingUpdate.downloadAndInstall((event) => {
      switch (event.event) {
        case "Started":
          total = typeof event.data.contentLength === "number" ? event.data.contentLength : null;
          st.updaterTotalBytes = total;
          st.updaterMessage = formatUpdaterProgressText(downloaded, total);
          break;
        case "Progress":
          downloaded += event.data.chunkLength;
          st.updaterDownloadedBytes = downloaded;
          st.updaterMessage = formatUpdaterProgressText(downloaded, total);
          break;
        case "Finished":
          st.updaterDownloadedBytes = total ?? downloaded;
          st.updaterMessage = "下载完成，正在验证签名并安装…";
          break;
      }

      const msgEl = document.getElementById("updater-progress-msg");
      const fillEl = document.getElementById("updater-progress-fill");
      if (msgEl && fillEl) {
        msgEl.textContent = st.updaterMessage;
        const pct =
          event.event === "Finished"
            ? 100
            : total && total > 0
              ? Math.min(99, Math.round((downloaded / total) * 100))
              : 18;
        fillEl.style.width = `${pct}%`;
      } else {
        onStateChange?.();
      }
    });

    await closePendingUpdate();
    st.updaterStatus = "installed";
    st.updaterMessage = `v${targetVersion} 已校验并安装完成，正在重启应用…`;
    void recordFrontendDiagnostic("app", "info", `应用内更新安装完成：v${targetVersion}`).catch(() => {});
    onStateChange?.();
    await relaunchForUpdate();
  } catch (err) {
    const msg = formatUpdaterError(err);
    st.updaterStatus = "error";
    st.updaterMessage = msg;
    void recordFrontendDiagnostic("app", "error", msg, String(err ?? "")).catch(() => {});
    onStateChange?.();
    showToast(msg);
  }
}

export async function relaunchForUpdate(): Promise<void> {
  try {
    await relaunch();
  } catch (err) {
    const msg = `自动重启失败，请手动重启 RLA 以完成更新（${err instanceof Error ? err.message : String(err)}）`;
    showToast(msg);
  }
}
