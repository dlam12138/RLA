//! Two-stage progressive system-tray hibernation for low-memory background residency.
//!
//! Stage 1 (0 -> `hibernate_secs`, default 10 min):
//!   Hide window immediately, switch WebView2 to low memory target, and (after a short
//!   flush grace period, only when no ACP / translation / sidecar task is active) call
//!   `TrySuspend()` on Windows so CPU drops to 0% with near-instant wake (< 50 ms).
//!
//! Stage 2 (after `hibernate_secs` with no active background tasks, or on manual tray action):
//!   Destroy the WebView window while keeping the lightweight Rust host + tray alive (~2-5 MB).
//!   The frontend's last UI snapshot is kept in `UiSessionStore` and restored transparently
//!   when the window is recreated.

use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use rla_domain::compute_sha256_hex;
use serde::{Deserialize, Serialize};
use tauri::menu::{MenuBuilder, MenuEvent};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{Manager, WebviewWindowBuilder};

use crate::diagnostics::SessionDiagnostics;
use crate::{
    ManagedAcp, ManagedSidecarInstaller, ManagedSingleInstance, ManagedTranslator,
    ManagedTrayHibernation,
};

pub const MAIN_WINDOW_LABEL: &str = "main";
const TRAY_ID: &str = "rla-tray";
const MENU_SHOW_ID: &str = "tray-show";
const MENU_HIBERNATE_ID: &str = "tray-hibernate";
const MENU_QUIT_ID: &str = "tray-quit";
const INSTANCE_LOCK_FILENAME: &str = "rla-instance.json";

const DEFAULT_HIBERNATE_SECS: u64 = 600;
const MIN_HIBERNATE_SECS: u64 = 5;
const BUSY_RECHECK_SECS: u64 = 60;
const STAGE1_SUSPEND_DELAY_MS: u64 = 1500;
const MAX_UI_STATE_BYTES: usize = 2 * 1024 * 1024;

pub fn resolve_hibernate_delay_secs() -> u64 {
    std::env::var("RLA_TRAY_HIBERNATE_SECS")
        .ok()
        .and_then(|v| v.trim().parse::<u64>().ok())
        .map(|s| s.max(MIN_HIBERNATE_SECS))
        .unwrap_or(DEFAULT_HIBERNATE_SECS)
}

#[derive(Default)]
pub struct UiSessionStore {
    snapshot: Mutex<Option<serde_json::Value>>,
}

impl UiSessionStore {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn save(&self, state: serde_json::Value) -> Result<(), String> {
        let encoded = serde_json::to_vec(&state)
            .map_err(|e| format!("无法序列化界面会话状态：{e}"))?;
        if encoded.len() > MAX_UI_STATE_BYTES {
            return Err("界面会话状态超过允许大小上限（2 MB）".to_string());
        }
        let mut guard = self
            .snapshot
            .lock()
            .map_err(|_| "ui session store mutex poisoned".to_string())?;
        *guard = Some(state);
        Ok(())
    }

