import "./fonts";
import "./styles/v3.css";
import "./styles/window-chrome.css";

import {
  detectTranslatorSidecar,
  getDiagnosticsSummary,
  getSavedSecrets,
  getWorkspaceSnapshot,
  isTauriRuntime,
  parseIpcError,
  probeZoteroLocal,
  recordFrontendDiagnostic,
  savePreferences,
} from "./ipc";
import { fallbackInvoke } from "./ipc_browser_fallback";
import { applyGlobalAppearanceVars, initThemeRuntimeListeners } from "./renderers/themeManager";
import {
  applyWorkspaceSnapshot,
  createInitialState,
  getState,
  hydrateStoredCustomMedia,
  setAppState,
  showToast,
  syncDraftFromApplied,
} from "./state/store";
import type { WorkspaceSnapshot } from "./ipc";
import {
  bindAgentDockEvents,
  closeAgentChatOnly,
  closeAgentConfigPopover,
  collapseAgentDock,
  expandAgentDock,
  renderAgentConfigPopover,
  setReadingAiOpen,
  syncAgentLayout,
  triggerPrompt,
} from "./views/agentDock";
import {
  handleStudioBackdropClick,
  navigateStudioBack,
  openSettingsDetail,
  registerViewCallbacks,
  renderAll,
  selectFieldMode,
  updateGlobalBadges,
} from "./views/navigation";
import { checkForAppUpdate, initAppVersion } from "./updater";
import { refreshAppearancePreviewOnly } from "./views/settings";
import {
  bindStaticOnboardingEvents,
  closeOnboarding,
  goOnboardingStep,
  renderOnboardingOverlay,
} from "./views/onboarding";
import {
  bindStaticReadingEvents,
  renderReadingView,
  resyncReadingPdfLayout,
  stopReadingTimer,
  syncReadingAiButtons,
} from "./views/reading";
import {
  bindStaticStudioShellEvents,
  handleImportPaperClick,
  onFieldSearchInput,
  renderFieldStageOnly,
  renderStudioField,
} from "./views/studio";
import { initWindowChrome } from "./views/windowChrome";
import { bindStaticShareReportModalEvents, closeShareReportModal } from "./views/tools";
import { bindStaticZoteroModalEvents, closeZoteroImportModal } from "./views/zoteroImportModal";

registerViewCallbacks({
  renderStudioField,
  renderFieldStageOnly,
  renderReadingView,
  renderAgentConfigPopover,
  renderOnboardingOverlay,
  collapseAgentDock,
  closeAgentChatOnly,
  closeAgentConfigPopover,
  stopReadingTimer,
  triggerAgentPrompt: triggerPrompt,
  syncAgentLayout,
  setReadingAiOpen,
  resyncReadingPdfLayout,
  syncReadingAiButtons,
});

function bindGlobalStaticEvents(): void {
  document.getElementById("hero-wordmark")?.addEventListener("click", () => {
    const s = getState();
    s.returnToReading = null;
    s.search = "";
    const inp = document.getElementById("field-search-input") as HTMLInputElement | null;
    if (inp) inp.value = "";
    selectFieldMode("home");
  });

  const searchInp = document.getElementById("field-search-input") as HTMLInputElement | null;
  searchInp?.addEventListener("input", () => {
    onFieldSearchInput(searchInp.value);
  });

  document.getElementById("import-paper-btn")?.addEventListener("click", () => {
    void handleImportPaperClick();
  });

  document.getElementById("corner-settings-btn")?.addEventListener("click", () => {
    selectFieldMode("settings");
  });

  document.getElementById("corner-tools-btn")?.addEventListener("click", () => {
    selectFieldMode("tools");
  });

  document.getElementById("studio-scroll")?.addEventListener("click", (e) => {
    handleStudioBackdropClick(e);
  });

  document.getElementById("onboarding-overlay")?.addEventListener("click", (e) => {
    if (e.target === document.getElementById("onboarding-overlay")) {
      closeOnboarding();
    }
  });

  document.addEventListener("keydown", (e) => {
    const s = getState();
    if (s.shareReportModalOpen) {
      if (e.key === "Escape") {
        e.preventDefault();
        closeShareReportModal();
      }
      return;
    }
    if (s.zoteroModalOpen) {
      if (e.key === "Escape") {
        e.preventDefault();
        closeZoteroImportModal();
      }
      return;
    }
    if (s.onboardingOpen) {
      if (e.key === "Escape") {
        e.preventDefault();
        closeOnboarding();
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        if (s.onboardingStep < 4) goOnboardingStep(s.onboardingStep + 1);
        else closeOnboarding();
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        if (s.onboardingStep > 0) goOnboardingStep(s.onboardingStep - 1);
      }
      return;
    }

    const activeTag = document.activeElement?.tagName ?? "";
    const inInput = ["INPUT", "TEXTAREA", "SELECT"].includes(activeTag);
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      if (s.view !== "studio") selectFieldMode("home");
      searchInp?.focus();
      searchInp?.select();
    } else if (
      (e.ctrlKey || e.metaKey) &&
      !e.altKey &&
      !inInput &&
      !s.onboardingOpen &&
      !s.zoteroModalOpen &&
      (e.key === "=" || e.key === "+" || e.key === "-" || e.key === "_" || e.key === "0")
    ) {
      e.preventDefault();
      const current = Math.max(12, Math.min(20, Math.round(s.preferences.ui_size || 14)));
      const next =
        e.key === "0"
          ? 14
          : e.key === "=" || e.key === "+"
            ? Math.min(20, current + 1)
            : Math.max(12, current - 1);
      if (next !== current) {
        s.preferences.ui_size = next;
        s.draftAppearance.ui_size = next;
        applyGlobalAppearanceVars();
        const slider = document.querySelector<HTMLInputElement>(
          'input[data-action="draft-ui-size"]',
        );
        if (slider) slider.value = String(next);
        document
          .querySelectorAll<HTMLButtonElement>('[data-action="draft-ui-size-preset"]')
          .forEach((btn) => {
            btn.classList.toggle("primary", Number(btn.dataset.val) === next);
          });
        refreshAppearancePreviewOnly();
        void savePreferences(s.preferences)
          .then((saved) => {
            s.preferences = saved;
          })
          .catch((err) => {
            showToast(parseIpcError(err).message);
          });
      }
      showToast(`界面字号：${next} px（${Math.round((next / 14) * 100)}%）`);
    } else if (e.key === "/" && !inInput) {
      e.preventDefault();
      expandAgentDock();
    } else if (e.key === "Escape") {
      navigateStudioBack();
    }
  });
}

