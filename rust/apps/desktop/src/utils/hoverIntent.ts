/**
 * Spatial hover-intent controller for side navigation rails (kubai-design-tips 025).
 * Fast sweeps never trigger previews; dwelling opens one card at a time;
 * sibling switches inside an already-open rail are snappier.
 */
const OPEN_DELAY_MS = 320;
const SIBLING_SWITCH_MS = 90;
const CLOSE_GRACE_MS = 260;
const FAST_SPEED_PX_PER_MS = 0.18;

const boundRails = new WeakSet<HTMLElement>();

export function closeRailHoverPreviews(rail: HTMLElement): void {
  rail.querySelectorAll<HTMLElement>(".edge-slot.hover-open").forEach((el) => {
    el.classList.remove("hover-open");
  });
}

export function attachRailHoverIntent(rail: HTMLElement): void {
  if (boundRails.has(rail)) return;
  boundRails.add(rail);

  let openTimer: number | null = null;
  let closeTimer: number | null = null;
  let activeSlot: HTMLElement | null = null;
  let pendingSlot: HTMLElement | null = null;
  let lastX = 0;
  let lastY = 0;
  let lastTime = 0;

  const clearOpen = () => {
    if (openTimer !== null) {
      window.clearTimeout(openTimer);
      openTimer = null;
    }
    pendingSlot = null;
  };

  const clearClose = () => {
    if (closeTimer !== null) {
      window.clearTimeout(closeTimer);
      closeTimer = null;
    }
  };

  const setOpenSlot = (slot: HTMLElement | null) => {
    if (activeSlot === slot) return;
    if (activeSlot) activeSlot.classList.remove("hover-open");
    rail.querySelectorAll<HTMLElement>(".edge-slot.hover-open").forEach((el) => {
      if (el !== slot) el.classList.remove("hover-open");
    });
    activeSlot = slot;
    if (activeSlot) activeSlot.classList.add("hover-open");
  };

  const scheduleOpen = (slot: HTMLElement, delayMs: number) => {
    clearClose();
    clearOpen();
    pendingSlot = slot;
    openTimer = window.setTimeout(() => {
      openTimer = null;
      if (pendingSlot === slot && rail.contains(slot)) {
        setOpenSlot(slot);
      }
      pendingSlot = null;
    }, delayMs);
  };

  const scheduleClose = () => {
    clearOpen();
    clearClose();
    closeTimer = window.setTimeout(() => {
      closeTimer = null;
      setOpenSlot(null);
    }, CLOSE_GRACE_MS);
  };

  const resolveSlot = (target: EventTarget | null): HTMLElement | null => {
    if (!(target instanceof Element)) return null;
    const slot = target.closest<HTMLElement>(".edge-slot");
    return slot && rail.contains(slot) ? slot : null;
  };

  rail.addEventListener("pointerenter", (ev) => {
    lastX = ev.clientX;
    lastY = ev.clientY;
    lastTime = performance.now();
  });

  rail.addEventListener("pointerover", (ev) => {
    const slot = resolveSlot(ev.target);
    if (!slot) return;
    const fromSlot = resolveSlot(ev.relatedTarget);
    if (fromSlot === slot) return;
    if (slot === activeSlot) {
      clearClose();
      clearOpen();
      return;
    }
    const delay = activeSlot ? SIBLING_SWITCH_MS : OPEN_DELAY_MS;
    scheduleOpen(slot, delay);
  });

  rail.addEventListener("pointermove", (ev) => {
    const now = performance.now();
    const dt = Math.max(8, now - (lastTime || now - 16));
    const dist = Math.hypot(ev.clientX - lastX, ev.clientY - lastY);
    const speed = dist / dt;
    lastX = ev.clientX;
    lastY = ev.clientY;
    lastTime = now;

    const slot = resolveSlot(ev.target);
    if (!slot) return;
    if (slot !== activeSlot && speed > FAST_SPEED_PX_PER_MS && !activeSlot) {
      // Cursor is sweeping across fast; restart dwell clock so preview does not flash.
      scheduleOpen(slot, OPEN_DELAY_MS);
    }
  });

  rail.addEventListener("pointerout", (ev) => {
    const fromSlot = resolveSlot(ev.target);
    if (!fromSlot) return;
    const toSlot = resolveSlot(ev.relatedTarget);
    if (toSlot === fromSlot) return;
    if (!toSlot) {
      scheduleClose();
    }
  });

  rail.addEventListener("pointerleave", () => {
    scheduleClose();
  });

  rail.addEventListener("click", () => {
    clearOpen();
    clearClose();
    setOpenSlot(null);
  });

  rail.addEventListener("focusout", (ev) => {
    const next = ev.relatedTarget;
    if (!(next instanceof Node) || !rail.contains(next)) {
      clearOpen();
      clearClose();
      setOpenSlot(null);
    }
  });

  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && (activeSlot || pendingSlot)) {
      clearOpen();
      clearClose();
      setOpenSlot(null);
    }
  });
}