    pub fn take(&self) -> Option<serde_json::Value> {
        self.snapshot.lock().ok().and_then(|mut g| g.take())
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TrayPhase {
    Active,
    HiddenStage1,
    HibernatedStage2,
}

struct TrayInner {
    phase: TrayPhase,
    generation: u64,
    was_maximized: bool,
    saved_size: Option<(u32, u32)>,
}

impl Default for TrayInner {
    fn default() -> Self {
        Self {
            phase: TrayPhase::Active,
            generation: 0,
            was_maximized: false,
            saved_size: None,
        }
    }
}

#[derive(Default)]
pub struct TrayHibernationController {
    inner: Mutex<TrayInner>,
    close_to_tray: AtomicBool,
    hibernation_exit_guard: AtomicBool,
    quitting: AtomicBool,
}

impl TrayHibernationController {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn set_close_to_tray(&self, enabled: bool) {
        self.close_to_tray.store(enabled, Ordering::SeqCst);
    }

    pub fn close_to_tray(&self) -> bool {
        self.close_to_tray.load(Ordering::SeqCst)
    }

    pub fn phase(&self) -> TrayPhase {
        self.inner
            .lock()
            .map(|g| g.phase)
            .unwrap_or(TrayPhase::Active)
    }

    pub fn mark_hidden_stage1(&self, was_maximized: bool, saved_size: Option<(u32, u32)>) -> u64 {
        let Ok(mut g) = self.inner.lock() else {
            return 0;
        };
        g.phase = TrayPhase::HiddenStage1;
        g.generation = g.generation.wrapping_add(1);
        g.was_maximized = was_maximized;
        g.saved_size = saved_size;
        g.generation
    }

    pub fn should_run_stage1_suspend(&self, expected_gen: u64) -> bool {
        if self.is_quitting() {
            return false;
        }
        self.inner
            .lock()
            .map(|g| g.phase == TrayPhase::HiddenStage1 && g.generation == expected_gen)
            .unwrap_or(false)
    }

    pub fn try_begin_stage2_hibernation(&self, expected_gen: Option<u64>, is_busy: bool) -> bool {
        if is_busy || self.is_quitting() {
            return false;
        }
        let Ok(mut g) = self.inner.lock() else {
            return false;
        };
        if let Some(gen) = expected_gen {
            if g.phase != TrayPhase::HiddenStage1 || g.generation != gen {
                return false;
            }
        }
        if g.phase == TrayPhase::HibernatedStage2 {
            return false;
        }
        g.phase = TrayPhase::HibernatedStage2;
        g.generation = g.generation.wrapping_add(1);
        self.hibernation_exit_guard.store(true, Ordering::SeqCst);
        true
    }

    pub fn mark_active(&self) -> (TrayPhase, bool, Option<(u32, u32)>) {
        self.hibernation_exit_guard.store(false, Ordering::SeqCst);
        let Ok(mut g) = self.inner.lock() else {
            return (TrayPhase::Active, false, None);
        };
        let prev = g.phase;
        let was_max = g.was_maximized;
        let size = g.saved_size;
        g.phase = TrayPhase::Active;
        g.generation = g.generation.wrapping_add(1);
        (prev, was_max, size)
    }

    pub fn consume_hibernation_exit_guard(&self) -> bool {
        self.hibernation_exit_guard.swap(false, Ordering::SeqCst)
    }

    pub fn begin_quit(&self) {
        self.quitting.store(true, Ordering::SeqCst);
        self.hibernation_exit_guard.store(false, Ordering::SeqCst);
        if let Ok(mut g) = self.inner.lock() {
            g.generation = g.generation.wrapping_add(1);
        }
    }

    pub fn is_quitting(&self) -> bool {
        self.quitting.load(Ordering::SeqCst)
    }
}

#[cfg(target_os = "windows")]
pub fn set_windows_webview_memory_level(window: &tauri::WebviewWindow, low: bool) {
    use webview2_com::Microsoft::Web::WebView2::Win32::{
        ICoreWebView2_19, COREWEBVIEW2_MEMORY_USAGE_TARGET_LEVEL,
    };
    use windows_core::Interface;

    let level = COREWEBVIEW2_MEMORY_USAGE_TARGET_LEVEL(i32::from(low));
    let _ = window.with_webview(move |webview| unsafe {
        if let Ok(core) = webview.controller().CoreWebView2() {
            if let Ok(wv19) = core.cast::<ICoreWebView2_19>() {
                let _ = wv19.SetMemoryUsageTargetLevel(level);
            }
        }
    });
}

#[cfg(target_os = "windows")]
pub fn set_windows_webview_suspended(window: &tauri::WebviewWindow, suspend: bool) {
    use webview2_com::Microsoft::Web::WebView2::Win32::{
        ICoreWebView2_19, ICoreWebView2_3, COREWEBVIEW2_MEMORY_USAGE_TARGET_LEVEL,
    };
    use webview2_com::TrySuspendCompletedHandler;
    use windows_core::Interface;

    let _ = window.with_webview(move |webview| unsafe {
        let controller = webview.controller();
        if suspend {
            let _ = controller.SetIsVisible(false);
            if let Ok(core) = controller.CoreWebView2() {
                if let Ok(wv19) = core.cast::<ICoreWebView2_19>() {
                    let _ = wv19.SetMemoryUsageTargetLevel(COREWEBVIEW2_MEMORY_USAGE_TARGET_LEVEL(1));
                }
                if let Ok(wv3) = core.cast::<ICoreWebView2_3>() {
                    let handler = TrySuspendCompletedHandler::create(Box::new(|_res, _ok| Ok(())));
                    let _ = wv3.TrySuspend(&handler);
                }
            }
        } else {
            let _ = controller.SetIsVisible(true);
            if let Ok(core) = controller.CoreWebView2() {
                if let Ok(wv3) = core.cast::<ICoreWebView2_3>() {
                    let _ = wv3.Resume();
                }
                if let Ok(wv19) = core.cast::<ICoreWebView2_19>() {
                    let _ = wv19.SetMemoryUsageTargetLevel(COREWEBVIEW2_MEMORY_USAGE_TARGET_LEVEL(0));
                }
            }
        }
    });
}

pub fn has_active_background_tasks(app: &tauri::AppHandle) -> bool {
    let acp_busy = app
        .try_state::<ManagedAcp>()
        .map(|s| s.0.has_active_turn())
        .unwrap_or(false);
    let tr_busy = app
        .try_state::<ManagedTranslator>()
        .map(|s| s.0.is_busy())
        .unwrap_or(false);
    let sc_busy = app
        .try_state::<ManagedSidecarInstaller>()
        .map(|s| s.0.is_busy())
        .unwrap_or(false);
    acp_busy || tr_busy || sc_busy
}

fn controller_arc(app: &tauri::AppHandle) -> Option<Arc<TrayHibernationController>> {
    app.try_state::<ManagedTrayHibernation>()
        .map(|s| s.0.clone())
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct InstanceLock {
    pid: u32,
    port: u16,
    token: String,
}

fn read_instance_lock(path: &Path) -> Option<InstanceLock> {
    let raw = fs::read_to_string(path).ok()?;
    serde_json::from_str::<InstanceLock>(&raw).ok()
}

fn write_instance_lock(path: &Path, lock: &InstanceLock) -> std::io::Result<()> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let bytes = serde_json::to_vec(lock)
        .map_err(|e| std::io::Error::new(std::io::ErrorKind::InvalidData, e))?;
    let tmp = path.with_extension(format!("json.{}.tmp", std::process::id()));
    fs::write(&tmp, &bytes)?;
    match fs::rename(&tmp, path) {
        Ok(()) => Ok(()),
        Err(_) => {
            let _ = fs::remove_file(path);
            let res = fs::rename(&tmp, path).or_else(|_| fs::write(path, &bytes));
            let _ = fs::remove_file(&tmp);
            res
        }
    }
}

pub fn try_wake_existing_instance(config_dir: &Path) -> bool {
    if std::env::var("RLA_ALLOW_MULTI_INSTANCE").as_deref() == Ok("1") {
        return false;
    }
    let lock_path = config_dir.join(INSTANCE_LOCK_FILENAME);
    let Some(lock) = read_instance_lock(&lock_path) else {
        return false;
    };
    if lock.port == 0 || lock.token.trim().is_empty() {
        return false;
    }
    let addr = SocketAddr::from(([127, 0, 0, 1], lock.port));
    let Ok(mut stream) = TcpStream::connect_timeout(&addr, Duration::from_millis(250)) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(400)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(250)));
    let msg = format!("RLA-WAKE {}\n", lock.token);
    if stream.write_all(msg.as_bytes()).is_err() {
        return false;
    }
    let _ = stream.flush();
    let mut buf = [0u8; 64];
    match stream.read(&mut buf) {
        Ok(n) if n > 0 => std::str::from_utf8(&buf[..n])
            .map(|s| s.starts_with("RLA-OK"))
            .unwrap_or(false),
        _ => false,
    }
}