async function bootstrap(): Promise<void> {
  await initWindowChrome();

  let snap: WorkspaceSnapshot;
  let startupError: string | null = null;
  let migrationCandidate: string | null = null;

  try {
    snap = await getWorkspaceSnapshot();
  } catch (err) {
    const parsed = parseIpcError(err);
    startupError = parsed.message;
    if (parsed.code === "SchemaVersionMismatch") {
      migrationCandidate = "default-workspace";
    }
    snap = await fallbackInvoke<WorkspaceSnapshot>("get_workspace_snapshot");
  }

  setAppState(createInitialState(snap));
  applyWorkspaceSnapshot(snap);

  try {
    const vault = await getSavedSecrets();
    const st = getState();
    st.savedSecrets = vault.secrets;
    st.secretCipherLabel = vault.cipher_label;
    st.sessionCustomApiKey = vault.secrets["agent:custom"] ?? "";
    const trSlot = `translator:${st.preferences.translator_config.service}`;
    st.sessionTranslatorKey = vault.secrets[trSlot] ?? "";
  } catch {
    // Non-fatal in preview or restricted env
  }

  if (migrationCandidate) {
    const st = getState();
    st.pendingMigrationDir = migrationCandidate;
    st.pendingMigrationError = startupError ?? "";
  }

  await hydrateStoredCustomMedia();
  syncDraftFromApplied();
  applyGlobalAppearanceVars(() => {
    applyGlobalAppearanceVars();
  });

  initThemeRuntimeListeners(() => {
    syncDraftFromApplied();
    updateGlobalBadges();
    const cur = getState();
    if (cur.view === "studio" && ["settings", "tools"].includes(cur.fieldMode)) {
      renderFieldStageOnly();
    }
  });

  bindGlobalStaticEvents();
  bindStaticStudioShellEvents();
  bindStaticReadingEvents();
  bindAgentDockEvents();
  bindStaticOnboardingEvents();
  bindStaticZoteroModalEvents();
  bindStaticShareReportModalEvents();

  window.addEventListener("error", (ev) => {
    void recordFrontendDiagnostic(
      "frontend",
      "error",
      ev.message || "Unhandled window error",
      ev.filename ? `${ev.filename}:${ev.lineno}` : undefined,
    ).catch(() => {});
  });
  window.addEventListener("unhandledrejection", (ev) => {
    const msg = ev.reason instanceof Error ? ev.reason.message : String(ev.reason ?? "Promise rejection");
    void recordFrontendDiagnostic("frontend", "error", msg, "unhandledrejection").catch(() => {});
  });

  renderAll();

  void getDiagnosticsSummary()
    .then((sum) => {
      getState().diagnosticsSummary = sum;
    })
    .catch(() => {});

  void probeZoteroLocal()
    .then((res) => {
      const st = getState();
      st.zoteroProbe = res;
      if (res.running) {
        st.preferences.zotero_port = String(res.port);
        st.testStatusZotero = res.message;
      }
      if (st.onboardingOpen) {
        renderOnboardingOverlay(false);
      } else if (
        st.view === "studio" &&
        (st.fieldMode === "library" ||
          st.fieldMode === "inbox" ||
          (st.fieldMode === "settings" && st.settingsTab === "connectors"))
      ) {
        renderFieldStageOnly();
      }
    })
    .catch(() => {});

  const customSidecarPath = getState().preferences.translator_config.custom_cli_path.trim();
  void detectTranslatorSidecar(customSidecarPath || undefined)
    .then((res) => {
      const st = getState();
      st.sidecarProbe = res;
      if (st.view === "studio" && st.fieldMode === "settings" && st.settingsTab === "connectors") {
        renderFieldStageOnly();
      }
    })
    .catch(() => {});

  void initAppVersion().then(() => {
    const st = getState();
    if (st.view === "studio" && st.fieldMode === "settings" && st.settingsTab === "about") {
      renderFieldStageOnly();
    }
  });

  if (isTauriRuntime() && getState().preferences.check_updates_on_startup) {
    window.setTimeout(() => {
      const cur = getState();
      if (!cur.preferences.check_updates_on_startup) return;
      void checkForAppUpdate({
        silent: true,
        onStateChange: () => {
          const st = getState();
          if (st.view === "studio" && st.fieldMode === "settings" && st.settingsTab === "about") {
            renderFieldStageOnly();
          }
        },
        onOpenUpdater: () => {
          openSettingsDetail("about");
        },
      });
    }, 2000);
  }

  if (startupError) {
    showToast(`工作区初始化提示：${startupError}`);
  }
}

void bootstrap();