pub struct SingleInstanceGuard {
    lock_path: PathBuf,
    token: String,
    port: u16,
    shutdown: Arc<AtomicBool>,
}

impl SingleInstanceGuard {
    pub fn start_with_callback(
        config_dir: &Path,
        on_wake: Arc<dyn Fn() + Send + Sync>,
    ) -> Option<Self> {
        let listener = TcpListener::bind(("127.0.0.1", 0)).ok()?;
        let port = listener.local_addr().ok()?.port();
        let pid = std::process::id();
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        let token = compute_sha256_hex(format!("rla:{pid}:{port}:{nanos}").as_bytes());
        let lock_path = config_dir.join(INSTANCE_LOCK_FILENAME);
        let lock = InstanceLock {
            pid,
            port,
            token: token.clone(),
        };
        if write_instance_lock(&lock_path, &lock).is_err() {
            return None;
        }

        let shutdown = Arc::new(AtomicBool::new(false));
        let shutdown_clone = shutdown.clone();
        let expected_cmd = format!("RLA-WAKE {token}");

        let _ = std::thread::Builder::new()
            .name("rla-single-instance".to_string())
            .spawn(move || {
                for incoming in listener.incoming() {
                    if shutdown_clone.load(Ordering::SeqCst) {
                        break;
                    }
                    let Ok(mut stream) = incoming else {
                        continue;
                    };
                    if shutdown_clone.load(Ordering::SeqCst) {
                        break;
                    }
                    let _ = stream.set_read_timeout(Some(Duration::from_millis(200)));
                    let _ = stream.set_write_timeout(Some(Duration::from_millis(200)));
                    let mut line = String::new();
                    let Ok(cloned) = stream.try_clone() else {
                        continue;
                    };
                    let mut reader = BufReader::new(cloned);
                    let _ = reader.by_ref().take(256).read_line(&mut line);
                    if line.trim() == expected_cmd {
                        on_wake();
                        let _ = stream.write_all(b"RLA-OK\n");
                        let _ = stream.flush();
                    }
                }
            });

        Some(Self {
            lock_path,
            token,
            port,
            shutdown,
        })
    }

    pub fn start(config_dir: &Path, app_handle: tauri::AppHandle) -> Option<Self> {
        let on_wake: Arc<dyn Fn() + Send + Sync> = Arc::new(move || {
            restore_or_recreate_main_window(&app_handle);
        });
        Self::start_with_callback(config_dir, on_wake)
    }

    pub fn cleanup(&self) {
        if !self.shutdown.swap(true, Ordering::SeqCst) {
            let addr = SocketAddr::from(([127, 0, 0, 1], self.port));
            let _ = TcpStream::connect_timeout(&addr, Duration::from_millis(50));
        }
        if let Some(existing) = read_instance_lock(&self.lock_path) {
            if existing.token == self.token {
                let _ = fs::remove_file(&self.lock_path);
            }
        }
    }
}

impl Drop for SingleInstanceGuard {
    fn drop(&mut self) {
        self.cleanup();
    }
}

pub fn setup_system_tray(app: &tauri::App, initial_visible: bool) -> tauri::Result<()> {
    let menu = MenuBuilder::new(app)
        .text(MENU_SHOW_ID, "显示 RLA")
        .text(MENU_HIBERNATE_ID, "立即深度休眠（释放内存）")
        .separator()
        .text(MENU_QUIT_ID, "退出 RLA")
        .build()?;

    let mut builder = TrayIconBuilder::with_id(TRAY_ID)
        .tooltip("RLA — 科研文献工作台")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app_handle: &tauri::AppHandle, event: MenuEvent| {
            match event.id().as_ref() {
                MENU_SHOW_ID => restore_or_recreate_main_window(app_handle),
                MENU_HIBERNATE_ID => {
                    let _ = execute_stage2_destroy(app_handle, None);
                }
                MENU_QUIT_ID => request_app_quit(app_handle),
                _ => {}
            }
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                restore_or_recreate_main_window(tray.app_handle());
            }
        });

    if let Some(icon) = app.default_window_icon() {
        builder = builder.icon(icon.clone());
    }
    let tray = builder.build(app)?;
    let _ = tray.set_visible(initial_visible);
    Ok(())
}

pub fn sync_close_to_tray(app: &tauri::AppHandle, enabled: bool) {
    if let Some(ctrl) = controller_arc(app) {
        ctrl.set_close_to_tray(enabled);
    }
    if let Some(tray) = app.tray_by_id(TRAY_ID) {
        let _ = tray.set_visible(enabled);
    }
}

pub fn cleanup_before_exit(app: &tauri::AppHandle) {
    if let Some(acp_state) = app.try_state::<ManagedAcp>() {
        acp_state.0.reset_session();
    }
    if let Some(sc_state) = app.try_state::<ManagedSidecarInstaller>() {
        sc_state.0.cancel();
    }
    if let Some(tr_state) = app.try_state::<ManagedTranslator>() {
        tr_state.0.cancel();
    }
    if let Some(single) = app.try_state::<ManagedSingleInstance>() {
        single.0.cleanup();
    }
    if let Some(tray) = app.tray_by_id(TRAY_ID) {
        let _ = tray.set_visible(false);
    }
}

pub fn enter_tray_stage1(app: &tauri::AppHandle, window: &tauri::WebviewWindow) {
    let Some(ctrl) = controller_arc(app) else {
        return;
    };
    let was_max = window.is_maximized().unwrap_or(false);
    let saved_size = if was_max {
        None
    } else {
        window.inner_size().ok().map(|s| (s.width, s.height))
    };

    let gen = ctrl.mark_hidden_stage1(was_max, saved_size);
    let _ = window.hide();
    #[cfg(target_os = "windows")]
    set_windows_webview_memory_level(window, true);

    let hibernate_secs = resolve_hibernate_delay_secs();
    SessionDiagnostics::global().record(
        "app",
        "info",
        format!("窗口已隐藏至系统托盘（Stage 1 低内存挂起，{}s 无任务后深度休眠）", hibernate_secs),
        None,
    );

    let app_clone = app.clone();
    let ctrl_clone = ctrl.clone();
    let _ = std::thread::Builder::new()
        .name("rla-tray-hibernate".to_string())
        .spawn(move || {
            let sleep_while_stage1 = |total: Duration| -> bool {
                let deadline = std::time::Instant::now() + total;
                while std::time::Instant::now() < deadline {
                    if !ctrl_clone.should_run_stage1_suspend(gen) {
                        return false;
                    }
                    let rem = deadline.saturating_duration_since(std::time::Instant::now());
                    std::thread::sleep(rem.min(Duration::from_millis(250)));
                }
                ctrl_clone.should_run_stage1_suspend(gen)
            };

            if !sleep_while_stage1(Duration::from_millis(STAGE1_SUSPEND_DELAY_MS)) {
                return;
            }
            if !has_active_background_tasks(&app_clone) {
                #[cfg(target_os = "windows")]
                if let Some(wv) = app_clone.get_webview_window(MAIN_WINDOW_LABEL) {
                    set_windows_webview_suspended(&wv, true);
                }
            }

            let remaining_secs = hibernate_secs.saturating_sub(2);
            if remaining_secs > 0 && !sleep_while_stage1(Duration::from_secs(remaining_secs)) {
                return;
            }
            while ctrl_clone.should_run_stage1_suspend(gen) {
                if has_active_background_tasks(&app_clone) {
                    SessionDiagnostics::global().record(
                        "app",
                        "info",
                        "检测到后台翻译或 AI 对话仍在进行，推迟托盘深度休眠",
                        None,
                    );
                    if !sleep_while_stage1(Duration::from_secs(BUSY_RECHECK_SECS)) {
                        return;
                    }
                    continue;
                }
                let _ = execute_stage2_destroy(&app_clone, Some(gen));
                break;
            }
        });
}

pub fn execute_stage2_destroy(app: &tauri::AppHandle, expected_gen: Option<u64>) -> bool {
    let Some(ctrl) = controller_arc(app) else {
        return false;
    };
    if has_active_background_tasks(app) {
        SessionDiagnostics::global().record(
            "app",
            "info",
            "后台仍有活跃翻译 / 安装 / AI 任务，已跳过 Stage 2 WebView 销毁",
            None,
        );
        return false;
    }
    if !ctrl.try_begin_stage2_hibernation(expected_gen, false) {
        return false;
    }
    if let Some(wv) = app.get_webview_window(MAIN_WINDOW_LABEL) {
        if let Err(err) = wv.destroy() {
            ctrl.mark_active();
            SessionDiagnostics::global().record(
                "app",
                "error",
                format!("销毁主窗口进入 Stage 2 休眠失败：{err}"),
                None,
            );
            return false;
        }
        SessionDiagnostics::global().record(
            "app",
            "info",
            "已进入托盘深度休眠（Stage 2），已销毁 WebView 释放内存",
            None,
        );
        return true;
    }
    false
}

pub fn restore_or_recreate_main_window(app: &tauri::AppHandle) {
    let Some(ctrl) = controller_arc(app) else {
        return;
    };
    let (prev_phase, was_max, _saved_size) = ctrl.mark_active();

    if let Some(wv) = app.get_webview_window(MAIN_WINDOW_LABEL) {
        #[cfg(target_os = "windows")]
        set_windows_webview_suspended(&wv, false);
        let _ = wv.show();
        let _ = wv.unminimize();
        let _ = wv.set_focus();
        if prev_phase != TrayPhase::Active {
            SessionDiagnostics::global().record(
                "app",
                "info",
                "已从托盘 Stage 1 秒开恢复主窗口",
                None,
            );
        }
        return;
    }

    let Some(win_cfg) = app.config().app.windows.first().cloned() else {
        SessionDiagnostics::global().record(
            "app",
            "error",
            "重建主窗口失败：未找到默认窗口配置",
            None,
        );
        return;
    };
    let mut builder = match WebviewWindowBuilder::from_config(app, &win_cfg) {
        Ok(b) => b,
        Err(err) => {
            SessionDiagnostics::global().record(
                "app",
                "error",
                format!("重建主窗口构建器失败：{err}"),
                None,
            );
            return;
        }
    };
    if was_max {
        builder = builder.maximized(true);
    }
    match builder.build() {
        Ok(wv) => {
            let _ = wv.show();
            let _ = wv.set_focus();
            SessionDiagnostics::global().record(
                "app",
                "info",
                "已从深度休眠重建主窗口并恢复会话状态",
                None,
            );
        }
        Err(err) => {
            SessionDiagnostics::global().record(
                "app",
                "error",
                format!("重建主窗口失败：{err}"),
                None,
            );
        }
    }
}

pub fn request_app_quit(app: &tauri::AppHandle) {
    if let Some(ctrl) = controller_arc(app) {
        ctrl.begin_quit();
    }
    cleanup_before_exit(app);
    app.exit(0);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stage1_to_wake_cancels_stale_generation() {
        let ctrl = TrayHibernationController::new();
        assert_eq!(ctrl.phase(), TrayPhase::Active);

        let gen1 = ctrl.mark_hidden_stage1(true, None);
        assert_eq!(ctrl.phase(), TrayPhase::HiddenStage1);
        assert!(ctrl.should_run_stage1_suspend(gen1));

        let (prev, was_max, _) = ctrl.mark_active();
        assert_eq!(prev, TrayPhase::HiddenStage1);
        assert!(was_max);
        assert!(!ctrl.should_run_stage1_suspend(gen1));
        assert!(!ctrl.try_begin_stage2_hibernation(Some(gen1), false));
    }

    #[test]
    fn stage2_blocks_when_busy_and_consumes_exit_guard_once() {
        let ctrl = TrayHibernationController::new();
        let gen1 = ctrl.mark_hidden_stage1(false, Some((1280, 820)));

        // Active background task must block Stage 2 destruction.
        assert!(!ctrl.try_begin_stage2_hibernation(Some(gen1), true));
        assert_eq!(ctrl.phase(), TrayPhase::HiddenStage1);

        // Once idle, Stage 2 succeeds and arms the one-shot exit guard.
        assert!(ctrl.try_begin_stage2_hibernation(Some(gen1), false));
        assert_eq!(ctrl.phase(), TrayPhase::HibernatedStage2);
        assert!(ctrl.consume_hibernation_exit_guard());
        // Consumed once so explicit Cmd+Q / exit is never blocked afterwards.
        assert!(!ctrl.consume_hibernation_exit_guard());

        // Waking transitions back to Active with saved dimensions.
        let (prev, was_max, size) = ctrl.mark_active();
        assert_eq!(prev, TrayPhase::HibernatedStage2);
        assert!(!was_max);
        assert_eq!(size, Some((1280, 820)));
    }

    #[test]
    fn ui_session_store_roundtrips_and_enforces_size_limit() {
        let store = UiSessionStore::new();
        assert!(store.take().is_none());

        let payload = serde_json::json!({ "view": "reading", "pdfPageNum": 4 });
        store.save(payload.clone()).unwrap();
        assert_eq!(store.take(), Some(payload));
        assert!(store.take().is_none());

        let oversized = serde_json::json!({ "blob": "x".repeat(MAX_UI_STATE_BYTES + 16) });
        assert!(store.save(oversized).is_err());
    }

    #[test]
    fn close_to_tray_defaults_false_and_toggles() {
        let ctrl = TrayHibernationController::new();
        assert!(!ctrl.close_to_tray());
        ctrl.set_close_to_tray(true);
        assert!(ctrl.close_to_tray());
        ctrl.set_close_to_tray(false);
        assert!(!ctrl.close_to_tray());
    }

    #[test]
    fn single_instance_wakes_matching_token_rejects_forged_and_cleans_up() {
        let dir = tempfile::TempDir::new().unwrap();
        let lock_path = dir.path().join(INSTANCE_LOCK_FILENAME);

        // Stale lock pointing to an unused/closed port must return false.
        let dead_port = {
            let tmp = TcpListener::bind(("127.0.0.1", 0)).unwrap();
            tmp.local_addr().unwrap().port()
        };
        write_instance_lock(
            &lock_path,
            &InstanceLock {
                pid: 99999,
                port: dead_port,
                token: "deadtoken".to_string(),
            },
        )
        .unwrap();
        assert!(!try_wake_existing_instance(dir.path()));

        let wake_hits = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let wake_hits_cb = wake_hits.clone();
        let guard = SingleInstanceGuard::start_with_callback(
            dir.path(),
            Arc::new(move || {
                wake_hits_cb.fetch_add(1, Ordering::SeqCst);
            }),
        )
        .expect("single instance listener should start");

        // Wrong token must NOT trigger wake callback.
        let addr = SocketAddr::from(([127, 0, 0, 1], guard.port));
        let mut forged = TcpStream::connect_timeout(&addr, Duration::from_millis(250)).unwrap();
        forged.write_all(b"RLA-WAKE wrong-token\n").unwrap();
        let _ = forged.flush();
        std::thread::sleep(Duration::from_millis(60));
        assert_eq!(wake_hits.load(Ordering::SeqCst), 0);

        // Valid lock wake must succeed and invoke callback once.
        assert!(try_wake_existing_instance(dir.path()));
        assert_eq!(wake_hits.load(Ordering::SeqCst), 1);

        guard.cleanup();
        assert!(!lock_path.exists());
    }
}
