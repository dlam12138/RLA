'use strict';

/*
 * Reicon 1.2.5 outline paths
 * Copyright (c) 2025 REICON
 *
 * MIT License
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 *
 * Outline names used below: Book6, Task, More, Copy3, Refresh3, Category,
 * Folder4, EyeOpen, Add, Play3, Filter3, SearchNormal, ChevronLeft,
 * ChevronRight, ChevronDown, Link8, Paperclip6, Warning, Xmark and Check3.
 */

/*
 * RLA Workbench — desktop-only Obsidian plugin.
 *
 * This file is a directly loadable CommonJS plugin. It talks only to a
 * literal IPv4 loopback endpoint with Node's http module, keeps the bearer
 * token in memory, never writes to the Vault, and only navigates to files
 * that are already indexed by Obsidian inside the RLA-owned directories.
 */

const http = require('http');
const crypto = require('crypto');
const { Plugin, ItemView, Modal, Notice, TFile } = require('obsidian');

const VIEW_TYPE = 'rla-workbench-view';
const HOST = '127.0.0.1';
const DEFAULT_PORT = 18765;
const API_PREFIX = '/v1';
const MARKER_CANDIDATES = Object.freeze(['RLA-Workbench.json', 'vault/RLA-Workbench.json']);
const MARKER_KIND = 'rla-workbench-demo-v1';
const CONTENT_DIRS = Object.freeze(['Generated', 'Handwritten', 'Assets']);
const READING_STATUSES = Object.freeze(['read', 'deep_read']);
const SOURCE_STATUSES = Object.freeze(['fresh', 'stale', 'unavailable']);
// The service re-freezes a plan only for these statuses; an active batch is
// the normal baseline for the next publish plan, not a reason to block it.
const PREVIEW_TASK_STATUSES = Object.freeze([
  'awaiting_approval',
  'approved',
  'needs_review',
]);
// The service rejects cancel for succeeded, cancelled, and running tasks.
// `running` is deliberately absent: it returns 409 invalid_state.
const CANCELABLE_TASK_STATUSES = Object.freeze([
  'awaiting_approval',
  'approved',
  'waiting_for_acp',
  'needs_review',
  'partial',
  'failed',
]);
const HANDOFF_TASK_STATUSES = Object.freeze([
  'waiting_for_acp',
  'needs_review',
  'running',
  'partial',
  'failed',
]);
// The service accepts a new attempt for exactly these statuses. A cancelled
// task, an unverified manual result, and a conflicted plan can all be retried;
// the new attempt still requires its own preview and approval.
const RETRYABLE_TASK_STATUSES = Object.freeze([
  'failed',
  'partial',
  'needs_review',
  'cancelled',
  'waiting_for_acp',
]);
// Requests whose lost response leaves a user-visible write (or a task
// creation) that must be reconciled. Preview and refresh are intentionally
// excluded: they are safe to request again without a user-visible duplicate.
const PENDING_ACTION_LABELS = Object.freeze({
  create: '创建任务',
  approve: '批准计划',
  run: '执行计划',
  retry: '重试任务',
  cancel: '取消任务',
  handoff: '生成交接载荷',
  result: '提交产物摘要',
  reading: '记录阅读状态',
});
const DIFF_EXCERPT_MAX_LINES = 60;
const DIFF_EXCERPT_MAX_CHARS = 4000;
const PLAN_FILES_PAGE_SIZE = 50;

const MAX_RESPONSE_BYTES = 4 * 1024 * 1024;
const MAX_REQUEST_BYTES = 64 * 1024;
const REQUEST_TIMEOUT_MS = 15000;
// A publish run writes the whole batch before it replies. The regular request
// budget is too narrow for a 29-file batch on slower disks, and timing out
// would hide a successful publication. Only this request gets the longer
// budget; every other request keeps the default above.
const PUBLISH_RUN_TIMEOUT_MS = 60000;
const MAX_MARKER_BYTES = 64 * 1024;
const MAX_TOKEN_LENGTH = 4096;
const MAX_VAULT_PATH_LENGTH = 1024;
const WINDOWS_RESERVED_DEVICE_NAMES = new Set([
  'CON', 'PRN', 'AUX', 'NUL', 'CONIN$', 'CONOUT$',
  'COM1', 'COM2', 'COM3', 'COM4', 'COM5', 'COM6', 'COM7', 'COM8', 'COM9',
  'COM¹', 'COM²', 'COM³',
  'LPT1', 'LPT2', 'LPT3', 'LPT4', 'LPT5', 'LPT6', 'LPT7', 'LPT8', 'LPT9',
  'LPT¹', 'LPT²', 'LPT³',
]);
const POLL_INTERVAL_MS = 60000;
const MENU_OPEN_DELAY_MS = 120;
const MENU_CLOSE_DELAY_MS = 220;
const MENU_SAFE_EDGE = 8;

const REICON_OUTLINE_PATHS = Object.freeze({"Book6":[{"tag":"path","attrs":{"d":"M3.5 18V7C3.5 3 4.5 2 8.5 2H15.5C19.5 2 20.5 3 20.5 7V17C20.5 17.14 20.5 17.28 20.49 17.42","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M6.35 15H20.5V18.5C20.5 20.43 18.93 22 17 22H7C5.07 22 3.5 20.43 3.5 18.5V17.85C3.5 16.28 4.78 15 6.35 15Z","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M8 7H16","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M8 10.5H13","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}}],"Task":[{"tag":"path","attrs":{"d":"M11 19.5H21","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M11 12.5H21","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M11 5.5H21","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M3 5.5L4 6.5L7 3.5","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M3 12.5L4 13.5L7 10.5","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M3 19.5L4 20.5L7 17.5","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}}],"More":[{"tag":"path","attrs":{"d":"M5 10C3.9 10 3 10.9 3 12C3 13.1 3.9 14 5 14C6.1 14 7 13.1 7 12C7 10.9 6.1 10 5 10Z","stroke":"currentColor","stroke-linejoin":"round","stroke-linecap":"round","stroke-width":"1.5"}},{"tag":"path","attrs":{"d":"M19 10C17.9 10 17 10.9 17 12C17 13.1 17.9 14 19 14C20.1 14 21 13.1 21 12C21 10.9 20.1 10 19 10Z","stroke":"currentColor","stroke-linejoin":"round","stroke-linecap":"round","stroke-width":"1.5"}},{"tag":"path","attrs":{"d":"M12 10C10.9 10 10 10.9 10 12C10 13.1 10.9 14 12 14C13.1 14 14 13.1 14 12C14 10.9 13.1 10 12 10Z","stroke":"currentColor","stroke-linejoin":"round","stroke-linecap":"round","stroke-width":"1.5"}}],"Copy3":[{"tag":"path","attrs":{"d":"M16 12.9V17.1C16 20.6 14.6 22 11.1 22H6.9C3.4 22 2 20.6 2 17.1V12.9C2 9.4 3.4 8 6.9 8H11.1C14.6 8 16 9.4 16 12.9Z","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M22 6.9V11.1C22 14.6 20.6 16 17.1 16H16V12.9C16 9.4 14.6 8 11.1 8H8V6.9C8 3.4 9.4 2 12.9 2H17.1C20.6 2 22 3.4 22 6.9Z","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}}],"Refresh3":[{"tag":"path","attrs":{"d":"M14.55 21.67C18.84 20.54 22 16.64 22 12C22 6.48 17.56 2 12 2C5.33 2 2 7.56 2 7.56M2 7.56V3M2 7.56H4.01H6.44","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M2 12C2 17.52 6.48 22 12 22","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round","stroke-dasharray":"3 3"}}],"Category":[{"tag":"path","attrs":{"d":"M5 10H7C9 10 10 9 10 7V5C10 3 9 2 7 2H5C3 2 2 3 2 5V7C2 9 3 10 5 10Z","stroke":"currentColor","stroke-width":"1.5","stroke-miterlimit":"10","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M17 10H19C21 10 22 9 22 7V5C22 3 21 2 19 2H17C15 2 14 3 14 5V7C14 9 15 10 17 10Z","stroke":"currentColor","stroke-width":"1.5","stroke-miterlimit":"10","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M17 22H19C21 22 22 21 22 19V17C22 15 21 14 19 14H17C15 14 14 15 14 17V19C14 21 15 22 17 22Z","stroke":"currentColor","stroke-width":"1.5","stroke-miterlimit":"10","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M5 22H7C9 22 10 21 10 19V17C10 15 9 14 7 14H5C3 14 2 15 2 17V19C2 21 3 22 5 22Z","stroke":"currentColor","stroke-width":"1.5","stroke-miterlimit":"10","stroke-linecap":"round","stroke-linejoin":"round"}}],"Folder4":[{"tag":"path","attrs":{"d":"M22 11V17C22 21 21 22 17 22H7C3 22 2 21 2 17V7C2 3 3 2 7 2H8.5C10 2 10.33 2.44 10.9 3.2L12.4 5.2C12.78 5.7 13 6 14 6H17C21 6 22 7 22 11Z","stroke":"currentColor","stroke-linejoin":"round","stroke-linecap":"round","stroke-width":"1.5","stroke-miterlimit":"10"}}],"EyeOpen":[{"tag":"path","attrs":{"d":"M 2.4787 10.6666 c 2.42 -2.468 5.792 -4 9.5213 -4 s 7.1013 1.5307 9.5213 4","fill":"none","stroke":"currentColor","stroke-linecap":"round","stroke-linejoin":"round","stroke-width":"1.5"}},{"tag":"circle","attrs":{"cx":"12","cy":"14","r":"3.6667","fill":"none","stroke":"currentColor","stroke-linecap":"round","stroke-linejoin":"round","stroke-width":"1.5"}},{"tag":"line","attrs":{"x1":"5.3613","y1":"8.4373","x2":"3.6667","y2":"5.6667","fill":"none","stroke":"currentColor","stroke-linecap":"round","stroke-linejoin":"round","stroke-width":"1.5"}},{"tag":"line","attrs":{"x1":"9.7333","y1":"6.8586","x2":"9.0973","y2":"3.692","fill":"none","stroke":"currentColor","stroke-linecap":"round","stroke-linejoin":"round","stroke-width":"1.5"}},{"tag":"line","attrs":{"x1":"18.6386","y1":"8.4373","x2":"20.3333","y2":"5.6667","fill":"none","stroke":"currentColor","stroke-linecap":"round","stroke-linejoin":"round","stroke-width":"1.5"}},{"tag":"line","attrs":{"x1":"14.2666","y1":"6.8586","x2":"14.9026","y2":"3.692","fill":"none","stroke":"currentColor","stroke-linecap":"round","stroke-linejoin":"round","stroke-width":"1.5"}}],"Add":[{"tag":"path","attrs":{"d":"M6 12H18","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M12 18V6","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}}],"Play3":[{"tag":"path","attrs":{"d":"M4 11.9999V8.43989C4 4.01989 7.13 2.2099 10.96 4.4199L14.05 6.1999L17.14 7.9799C20.97 10.1899 20.97 13.8099 17.14 16.0199L14.05 17.7999L10.96 19.5799C7.13 21.7899 4 19.9799 4 15.5599V11.9999Z","stroke":"currentColor","stroke-width":"1.5","stroke-miterlimit":"10","stroke-linecap":"round","stroke-linejoin":"round"}}],"Filter3":[{"tag":"path","attrs":{"d":"M5.40002 2.09998H18.6C19.7 2.09998 20.6 2.99998 20.6 4.09998V6.29998C20.6 7.09998 20.1 8.09998 19.6 8.59998L15.3 12.4C14.7 12.9 14.3 13.9 14.3 14.7V19C14.3 19.6 13.9 20.4 13.4 20.7L12 21.6C10.7 22.4 8.90002 21.5 8.90002 19.9V14.6C8.90002 13.9 8.50002 13 8.10002 12.5L4.30002 8.49998C3.80002 7.99998 3.40002 7.09998 3.40002 6.49998V4.19998C3.40002 2.99998 4.30002 2.09998 5.40002 2.09998Z","stroke":"currentColor","stroke-width":"1.5","stroke-miterlimit":"10","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M10.93 2.09998L6 9.99998","stroke":"currentColor","stroke-width":"1.5","stroke-miterlimit":"10","stroke-linecap":"round","stroke-linejoin":"round"}}],"SearchNormal":[{"tag":"path","attrs":{"d":"M11 20C15.9706 20 20 15.9706 20 11C20 6.02944 15.9706 2 11 2C6.02944 2 2 6.02944 2 11C2 15.9706 6.02944 20 11 20Z","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M18.9299 20.6898C19.4599 22.2898 20.6699 22.4498 21.5999 21.0498C22.4499 19.7698 21.8899 18.7198 20.3499 18.7198C19.2099 18.7098 18.5699 19.5998 18.9299 20.6898Z","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}}],"ChevronLeft":[{"tag":"polyline","attrs":{"points":"15.3333 20.3333 7 12 15.3333 3.6667","fill":"none","stroke":"currentColor","stroke-linecap":"round","stroke-linejoin":"round","stroke-width":"1.5"}}],"ChevronRight":[{"tag":"polyline","attrs":{"points":"8.6666 3.6667 17 12 8.6666 20.3333","fill":"none","stroke":"currentColor","stroke-linecap":"round","stroke-linejoin":"round","stroke-width":"1.5"}}],"ChevronDown":[{"tag":"polyline","attrs":{"points":"20.3333 8.6666 12 17 3.6667 8.6666","fill":"none","stroke":"currentColor","stroke-linecap":"round","stroke-linejoin":"round","stroke-width":"1.5"}}],"Link8":[{"tag":"path","attrs":{"d":"M3.27 12C2.48 11.05 2 9.83 2 8.5C2 5.48 4.47 3 7.5 3H12.5C15.52 3 18 5.48 18 8.5C18 11.52 15.53 14 12.5 14H10","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M20.73 12C21.52 12.95 22 14.17 22 15.5C22 18.52 19.53 21 16.5 21H11.5C8.48 21 6 18.52 6 15.5C6 12.48 8.47 10 11.5 10H14","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}}],"Paperclip6":[{"tag":"path","attrs":{"d":"M11.9707 12V15.5C11.9707 17.43 13.5407 19 15.4707 19C17.4007 19 18.9707 17.43 18.9707 15.5V10C18.9707 6.13 15.8407 3 11.9707 3C8.1007 3 4.9707 6.13 4.9707 10V16C4.9707 19.31 7.6607 22 10.9707 22","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}}],"Warning":[{"tag":"path","attrs":{"d":"M12 7.75V13","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M21.08 8.58003V15.42C21.08 16.54 20.48 17.58 19.51 18.15L13.57 21.58C12.6 22.14 11.4 22.14 10.42 21.58L4.47998 18.15C3.50998 17.59 2.90997 16.55 2.90997 15.42V8.58003C2.90997 7.46003 3.50998 6.41999 4.47998 5.84999L10.42 2.42C11.39 1.86 12.59 1.86 13.57 2.42L19.51 5.84999C20.48 6.41999 21.08 7.45003 21.08 8.58003Z","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M12 16.2V16.2999","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}}],"Xmark":[{"tag":"line","attrs":{"x1":"18.6666","y1":"5.3333","x2":"5.3333","y2":"18.6666","fill":"none","stroke":"currentColor","stroke-linecap":"round","stroke-linejoin":"round","stroke-width":"1.5"}},{"tag":"line","attrs":{"x1":"5.3333","y1":"5.3333","x2":"18.6666","y2":"18.6666","fill":"none","stroke":"currentColor","stroke-linecap":"round","stroke-linejoin":"round","stroke-width":"1.5"}}],"Check3":[{"tag":"path","attrs":{"d":"M11.02 19.5H7.5C6.88 19.5 6.33 19.48 5.84 19.41C3.21 19.12 2.5 17.88 2.5 14.5V9.5C2.5 6.12 3.21 4.88 5.84 4.59C6.33 4.52 6.88 4.5 7.5 4.5H10.96","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M15.02 4.5H16.5C17.12 4.5 17.67 4.52 18.16 4.59C20.79 4.88 21.5 6.12 21.5 9.5V14.5C21.5 17.88 20.79 19.12 18.16 19.41C17.67 19.48 17.12 19.5 16.5 19.5H15.02","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M15 2V22","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}},{"tag":"path","attrs":{"d":"M8 8.5V15.5","stroke":"currentColor","stroke-width":"1.5","stroke-linecap":"round","stroke-linejoin":"round"}}]});

function createIcon(parent, name) {
  const paths = REICON_OUTLINE_PATHS[name];
  if (!paths) return null;
  const box = parent.createDiv({ cls: 'rla-wb-icon-box' });
  box.setAttribute('aria-hidden', 'true');
  const svg = box.createSvg('svg', {
    attr: {
      width: '18',
      height: '18',
      viewBox: '0 0 24 24',
      fill: 'none',
      'aria-hidden': 'true',
      focusable: 'false',
    },
  });
  for (const path of paths) {
    svg.createSvg(path.tag, {
      attr: {
        ...path.attrs,
        stroke: 'currentColor',
        'stroke-width': '1.5',
        'stroke-linecap': 'round',
        'stroke-linejoin': 'round',
        'vector-effect': 'non-scaling-stroke',
      },
    });
  }
  return box;
}

function pointInRect(point, rect) {
  return !!point && !!rect
    && Number.isFinite(point.x) && Number.isFinite(point.y)
    && Number.isFinite(rect.left) && Number.isFinite(rect.right)
    && Number.isFinite(rect.top) && Number.isFinite(rect.bottom)
    && point.x >= rect.left && point.x <= rect.right
    && point.y >= rect.top && point.y <= rect.bottom;
}

function isPointInSafeTriangle(point, apex, childRect, side) {
  if (!point || !apex || !childRect || !['left', 'right', 'above', 'below'].includes(side)) return false;
  const coordinates = [
    point.x, point.y, apex.x, apex.y,
    childRect.left, childRect.right, childRect.top, childRect.bottom,
  ];
  if (!coordinates.every(Number.isFinite) || childRect.right < childRect.left
      || childRect.bottom < childRect.top) return false;
  let upper;
  let lower;
  if (side === 'right' || side === 'left') {
    const edgeX = side === 'right' ? childRect.left : childRect.right;
    upper = { x: edgeX, y: childRect.top };
    lower = { x: edgeX, y: childRect.bottom };
  } else {
    const edgeY = side === 'below' ? childRect.top : childRect.bottom;
    upper = { x: childRect.left, y: edgeY };
    lower = { x: childRect.right, y: edgeY };
  }
  const cross = (a, b, c) => (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
  const area = cross(apex, upper, lower);
  if (Math.abs(area) < 1e-7) return false;
  const first = cross(apex, upper, point);
  const second = cross(upper, lower, point);
  const third = cross(lower, apex, point);
  const epsilon = 1e-7;
  return (first >= -epsilon && second >= -epsilon && third >= -epsilon)
    || (first <= epsilon && second <= epsilon && third <= epsilon);
}

function initialMenuState() {
  return {
    open: false,
    activeParent: null,
    pendingParent: null,
    openDueAt: null,
    closeDueAt: null,
    closeMenuWhenDue: false,
    safeTriangle: null,
    pointer: null,
    lastPointerAt: null,
    generation: 0,
  };
}

function reduceMenu(state, event, nowMs) {
  const current = { ...initialMenuState(), ...(state || {}) };
  const action = event && String(event.type || '').toUpperCase();
  const next = { ...current };
  const generation = () => { next.generation += 1; };
  const point = event && event.point;

  if (action === 'OPEN') {
    next.open = true;
    next.activeParent = null;
    next.pendingParent = null;
    next.openDueAt = null;
    next.closeDueAt = null;
    next.closeMenuWhenDue = false;
    next.safeTriangle = null;
    generation();
    return next;
  }
  if (action === 'CLOSE') {
    next.open = false;
    next.activeParent = null;
    next.pendingParent = null;
    next.openDueAt = null;
    next.closeDueAt = null;
    next.closeMenuWhenDue = false;
    next.safeTriangle = null;
    generation();
    return next;
  }
  if (!current.open) return current;

  if (action === 'TOGGLE_PARENT') {
    if (current.activeParent === event.parent) {
      next.activeParent = null;
      next.pendingParent = null;
      next.openDueAt = null;
      next.closeDueAt = null;
      next.closeMenuWhenDue = false;
      next.safeTriangle = null;
      generation();
      return next;
    }
    return reduceMenu(current, { ...event, type: 'ENTER_PARENT', immediate: true }, nowMs);
  }
  if (action === 'ENTER_PARENT') {
    if (!event.parent) return current;
    next.pointer = point || current.pointer;
    next.lastPointerAt = point ? nowMs : current.lastPointerAt;
    next.closeDueAt = null;
    next.closeMenuWhenDue = false;
    if (event.immediate) {
      next.activeParent = event.parent;
      next.pendingParent = null;
      next.openDueAt = null;
      next.safeTriangle = null;
      generation();
      return next;
    }
    if (current.activeParent === event.parent) {
      next.pendingParent = null;
      next.openDueAt = null;
      next.safeTriangle = null;
      generation();
      return next;
    }
    next.pendingParent = event.parent;
    next.openDueAt = nowMs + MENU_OPEN_DELAY_MS;
    generation();
    return next;
  }
  if (action === 'LEAVE_PARENT') {
    if (current.activeParent !== event.parent) {
      if (current.pendingParent !== event.parent) return current;
      next.pointer = point || current.pointer;
      next.lastPointerAt = point ? nowMs : current.lastPointerAt;
      next.pendingParent = null;
      next.openDueAt = null;
      generation();
      return next;
    }
    const apex = event.apex || point || current.pointer;
    next.pointer = point || current.pointer;
    next.lastPointerAt = point ? nowMs : current.lastPointerAt;
    next.pendingParent = null;
    next.openDueAt = null;
    next.closeDueAt = nowMs + MENU_CLOSE_DELAY_MS;
    next.closeMenuWhenDue = false;
    next.safeTriangle = event.childRect && apex
      ? { apex, childRect: event.childRect, side: event.side }
      : null;
    generation();
    return next;
  }
  if (action === 'LEAVE_MENU') {
    next.pointer = point || current.pointer;
    next.lastPointerAt = point ? nowMs : current.lastPointerAt;
    next.closeDueAt = nowMs + MENU_CLOSE_DELAY_MS;
    next.closeMenuWhenDue = true;
    const apex = event.apex || point || current.pointer;
    if (event.childRect && apex && current.activeParent) {
      next.safeTriangle = { apex, childRect: event.childRect, side: event.side };
    }
    generation();
    return next;
  }
  if (action === 'ENTER_MENU') {
    next.closeDueAt = null;
    next.closeMenuWhenDue = false;
    generation();
    return next;
  }
  if (action === 'ENTER_CHILD') {
    if (event.parent !== current.activeParent) return current;
    next.pointer = point || current.pointer;
    next.lastPointerAt = point ? nowMs : current.lastPointerAt;
    next.pendingParent = null;
    next.openDueAt = null;
    next.closeDueAt = null;
    next.closeMenuWhenDue = false;
    next.safeTriangle = null;
    generation();
    return next;
  }
  if (action === 'POINTER_MOVE') {
    next.pointer = point || current.pointer;
    next.lastPointerAt = point ? nowMs : current.lastPointerAt;
    if (current.safeTriangle && point) {
      const safe = isPointInSafeTriangle(
        point,
        current.safeTriangle.apex,
        current.safeTriangle.childRect,
        current.safeTriangle.side,
      );
      if (!safe) {
        next.safeTriangle = null;
        if (current.pendingParent) {
          next.openDueAt = nowMs + MENU_OPEN_DELAY_MS;
          generation();
        }
      }
    }
    return next;
  }
  if (action === 'OPEN_DUE') {
    if (event.generation !== current.generation || !current.pendingParent
        || current.openDueAt === null || nowMs < current.openDueAt) return current;
    if (current.safeTriangle && current.pointer
        && isPointInSafeTriangle(
          current.pointer,
          current.safeTriangle.apex,
          current.safeTriangle.childRect,
          current.safeTriangle.side,
        ) && current.lastPointerAt !== null
        && nowMs - current.lastPointerAt < MENU_OPEN_DELAY_MS) {
      next.openDueAt = current.lastPointerAt + MENU_OPEN_DELAY_MS;
      generation();
      return next;
    }
    next.activeParent = current.pendingParent;
    next.pendingParent = null;
    next.openDueAt = null;
    next.closeDueAt = null;
    next.closeMenuWhenDue = false;
    next.safeTriangle = null;
    generation();
    return next;
  }
  if (action === 'CLOSE_DUE') {
    if (event.generation !== current.generation || current.closeDueAt === null
        || nowMs < current.closeDueAt) return current;
    if (current.safeTriangle && current.pointer
        && isPointInSafeTriangle(
          current.pointer,
          current.safeTriangle.apex,
          current.safeTriangle.childRect,
          current.safeTriangle.side,
        ) && current.lastPointerAt !== null
        && nowMs - current.lastPointerAt < MENU_CLOSE_DELAY_MS) {
      next.closeDueAt = current.lastPointerAt + MENU_CLOSE_DELAY_MS;
      generation();
      return next;
    }
    if (current.closeMenuWhenDue) {
      next.open = false;
      next.activeParent = null;
    } else {
      next.activeParent = null;
    }
    next.pendingParent = null;
    next.openDueAt = null;
    next.closeDueAt = null;
    next.closeMenuWhenDue = false;
    next.safeTriangle = null;
    generation();
    return next;
  }
  return current;
}

function menuPanelPlacement(anchorRect, panelRect, viewport, mode = 'root') {
  const viewportWidth = Math.max(0, viewport.width || 0);
  const viewportHeight = Math.max(0, viewport.height || 0);
  const edge = MENU_SAFE_EDGE;
  const rawWidth = Math.max(0, panelRect.width || panelRect.right - panelRect.left || 0);
  const rawHeight = Math.max(0, panelRect.height || panelRect.bottom - panelRect.top || 0);
  const width = Math.min(rawWidth, Math.max(0, viewportWidth - edge * 2));
  const height = Math.min(rawHeight, Math.max(0, viewportHeight - edge * 2));
  const maxLeft = Math.max(edge, viewportWidth - width - edge);
  const maxTop = Math.max(edge, viewportHeight - height - edge);
  let left;
  let top;
  let side = 'right';
  let stacked = false;
  if (mode === 'submenu') {
    const rightSpace = viewportWidth - anchorRect.right - edge;
    const leftSpace = anchorRect.left - edge;
    const fitsRight = rightSpace >= width + edge;
    const fitsLeft = leftSpace >= width + edge;
    if (!fitsRight && !fitsLeft) {
      side = 'below';
      stacked = true;
      left = edge;
      top = anchorRect.bottom + edge;
    } else {
      side = fitsRight && (!fitsLeft || rightSpace >= leftSpace) ? 'right' : 'left';
      left = side === 'right' ? anchorRect.right + edge : anchorRect.left - width - edge;
      top = anchorRect.top;
    }
  } else {
    left = anchorRect.left;
    top = anchorRect.bottom + edge;
    if (top + height > viewportHeight - edge && anchorRect.top - height - edge >= edge) {
      top = anchorRect.top - height - edge;
    }
  }
  return {
    left: Math.min(maxLeft, Math.max(edge, left)),
    top: Math.min(maxTop, Math.max(edge, top)),
    side,
    stacked,
  };
}

class WorkbenchError extends Error {
  constructor(code, message, extra) {
    super(message);
    this.name = 'WorkbenchError';
    this.code = code;
    if (extra && typeof extra === 'object') {
      for (const [key, value] of Object.entries(extra)) {
        if (key === 'name' || key === 'message' || key === 'stack') continue;
        this[key] = value;
      }
    }
  }
}

function fail(code, message, extra) {
  throw new WorkbenchError(code, message, extra);
}

function isPlainObject(value) {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return false;
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function asString(value) {
  return typeof value === 'string' ? value : null;
}

function nonEmptyString(value) {
  return typeof value === 'string' && value.length > 0 ? value : null;
}

function asYearString(value) {
  if (typeof value === 'string' && value.length > 0) return value;
  if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  return null;
}

function asNonNegativeInteger(value) {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : null;
}

function boundedText(value, max = 2000) {
  const text = typeof value === 'string' ? value : String(value == null ? '' : value);
  return text.length > max ? `${text.slice(0, max)}…（已截断）` : text;
}

function truncateText(value, max = 120) {
  if (typeof value !== 'string') return '';
  return value.length > max ? `${value.slice(0, max)}…` : value;
}

function isSha256(value) {
  return typeof value === 'string' && /^[0-9a-f]{64}$/i.test(value);
}

function shaEqual(left, right) {
  return isSha256(left) && isSha256(right) && left.toLowerCase() === right.toLowerCase();
}

function normalizeShaInput(value) {
  if (typeof value !== 'string') return null;
  const text = value.trim().toLowerCase();
  return isSha256(text) ? text : null;
}

function nowIso() {
  return new Date().toISOString();
}

function errorText(error) {
  if (error instanceof WorkbenchError) return error.message;
  if (error && typeof error.message === 'string' && error.message) {
    return boundedText(error.message, 500);
  }
  return '操作失败，请重试。';
}

function shortId(value) {
  if (typeof value !== 'string' || !value) return '未知';
  return value.length > 18 ? `${value.slice(0, 10)}…${value.slice(-4)}` : value;
}

function shortSha(value) {
  if (isSha256(value)) return `${value.slice(0, 12)}…`;
  return value ? boundedText(value, 24) : '未知';
}

function formatTimestamp(value) {
  if (typeof value !== 'string' || !value) return '未知';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return boundedText(value, 80);
  const pad = (part) => String(part).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

function formatRelativeTime(value, now = Date.now()) {
  if (typeof value !== 'string' || !value) return '时间未提供';
  const timestamp = Date.parse(value);
  if (Number.isNaN(timestamp)) return boundedText(value, 80);
  const elapsedSeconds = Math.max(0, Math.floor((now - timestamp) / 1000));
  if (elapsedSeconds < 60) return '刚刚';
  const minutes = Math.floor(elapsedSeconds / 60);
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  const days = Math.floor(hours / 24);
  if (days < 14) return `${days} 天前`;
  return formatTimestamp(value).slice(0, 10);
}

function formatByteCount(value) {
  if (!Number.isInteger(value) || value < 0) return '未知';
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KiB`;
  return `${(value / 1024 / 1024).toFixed(1)} MiB`;
}

/* ------------------------------------------------------------------ */
/* JSON display helpers                                                */
/* ------------------------------------------------------------------ */

function sanitizeJson(value, depth = 0, seen = new WeakSet()) {
  if (value === null || typeof value === 'boolean') return value;
  if (typeof value === 'number') return Number.isFinite(value) ? value : String(value);
  if (typeof value === 'string') return boundedText(value, 20000);
  if (typeof value !== 'object') return String(value);
  if (depth >= 6) return '[深度截断]';
  if (seen.has(value)) return '[循环引用]';
  seen.add(value);
  if (Array.isArray(value)) {
    const out = value.slice(0, 200).map((item) => sanitizeJson(item, depth + 1, seen));
    if (value.length > 200) out.push(`[… ${value.length - 200} 项截断]`);
    return out;
  }
  const out = Object.create(null);
  const keys = Object.keys(value);
  for (const key of keys.slice(0, 200)) {
    if (key === '__proto__' || key === 'constructor' || key === 'prototype') continue;
    out[key] = sanitizeJson(value[key], depth + 1, seen);
  }
  if (keys.length > 200) out['…'] = '字段截断';
  return out;
}

function sanitizePlanJson(value) {
  if (value === null || typeof value === 'boolean' || typeof value === 'string') return value;
  if (typeof value === 'number') return Number.isFinite(value) ? value : String(value);
  if (typeof value !== 'object') return String(value);

  const seen = new WeakMap();
  const root = Array.isArray(value) ? [] : Object.create(null);
  seen.set(value, root);
  const pending = [{ source: value, target: root }];
  const assign = (source, key, target) => {
    if (source === null || typeof source === 'boolean' || typeof source === 'string') {
      target[key] = source;
      return;
    }
    if (typeof source === 'number') {
      target[key] = Number.isFinite(source) ? source : String(source);
      return;
    }
    if (typeof source !== 'object') {
      target[key] = String(source);
      return;
    }
    if (seen.has(source)) {
      target[key] = '[循环引用]';
      return;
    }
    const child = Array.isArray(source) ? [] : Object.create(null);
    seen.set(source, child);
    target[key] = child;
    pending.push({ source, target: child });
  };

  while (pending.length > 0) {
    const current = pending.pop();
    if (Array.isArray(current.source)) {
      for (let index = 0; index < current.source.length; index += 1) {
        assign(current.source[index], index, current.target);
      }
      continue;
    }
    for (const key of Object.keys(current.source)) {
      if (key === '__proto__' || key === 'constructor' || key === 'prototype') continue;
      if (/token|password|secret|authorization|credential|api[_-]?key/i.test(key)) {
        current.target[key] = '[已隐藏]';
      } else {
        assign(current.source[key], key, current.target);
      }
    }
  }
  return root;
}

function formatJson(value) {
  if (value === undefined) return '未提供';
  try {
    const text = JSON.stringify(sanitizeJson(value), null, 2);
    if (text === undefined) return '未提供';
    return boundedText(text, 20000);
  } catch (error) {
    return boundedText(String(value), 2000);
  }
}

function formatPlanJson(value) {
  try {
    const sanitized = sanitizePlanJson(value);
    let text = JSON.stringify(sanitized, null, 2);
    if (text === undefined) text = 'null';
    let bytes = Buffer.byteLength(text, 'utf8');
    if (bytes > MAX_RESPONSE_BYTES) {
      text = JSON.stringify(sanitized);
      bytes = Buffer.byteLength(text, 'utf8');
    }
    if (bytes > MAX_RESPONSE_BYTES) {
      return {
        complete: false,
        bytes,
        text: '计划数据超过现有本机响应查看上限；为避免展示不完整 JSON，未显示截断内容。',
      };
    }
    return { complete: true, bytes, text };
  } catch (error) {
    return {
      complete: false,
      bytes: 0,
      text: '无法将计划数据序列化为完整 JSON。',
    };
  }
}

function hasUnviewablePlanData(value) {
  const pending = [value];
  const seen = new WeakSet();
  while (pending.length > 0) {
    const current = pending.pop();
    if (current === null || typeof current === 'boolean' || typeof current === 'string') continue;
    if (typeof current === 'number') {
      if (!Number.isFinite(current)) return true;
      continue;
    }
    if (typeof current !== 'object') return true;
    if (seen.has(current)) return true;
    seen.add(current);
    if (Array.isArray(current)) {
      if (Object.keys(current).length !== current.length || Object.getOwnPropertySymbols(current).length) return true;
      for (let index = 0; index < current.length; index += 1) {
        if (!Object.prototype.hasOwnProperty.call(current, index)) return true;
        pending.push(current[index]);
      }
      continue;
    }
    if (!isPlainObject(current) || Object.getOwnPropertySymbols(current).length) return true;
    for (const key of Object.keys(current)) {
      if (key === '__proto__' || key === 'constructor' || key === 'prototype'
          || /token|password|secret|authorization|credential|api[_-]?key/i.test(key)) return true;
      pending.push(current[key]);
    }
  }
  return false;
}

function formatIntakePlanProjection(plan, intake) {
  if (!plan || !intake
      || typeof intake.workspaceId !== 'string' || !intake.workspaceId
      || typeof intake.intakeId !== 'string' || !intake.intakeId
      || typeof plan.planId !== 'string' || !plan.planId
      || !isSha256(plan.planSha256)) {
    return { complete: false, bytes: 0, text: '缺少目标身份或冻结计划数据；已锁定批准、执行和对账。' };
  }
  const projection = {
    target_library: {
      workspace_id: intake.workspaceId,
      intake_id: intake.intakeId,
    },
    plan_id: plan.planId,
    plan_sha256: plan.planSha256,
    operation: plan.operation,
    candidate_id: plan.candidateId,
    record_id: plan.recordId,
    revision_before: plan.revisionBefore,
    revision_after: plan.revisionAfter,
    category: plan.category ?? null,
    fields_after: plan.fieldsAfter,
    changes: plan.changes,
    target: plan.target,
    backup: plan.backup,
    status: plan.status,
    approval: plan.approval,
    execution: plan.execution,
  };
  if (plan.fieldsBeforeProvided) projection.fields_before = plan.fieldsBefore;
  if (plan.categoryBeforeProvided) projection.category_before = plan.categoryBefore;
  if (plan.recordSha256BeforeProvided) projection.record_sha256_before = plan.recordSha256Before;
  if (plan.candidateEvidenceSha256Provided) {
    projection.candidate_evidence_sha256 = plan.candidateEvidenceSha256;
  }
  if (plan.sourcesProvided) projection.sources = plan.sources;
  if (plan.attachmentProvided) projection.attachment = plan.attachment;
  if (plan.changedProvided) projection.changed = plan.changed;
  if (plan.noOpProvided) projection.no_op = plan.noOp;
  return formatPlanJson(projection);
}

function intakePlanReviewStatus(plan, intake) {
  if (!plan || !isPlainObject(plan.fieldsAfter) || !Array.isArray(plan.changes)) {
    return { complete: false, error: '服务没有返回完整 fields_after 和 changes；批准、执行与对账已锁定。' };
  }
  if (plan.displayComplete === false) {
    return {
      complete: false,
      error: plan.displayProblem || '冻结计划内容不完整；批准、执行与对账已锁定。',
    };
  }
  const categoryProvided = plan.categoryProvided === false
    ? false
    : Object.prototype.hasOwnProperty.call(plan, 'category');
  const operation = plan.operation;
  const isCreate = operation === 'create';
  const isUpdate = operation === 'update';
  const isLinkAttachment = operation === 'link-attachment';
  const knownOperation = isCreate || isUpdate || isLinkAttachment;
  const validCategoryBefore = plan.categoryBefore === null
    || normalizeIntakeCategory(plan.categoryBefore) !== undefined;
  const requiredReviewDataPresent = knownOperation
    && typeof plan.planId === 'string' && plan.planId.length > 0
    && isSha256(plan.planSha256)
    && plan.operationProvided !== false
    && (isCreate || isUpdate ? isSha256(plan.candidateId) : plan.candidateId === null)
    && (isCreate || plan.candidateIdProvided !== false)
    && typeof plan.recordId === 'string' && plan.recordId.trim().length > 0
    && Number.isInteger(plan.revisionBefore) && plan.revisionBefore >= 0
    && Number.isInteger(plan.revisionAfter) && plan.revisionAfter >= 0
    && categoryProvided && normalizeIntakeCategory(plan.category) !== undefined
    && typeof plan.status === 'string' && plan.status.length > 0
    && plan.statusProvided !== false
    && plan.approvalProvided !== false
    && plan.executionProvided !== false
    && plan.fieldsAfterProvided !== false
    && plan.changesProvided !== false
    && safeIntakeRelativePath(plan.target) !== null
    && safeIntakeRelativePath(plan.backup) !== null;
  if (!requiredReviewDataPresent) {
    return {
      complete: false,
      error: '冻结计划缺少必要身份、状态、目标记录路径或备份目录路径，批准、执行与对账已锁定。',
    };
  }
  if (isUpdate || isLinkAttachment) {
    if (!isPlainObject(plan.fieldsBefore) || plan.fieldsBeforeProvided === false
        || !plan.categoryBeforeProvided || !validCategoryBefore
        || !isSha256(plan.recordSha256Before)) {
      return {
        complete: false,
        error: '已有记录计划缺少完整写前字段、分类或记录 SHA-256；批准、执行与对账已锁定。',
      };
    }
  }
  if (isUpdate && (!isSha256(plan.candidateEvidenceSha256)
      || plan.candidateEvidenceSha256Provided === false
      || !Array.isArray(plan.sources) || plan.sourcesProvided === false
      || plan.sourcesComplete !== true)) {
    return {
      complete: false,
      error: '更新计划缺少准入候选摘要或完整来源证据；批准、执行与对账已锁定。',
    };
  }
  if (isLinkAttachment && (!plan.attachment
      || plan.attachmentProvided === false
      || !['pdf', 'si'].includes(plan.attachment.role)
      || !safeIntakeLeafName(plan.attachment.name)
      || !Number.isInteger(plan.attachment.bytes) || plan.attachment.bytes < 0
      || !isSha256(plan.attachment.sha256)
      || safeIntakeRelativePath(plan.attachment.packagePath) === null
      || (plan.changed === true && !isSha256(plan.attachment.planSha256))
      || (plan.changed === false && plan.attachment.planSha256 !== null))) {
    return {
      complete: false,
      error: '附件计划缺少完整角色、来源指纹、相对包路径或子计划摘要；批准、执行与对账已锁定。',
    };
  }
  if (isLinkAttachment && plan.execution) {
    const effect = intakeExecutionLinkEffect(plan.execution);
    if (intakeExecutionHasInvalidLinkEffect(plan.execution)
        || (effect && (!shaEqual(effect.payload_sha256, plan.attachment.sha256)
          || effect.package_path !== plan.attachment.packagePath))
        || (intakeExecutionSucceeded(plan.execution) && !effect)) {
      return {
        complete: false,
        error: '附件执行回执缺少有效的包实读摘要，或与冻结源摘要和包路径不一致；批准、执行与对账已锁定。',
      };
    }
  }
  if ((isUpdate || isLinkAttachment)
      && (plan.changedProvided === false || typeof plan.changed !== 'boolean'
        || (plan.changed === false && !['unchanged', 'already_linked'].includes(plan.noOp)))) {
    return {
      complete: false,
      error: '已有记录计划缺少明确 changed/no_op 状态；批准、执行与对账已锁定。',
    };
  }
  if (plan.changed === false && !['unchanged', 'already_linked'].includes(plan.noOp)) {
    return { complete: false, error: '无变更计划缺少可核对的 no_op 原因。' };
  }
  if (plan.changed === true && plan.noOp != null) {
    return { complete: false, error: '变更计划同时声明 no_op，计划状态不一致。' };
  }
  if ((plan.fieldsBefore !== undefined && hasUnviewablePlanData(plan.fieldsBefore))
      || hasUnviewablePlanData(plan.fieldsAfter)
      || hasUnviewablePlanData(plan.changes)
      || ((isUpdate || isLinkAttachment) && hasUnviewablePlanData(plan.sources))
      || (isLinkAttachment && hasUnviewablePlanData(plan.attachment))
      || (plan.execution !== undefined && hasUnviewablePlanData(plan.execution))) {
    return { complete: false, error: '计划包含无法完整且安全显示的字段；批准、执行与对账已锁定。' };
  }
  const values = formatPlanJson({
    ...(plan.fieldsBeforeProvided ? { fields_before: plan.fieldsBefore } : {}),
    fields_after: plan.fieldsAfter,
    changes: plan.changes,
    ...(plan.sourcesProvided ? { sources: plan.sources } : {}),
    ...(plan.attachmentProvided ? { attachment: plan.attachment } : {}),
    ...(plan.executionProvided ? { execution: plan.execution } : {}),
  });
  if (!values.complete) {
    return { complete: false, error: values.text };
  }
  const projection = formatIntakePlanProjection(plan, intake);
  if (!projection.complete) return { complete: false, error: projection.text };
  return { complete: true, error: null };
}

function intakePlanActionable(plan, intake) {
  return !!plan && plan.displayComplete !== false
    && intakePlanReviewStatus(plan, intake).complete;
}

function intakePlanWritable(plan, intake) {
  if (!intakePlanActionable(plan, intake)) return false;
  if (plan.changed === false || plan.noOp != null) return false;
  if (plan.operation === 'update' || plan.operation === 'link-attachment') {
    return plan.changed === true;
  }
  return plan.operation === 'create';
}

function intakeExecutionLinkEffect(execution) {
  if (!isPlainObject(execution)) return null;
  if (execution.link_effect_valid === true && isPlainObject(execution.link_effect)) {
    return execution.link_effect;
  }
  return intakeExecutionLinkEffect(execution.result)
    || intakeExecutionLinkEffect(execution.reconcile);
}

function intakeExecutionHasInvalidLinkEffect(execution) {
  if (!isPlainObject(execution)) return false;
  if (execution.link_effect_valid === false) return true;
  return intakeExecutionHasInvalidLinkEffect(execution.result)
    || intakeExecutionHasInvalidLinkEffect(execution.reconcile);
}

function formatTextValue(value) {
  if (value === null || value === undefined) return '未提供';
  if (typeof value === 'string') return boundedText(value, 20000);
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  if (Array.isArray(value) && value.every((item) => typeof item === 'string')) {
    if (value.length === 0) return '（空）';
    return value.map((item) => `• ${boundedText(item, 2000)}`).join('\n');
  }
  return formatJson(value);
}

/* ------------------------------------------------------------------ */
/* HTTP client                                                         */
/* ------------------------------------------------------------------ */

function validatePort(value) {
  let port;
  if (typeof value === 'number') {
    port = value;
  } else if (typeof value === 'string' && /^[0-9]{1,5}$/.test(value.trim())) {
    port = Number(value.trim());
  } else {
    fail('invalid_request', '端口必须是 1–65535 之间的整数。');
  }
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    fail('invalid_request', '端口必须是 1–65535 之间的整数。');
  }
  return port;
}

function validateToken(value) {
  if (typeof value !== 'string' || value.length === 0) {
    fail('invalid_request', '请输入本次服务令牌。');
  }
  if (value.length > MAX_TOKEN_LENGTH) {
    fail('invalid_request', '服务令牌过长。');
  }
  // Bearer credentials do not contain whitespace or control characters.
  if (/[\u0000- \u007f]/.test(value)) {
    fail('invalid_request', '服务令牌不能包含空白或控制字符。');
  }
  return value;
}

function makeIdempotencyKey() {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  return crypto.randomBytes(16).toString('hex');
}

function actionSignature(method, path, body) {
  return `${method} ${path} ${JSON.stringify(body)}`;
}

function pendingOperationFor(path, body) {
  if (path === '/v1/tasks') {
    return { action: 'create', label: PENDING_ACTION_LABELS.create, taskId: null };
  }
  if (path === '/v1/reading-events') {
    return { action: 'reading', label: PENDING_ACTION_LABELS.reading, taskId: null };
  }
  const match = /^\/v1\/tasks\/([^/]+)\/([a-z]+)$/.exec(path);
  if (!match) return null;
  const label = PENDING_ACTION_LABELS[match[2]];
  if (!label) return null;
  return { action: match[2], label, taskId: match[1] };
}

function encodePathSegment(segment) {
  if (typeof segment !== 'string' || segment.length === 0 || segment.length > 256) {
    fail('invalid_request', '请求路径片段无效。');
  }
  if (segment === '.' || segment === '..') {
    fail('invalid_request', '请求路径片段无效。');
  }
  if (/[\u0000-\u001f\u007f/\\?#]/.test(segment)) {
    fail('invalid_request', '请求路径片段包含不允许的字符。');
  }
  return encodeURIComponent(segment);
}

function buildApiPath(...segments) {
  const parts = [API_PREFIX.slice(1), ...segments.map(encodePathSegment)];
  return `/${parts.join('/')}`;
}

function assertApiPath(path) {
  if (typeof path !== 'string' || !path.startsWith(`${API_PREFIX}/`) || path.length > 2048) {
    fail('invalid_request', '请求路径无效。');
  }
  if (/[\u0000- \u007f\\?#]/.test(path) || path.includes('//')) {
    fail('invalid_request', '请求路径包含不允许的字符。');
  }
  if (/(?:^|\/)\.\.?(?:\/|$)/.test(path) || /%2e|%2f|%5c/i.test(path)) {
    fail('invalid_request', '请求路径包含不允许的片段。');
  }
}

function extractServerError(text) {
  try {
    const parsed = JSON.parse(text);
    if (isPlainObject(parsed) && typeof parsed.error === 'string' && parsed.error) {
      return {
        code: boundedText(parsed.error, 120),
        message: boundedText(parsed.error, 500),
      };
    }
  } catch (error) {
    return null;
  }
  return null;
}

function validateHttpOptions(options) {
  if (!isPlainObject(options)) fail('invalid_request', '请求参数无效。');
  const port = validatePort(options.port);
  const token = validateToken(options.token);
  const method = options.method;
  if (method !== 'GET' && method !== 'POST') fail('invalid_request', '请求方法无效。');
  const path = options.path;
  assertApiPath(path);

  let payload = null;
  let idempotencyKey = null;
  if (method === 'POST') {
    if (!isPlainObject(options.body)) fail('invalid_request', 'POST 请求需要 JSON 对象。');
    let text;
    try {
      text = JSON.stringify(options.body);
    } catch (error) {
      fail('invalid_request', 'POST 请求体无法序列化。');
    }
    payload = Buffer.from(text, 'utf8');
    if (payload.length > MAX_REQUEST_BYTES) fail('invalid_request', 'POST 请求体超过大小上限。');
    idempotencyKey = options.idempotencyKey;
    if (typeof idempotencyKey !== 'string' || !/^[A-Za-z0-9._:-]{8,200}$/.test(idempotencyKey)) {
      fail('invalid_request', 'POST 请求缺少有效的幂等键。');
    }
  } else if (options.body != null || options.idempotencyKey != null) {
    fail('invalid_request', 'GET 请求不能携带请求体或幂等键。');
  }

  const timeoutMs = options.timeoutMs == null ? REQUEST_TIMEOUT_MS : options.timeoutMs;
  if (!Number.isInteger(timeoutMs) || timeoutMs < 100 || timeoutMs > 60000) {
    fail('invalid_request', '请求超时设置无效。');
  }
  const maxBytes = options.maxBytes == null ? MAX_RESPONSE_BYTES : options.maxBytes;
  if (!Number.isInteger(maxBytes) || maxBytes < 1024 || maxBytes > 16 * 1024 * 1024) {
    fail('invalid_request', '响应大小上限设置无效。');
  }

  const headers = {
    Accept: 'application/json',
    Authorization: `Bearer ${token}`,
  };
  if (payload) {
    headers['Content-Type'] = 'application/json';
    headers['Content-Length'] = String(payload.length);
  }
  if (idempotencyKey) headers['Idempotency-Key'] = idempotencyKey;

  return { port, method, path, headers, payload, timeoutMs, maxBytes };
}

function httpRequest(options) {
  return new Promise((resolve, reject) => {
    let validated;
    try {
      validated = validateHttpOptions(options);
    } catch (error) {
      reject(error);
      return;
    }

    const { port, method, path, headers, payload, timeoutMs, maxBytes } = validated;
    let settled = false;
    let request = null;
    let timer = null;

    const finish = (error, value) => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      if (error) reject(error);
      else resolve(value);
    };

    const abort = (error) => {
      finish(error);
      if (request) {
        try {
          request.destroy();
        } catch (ignored) {
          // The request may already be closed.
        }
      }
    };

    try {
      request = http.request({
        hostname: HOST,
        port,
        method,
        path,
        headers,
        agent: false,
        family: 4,
        timeout: timeoutMs,
      });
    } catch (error) {
      finish(new WorkbenchError('network', '无法创建本地服务请求。'));
      return;
    }

    timer = setTimeout(() => {
      abort(new WorkbenchError('timeout', `请求超时（${timeoutMs} 毫秒）。`));
    }, timeoutMs);

    request.on('timeout', () => {
      abort(new WorkbenchError('timeout', `请求超时（${timeoutMs} 毫秒）。`));
    });

    request.on('error', (error) => {
      if (settled) return;
      const causeCode = error && error.code ? String(error.code) : 'unknown';
      finish(new WorkbenchError('network', `无法连接本地服务（${causeCode}）。`, { causeCode }));
    });

    request.on('response', (response) => {
      const status = response.statusCode || 0;
      if (status >= 300 && status < 400) {
        try {
          response.destroy();
        } catch (ignored) {
          // Ignore teardown errors.
        }
        abort(new WorkbenchError('redirect', `服务返回重定向（HTTP ${status}），已拒绝。`, { status }));
        return;
      }

      const chunks = [];
      let total = 0;
      let stopped = false;

      response.on('data', (chunk) => {
        if (settled || stopped) return;
        total += chunk.length;
        if (total > maxBytes) {
          stopped = true;
          try {
            response.destroy();
          } catch (ignored) {
            // Ignore teardown errors.
          }
          abort(new WorkbenchError('response_too_large', `响应超过 ${maxBytes} 字节上限。`));
          return;
        }
        chunks.push(chunk);
      });

      response.on('end', () => {
        if (settled || stopped) return;
        const text = Buffer.concat(chunks, total).toString('utf8');
        if (status < 200 || status >= 300) {
          const serverError = extractServerError(text);
          const code = status === 401 ? 'unauthorized' : status === 403 ? 'forbidden' : 'http_error';
          const extra = { status };
          let message = `服务返回错误（HTTP ${status}）。`;
          if (serverError) {
            extra.serverCode = serverError.code;
            message = serverError.code === 'idempotency_in_progress'
              ? `服务仍在处理同一请求（HTTP ${status}: idempotency_in_progress）；请稍后重试，重试会沿用同一请求键。`
              : `服务返回错误（HTTP ${status}）：${boundedText(serverError.message, 300)}`;
          }
          finish(new WorkbenchError(code, message, extra));
          return;
        }
        if (!text.trim()) {
          finish(null, { status, body: {} });
          return;
        }
        let body;
        try {
          body = JSON.parse(text);
        } catch (error) {
          finish(new WorkbenchError('invalid_json', '服务响应不是有效 JSON。', { status }));
          return;
        }
        if (!isPlainObject(body)) {
          finish(new WorkbenchError('invalid_response', '服务响应不是 JSON 对象。', { status }));
          return;
        }
        finish(null, { status, body });
      });

      response.on('error', () => {
        abort(new WorkbenchError('network', '读取本地服务响应失败。'));
      });

      response.on('close', () => {
        if (!settled && !stopped) {
          finish(new WorkbenchError('network', '本地服务连接提前关闭。'));
        }
      });
    });

    request.end(payload || undefined);
  });
}

function shouldRetainKeyAfterError(error) {
  if (!(error instanceof WorkbenchError)) return true;
  if (error.code === 'invalid_request') return false;
  if (error.code === 'unauthorized' || error.code === 'forbidden') return false;
  if (error.code === 'http_error') {
    // The service has claimed this key and is still processing it. The
    // recorded outcome is recovered only by repeating the identical
    // request with the same key, so the key must not be discarded.
    if (error.serverCode === 'idempotency_in_progress') return true;
    return !(typeof error.status === 'number' && error.status >= 400 && error.status < 500);
  }
  return true;
}

class KeyRing {
  constructor(generate = makeIdempotencyKey) {
    this.generate = generate;
    this.entries = new Map();
  }

  keyFor(signature) {
    const existing = this.entries.get(signature);
    if (existing) {
      this.entries.delete(signature);
      this.entries.set(signature, existing);
      return existing.key;
    }
    const key = this.generate();
    this.entries.set(signature, { key, at: Date.now() });
    if (this.entries.size > 200) {
      const oldest = this.entries.keys().next().value;
      this.entries.delete(oldest);
    }
    return key;
  }

  has(signature) {
    return this.entries.has(signature);
  }

  settle(signature, success) {
    if (success) this.entries.delete(signature);
  }

  clear() {
    this.entries.clear();
  }

  get size() {
    return this.entries.size;
  }
}

/* ------------------------------------------------------------------ */
/* Workspace focus helpers                                             */
/* ------------------------------------------------------------------ */

async function revealAndFocusLeaf(workspace, leaf) {
  if (!workspace || !leaf) return false;
  if (typeof workspace.revealLeaf === 'function') {
    try {
      await workspace.revealLeaf(leaf);
    } catch (error) {
      // A stale leaf reference is the caller's responsibility.
    }
  }
  if (typeof workspace.setActiveLeaf === 'function') {
    try {
      // A reused leaf stays in the background unless it is activated; a
      // view rendered there has no client rects and cannot be clicked.
      workspace.setActiveLeaf(leaf, { focus: true });
    } catch (error) {
      // Older hosts may reject the focus option; try the container below.
    }
  }
  const view = leaf.view;
  const container = view && (view.containerEl || view.contentEl);
  if (container && typeof container.focus === 'function') {
    try {
      container.focus({ preventScroll: true });
    } catch (error) {
      try {
        container.focus();
      } catch (ignored) {
        // The host container itself is not focusable.
      }
    }
  }
  return true;
}

/* ------------------------------------------------------------------ */
/* Vault marker and path checks                                        */
/* ------------------------------------------------------------------ */

function parseMarkerText(text, source) {
  if (typeof text !== 'string' || !text) {
    fail('marker_invalid', `Vault 标记 ${source} 为空。`);
  }
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch (error) {
    fail('marker_invalid', `Vault 标记 ${source} 不是有效 JSON。`);
  }
  if (!isPlainObject(parsed)) {
    fail('marker_invalid', `Vault 标记 ${source} 不是 JSON 对象。`);
  }
  if (parsed.kind !== MARKER_KIND) {
    fail('marker_invalid', `Vault 标记 ${source} 的类型不是 ${MARKER_KIND}。`);
  }
  const workspaceId = nonEmptyString(parsed.workspace_id);
  if (!workspaceId || workspaceId.length > 256 || /[\u0000-\u001f\u007f]/.test(workspaceId)) {
    fail('marker_invalid', `Vault 标记 ${source} 缺少有效的工作区标识。`);
  }
  return { workspaceId, source };
}

function chooseContentPrefix(flags) {
  const rootMarker = !!flags.rootMarker;
  const vaultMarker = !!flags.vaultMarker;
  const rootContent = !!flags.rootContent;
  const vaultContent = !!flags.vaultContent;
  if (rootMarker && rootContent) return '';
  if (vaultContent) return 'vault/';
  if (rootContent) return '';
  return vaultMarker ? 'vault/' : '';
}

async function statDirectory(adapter, path) {
  try {
    const stat = await adapter.stat(path);
    return !!stat && stat.type === 'folder';
  } catch (error) {
    return false;
  }
}

async function hasContentLayout(adapter, prefix) {
  for (const dir of CONTENT_DIRS) {
    if (!(await statDirectory(adapter, `${prefix}${dir}`))) return false;
  }
  return true;
}

async function readMarkerCandidate(adapter, path) {
  let exists;
  try {
    exists = await adapter.exists(path);
  } catch (error) {
    fail('marker_invalid', `无法检查 Vault 标记 ${path}。`);
  }
  if (!exists) return null;

  let stat;
  try {
    stat = await adapter.stat(path);
  } catch (error) {
    fail('marker_invalid', `无法读取 Vault 标记 ${path} 的文件信息。`);
  }
  if (!stat || stat.type !== 'file') {
    fail('marker_invalid', `Vault 标记 ${path} 不是普通文件。`);
  }
  if (typeof stat.size === 'number' && stat.size > MAX_MARKER_BYTES) {
    fail('marker_invalid', `Vault 标记 ${path} 超过大小上限。`);
  }

  let text;
  try {
    text = await adapter.read(path);
  } catch (error) {
    fail('marker_invalid', `无法读取 Vault 标记 ${path}。`);
  }
  if (typeof text === 'string' && Buffer.byteLength(text, 'utf8') > MAX_MARKER_BYTES) {
    fail('marker_invalid', `Vault 标记 ${path} 超过大小上限。`);
  }
  return parseMarkerText(text, path);
}

async function inspectVaultMarker(adapter) {
  if (!adapter || typeof adapter.exists !== 'function' || typeof adapter.stat !== 'function' || typeof adapter.read !== 'function') {
    fail('marker_unavailable', '无法访问当前 Vault 的文件适配器。');
  }

  const markers = [];
  for (const path of MARKER_CANDIDATES) {
    const marker = await readMarkerCandidate(adapter, path);
    if (marker) markers.push(marker);
  }
  if (markers.length === 0) {
    fail('marker_missing', '当前 Vault 未找到 RLA-Workbench.json 标记，连接已拒绝。');
  }

  const workspaceId = markers[0].workspaceId;
  for (const marker of markers) {
    if (marker.workspaceId !== workspaceId) {
      fail('marker_conflict', '当前 Vault 中存在不一致的 RLA 工作区标记。');
    }
  }

  const rootMarker = markers.some((marker) => marker.source === MARKER_CANDIDATES[0]);
  const vaultMarker = markers.some((marker) => marker.source === MARKER_CANDIDATES[1]);
  const rootContent = await hasContentLayout(adapter, '');
  const vaultContent = await hasContentLayout(adapter, 'vault/');
  const contentPrefix = chooseContentPrefix({ rootMarker, vaultMarker, rootContent, vaultContent });

  return {
    workspaceId,
    markerPath: markers[0].source,
    contentPrefix,
    hasContentLayout: contentPrefix === 'vault/' ? vaultContent : rootContent,
  };
}

function normalizeVaultPath(rawPath) {
  if (typeof rawPath !== 'string' || rawPath.length === 0) {
    fail('invalid_path', '文件路径未提供。');
  }
  if (rawPath.length > MAX_VAULT_PATH_LENGTH) {
    fail('invalid_path', '文件路径过长。');
  }
  if (/[\u0000-\u001f\u007f]/.test(rawPath)) {
    fail('invalid_path', '文件路径包含控制字符。');
  }
  if (rawPath.startsWith('/') || rawPath.includes('\\') || rawPath.includes(':')) {
    fail('invalid_path', '文件路径必须是 Vault 内的相对路径。');
  }
  if (/[?#]/.test(rawPath) || /%2e|%2f|%5c/i.test(rawPath)) {
    fail('invalid_path', '文件路径包含不允许的字符。');
  }
  const segments = rawPath.split('/');
  if (segments.some((segment) => !segment || segment === '.' || segment === '..')) {
    fail('invalid_path', '文件路径包含空片段或上级目录。');
  }
  if (!CONTENT_DIRS.includes(segments[0])) {
    fail('invalid_path', `文件路径不在允许的所有权目录（${CONTENT_DIRS.join('/')}）内。`);
  }
  return segments.join('/');
}

function resolveContentPath(rawPath, contentPrefix) {
  const normalized = normalizeVaultPath(rawPath);
  if (contentPrefix !== '' && contentPrefix !== 'vault/') {
    fail('invalid_path', 'Vault 内容前缀无效。');
  }
  return `${contentPrefix}${normalized}`;
}

function fileForPath(app, vaultPath) {
  if (!app || !app.vault || typeof app.vault.getAbstractFileByPath !== 'function') {
    fail('vault_unavailable', '当前 Vault 无法查询文件索引。');
  }
  const file = app.vault.getAbstractFileByPath(vaultPath);
  if (!(file instanceof TFile)) return null;
  if (file.path !== vaultPath) return null;
  return file;
}

/* ------------------------------------------------------------------ */
/* Snapshot normalization                                              */
/* ------------------------------------------------------------------ */

function normalizeSource(raw) {
  if (!isPlainObject(raw)) {
    return { sha256: null, manifestSha256: null, label: null };
  }
  return {
    sha256: asString(raw.sha256),
    manifestSha256: asString(raw.manifest_sha256),
    label: asString(raw.label),
  };
}

function normalizeCounts(raw) {
  const counts = { papers: null, notes: null, attachments: null };
  if (!isPlainObject(raw)) return counts;
  for (const key of Object.keys(counts)) {
    counts[key] = asNonNegativeInteger(raw[key]);
  }
  return counts;
}

function normalizeNote(raw, warnings) {
  if (raw === null || raw === undefined) return null;
  if (!isPlainObject(raw)) {
    warnings.push('论文的 note 字段不是对象，按状态未知处理。');
    return { path: null, status: null, sha256: null };
  }
  return {
    path: asString(raw.path),
    status: asString(raw.status),
    sha256: asString(raw.sha256),
  };
}

function normalizeAttachments(raw, warnings) {
  if (raw === null || raw === undefined) return null;
  if (!Array.isArray(raw)) {
    warnings.push('论文的 attachments 字段不是数组，按未提供处理。');
    return null;
  }
  return raw.slice(0, 100).map((item) => {
    if (!isPlainObject(item)) {
      warnings.push('附件记录不是对象，按状态未知处理。');
      return { role: null, path: null, status: null, sha256: null, bytes: null };
    }
    return {
      role: asString(item.role),
      path: asString(item.path),
      status: asString(item.status),
      sha256: asString(item.sha256),
      bytes: asNonNegativeInteger(item.bytes),
    };
  });
}

function normalizePaper(raw, warnings) {
  if (!isPlainObject(raw)) {
    warnings.push('论文记录不是对象，已跳过。');
    return null;
  }
  const id = nonEmptyString(raw.id);
  if (!id || id.length > 256 || /[\u0000-\u001f\u007f]/.test(id)) {
    warnings.push('论文记录缺少有效标识，已跳过。');
    return null;
  }
  let categories = null;
  if (Array.isArray(raw.categories)) {
    categories = raw.categories.filter((item) => typeof item === 'string' && item.length > 0).slice(0, 100);
  } else if (raw.categories !== undefined && raw.categories !== null) {
    warnings.push(`论文 ${id} 的 categories 字段不是数组，按未提供处理。`);
  }
  return {
    id,
    title: asString(raw.title),
    authors: asString(raw.authors),
    year: asYearString(raw.year),
    doi: asString(raw.doi),
    citationKey: asString(raw.citation_key),
    type: asString(raw.type),
    categories,
    note: normalizeNote(raw.note, warnings),
    attachments: normalizeAttachments(raw.attachments, warnings),
    provenance: raw.provenance == null ? null : sanitizeJson(raw.provenance),
    partial: raw.partial === true,
  };
}

function normalizeCategories(raw, warnings) {
  if (raw === null || raw === undefined) return null;
  if (!Array.isArray(raw)) {
    warnings.push('快照的 categories 字段不是数组，按未提供处理。');
    return null;
  }
  return raw.slice(0, 200).map((item) => {
    if (!isPlainObject(item)) {
      warnings.push('分类记录不是对象，按未命名分类处理。');
      return { name: null, paperIds: [] };
    }
    const name = asString(item.name);
    if (!Array.isArray(item.paper_ids)) {
      warnings.push(`分类 ${name || '（未命名）'} 缺少 paper_ids 数组。`);
      return { name, paperIds: [] };
    }
    const paperIds = item.paper_ids
      .filter((paperId) => typeof paperId === 'string' && paperId.length > 0 && paperId.length <= 256)
      .slice(0, 2000);
    if (paperIds.length !== item.paper_ids.length) {
      warnings.push(`分类 ${name || '（未命名）'} 含无效的论文标识，已忽略。`);
    }
    return { name, paperIds };
  });
}

function normalizeSnapshot(raw, warnings) {
  if (!isPlainObject(raw)) {
    fail('invalid_response', '快照内容不是 JSON 对象。');
  }
  const version = asString(raw.version);
  if (version && !isSha256(version)) {
    warnings.push('快照版本不是 64 位十六进制 SHA-256，界面按原值显示。');
  }
  const source = normalizeSource(raw.source);
  const counts = normalizeCounts(raw.counts);
  const categories = normalizeCategories(raw.categories, warnings);

  const papers = [];
  const seen = new Set();
  if (Array.isArray(raw.papers)) {
    for (const item of raw.papers.slice(0, 2000)) {
      const paper = normalizePaper(item, warnings);
      if (!paper) continue;
      if (seen.has(paper.id)) {
        warnings.push(`快照包含重复的论文标识 ${paper.id}，仅保留第一条。`);
        continue;
      }
      seen.add(paper.id);
      papers.push(paper);
    }
  } else {
    warnings.push('快照未提供 papers 数组。');
  }

  if (counts.papers !== null && counts.papers !== papers.length) {
    warnings.push(`服务计数 papers=${counts.papers}，与快照列表中的 ${papers.length} 篇不一致。`);
  }
  if (categories) {
    for (const category of categories) {
      let missing = 0;
      for (const paperId of category.paperIds) {
        if (!seen.has(paperId)) missing += 1;
      }
      if (missing > 0) {
        warnings.push(`分类 ${category.name || '（未命名）'} 引用了 ${missing} 个快照中不存在的论文标识。`);
      }
    }
  }

  return { version, source, counts, categories, papers };
}

function normalizeReading(raw, warnings) {
  const reading = Object.create(null);
  if (raw === null || raw === undefined) return reading;
  if (!isPlainObject(raw)) {
    warnings.push('reading 字段不是对象，阅读状态按未确认处理。');
    return reading;
  }
  for (const [paperId, status] of Object.entries(raw)) {
    if (typeof paperId !== 'string' || !paperId || paperId.length > 256) continue;
    if (!READING_STATUSES.includes(status)) {
      warnings.push(`论文 ${paperId} 的阅读状态无法识别，已忽略。`);
      continue;
    }
    reading[paperId] = status;
  }
  return reading;
}

function conflictRecord(item) {
  if (typeof item === 'string') {
    return {
      structured: false,
      path: '',
      area: '未提供',
      kind: '未提供',
      expected: '',
      observed: '',
      diff: '',
      text: boundedText(item, 2000),
    };
  }
  if (!isPlainObject(item)) {
    return {
      structured: false,
      path: '',
      area: '未提供',
      kind: '未提供',
      expected: '',
      observed: '',
      diff: '',
      text: boundedText(formatJson(item), 2000),
    };
  }
  const diff = hasOwn(item, 'diff') && typeof item.diff === 'string'
    ? item.diff
    : boundedText(firstStringValue(item, ['detail', 'message']), 20000);
  return {
    structured: true,
    path: firstStringValue(item, ['path', 'target', 'file']),
    area: firstStringValue(item, ['area', 'scope']) || '未提供',
    kind: firstStringValue(item, ['kind', 'type', 'reason']) || '未提供',
    expected: firstStringValue(item, ['expected_sha256', 'expected', 'before_sha256']),
    observed: firstStringValue(item, ['observed_sha256', 'observed', 'actual_sha256']),
    diff,
    text: '',
  };
}

function normalizeConflicts(raw) {
  if (!Array.isArray(raw)) return [];
  return raw.map(conflictRecord);
}

function snapshotConflictEvidenceSha256(conflicts) {
  const digest = crypto.createHash('sha256');
  for (const conflict of conflicts) {
    digest.update(JSON.stringify([
      conflict && conflict.structured,
      conflict && conflict.path,
      conflict && conflict.area,
      conflict && conflict.kind,
      conflict && conflict.expected,
      conflict && conflict.observed,
      conflict && conflict.diff,
      conflict && conflict.text,
    ]));
    digest.update('\n');
  }
  return digest.digest('hex');
}

function isDiffHeaderLine(line) {
  return line.startsWith('--- ') || line.startsWith('+++ ');
}

function isDiffChangedLine(line) {
  return (line.startsWith('+') || line.startsWith('-')) && !isDiffHeaderLine(line);
}

// A drift diff can be large and the changed line is often at the very end
// (an appended edit). Keep the head, the tail, and the first/last changed
// lines, then apply a character cap to the joined excerpt.
function diffExcerpt(diff, options = {}) {
  const text = typeof diff === 'string' ? diff : '';
  if (!text.trim()) {
    return { text: '', truncated: false, totalLines: 0, changedLines: 0 };
  }
  const maxLines = Number.isInteger(options.maxLines) ? options.maxLines : DIFF_EXCERPT_MAX_LINES;
  const maxChars = Number.isInteger(options.maxChars) ? options.maxChars : DIFF_EXCERPT_MAX_CHARS;
  const lines = text.split(/\r?\n/);
  while (lines.length > 0 && lines[lines.length - 1] === '') lines.pop();
  const changed = [];
  for (let index = 0; index < lines.length; index += 1) {
    if (isDiffChangedLine(lines[index])) changed.push(index);
  }
  let truncated = lines.length > maxLines;
  const keep = new Set();
  if (lines.length <= maxLines) {
    for (let index = 0; index < lines.length; index += 1) keep.add(index);
  } else {
    const headCount = Math.max(1, Math.floor(maxLines / 2) - 1);
    const tailCount = Math.max(1, maxLines - headCount - 1);
    for (let index = 0; index < headCount; index += 1) keep.add(index);
    for (let index = lines.length - tailCount; index < lines.length; index += 1) keep.add(index);
    if (changed.length > 0) {
      keep.add(changed[0]);
      keep.add(changed[changed.length - 1]);
    }
  }
  const rendered = [];
  let previous = -1;
  for (const index of Array.from(keep).sort((left, right) => left - right)) {
    if (previous >= 0 && index > previous + 1) {
      rendered.push(`…（省略 ${index - previous - 1} 行）…`);
    }
    const renderedLine = boundedText(lines[index], 1000);
    if (lines[index].length > 1000) truncated = true;
    rendered.push(renderedLine);
    previous = index;
  }
  let excerpt = rendered.join('\n');
  if (excerpt.length > maxChars) {
    const half = Math.max(1, Math.floor((maxChars - 24) / 2));
    excerpt = `${excerpt.slice(0, half)}\n…（已截断）…\n${excerpt.slice(-half)}`;
    truncated = true;
  }
  return {
    text: excerpt,
    truncated,
    totalLines: lines.length,
    changedLines: changed.length,
  };
}

function isPublishBatchId(value) {
  return typeof value === 'string' && /^[0-9a-f]{32}$/.test(value);
}

function normalizeSnapshotPayload(raw, expectedWorkspaceId) {
  if (!isPlainObject(raw)) {
    fail('invalid_response', '服务响应不是 JSON 对象。');
  }
  const workspaceId = nonEmptyString(raw.workspace_id);
  if (!workspaceId) {
    fail('invalid_response', '服务响应缺少 workspace_id。');
  }
  if (expectedWorkspaceId && workspaceId !== expectedWorkspaceId) {
    fail('workspace_mismatch', '服务工作区与当前 Vault 标记不一致，连接已拒绝。');
  }

  const warnings = [];
  let sourceStatus = asString(raw.source_status) || 'unknown';
  if (!SOURCE_STATUSES.includes(sourceStatus)) {
    warnings.push(`来源状态 ${sourceStatus} 无法识别，按未知显示。`);
    sourceStatus = 'unknown';
  }

  let snapshot = null;
  if (raw.snapshot !== null && raw.snapshot !== undefined) {
    snapshot = normalizeSnapshot(raw.snapshot, warnings);
  } else if (!Object.prototype.hasOwnProperty.call(raw, 'snapshot')) {
    warnings.push('服务响应未包含 snapshot 字段。');
  }

  let activeBatchState = 'missing';
  let activeBatch = null;
  if (Object.prototype.hasOwnProperty.call(raw, 'active_batch')) {
    if (raw.active_batch === null) {
      activeBatchState = 'empty';
    } else if (isPublishBatchId(raw.active_batch)) {
      activeBatchState = 'present';
      activeBatch = raw.active_batch;
    } else {
      activeBatchState = 'invalid';
      warnings.push('服务响应的 active_batch 字段无效，活动批次待核对。');
    }
  } else {
    warnings.push('服务响应未包含 active_batch，活动批次待核对。');
  }

  return {
    workspaceId,
    sourceStatus,
    refreshedAt: asString(raw.refreshed_at),
    attemptedAt: asString(raw.attempted_at),
    error: raw.error == null
      ? null
      : typeof raw.error === 'string'
        ? boundedText(raw.error, 2000)
        : formatJson(raw.error),
    snapshot,
    reading: normalizeReading(raw.reading, warnings),
    activeBatch,
    activeBatchState,
    conflicts: normalizeConflicts(raw.conflicts),
    warnings,
  };
}

/* ------------------------------------------------------------------ */
/* Task normalization                                                  */
/* ------------------------------------------------------------------ */

function normalizeHandoff(raw) {
  if (raw === null || raw === undefined) return null;
  if (!isPlainObject(raw)) return null;
  return {
    taskId: asString(raw.task_id),
    attemptId: asString(raw.attempt_id),
    inputSha256: asString(raw.input_sha256),
    artifactPath: asString(raw.artifact_path),
    instructions: asString(raw.instructions),
    input: raw.input === undefined ? null : sanitizeJson(raw.input),
    leaseExpiresAt: asString(raw.lease_expires_at),
  };
}

function normalizeEvents(raw) {
  if (!Array.isArray(raw)) return null;
  return raw.slice(0, 500).map((event) => {
    if (!isPlainObject(event)) {
      return { type: null, at: null, details: sanitizeJson(event) };
    }
    return {
      type: asString(event.type),
      at: asString(event.at),
      details: sanitizeJson(event),
    };
  });
}

function verifiedDashboardReceipt(raw) {
  if (!isPlainObject(raw) || raw.kind !== 'publish' || raw.status !== 'succeeded'
      || typeof raw.attempt_id !== 'string' || raw.attempt_id.length === 0
      || !isSha256(raw.plan_sha256) || !isPlainObject(raw.plan)
      || raw.plan.kind !== 'rla_workbench_publish_plan') return null;
  const batchId = raw.plan.batch_id;
  if (typeof batchId !== 'string' || !/^[0-9a-f]{32}$/.test(batchId)) return null;
  const path = `Generated/${batchId}/Dashboard.md`;
  if (!Array.isArray(raw.plan.changes)) return null;
  const dashboardChanges = raw.plan.changes.filter((change) => isPlainObject(change) && change.path === path);
  if (dashboardChanges.length !== 1 || !isSha256(dashboardChanges[0].after_sha256)) return null;
  if (!Array.isArray(raw.effects) || !raw.effects.every((effect) => typeof effect === 'string')
      || !raw.effects.includes(`vault/${path}`) || !Array.isArray(raw.events)) return null;

  const hasBoundSuccess = (event) => isPlainObject(event)
    && event.type === 'succeeded'
    && event.attempt_id === raw.attempt_id
    && event.plan_sha256 === raw.plan_sha256
    && event.error === null
    && Number.isSafeInteger(event.effect_count)
    && event.effect_count === raw.effects.length;
  for (let index = 0; index + 1 < raw.events.length; index += 1) {
    const event = raw.events[index];
    const succeeded = raw.events[index + 1];
    if (!isPlainObject(event) || !hasBoundSuccess(succeeded)) continue;
    const regularPublish = event.type === 'publication_verified'
      && event.attempt_id === raw.attempt_id
      && event.plan_sha256 === raw.plan_sha256;
    const recoveredPublish = event.type === 'reconciled'
      && event.outcome === 'succeeded'
      && event.attempt_id === raw.attempt_id;
    if (regularPublish || recoveredPublish) {
      return { path, sha256: dashboardChanges[0].after_sha256.toLowerCase() };
    }
  }
  return null;
}

function normalizeTask(raw) {
  if (!isPlainObject(raw)) {
    fail('invalid_response', '任务记录不是 JSON 对象。');
  }
  const id = nonEmptyString(raw.id);
  if (!id || id.length > 256 || /[\u0000-\u001f\u007f]/.test(id)) {
    fail('invalid_response', '任务记录缺少有效标识。');
  }
  let effects = null;
  if (Array.isArray(raw.effects)) {
    effects = raw.effects.filter((item) => typeof item === 'string').slice(0, 200);
  } else if (raw.effects !== undefined && raw.effects !== null) {
    effects = null;
  }

  return {
    id,
    kind: asString(raw.kind),
    paperId: asString(raw.paper_id),
    status: asString(raw.status),
    attemptId: asString(raw.attempt_id),
    inputSha256: asString(raw.input_sha256),
    planSha256: asString(raw.plan_sha256),
    plan: raw.plan == null ? null : sanitizePlanJson(raw.plan),
    approval: raw.approval == null ? null : sanitizeJson(raw.approval),
    events: normalizeEvents(raw.events),
    effects,
    dashboardReceipt: verifiedDashboardReceipt(raw),
    handoff: normalizeHandoff(raw.handoff),
    error: raw.error == null
      ? null
      : typeof raw.error === 'string'
        ? boundedText(raw.error, 2000)
        : formatJson(raw.error),
  };
}

function normalizeTasksPayload(raw) {
  if (!isPlainObject(raw) || !Array.isArray(raw.tasks)) {
    fail('invalid_response', '任务响应缺少 tasks 数组。');
  }
  const warnings = [];
  const tasks = [];
  const seen = new Set();
  const taskRecords = raw.tasks.length > 500 ? raw.tasks.slice(-500) : raw.tasks;
  if (raw.tasks.length > 500) {
    warnings.push(`服务返回 ${raw.tasks.length} 项任务，已保留最新 500 项。`);
  }
  for (const item of taskRecords) {
    let task;
    try {
      task = normalizeTask(item);
    } catch (error) {
      warnings.push('任务列表中有一条记录无效，已跳过。');
      continue;
    }
    if (seen.has(task.id)) {
      warnings.push(`任务列表包含重复标识 ${task.id}，仅保留第一条。`);
      continue;
    }
    seen.add(task.id);
    tasks.push(task);
  }
  return { tasks, warnings };
}

function safeInboxName(value, extension) {
  if (typeof value !== 'string' || value.length === 0 || value.length > 255
      || value === '.' || value === '..'
      || /[\\/\u0000-\u001f\u007f]/.test(value)
      || !value.toLowerCase().endsWith(extension)) return null;
  return value;
}

function safeIntakeLeafName(value) {
  if (typeof value !== 'string' || value.length === 0 || value.length > 255
      || value === '.' || value === '..'
      || /[\\/\u0000-\u001f\u007f]/.test(value)
      || isReservedWindowsPathSegment(value)) return null;
  return value;
}

function safeIntakeSourceName(value) {
  return typeof value === 'string' && value.length > 0 && value.length <= 255
    && value !== '.' && value !== '..' && !/[\\/\u0000-\u001f\u007f]/.test(value)
    ? value
    : null;
}

function normalizeIntakeCategory(value) {
  if (value === null) return null;
  if (typeof value === 'string' && value.length > 0 && value.length <= 512) return value;
  if (Array.isArray(value) && value.every((item) => typeof item === 'string'
      && item.length > 0 && item.length <= 512)) return value.slice();
  return undefined;
}

function normalizeIntakeVersion(value) {
  if (!isPlainObject(value) || typeof value.kind !== 'string'
      || value.kind.length === 0 || value.kind.length > 80
      || (value.edition !== null && value.edition !== undefined
        && (typeof value.edition !== 'string' || value.edition.length > 1000))) return null;
  return {
    kind: boundedText(value.kind, 80),
    edition: value.edition == null ? null : value.edition,
  };
}

function safeIntakeRecordId(value) {
  return typeof value === 'string' && value.length > 0 && value.length <= 256
    && !/[\\/\u0000-\u001f\u007f]/.test(value)
    ? value
    : null;
}

function normalizeIntakeRecordRow(raw) {
  if (!isPlainObject(raw)
      || !safeIntakeRecordId(raw.record_id)
      || !Number.isInteger(raw.revision) || raw.revision < 1
      || !isSha256(raw.record_sha256)
      || !Object.prototype.hasOwnProperty.call(raw, 'title')
      || (raw.title !== null && typeof raw.title !== 'string')
      || !Object.prototype.hasOwnProperty.call(raw, 'doi')
      || (raw.doi !== null && typeof raw.doi !== 'string')
      || !Object.prototype.hasOwnProperty.call(raw, 'category')
      || normalizeIntakeCategory(raw.category) === undefined
      || !Number.isInteger(raw.attachment_count) || raw.attachment_count < 0
      || !normalizeIntakeVersion(raw.version)) {
    fail('invalid_response', '已有书目列表包含缺少身份、修订、摘要或分类的记录。');
  }
  return {
    recordId: raw.record_id,
    revision: raw.revision,
    recordSha256: raw.record_sha256.toLowerCase(),
    title: raw.title === null ? null : boundedText(raw.title, 20000),
    doi: raw.doi === null ? null : boundedText(raw.doi, 2000),
    category: sanitizePlanJson(normalizeIntakeCategory(raw.category)),
    version: normalizeIntakeVersion(raw.version),
    attachmentCount: raw.attachment_count,
  };
}

function normalizeIntakeRecords(raw, workspaceId, intakeId) {
  assertIntakeResponseIdentity(raw, workspaceId, intakeId);
  if (!Array.isArray(raw.records) || raw.records.length > 100
      || !Object.prototype.hasOwnProperty.call(raw, 'next_after')
      || (raw.next_after !== null
        && (typeof raw.next_after !== 'string' || !/^[0-9a-f]{32}$/i.test(raw.next_after)))) {
    fail('invalid_response', '已有书目分页响应超出上限或游标无效。');
  }
  const records = raw.records.map(normalizeIntakeRecordRow);
  const seen = new Set();
  for (let index = 0; index < records.length; index += 1) {
    const record = records[index];
    if (seen.has(record.recordId)
        || (index > 0 && records[index - 1].recordId >= record.recordId)) {
      fail('invalid_response', '已有书目分页重复或未按记录 ID 升序排列。');
    }
    seen.add(record.recordId);
  }
  if (raw.next_after !== null && records.length === 0) {
    fail('invalid_response', '空的已有书目分页不能继续提供游标。');
  }
  return {
    records,
    nextAfter: raw.next_after === null ? null : raw.next_after.toLowerCase(),
  };
}

function normalizeIntakeRecordDetail(raw, workspaceId, intakeId, expectedRecordId) {
  assertIntakeResponseIdentity(raw, workspaceId, intakeId);
  const summary = normalizeIntakeRecordRow(raw);
  if (summary.recordId !== expectedRecordId || !isPlainObject(raw.fields)
      || !Array.isArray(raw.attachments)) {
    fail('invalid_response', '书目详情与所选记录不匹配，或缺少完整字段与附件关系。');
  }
  const attachments = raw.attachments.map((entry) => {
    if (!isPlainObject(entry)) fail('invalid_response', '书目附件关系格式无效。');
    for (const [key, value] of Object.entries(entry)) {
      if (/path/i.test(key) && typeof value === 'string'
          && safeIntakeRelativePath(value) === null) {
        fail('invalid_response', '书目附件关系包含绝对或不安全路径。');
      }
    }
    const sourceName = safeIntakeLeafName(entry.source_name);
    if (!['pdf', 'si'].includes(entry.role) || !sourceName
        || (entry.role === 'pdf' && !sourceName.toLowerCase().endsWith('.pdf'))
        || !Number.isInteger(entry.bytes) || entry.bytes < 0
        || !isSha256(entry.sha256)) {
      fail('invalid_response', '书目附件关系缺少有效角色、来源名、大小或摘要。');
    }
    const item = {
      role: entry.role,
      source_name: sourceName,
      bytes: entry.bytes,
      sha256: entry.sha256.toLowerCase(),
    };
    if (Object.prototype.hasOwnProperty.call(entry, 'package_path')) {
      const path = safeIntakeRelativePath(entry.package_path);
      if (!path) fail('invalid_response', '书目附件关系包路径不安全。');
      item.package_path = path;
    }
    if (Object.prototype.hasOwnProperty.call(entry, 'plan_sha256')) {
      if (entry.plan_sha256 !== null && !isSha256(entry.plan_sha256)) {
        fail('invalid_response', '书目附件关系子计划摘要无效。');
      }
      item.plan_sha256 = entry.plan_sha256 === null ? null : entry.plan_sha256.toLowerCase();
    }
    return item;
  });
  const fields = sanitizePlanJson(raw.fields);
  const detailView = formatPlanJson({ fields, version: summary.version, attachments });
  const displayProblem = hasUnviewablePlanData(raw.fields)
    ? '书目包含无法安全完整显示的字段。'
    : !detailView.complete
      ? detailView.text
      : summary.attachmentCount !== attachments.length
        ? '附件关系数量与记录摘要不一致。'
        : null;
  return {
    ...summary,
    workspaceId,
    intakeId,
    fields,
    attachments,
    displayComplete: displayProblem === null,
    displayProblem,
  };
}

function normalizeIntakeBinding(raw, expectedWorkspaceId) {
  if (!isPlainObject(raw)
      || typeof raw.workspace_id !== 'string'
      || raw.workspace_id !== expectedWorkspaceId
      || typeof raw.intake_id !== 'string'
      || raw.intake_id.length === 0
      || raw.intake_id.length > 256
      || !Array.isArray(raw.categories)
      || typeof raw.paused !== 'boolean'
      || typeof raw.restore_state !== 'string') {
    fail('invalid_response', '导入库身份或状态响应无效，已隐藏导入操作。');
  }
  const categories = [];
  const seen = new Set();
  for (const entry of raw.categories) {
    const name = typeof entry === 'string'
      ? entry
      : (isPlainObject(entry) ? entry.name : null);
    if (typeof name !== 'string' || name.length === 0 || name.length > 512 || seen.has(name)) continue;
    seen.add(name);
    categories.push(name);
  }
  let planOperations = ['create'];
  if (Object.prototype.hasOwnProperty.call(raw, 'plan_operations')) {
    if (!Array.isArray(raw.plan_operations)
        || raw.plan_operations.some((item) => typeof item !== 'string')) {
      fail('invalid_response', '导入服务的计划操作能力列表无效。');
    }
    const supported = new Set(['create', 'update', 'link-attachment']);
    planOperations = Array.from(new Set(raw.plan_operations.filter((item) => supported.has(item))));
  }
  return {
    workspaceId: raw.workspace_id,
    intakeId: raw.intake_id,
    categories,
    planOperations,
    paused: raw.paused,
    restoreState: boundedText(raw.restore_state, 80),
  };
}

function assertIntakeResponseIdentity(raw, workspaceId, intakeId) {
  if (!isPlainObject(raw)
      || raw.workspace_id !== workspaceId
      || raw.intake_id !== intakeId) {
    fail('intake_identity_mismatch', '导入响应与当前双库身份不一致，已丢弃该响应。');
  }
}

function normalizeIntakeInputs(raw, workspaceId, intakeId) {
  assertIntakeResponseIdentity(raw, workspaceId, intakeId);
  if (!Array.isArray(raw.pdf_names) || !Array.isArray(raw.csl_names)
      || (Object.prototype.hasOwnProperty.call(raw, 'attachment_names')
        && !Array.isArray(raw.attachment_names))) {
    fail('invalid_response', '导入 Inbox 列表响应无效。');
  }
  const pdfNames = raw.pdf_names.map((name) => safeInboxName(name, '.pdf')).filter(Boolean);
  const cslNames = raw.csl_names.map((name) => safeInboxName(name, '.json')).filter(Boolean);
  const attachmentNames = (raw.attachment_names || [])
    .map(safeIntakeLeafName).filter(Boolean);
  return {
    pdfNames: Array.from(new Set(pdfNames)).slice(0, 500),
    cslNames: Array.from(new Set(cslNames)).slice(0, 500),
    attachmentNames: Array.from(new Set(attachmentNames)).slice(0, 500),
    truncated: raw.truncated === true || raw.pdf_names.length > 500
      || raw.csl_names.length > 500 || (raw.attachment_names || []).length > 500,
  };
}

function sourceDisplayName(source) {
  if (!isPlainObject(source)) return null;
  let name = source.name || source.file_name || source.filename;
  if (typeof name !== 'string' && typeof source.path === 'string') {
    name = source.path.split(/[\\/]/).pop();
  }
  if (typeof name !== 'string' || !name) return null;
  const leaf = name.split(/[\\/]/).pop();
  if (!leaf || leaf === '.' || leaf === '..' || /[\u0000-\u001f\u007f]/.test(leaf)) return null;
  return boundedText(leaf, 255);
}

function normalizeIntakeCandidate(raw, workspaceId, intakeId) {
  assertIntakeResponseIdentity(raw, workspaceId, intakeId);
  if (typeof raw.candidate_id !== 'string' || !isSha256(raw.candidate_id)
      || !isPlainObject(raw.fields)) {
    fail('invalid_response', '候选响应缺少有效标识或字段。');
  }
  const sources = Array.isArray(raw.sources) ? raw.sources.slice(0, 8).map((source) => ({
    kind: typeof source.kind === 'string' ? boundedText(source.kind, 40) : 'unknown',
    name: sourceDisplayName(source) || '名称未提供',
    bytes: asNonNegativeInteger(source.bytes),
    sha256: isSha256(source.sha256) ? source.sha256.toLowerCase() : null,
    status: typeof source.status === 'string' ? boundedText(source.status, 40) : 'unknown',
  })) : [];
  const candidateEvidenceSha256 = raw.can_update === true && isSha256(raw.candidate_evidence_sha256)
    ? raw.candidate_evidence_sha256.toLowerCase() : null;
  const reviewProjection = isPlainObject(raw.review_projection)
    ? {
      status: typeof raw.review_projection.status === 'string'
        ? boundedText(raw.review_projection.status, 80) : 'unknown',
      duplicateCandidates: Array.isArray(raw.review_projection.duplicate_candidates)
        ? sanitizeJson(raw.review_projection.duplicate_candidates) : [],
      categoryCandidates: Array.isArray(raw.review_projection.category_candidates)
        ? sanitizeJson(raw.review_projection.category_candidates) : [],
      reviewReasons: Array.isArray(raw.review_projection.review_reasons)
        ? sanitizeJson(raw.review_projection.review_reasons) : [],
      blockingReasons: Array.isArray(raw.review_projection.blocking_reasons)
        ? sanitizeJson(raw.review_projection.blocking_reasons) : [],
    }
    : null;
  return {
    candidateId: raw.candidate_id.toLowerCase(),
    status: typeof raw.status === 'string' ? boundedText(raw.status, 80) : 'unknown',
    fields: sanitizeJson(raw.fields),
    fieldDifferences: Array.isArray(raw.field_differences) ? sanitizeJson(raw.field_differences) : [],
    duplicateCandidates: Array.isArray(raw.duplicate_candidates) ? sanitizeJson(raw.duplicate_candidates) : [],
    categoryCandidates: Array.isArray(raw.category_candidates) ? sanitizeJson(raw.category_candidates) : [],
    reviewReasons: Array.isArray(raw.review_reasons) ? sanitizeJson(raw.review_reasons) : [],
    blockingReasons: Array.isArray(raw.blocking_reasons) ? sanitizeJson(raw.blocking_reasons) : [],
    updateBlockingReasons: Array.isArray(raw.update_blocking_reasons)
      ? sanitizeJson(raw.update_blocking_reasons) : [],
    reviewProjection,
    sources,
    canFreeze: raw.can_freeze === true,
    canUpdate: raw.can_update === true && !!candidateEvidenceSha256,
    candidateEvidenceSha256,
  };
}

function isReservedWindowsPathSegment(segment) {
  if (segment.trim().length === 0 || segment.endsWith('.') || segment.endsWith(' ')
      || /[<>:"|?*]/.test(segment)) return true;
  const deviceName = segment.split('.', 1)[0].replace(/ +$/g, '').toUpperCase();
  return WINDOWS_RESERVED_DEVICE_NAMES.has(deviceName);
}

function safeIntakeRelativePath(value) {
  if (typeof value !== 'string' || value.length === 0 || value.length > MAX_VAULT_PATH_LENGTH
      || value.startsWith('/') || value.startsWith('\\') || /^[A-Za-z]:/.test(value)) return null;
  const normalized = value.replace(/\\/g, '/');
  const segments = normalized.split('/');
  if (segments.some((segment) => !segment || segment === '.' || segment === '..'
      || isReservedWindowsPathSegment(segment)
      || /[\u0000-\u001f\u007f]/.test(segment))) return null;
  return normalized;
}

function normalizeIntakeApproval(value) {
  if (!isPlainObject(value) || !isSha256(value.plan_sha256)) return null;
  return {
    planSha256: value.plan_sha256.toLowerCase(),
    approvedAt: typeof value.approved_at === 'string' ? boundedText(value.approved_at, 100) : null,
  };
}

function normalizeIntakeExecution(value) {
  if (!isPlainObject(value)) return null;
  const out = Object.create(null);
  for (const key of [
    'status', 'plan_id', 'plan_sha256', 'operation', 'record_id', 'revision',
    'revision_after', 'record_sha256',
    'relative_backup', 'changed', 'replayed', 'adopted', 'request_key', 'partial', 'retry', 'error',
    'no_op', 'fields_before', 'fields_after', 'category_before',
    'record_sha256_before', 'record_sha256_after', 'candidate_evidence_sha256', 'sources', 'attachment',
  ]) {
    if (!Object.prototype.hasOwnProperty.call(value, key)) continue;
    if (key === 'relative_backup') {
      const path = safeIntakeRelativePath(value[key]);
      if (path) out[key] = path;
      continue;
    }
    out[key] = sanitizePlanJson(value[key]);
  }
  if (Object.prototype.hasOwnProperty.call(value, 'link_effect')) {
    const effect = value.link_effect;
    const packagePath = isPlainObject(effect) ? safeIntakeRelativePath(effect.package_path) : null;
    if (isPlainObject(effect) && isSha256(effect.payload_sha256) && packagePath) {
      out.link_effect = {
        payload_sha256: effect.payload_sha256.toLowerCase(),
        package_path: packagePath,
      };
      out.link_effect_valid = true;
    } else {
      out.link_effect = null;
      out.link_effect_valid = false;
    }
  }
  if (Object.prototype.hasOwnProperty.call(value, 'reconcile')) {
    out.reconcile = normalizeIntakeExecution(value.reconcile);
  }
  if (Object.prototype.hasOwnProperty.call(value, 'result')) {
    out.result = normalizeIntakeExecution(value.result);
  }
  if (isPlainObject(value.record)) {
    const record = Object.create(null);
    for (const key of [
      'kind', 'schema_version', 'record_id', 'revision', 'fields', 'doi_key',
      'version', 'original_pdf_sha256', 'category', 'attachments',
      'source_candidate_id', 'created_at', 'updated_at',
    ]) {
      if (Object.prototype.hasOwnProperty.call(value.record, key)) record[key] = sanitizePlanJson(value.record[key]);
    }
    out.record = record;
  }
  return out;
}

function intakeExecutionSucceeded(execution) {
  if (!isPlainObject(execution)) return false;
  if (['applied', 'complete', 'succeeded'].includes(execution.status)) return true;
  return intakeExecutionSucceeded(execution.result)
    || intakeExecutionSucceeded(execution.reconcile);
}

function normalizeIntakeSourceEvidence(value) {
  if (!Array.isArray(value)) return { sources: null, complete: false };
  let complete = true;
  const sources = value.map((source) => {
    if (!isPlainObject(source)) {
      complete = false;
      return { kind: 'unknown', name: null, bytes: null, sha256: null, status: null };
    }
    const name = safeIntakeSourceName(source.name);
    const bytes = asNonNegativeInteger(source.bytes);
    const sha256 = isSha256(source.sha256) ? source.sha256.toLowerCase() : null;
    const status = typeof source.status === 'string' && source.status.length > 0
      ? boundedText(source.status, 80) : null;
    if (!name || bytes === null || !sha256 || !status) complete = false;
    return {
      kind: typeof source.kind === 'string' ? boundedText(source.kind, 80) : 'unknown',
      name,
      bytes,
      sha256,
      status,
    };
  });
  return { sources, complete };
}

function normalizeIntakePlanAttachment(value, changed) {
  if (!isPlainObject(value)) return { attachment: null, complete: false };
  const name = safeIntakeLeafName(value.name);
  const packagePath = safeIntakeRelativePath(value.package_path);
  const bytes = asNonNegativeInteger(value.bytes);
  const sha256 = isSha256(value.sha256) ? value.sha256.toLowerCase() : null;
  const planSha256 = value.plan_sha256 === null
    ? null
    : (isSha256(value.plan_sha256) ? value.plan_sha256.toLowerCase() : null);
  const complete = ['pdf', 'si'].includes(value.role)
    && !!name
    && (value.role !== 'pdf' || name.toLowerCase().endsWith('.pdf'))
    && bytes !== null && !!sha256 && !!packagePath
    && (changed === false ? value.plan_sha256 === null : !!planSha256);
  return {
    attachment: {
      role: value.role,
      name,
      bytes,
      sha256,
      packagePath,
      planSha256,
    },
    complete,
  };
}

function normalizeIntakePlan(raw, workspaceId, intakeId) {
  assertIntakeResponseIdentity(raw, workspaceId, intakeId);
  const embedded = isPlainObject(raw.plan) ? raw.plan : null;
  const after = embedded && isPlainObject(embedded.after) ? embedded.after : null;
  const before = embedded && isPlainObject(embedded.before) ? embedded.before : null;
  const record = embedded && isPlainObject(embedded.record) ? embedded.record : null;
  const has = (object, key) => !!object && Object.prototype.hasOwnProperty.call(object, key);
  const choose = (key, fallback = null) => has(raw, key) ? raw[key]
    : (has(embedded, key) ? embedded[key] : fallback);
  const rawId = raw.plan_id || (embedded && embedded.plan_id);
  const rawSha = raw.plan_sha256 || (embedded && embedded.plan_sha256);
  if (typeof rawId !== 'string' || rawId.length === 0 || rawId.length > 256 || !isSha256(rawSha)) {
    fail('invalid_response', '冻结计划缺少有效标识或 SHA-256。');
  }
  const rawOperation = typeof raw.operation === 'string' ? raw.operation : (embedded && embedded.operation);
  const operationProvided = typeof rawOperation === 'string';
  const operation = typeof rawOperation === 'string' ? rawOperation : 'create';
  const candidateIdProvided = has(raw, 'candidate_id') || has(embedded, 'candidate_id');
  const rawCandidateId = has(raw, 'candidate_id') ? raw.candidate_id
    : (embedded && embedded.candidate_id);
  const candidateId = typeof rawCandidateId === 'string' ? rawCandidateId : null;
  const rawRecordId = typeof raw.record_id === 'string'
    ? raw.record_id
    : (record && record.record_id);
  const recordId = typeof rawRecordId === 'string' ? rawRecordId : null;
  const revisionBefore = asNonNegativeInteger(choose('revision_before'))
    ?? (record ? asNonNegativeInteger(record.revision_before) : null);
  const revisionAfter = asNonNegativeInteger(choose('revision_after'))
    ?? (record ? asNonNegativeInteger(record.revision_after) : null);
  const rawTarget = Object.prototype.hasOwnProperty.call(raw, 'target_path') ? raw.target_path
    : (Object.prototype.hasOwnProperty.call(raw, 'target') ? raw.target
      : (record && Object.prototype.hasOwnProperty.call(record, 'path') ? record.path : null));
  const rawBackup = Object.prototype.hasOwnProperty.call(raw, 'backup_path') ? raw.backup_path
    : (Object.prototype.hasOwnProperty.call(raw, 'backup') ? raw.backup
      : (embedded && isPlainObject(embedded.backup) ? embedded.backup.directory : null));
  const target = safeIntakeRelativePath(rawTarget);
  const backup = safeIntakeRelativePath(rawBackup);
  const missingTarget = rawTarget == null;
  const missingBackup = rawBackup == null;
  const malformedTarget = rawTarget != null && target === null;
  const malformedBackup = rawBackup != null && backup === null;
  const malformedPlanIdentity = !operationProvided
    || !['create', 'update', 'link-attachment'].includes(operation)
    || ((operation === 'create' || operation === 'update') && !isSha256(candidateId))
    || (operation === 'link-attachment' && (!candidateIdProvided || rawCandidateId !== null))
    || !safeIntakeRecordId(recordId)
    || revisionBefore === null || revisionAfter === null;
  const fieldsAfterValue = has(raw, 'fields_after') ? raw.fields_after
    : (after && has(after, 'fields') ? after.fields : choose('fields_after'));
  const fieldsAfter = isPlainObject(fieldsAfterValue) ? fieldsAfterValue : null;
  const fieldsBeforeValue = has(raw, 'fields_before') ? raw.fields_before
    : (before && has(before, 'fields') ? before.fields : choose('fields_before'));
  const fieldsBefore = isPlainObject(fieldsBeforeValue) ? fieldsBeforeValue : null;
  const rawChanges = Array.isArray(raw.changes)
    ? raw.changes
    : (embedded && Array.isArray(embedded.changes) ? embedded.changes : null);
  const categoryProvided = has(raw, 'category')
    || has(embedded, 'category') || has(after, 'category');
  const fieldsAfterProvided = has(raw, 'fields_after') || has(after, 'fields') || has(embedded, 'fields_after');
  const fieldsBeforeProvided = has(raw, 'fields_before') || has(before, 'fields') || has(embedded, 'fields_before');
  const changesProvided = has(raw, 'changes') || has(embedded, 'changes');
  const malformedFieldsAfter = Object.prototype.hasOwnProperty.call(raw, 'fields_after')
    && !isPlainObject(raw.fields_after);
  const malformedFieldsBefore = has(raw, 'fields_before')
    && raw.fields_before !== null && !isPlainObject(raw.fields_before);
  const malformedChanges = Object.prototype.hasOwnProperty.call(raw, 'changes')
    && !Array.isArray(raw.changes);
  const statusProvided = typeof raw.status === 'string' && raw.status.trim().length > 0;
  const approvalProvided = Object.prototype.hasOwnProperty.call(raw, 'approval');
  const approval = normalizeIntakeApproval(raw.approval);
  const malformedApproval = approvalProvided && raw.approval != null && !approval;
  const executionProvided = Object.prototype.hasOwnProperty.call(raw, 'execution');
  const malformedExecution = executionProvided && raw.execution != null && !isPlainObject(raw.execution);
  const malformedExecutionRecord = isPlainObject(raw.execution)
    && Object.prototype.hasOwnProperty.call(raw.execution, 'record')
    && !isPlainObject(raw.execution.record);
  const unviewableExecution = isPlainObject(raw.execution) && hasUnviewablePlanData(raw.execution);
  const safeFieldsAfter = fieldsAfter ? sanitizePlanJson(fieldsAfter) : null;
  const safeFieldsBefore = fieldsBefore ? sanitizePlanJson(fieldsBefore) : null;
  const safeChanges = rawChanges ? sanitizePlanJson(rawChanges) : [];
  const rawCategory = has(raw, 'category') ? raw.category
    : (has(embedded, 'category') ? embedded.category : (after && after.category));
  const rawCategoryBefore = has(raw, 'category_before') ? raw.category_before
    : (has(embedded, 'category_before') ? embedded.category_before : (before && before.category));
  const categoryBefore = normalizeIntakeCategory(rawCategoryBefore);
  const categoryBeforeProvided = has(raw, 'category_before')
    || has(embedded, 'category_before') || has(before, 'category');
  const rawRecordSha256Before = choose('record_sha256_before');
  const recordSha256Before = isSha256(rawRecordSha256Before)
    ? rawRecordSha256Before.toLowerCase() : null;
  const recordSha256BeforeProvided = has(raw, 'record_sha256_before') || has(embedded, 'record_sha256_before');
  const rawCandidateEvidenceSha256 = choose('candidate_evidence_sha256');
  const candidateEvidenceSha256 = isSha256(rawCandidateEvidenceSha256)
    ? rawCandidateEvidenceSha256.toLowerCase() : null;
  const candidateEvidenceSha256Provided = has(raw, 'candidate_evidence_sha256')
    || has(embedded, 'candidate_evidence_sha256');
  const sourcesProvided = has(raw, 'sources') || has(embedded, 'sources');
  const sourcesProjection = normalizeIntakeSourceEvidence(choose('sources'));
  const changedProvided = has(raw, 'changed') || has(embedded, 'changed');
  const changedValue = choose('changed');
  const changed = typeof changedValue === 'boolean' ? changedValue : null;
  const noOpProvided = has(raw, 'no_op') || has(embedded, 'no_op');
  const rawNoOp = choose('no_op');
  const noOp = rawNoOp === 'unchanged' || rawNoOp === 'already_linked' ? rawNoOp : null;
  const attachmentProvided = has(raw, 'attachment') || has(embedded, 'attachment');
  const attachmentProjection = normalizeIntakePlanAttachment(choose('attachment'), changed);
  const valuesProjection = formatPlanJson({
    ...(safeFieldsBefore ? { fields_before: safeFieldsBefore } : {}),
    fields_after: safeFieldsAfter,
    changes: safeChanges,
    ...(sourcesProjection.sources ? { sources: sourcesProjection.sources } : {}),
    ...(attachmentProjection.attachment ? { attachment: attachmentProjection.attachment } : {}),
  });
  const unviewableValues = (fieldsAfter && hasUnviewablePlanData(fieldsAfter))
    || (fieldsBefore && hasUnviewablePlanData(fieldsBefore))
    || (rawChanges && hasUnviewablePlanData(rawChanges))
    || (sourcesProjection.sources && hasUnviewablePlanData(sourcesProjection.sources))
    || (attachmentProjection.attachment && hasUnviewablePlanData(attachmentProjection.attachment));
  const validCategory = normalizeIntakeCategory(rawCategory);
  let displayProblem = null;
  if (!fieldsAfter || !Array.isArray(rawChanges) || !fieldsAfterProvided || !changesProvided) {
    displayProblem = '服务没有返回完整 fields_after 和 changes；计划内容不完整。';
  } else if (!categoryProvided || validCategory === undefined) {
    displayProblem = '服务没有返回可核对的冻结分类；计划内容不完整。';
  } else if (malformedPlanIdentity || !statusProvided || !approvalProvided || !executionProvided
      || missingTarget || missingBackup || malformedTarget || malformedBackup) {
    displayProblem = '计划身份、状态、批准或执行状态、目标记录路径或备份目录路径缺失或异常；计划摘要不完整。';
  } else if (malformedFieldsAfter || malformedFieldsBefore || malformedChanges || malformedApproval || malformedExecution
      || malformedExecutionRecord || unviewableValues || unviewableExecution) {
    displayProblem = '冻结书目、变更或执行回执包含异常或敏感字段，无法完整且安全显示。';
  } else if (!valuesProjection.complete) {
    displayProblem = valuesProjection.text;
  } else if ((operation === 'update' || operation === 'link-attachment')
      && (!fieldsBefore || !fieldsBeforeProvided || !categoryBeforeProvided
        || categoryBefore === undefined || !recordSha256BeforeProvided || !recordSha256Before)) {
    displayProblem = '已有记录计划缺少完整写前字段、分类或记录 SHA-256；计划内容不完整。';
  } else if (operation === 'update'
      && (!candidateEvidenceSha256Provided || !candidateEvidenceSha256
        || !sourcesProvided || !Array.isArray(sourcesProjection.sources) || !sourcesProjection.complete)) {
    displayProblem = '更新计划缺少候选证据摘要或完整来源投影；计划内容不完整。';
  } else if (operation === 'link-attachment'
      && (!attachmentProvided || !attachmentProjection.complete)) {
    displayProblem = '附件计划缺少完整附件证据、相对包路径或子计划摘要；计划内容不完整。';
  } else if ((operation === 'update' || operation === 'link-attachment')
      && (!changedProvided || changed === null
        || (changed === false && !noOpProvided)
        || (changed === false && !['unchanged', 'already_linked'].includes(noOp)))) {
    displayProblem = '已有记录计划缺少明确 changed/no_op 状态；计划内容不完整。';
  } else if (changed === false && (!noOpProvided || !['unchanged', 'already_linked'].includes(noOp))) {
    displayProblem = '无变更计划缺少可核对的 no_op 原因。';
  } else if (changed === true && noOpProvided && rawNoOp !== null) {
    displayProblem = '变更计划同时声明 no_op，计划状态不一致。';
  }
  const displayComplete = displayProblem === null;
  const executionStatusProvided = Object.prototype.hasOwnProperty.call(raw, 'execution_status');
  const executionStatus = typeof raw.execution_status === 'string'
    ? boundedText(raw.execution_status, 80)
    : null;
  const execution = normalizeIntakeExecution(raw.execution)
    || (executionStatus ? { status: executionStatus } : null);
  return {
    planId: rawId,
    planSha256: rawSha.toLowerCase(),
    operation,
    operationProvided,
    candidateId: isSha256(candidateId) ? candidateId.toLowerCase() : candidateId,
    candidateIdProvided,
    recordId,
    revisionBefore,
    revisionAfter,
    fieldsAfter: safeFieldsAfter,
    fieldsAfterProvided,
    fieldsBefore: safeFieldsBefore,
    fieldsBeforeProvided,
    category: validCategory === undefined ? null : sanitizePlanJson(validCategory),
    categoryBefore: categoryBefore === undefined ? null : sanitizePlanJson(categoryBefore),
    categoryBeforeProvided,
    recordSha256Before,
    recordSha256BeforeProvided,
    candidateEvidenceSha256,
    candidateEvidenceSha256Provided,
    sources: sourcesProjection.sources,
    sourcesProvided,
    sourcesComplete: sourcesProjection.complete,
    attachment: attachmentProjection.attachment,
    attachmentProvided,
    attachmentComplete: attachmentProjection.complete,
    changed,
    changedProvided,
    noOp,
    noOpProvided,
    changes: safeChanges,
    changesProvided,
    displayComplete,
    displayProblem,
    target,
    backup,
    status: typeof raw.status === 'string' ? boundedText(raw.status, 80) : 'unknown',
    statusProvided,
    approval,
    approvalProvided,
    categoryProvided,
    executionProvided,
    executionStatus,
    executionStatusProvided,
    execution,
    duplicate: raw.duplicate === true,
    duplicateProvided: Object.prototype.hasOwnProperty.call(raw, 'duplicate'),
  };
}

function mergeIntakePlanSummary(detail, latest) {
  if (!detail || detail.planSha256 !== latest.planSha256) return null;
  const merged = { ...detail };
  if (latest.statusProvided) merged.status = latest.status;
  if (latest.approvalProvided) merged.approval = latest.approval;
  if (latest.categoryProvided) merged.category = latest.category;
  if (latest.revisionAfter !== null) merged.revisionAfter = latest.revisionAfter;
  if (latest.executionStatusProvided) {
    if (latest.executionStatus === null) {
      merged.execution = null;
    } else {
      merged.execution = {
        ...(detail.execution || {}),
        ...(latest.execution || {}),
        status: latest.executionStatus,
      };
    }
  } else if (latest.execution) {
    merged.execution = { ...(detail.execution || {}), ...latest.execution };
  }
  if (latest.duplicateProvided) merged.duplicate = latest.duplicate;
  return merged;
}

function normalizeIntakePlans(raw, workspaceId, intakeId) {
  assertIntakeResponseIdentity(raw, workspaceId, intakeId);
  if (!Array.isArray(raw.plans)) fail('invalid_response', '导入计划列表响应无效。');
  const plans = [];
  const seen = new Set();
  for (const entry of raw.plans.slice(-200)) {
    try {
      const plan = normalizeIntakePlan(entry, workspaceId, intakeId);
      if (seen.has(plan.planId)) continue;
      seen.add(plan.planId);
      plans.push(plan);
    } catch (error) {
      // A malformed list item is omitted; opening its detail still requires
      // a fresh identity-bound GET and full plan validation.
    }
  }
  return { plans, truncated: raw.truncated === true || raw.plans.length > 200 };
}

function normalizeIntakeRequest(raw, workspaceId, intakeId) {
  assertIntakeResponseIdentity(raw, workspaceId, intakeId);
  if (!['unknown', 'in_progress', 'recorded'].includes(raw.request_status)) {
    fail('invalid_response', '导入请求回执状态无效。');
  }
  const recoveryActions = ['retry_same_request', 'reconcile_plan', 'inspect_plan', 'verify_effect'];
  if (raw.recovery_action != null
      && (typeof raw.recovery_action !== 'string' || !recoveryActions.includes(raw.recovery_action))) {
    fail('invalid_response', '导入请求恢复建议无效。');
  }
  if (raw.plan_status != null && typeof raw.plan_status !== 'string') {
    fail('invalid_response', '导入请求关联计划状态无效。');
  }
  return {
    requestStatus: raw.request_status,
    operation: typeof raw.operation === 'string' ? boundedText(raw.operation, 80) : null,
    planId: typeof raw.plan_id === 'string' ? raw.plan_id : null,
    recoveryAction: typeof raw.recovery_action === 'string' ? raw.recovery_action : null,
    planStatus: typeof raw.plan_status === 'string' ? boundedText(raw.plan_status, 80) : null,
    result: isPlainObject(raw.result)
      ? (['plan.create', 'plan.update', 'plan.link-attachment'].includes(raw.operation)
        ? sanitizePlanJson(raw.result) : sanitizeJson(raw.result))
      : null,
  };
}

function assertIntakeRequestMatches(record, receipt, workspaceId, intakeId) {
  if (receipt.requestStatus === 'unknown') {
    if (receipt.operation !== null || receipt.planId !== null || receipt.result !== null
        || receipt.recoveryAction !== null || receipt.planStatus !== null) {
      fail('invalid_response', 'unknown 请求响应携带了不一致的业务回执。');
    }
    return;
  }

  const expectedOperation = {
    scan: 'scan',
    create: 'plan.create',
    update: 'plan.update',
    'link-attachment': 'plan.link-attachment',
    approve: 'approve',
    apply: 'apply',
    reconcile: 'reconcile',
  }[record.action];
  if (!expectedOperation || receipt.operation !== expectedOperation
      || (record.planId && receipt.planId !== record.planId)) {
    fail('invalid_response', '原键回执的操作或计划 ID 与待核对请求不匹配。');
  }
  if (record.action === 'scan' && receipt.planId !== null) {
    fail('invalid_response', '候选扫描回执意外关联了计划。');
  }
  if (['create', 'update', 'link-attachment'].includes(record.action)
      && receipt.planId !== null && !isSha256(receipt.planId)) {
    fail('invalid_response', '冻结计划回执包含无效计划 ID。');
  }
  if (receipt.requestStatus !== 'recorded') return;

  const result = receipt.result;
  if (!result) fail('invalid_response', '已记录的导入请求没有成功回执内容。');
  assertIntakeResponseIdentity(result, workspaceId, intakeId);
  if (record.action === 'scan') {
    if (receipt.planId !== null || result.plan_id != null) {
      fail('invalid_response', '候选扫描回执关联了不匹配的计划。');
    }
    return;
  }

  const resultPlanId = result.plan_id;
  if (!isSha256(receipt.planId) || receipt.planId !== resultPlanId
      || (record.planId && receipt.planId !== record.planId)) {
    fail('invalid_response', '已记录回执的计划 ID 与原请求不匹配。');
  }
  if (['create', 'update', 'link-attachment'].includes(record.action)) {
    if (result.operation !== record.action || !isSha256(result.plan_sha256)) {
      fail('invalid_response', '冻结计划回执的操作或摘要无效。');
    }
    return;
  }
  if (!isPlainObject(record.body) || !isSha256(record.body.plan_sha256)
      || !isSha256(result.plan_sha256) || !shaEqual(result.plan_sha256, record.body.plan_sha256)) {
    fail('invalid_response', '已记录回执的计划摘要与原请求不匹配。');
  }
}

function retainSuccessfulPublicationTask(tasks, warnings, cachedTasks, check) {
  if (!Array.isArray(tasks) || !check || !check.taskId) return { tasks, warnings };
  const matchesCheck = (task) => task && task.id === check.taskId
    && task.kind === 'publish'
    && task.status === 'succeeded'
    && (task.attemptId || null) === (check.attemptId || null);
  const verified = matchesCheck(check.successfulTask)
    ? check.successfulTask
    : (Array.isArray(cachedTasks) ? cachedTasks.find(matchesCheck) : null);
  if (!verified || tasks.some((task) => task && task.id === check.taskId)) return { tasks, warnings };
  const retainedTasks = tasks.length >= 500 ? tasks.slice(-499) : tasks.slice();
  retainedTasks.push(verified);
  return {
    tasks: retainedTasks,
    warnings: warnings.concat(`任务列表未返回成功发布任务 ${check.taskId}；已保留其本机成功回执。`),
  };
}

function handoffBinding(task) {
  const handoff = task && task.handoff;
  if (!handoff) return { ok: false, reason: '尚未获取交接信息。' };
  if (!handoff.taskId || handoff.taskId !== task.id) {
    return { ok: false, reason: '交接载荷的任务标识与当前任务不一致。' };
  }
  if (!handoff.attemptId || !task.attemptId || handoff.attemptId !== task.attemptId) {
    return { ok: false, reason: '交接载荷的尝试标识与当前任务不一致，请重新获取交接信息。' };
  }
  if (!isSha256(handoff.inputSha256)) {
    return { ok: false, reason: '交接载荷未提供有效的输入摘要。' };
  }
  if (!handoff.artifactPath) {
    return { ok: false, reason: '交接载荷未提供预留产物位置。' };
  }
  return { ok: true, reason: '' };
}

function approvalPlanHash(approval) {
  if (!isPlainObject(approval)) return null;
  for (const key of ['plan_sha256', 'planSha256', 'plan_hash']) {
    if (typeof approval[key] === 'string' && approval[key]) return approval[key];
  }
  return null;
}

// Statuses a completed run request can leave behind. `running` is not
// included: the recorded outcome does not exist yet and the identical
// request must be replayed later.
const RUN_RECORDED_STATUSES = Object.freeze([
  'succeeded',
  'failed',
  'partial',
  'needs_review',
  'waiting_for_acp',
]);

function eventMatchesAttempt(event, types, planSha, attemptId) {
  if (!isPlainObject(event) || !types.includes(event.type)) return false;
  const details = isPlainObject(event.details) ? event.details : {};
  if (!shaEqual(details.plan_sha256, planSha)) return false;
  if (attemptId && typeof details.attempt_id === 'string' && details.attempt_id !== attemptId) return false;
  return true;
}

function approvalRecorded(task, planSha) {
  if (!task || !isPlainObject(task.approval)) return false;
  if (!shaEqual(task.planSha256, planSha)) return false;
  if (!shaEqual(approvalPlanHash(task.approval), planSha)) return false;
  if (Array.isArray(task.events)) {
    return task.events.some((event) => eventMatchesAttempt(event, ['approved'], planSha, task.attemptId));
  }
  return true;
}

function runRecordedForAttempt(task, planSha, attemptId) {
  if (!task) return false;
  if (!shaEqual(task.planSha256, planSha)) return false;
  if (!attemptId || task.attemptId !== attemptId) return false;
  return RUN_RECORDED_STATUSES.includes(task.status);
}

function runRequestOptions(task) {
  return task && task.kind === 'publish'
    ? { timeoutMs: PUBLISH_RUN_TIMEOUT_MS }
    : null;
}

function taskLatestEventAt(task) {
  if (!task || !Array.isArray(task.events)) return null;
  let latest = null;
  let latestTime = -1;
  for (const event of task.events) {
    if (!event || typeof event.at !== 'string') continue;
    const time = Date.parse(event.at);
    if (!Number.isNaN(time) && time >= latestTime) {
      latestTime = time;
      latest = event.at;
    }
  }
  return latest;
}

/* ------------------------------------------------------------------ */
/* Plan presentation helpers                                           */
/* ------------------------------------------------------------------ */

const PLAN_SECTION_DEFS = Object.freeze([
  { label: '摘要', aliases: ['summary', 'description'] },
  { label: '目标', aliases: ['target', 'destination'] },
  { label: '来源版本', aliases: ['source_version', 'snapshot_version', 'sourceVersion', 'target_version', 'source'] },
  { label: '变更前', aliases: ['before', 'before_summary', 'baseline'] },
  { label: '变更后', aliases: ['after', 'after_summary', 'proposed'] },
  { label: '变更内容', aliases: ['changes', 'diff', 'files'] },
  { label: '证据', aliases: ['evidence'] },
  { label: '影响范围', aliases: ['impact', 'scope', 'affected'] },
  { label: '备份', aliases: ['backup', 'backup_summary'] },
  { label: '恢复', aliases: ['restore', 'restore_summary', 'recovery'] },
  { label: '批次', aliases: ['batch', 'batch_id', 'previous_batch', 'active_batch'] },
  { label: '说明', aliases: ['notes'] },
]);

// Rendered in a dedicated conflict table instead of the generic plan dump.
const PLAN_CONFLICT_KEYS = Object.freeze(['conflicts']);

function pickFirstAlias(source, aliases) {
  for (const alias of aliases) {
    if (Object.prototype.hasOwnProperty.call(source, alias) && source[alias] !== null && source[alias] !== undefined) {
      return { key: alias, value: source[alias] };
    }
  }
  return null;
}

function planSections(plan) {
  if (plan === null || plan === undefined) return [];
  if (!isPlainObject(plan)) {
    return [{ label: '计划内容', value: formatTextValue(plan) }];
  }
  const sections = [];
  const used = new Set();
  for (const definition of PLAN_SECTION_DEFS) {
    const found = pickFirstAlias(plan, definition.aliases);
    if (!found) continue;
    used.add(found.key);
    sections.push({ label: definition.label, value: formatTextValue(found.value), rawValue: found.value });
  }
  const rest = Object.create(null);
  for (const key of Object.keys(plan)) {
    if (used.has(key)) continue;
    if (PLAN_CONFLICT_KEYS.includes(key)) continue;
    rest[key] = plan[key];
  }
  if (Object.keys(rest).length > 0) {
    sections.push({ label: '其他计划字段', value: formatJson(rest), rawValue: rest });
  }
  return sections;
}

function firstStringValue(source, keys) {
  for (const key of keys) {
    if (typeof source[key] === 'string' && source[key]) return source[key];
  }
  return '';
}

function extractPlanFiles(plan) {
  if (!isPlainObject(plan)) return [];
  let files = plan.files;
  if (!Array.isArray(files) && Array.isArray(plan.changes)) {
    const candidate = plan.changes.filter((item) => isPlainObject(item) && (item.path || item.name || item.target));
    if (candidate.length > 0) {
      files = candidate;
    }
  }
  if (!Array.isArray(files)) return [];
  return files
    .filter((item) => isPlainObject(item))
    .map((item, index) => ({
      path: firstStringValue(item, ['path', 'name', 'target', 'file']) || `（第 ${index + 1} 项）`,
      action: firstStringValue(item, ['action', 'change', 'kind', 'type', 'status']),
      before: firstStringValue(item, ['before_sha256', 'existing_sha256', 'baseline_sha256', 'old_sha256']),
      after: firstStringValue(item, ['after_sha256', 'new_sha256', 'proposed_sha256', 'sha256']),
      beforePathPresent: hasOwn(item, 'before_path'),
      beforePath: typeof item.before_path === 'string' && item.before_path ? item.before_path : null,
      beforeContent: typeof item.before === 'string' ? item.before : null,
      afterContent: typeof item.after === 'string' ? item.after : null,
      diff: typeof item.diff === 'string' ? item.diff : null,
    }));
}

function parseUnifiedDiff(diff) {
  if (typeof diff !== 'string' || !diff.trim()) return { ok: false, reason: '未提供文本差异。' };
  const lines = diff.split(/\r?\n/);
  let fromPath = null;
  let toPath = null;
  let sawHunk = false;
  let additions = 0;
  let deletions = 0;
  let oldRemaining = 0;
  let newRemaining = 0;
  let inHunk = false;
  const hunkHeader = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?:.*)$/;

  for (const line of lines) {
    const hunk = hunkHeader.exec(line);
    if (hunk) {
      if (inHunk && (oldRemaining !== 0 || newRemaining !== 0)) {
        return { ok: false, reason: '差异 hunk 长度与内容不一致。' };
      }
      sawHunk = true;
      inHunk = true;
      oldRemaining = hunk[2] === undefined ? 1 : Number(hunk[2]);
      newRemaining = hunk[4] === undefined ? 1 : Number(hunk[4]);
      continue;
    }

    if (!inHunk) {
      if (line.startsWith('--- ')) {
        fromPath = line.slice(4).replace(/\t.*$/, '');
        continue;
      }
      if (line.startsWith('+++ ')) {
        toPath = line.slice(4).replace(/\t.*$/, '');
        continue;
      }
      if (!line || line.startsWith('diff --git ') || line.startsWith('index ')
          || line.startsWith('new file mode ') || line.startsWith('deleted file mode ')) continue;
      return { ok: false, reason: '差异包含无法识别的 hunk 前内容。' };
    }

    if (line.startsWith('\\ No newline at end of file')) continue;
    if (line.startsWith(' ')) {
      oldRemaining -= 1;
      newRemaining -= 1;
    } else if (line.startsWith('+')) {
      newRemaining -= 1;
      additions += 1;
    } else if (line.startsWith('-')) {
      oldRemaining -= 1;
      deletions += 1;
    } else {
      return { ok: false, reason: '差异 hunk 中包含无效行。' };
    }
    if (oldRemaining < 0 || newRemaining < 0) {
      return { ok: false, reason: '差异 hunk 实际行数超过声明长度。' };
    }
    if (oldRemaining === 0 && newRemaining === 0) inHunk = false;
  }

  if (!sawHunk) return { ok: false, reason: '差异未包含可核验的 unified diff hunk。' };
  if (inHunk || oldRemaining !== 0 || newRemaining !== 0) {
    return { ok: false, reason: '差异 hunk 不完整。' };
  }
  return { ok: true, additions, deletions, fromPath, toPath };
}

function planDiffConfidence(file) {
  if (file && file.diff === '') {
    const validPath = file.beforePathPresent && typeof file.beforePath === 'string' && !!file.beforePath;
    const beforeDigestMatches = typeof file.beforeContent === 'string'
      && isSha256(file.before)
      && crypto.createHash('sha256').update(file.beforeContent, 'utf8').digest('hex') === file.before.toLowerCase();
    const afterDigestMatches = typeof file.afterContent === 'string'
      && isSha256(file.after)
      && crypto.createHash('sha256').update(file.afterContent, 'utf8').digest('hex') === file.after.toLowerCase();
    if (validPath && beforeDigestMatches && afterDigestMatches && shaEqual(file.before, file.after)) {
      return {
        ok: true,
        unchanged: true,
        reason: '',
        diff: { additions: 0, deletions: 0 },
      };
    }
    return {
      ok: false,
      unchanged: false,
      reason: '服务返回空差异，但前后路径、摘要或内容证据不足，无法确认内容相同。',
      diff: null,
    };
  }

  const parsed = parseUnifiedDiff(file.diff);
  if (!parsed.ok) return { ok: false, reason: parsed.reason, diff: parsed };

  if (file.beforePathPresent && file.beforePath === null) {
    if (parsed.fromPath === '/dev/null' && parsed.toPath === file.path) {
      return { ok: true, reason: '', diff: parsed, isNewFile: true };
    }
    return { ok: false, reason: '新建文件缺少与目标路径匹配的 /dev/null 差异头。', diff: parsed };
  }

  if (file.beforePath) {
    const oldEvidenceMatches = typeof file.beforeContent === 'string'
      && isSha256(file.before)
      && crypto.createHash('sha256').update(file.beforeContent, 'utf8').digest('hex') === file.before.toLowerCase();
    if (!oldEvidenceMatches) {
      return {
        ok: false,
        reason: '旧文件内容或摘要缺失/不匹配；服务可能以空文本生成差异，无法可靠计算行数。',
        diff: parsed,
      };
    }
    return { ok: true, reason: '', diff: parsed, isNewFile: false };
  }

  return { ok: false, reason: '计划未提供可核验的变更前路径。', diff: parsed };
}

function planSourceVersionValue(plan) {
  if (!isPlainObject(plan)) return null;
  for (const key of ['source_version', 'snapshot_version', 'sourceVersion', 'target_version']) {
    if (typeof plan[key] === 'string' && plan[key]) return plan[key];
  }
  if (typeof plan.source === 'string' && plan.source) return plan.source;
  return null;
}

function planSourceVersion(plan, envelope) {
  const value = planSourceVersionValue(plan);
  if (value) return value;
  if (envelope && envelope.snapshot && envelope.snapshot.source) {
    if (envelope.snapshot.source.label) return envelope.snapshot.source.label;
    if (envelope.snapshot.source.sha256) return `来源 SHA-256 ${envelope.snapshot.source.sha256}`;
  }
  return '未提供';
}

function planConflicts(plan) {
  if (!isPlainObject(plan) || !Array.isArray(plan.conflicts)) return [];
  return plan.conflicts
    .filter((item) => isPlainObject(item))
    .map(conflictRecord);
}

function planSummaryText(plan) {
  if (plan === null || plan === undefined) return '计划内容未提供。';
  if (isPlainObject(plan) && plan.kind === 'paper_audit') {
    const paperId = typeof plan.paper_id === 'string' && plan.paper_id
      ? plan.paper_id
      : '未提供';
    const artifactPath = typeof plan.artifact_path === 'string' && plan.artifact_path
      ? plan.artifact_path
      : '未提供';
    const lines = [
      `论文：${paperId}`,
      `预留产物路径：${artifactPath}`,
    ];
    if (!hasOwn(plan, 'executor')) {
      lines.push('结果模式：人工回传');
    } else if (plan.executor === 'synthetic-stdio-v1') {
      lines.push('执行模式：固定 synthetic-stdio-v1');
    } else {
      lines.push('执行模式：未识别');
    }
    return lines.join('\n');
  }
  if (isPlainObject(plan) && plan.kind === 'rla_workbench_publish_plan') {
    const recovery = isPlainObject(plan.recovery) ? plan.recovery : {};
    const targetDir = typeof recovery.target_dir === 'string' && recovery.target_dir
      ? recovery.target_dir
      : '未提供';
    const lines = [
      `目标目录：${targetDir}`,
      `批次：${typeof plan.batch_id === 'string' && plan.batch_id ? plan.batch_id : '未提供'}`,
      `文件数：${Array.isArray(plan.changes) ? `${plan.changes.length} 项` : '未提供'}`,
      `冲突：${Array.isArray(plan.conflicts) ? `${plan.conflicts.length} 项` : '未提供'}`,
    ];
    return lines.join('\n');
  }
  const sections = planSections(plan);
  const summaryValue = (section) => truncateText(
    section.value.replace(/\s+/g, ' ').trim(),
    240,
  );
  const target = sections.find((section) => section.label === '目标')
    || sections.find((section) => section.label === '摘要')
    || (!isPlainObject(plan) ? sections[0] : null);
  const batch = sections.find((section) => section.label === '批次');
  const lines = [];
  if (target) lines.push(`目标：${summaryValue(target)}`);
  else lines.push('目标：未提供');
  if (batch) lines.push(`批次：${summaryValue(batch)}`);

  const declaredFiles = isPlainObject(plan)
    ? (Array.isArray(plan.files) ? plan.files : Array.isArray(plan.changes) ? plan.changes : null)
    : null;
  if (declaredFiles) {
    const recognizedCount = extractPlanFiles(plan).length;
    lines.push(`文件数：${declaredFiles.length} 项`);
    if (recognizedCount !== declaredFiles.length) {
      lines.push(`可识别路径：${recognizedCount} 项`);
    }
  } else {
    lines.push('文件数：未提供');
  }
  if (isPlainObject(plan) && Array.isArray(plan.conflicts)) {
    lines.push(`冲突：${plan.conflicts.length} 项`);
  } else {
    lines.push('冲突：未提供');
  }
  return lines.join('\n');
}

/* ------------------------------------------------------------------ */
/* Labels and action controls                                          */
/* ------------------------------------------------------------------ */

const TASK_STATUS_LABELS = Object.freeze({
  queued: '排队中',
  awaiting_approval: '等待批准',
  approved: '已批准（未执行）',
  running: '执行中',
  waiting_for_acp: '等待人工/ACP',
  needs_review: '待人工核验',
  succeeded: '已成功',
  partial: '部分完成',
  failed: '失败',
  cancel_requested: '已请求取消',
  cancelled: '已取消',
});

const KIND_LABELS = Object.freeze({
  publish: '生成发布',
  paper_audit: '论文审计',
});

const ROLE_LABELS = Object.freeze({
  original: '原文',
  translation: '译文',
  supplement: '补充材料',
});

const ATTACHMENT_STATUS_LABELS = Object.freeze({
  available: '可用',
  missing: '缺失',
  not_expected: '未预设（无需提供）',
  unavailable: '不可用',
});

const READING_LABELS = Object.freeze({
  read: '已读',
  deep_read: '精读',
});

const SOURCE_STATUS_LABELS = Object.freeze({
  fresh: '新鲜',
  stale: '已过期',
  unavailable: '不可用',
  unknown: '未知',
});

function statusLabel(map, value, fallback = '未知') {
  if (!value) return fallback;
  return map[value] || `未知状态（${boundedText(value, 60)}）`;
}

function taskStatusTone(status) {
  if (status === 'succeeded') return 'success';
  if (status === 'failed') return 'error';
  if (status === 'cancelled') return 'neutral';
  if (status === 'partial' || status === 'needs_review' || status === 'awaiting_approval') return 'warning';
  if (status === 'approved' || status === 'running' || status === 'waiting_for_acp' || status === 'queued' || status === 'cancel_requested') {
    return 'info';
  }
  return 'neutral';
}

function attachmentTone(status) {
  if (status === 'available') return 'success';
  if (status === 'missing') return 'warning';
  if (status === 'unavailable') return 'warning';
  if (status === 'not_expected') return 'neutral';
  return 'neutral';
}

function noteTone(note) {
  if (!note) return 'neutral';
  return attachmentTone(note.status);
}

function readingTone(status) {
  if (status === 'deep_read' || status === 'read') return 'success';
  return status ? 'neutral' : 'warning';
}

function sourceTone(status) {
  if (status === 'fresh') return 'success';
  if (status === 'stale') return 'warning';
  if (status === 'unavailable') return 'error';
  return 'neutral';
}

function computeTaskControls(task, context) {
  const online = !!context.online;
  const busy = !!context.busy;
  const screenFresh = !!context.screenFresh;
  const preview = context.preview || null;

  const disabledReason = !online
    ? '连接已断开，请先重试连接。'
    : busy
      ? '正在处理上一个请求。'
      : '';
  const base = online && !busy;
  const status = task && typeof task.status === 'string' ? task.status : null;
  const planSha = task && isSha256(task.planSha256) ? task.planSha256 : null;
  const previewMatches = !!(preview && planSha && shaEqual(preview.planSha, planSha));
  const conflicts = planConflicts(task && task.plan);
  const conflictReason = conflicts.length > 0
    ? `冻结计划记录了 ${conflicts.length} 项冲突，服务不会执行；请先处理冲突并重新预览。`
    : '';
  const screenFreshReason = screenFresh ? '' : '来源不是最新状态，请先刷新来源。';

  const notFound = task ? '' : '任务不存在。';
  const statusReason = () => `任务状态为“${taskStatusLabel(status)}”，当前不可执行该操作。`;

  const previewControl = {
    enabled: base && !!task && PREVIEW_TASK_STATUSES.includes(status),
    reason: disabledReason
      || notFound
      || (PREVIEW_TASK_STATUSES.includes(status) ? '' : statusReason()),
  };

  let approveReason = disabledReason || notFound || screenFreshReason;
  if (!approveReason && status !== 'awaiting_approval') approveReason = statusReason();
  if (!approveReason && !planSha) approveReason = '任务未提供有效的计划摘要，不能批准。';
  if (!approveReason && !previewMatches) approveReason = '请先在当前连接中预览并核对计划摘要。';
  if (!approveReason && conflictReason) approveReason = conflictReason;
  const approve = { enabled: !approveReason, reason: approveReason };

  let runReason = disabledReason || notFound || screenFreshReason;
  if (!runReason && status !== 'approved') runReason = statusReason();
  if (!runReason && !planSha) runReason = '任务未提供有效的计划摘要，不能执行。';
  if (!runReason && !previewMatches) runReason = '请先在当前连接中预览并核对计划摘要。';
  if (!runReason && conflictReason) runReason = conflictReason;
  const run = { enabled: !runReason, reason: runReason };

  const retry = {
    enabled: base && !!task && RETRYABLE_TASK_STATUSES.includes(status),
    reason: disabledReason || notFound || (RETRYABLE_TASK_STATUSES.includes(status) ? '' : statusReason()),
  };

  const cancel = {
    enabled: base && !!task && CANCELABLE_TASK_STATUSES.includes(status),
    reason: disabledReason || notFound || (CANCELABLE_TASK_STATUSES.includes(status) ? '' : statusReason()),
  };

  const handoff = {
    enabled: base && !!task && HANDOFF_TASK_STATUSES.includes(status),
    reason: disabledReason || notFound || (HANDOFF_TASK_STATUSES.includes(status) ? '' : statusReason()),
  };

  const binding = handoffBinding(task);
  let resultReason = disabledReason || notFound;
  if (!resultReason && !binding.ok) resultReason = binding.reason;
  if (!resultReason && !HANDOFF_TASK_STATUSES.includes(status)) resultReason = statusReason();
  const result = { enabled: !resultReason, reason: resultReason };

  return { preview: previewControl, approve, run, retry, cancel, handoff, result };
}

function computeCreateControls(context, paperId) {
  const disabledReason = !context.online
    ? '连接已断开，请先重试连接。'
    : context.busy
      ? '正在处理上一个请求。'
      : '';
  const base = context.online && !context.busy;
  // An existing active batch is the normal baseline for the next publish
  // plan. Only a missing source snapshot prevents freezing a plan at all.
  const sourceReason = context.hasSnapshot ? '' : '来源不可用，暂无可用快照；请先刷新来源。';
  return {
    publish: {
      enabled: base && !!context.hasSnapshot,
      reason: disabledReason || sourceReason,
    },
    paperAudit: {
      enabled: base && !!paperId,
      reason: disabledReason || (!paperId ? '论文缺少有效标识。' : ''),
    },
  };
}

function computeReadingControls(paperId, currentStatus, context) {
  const disabledReason = !context.online
    ? '连接已断开，请先重试连接。'
    : context.busy
      ? '正在处理上一个请求。'
      : '';
  const base = context.online && !context.busy && !!paperId;
  const readEnabled = base && currentStatus !== 'read' && currentStatus !== 'deep_read';
  const deepEnabled = base && currentStatus !== 'deep_read';
  return {
    read: {
      enabled: readEnabled,
      reason: disabledReason || (!paperId ? '论文缺少有效标识。' : readEnabled ? '' : '已记录为已读或精读。'),
    },
    deepRead: {
      enabled: deepEnabled,
      reason: disabledReason || (!paperId ? '论文缺少有效标识。' : deepEnabled ? '' : '已记录为精读。'),
    },
  };
}

function taskStatusLabel(status) {
  return statusLabel(TASK_STATUS_LABELS, status);
}

function kindLabel(kind) {
  return statusLabel(KIND_LABELS, kind);
}

function roleLabel(role) {
  return statusLabel(ROLE_LABELS, role);
}

function attachmentStatusLabel(status) {
  return statusLabel(ATTACHMENT_STATUS_LABELS, status);
}

function readingLabel(status) {
  return status ? statusLabel(READING_LABELS, status, '未确认') : '未确认';
}

function sourceStatusLabel(status) {
  return statusLabel(SOURCE_STATUS_LABELS, status);
}

/* ------------------------------------------------------------------ */
/* DOM helpers                                                         */
/* ------------------------------------------------------------------ */

function createBadge(parent, text, tone, title) {
  const badge = parent.createEl('span', {
    cls: `rla-wb-badge rla-wb-status-pill${tone ? ` is-${tone}` : ''}`,
  });
  badge.setText(text);
  if (title) badge.title = title;
  return badge;
}

function createHashChip(parent, value, onCopy) {
  if (!isSha256(value)) {
    return parent.createSpan({ cls: 'rla-wb-hash-value', text: value || '未提供' });
  }
  const chip = parent.createEl('button', { cls: 'rla-wb-hash-chip' });
  chip.type = 'button';
  const label = `${value.slice(0, 8)}…${value.slice(-4)}`;
  chip.setText(label);
  chip.title = value;
  chip.setAttribute('aria-label', `复制 SHA-256 ${label}`);
  chip.setAttribute('data-full', value);
  chip.disabled = typeof onCopy !== 'function';
  if (onCopy) {
    const feedback = parent.createSpan({ cls: 'rla-wb-copy-feedback', attr: { 'aria-live': 'polite' } });
    const announce = (success) => {
      feedback.className = `rla-wb-copy-feedback ${success ? 'is-success' : 'is-error'}`;
      feedback.setText(success ? '已复制' : '复制失败');
    };
    chip.addEventListener('click', () => {
      try {
        const result = onCopy(value);
        if (result && typeof result.catch === 'function') {
          result.then(() => announce(true)).catch((error) => {
            announce(false);
            console.error('RLA Workbench hash copy failed.', error && error.code ? error.code : 'unexpected');
          });
        } else {
          announce(true);
        }
      } catch (error) {
        announce(false);
        console.error('RLA Workbench hash copy failed.', error && error.code ? error.code : 'unexpected');
      }
    });
  }
  return chip;
}

function setCellLabel(cell, label) {
  cell.dataset.label = label;
  return cell;
}

function createButton(parent, text, onClick, options = {}) {
  const classes = ['rla-wb-button', options.cls || ''];
  if (options.intent) classes.push('rla-wb-intent-action');
  if (options.critical) classes.push('rla-wb-critical');
  const button = parent.createEl('button', {
    cls: classes.filter(Boolean).join(' '),
  });
  button.type = 'button';
  button.setText(text);
  button.disabled = !!options.disabled;
  if (options.title) {
    button.title = options.title;
    button.setAttribute('aria-label', options.title);
  }
  if (isPlainObject(options.attr)) {
    for (const [name, value] of Object.entries(options.attr)) {
      if (typeof name === 'string' && value != null) button.setAttribute(name, String(value));
    }
  }
  if (options.icon) createIcon(button, options.icon);
  if (onClick) {
    button.addEventListener('click', () => {
      if (button.disabled) return;
      try {
        const result = onClick();
        if (result && typeof result.catch === 'function') {
          result.catch((error) => {
            console.error('RLA Workbench action failed.', error && error.code ? error.code : 'unexpected');
          });
        }
      } catch (error) {
        console.error('RLA Workbench action failed.', error && error.code ? error.code : 'unexpected');
      }
    });
  }
  return button;
}

function createKvRow(parent, label, value, options = {}) {
  const row = parent.createDiv({ cls: 'rla-wb-kv-row' });
  row.createDiv({ cls: 'rla-wb-kv-label', text: label });
  if (options.pre) {
    const pre = row.createEl('pre', { cls: 'rla-wb-pre rla-wb-kv-value' });
    pre.setText(value == null || value === '' ? '未提供' : String(value));
    return pre;
  }
  const valueEl = row.createDiv({
    cls: `rla-wb-kv-value${options.code ? ' rla-wb-code' : ''}`,
  });
  valueEl.setText(value == null || value === '' ? '未提供' : String(value));
  return valueEl;
}

function createHashKvRow(parent, label, value, onCopy) {
  const row = parent.createDiv({ cls: 'rla-wb-kv-row' });
  row.createDiv({ cls: 'rla-wb-kv-label', text: label });
  createHashChip(row.createDiv({ cls: 'rla-wb-kv-value' }), value, onCopy);
  return row;
}

function renderConflictDiff(parent, diff, options = {}) {
  const excerpt = diffExcerpt(diff);
  const pre = parent.createEl('pre', { cls: 'rla-wb-pre rla-wb-conflict-diff' });
  pre.setText(excerpt.text || '服务未提供文本差异。');
  if (excerpt.truncated) {
    renderReturnedDiffDetails(
      parent,
      '查看全部服务返回文本（服务端上限 262,144 字符）',
      diff,
      'rla-wb-details',
      {
        reviewAttribute: options.reviewAttribute
          || (options.reviewIndex === undefined ? null : 'data-review-plan-conflict-index'),
        reviewIndex: options.reviewIndex,
        open: !!options.open,
      },
    );
  }
  return excerpt;
}

function renderReturnedDiffDetails(parent, summaryText, diff, cls = 'rla-wb-details rla-wb-full-diff', options = {}) {
  const details = parent.createEl('details', { cls });
  if (options.reviewAttribute && Number.isInteger(options.reviewIndex)) {
    details.setAttribute(options.reviewAttribute, String(options.reviewIndex));
  }
  details.createEl('summary', { text: summaryText });
  let rendered = false;
  const renderContents = () => {
    if (rendered) return;
    rendered = true;
    details.createEl('pre', { cls: 'rla-wb-pre', text: diff });
  };
  details.addEventListener('toggle', () => {
    if (details.open) renderContents();
  });
  if (options.open) {
    details.open = true;
    renderContents();
  }
  return details;
}

function renderLazyDiffDetails(parent, summaryText, diff, fullSummaryText, options = {}) {
  const details = parent.createEl('details', { cls: 'rla-wb-details rla-wb-file-diff-details' });
  if (Number.isInteger(options.reviewIndex)) {
    details.setAttribute('data-review-file-diff-index', String(options.reviewIndex));
  }
  details.createEl('summary', { text: summaryText });
  let rendered = false;
  const renderContents = () => {
    if (rendered) return;
    rendered = true;
    const excerpt = diffExcerpt(diff);
    renderUnifiedDiffLines(details, excerpt.text);
    if (excerpt.truncated) {
      renderReturnedDiffDetails(
        details,
        fullSummaryText,
        diff,
        'rla-wb-details rla-wb-full-diff',
        {
          reviewAttribute: 'data-review-full-file-diff-index',
          reviewIndex: options.reviewIndex,
          open: !!options.fullOpen,
        },
      );
    }
  };
  details.addEventListener('toggle', () => {
    if (details.open) renderContents();
  });
  if (options.open) {
    details.open = true;
    renderContents();
  }
  return details;
}

function visitElements(root, visitor) {
  if (!root) return;
  const pending = [root];
  while (pending.length > 0) {
    const current = pending.pop();
    visitor(current);
    const children = current && current.children;
    if (!children) continue;
    for (let index = children.length - 1; index >= 0; index -= 1) {
      pending.push(children[index]);
    }
  }
}

function findElementsByClass(root, className) {
  const found = [];
  visitElements(root, (element) => {
    if (element.classList && element.classList.contains(className)) found.push(element);
  });
  return found;
}

function markHashReviewControl(root, attribute, key) {
  const button = findElementsByClass(root, 'rla-wb-hash-chip')[0];
  if (button) button.setAttribute(attribute, key);
}

function renderPagedItems(parent, items, renderItem, options = {}) {
  const pageSize = Number.isInteger(options.pageSize) && options.pageSize > 0
    ? options.pageSize
    : PLAN_FILES_PAGE_SIZE;
  const requestedCount = Number.isInteger(options.initialCount) && options.initialCount > 0
    ? options.initialCount
    : pageSize;
  let displayed = 0;
  const appendThrough = (limit) => {
    const end = Math.min(Math.max(limit, displayed), items.length);
    while (displayed < end) {
      renderItem(items[displayed], displayed);
      displayed += 1;
    }
    if (typeof options.onDisplayed === 'function') options.onDisplayed(displayed);
  };
  appendThrough(requestedCount);

  let moreButton = null;
  if (displayed < items.length) {
    const pagination = (options.paginationParent || parent).createDiv({
      cls: `rla-wb-pagination${options.paginationClass ? ` ${options.paginationClass}` : ''}`,
    });
    const updateButton = () => {
      if (displayed >= items.length) {
        moreButton.disabled = true;
        moreButton.setText(`已显示全部 ${items.length} 项`);
        return;
      }
      const nextCount = Math.min(pageSize, items.length - displayed);
      moreButton.setText(`显示接下来的 ${nextCount} 项（${displayed} / ${items.length}）`);
    };
    moreButton = createButton(pagination, '', () => {
      appendThrough(displayed + pageSize);
      updateButton();
    }, {
      cls: `rla-wb-secondary${options.buttonClass ? ` ${options.buttonClass}` : ''}`,
    });
    if (options.reviewFocusKey) {
      moreButton.setAttribute('data-review-plan-control', options.reviewFocusKey);
    }
    updateButton();
  }
  return { get displayed() { return displayed; }, moreButton };
}

function renderUnifiedDiffLines(parent, text) {
  const lines = parent.createDiv({ cls: 'rla-wb-diff-lines' });
  let inHunk = false;
  let oldRemaining = 0;
  let newRemaining = 0;
  const hunkHeader = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?:.*)$/;
  for (const line of String(text || '').split(/\r?\n/)) {
    if (!line) continue;
    const hunk = hunkHeader.exec(line);
    if (hunk) {
      inHunk = true;
      oldRemaining = hunk[2] === undefined ? 1 : Number(hunk[2]);
      newRemaining = hunk[4] === undefined ? 1 : Number(hunk[4]);
      lines.createDiv({ cls: 'rla-wb-diff-line is-hunk', text: line });
      if (oldRemaining === 0 && newRemaining === 0) inHunk = false;
      continue;
    }

    let tone = 'is-context';
    if (inHunk) {
      if (line.startsWith('\\ No newline at end of file')) {
        tone = 'is-header';
      } else if (line.startsWith('+')) {
        tone = 'is-added';
        newRemaining -= 1;
      } else if (line.startsWith('-')) {
        tone = 'is-removed';
        oldRemaining -= 1;
      } else if (line.startsWith(' ')) {
        oldRemaining -= 1;
        newRemaining -= 1;
      } else {
        tone = 'is-header';
      }
      if (oldRemaining <= 0 && newRemaining <= 0) inHunk = false;
    } else if (line.startsWith('+++ ') || line.startsWith('--- ')) {
      tone = 'is-header';
    }
    lines.createDiv({ cls: `rla-wb-diff-line ${tone}`, text: line });
  }
  return lines;
}

function renderConflictRecord(parent, conflict, onCopy, options = {}) {
  if (!conflict || conflict.structured === false) {
    parent.setText(conflict && conflict.text ? boundedText(conflict.text, 2000) : '未提供冲突详情。');
    return;
  }
  const title = parent.createDiv({ cls: 'rla-wb-conflict-title' });
  title.setText(`${conflict.area} · ${conflict.path || '路径未提供'} · ${conflict.kind}`);
  createHashKvRow(parent, '期望 SHA-256', conflict.expected || null, onCopy);
  createHashKvRow(parent, '实际 SHA-256', conflict.observed || null, onCopy);
  if (conflict.diff) renderConflictDiff(parent, conflict.diff, {
    reviewAttribute: options.reviewAttribute,
    reviewIndex: options.reviewIndex,
    open: !!options.open,
  });
  else parent.createDiv({ cls: 'rla-wb-muted', text: '服务未提供文本差异。' });
}

function createSection(parent, title, options = {}) {
  const section = parent.createEl('section', {
    cls: `rla-wb-card rla-wb-section${options.cls ? ` ${options.cls}` : ''}`,
  });
  const header = section.createDiv({ cls: 'rla-wb-card-header' });
  const titleEl = header.createEl('h3', { cls: 'rla-wb-card-title' });
  titleEl.setText(title);
  let actionEl = null;
  if (options.action) {
    actionEl = header.createDiv({ cls: 'rla-wb-card-action rla-wb-intent-region' });
  }
  const body = section.createDiv({ cls: 'rla-wb-card-body' });
  return { section, header, body, actionEl };
}

function createIntentRegion(parent, classes = '') {
  return parent.createDiv({
    cls: `rla-wb-intent-region${classes ? ` ${classes}` : ''}`,
  });
}

function createTable(parent, headers) {
  const wrap = parent.createDiv({ cls: 'rla-wb-table-wrap' });
  const table = wrap.createEl('table', { cls: 'rla-wb-table' });
  const head = table.createEl('thead');
  const headRow = head.createEl('tr');
  for (const header of headers) {
    const th = headRow.createEl('th');
    th.setText(header);
  }
  const tbody = table.createEl('tbody');
  return { wrap, table, tbody };
}

function createStat(parent, label, value, hint, tone, options = {}) {
  const card = parent.createDiv({ cls: `rla-wb-stat${tone ? ` is-${tone}` : ''}` });
  card.createDiv({ cls: 'rla-wb-stat-label', text: label });
  const valueEl = card.createDiv({ cls: 'rla-wb-stat-value' });
  valueEl.setText(String(value));
  if (hint) {
    card.createDiv({
      cls: `rla-wb-stat-hint${options.hintTone ? ` is-${options.hintTone}` : ''}`,
      text: hint,
    });
  }
  if (options.progress && Number.isFinite(options.progress.max) && options.progress.max > 0) {
    const current = Math.max(0, Math.min(options.progress.current, options.progress.max));
    const progress = card.createDiv({ cls: 'rla-wb-stat-progress' });
    progress.setAttribute('role', 'progressbar');
    progress.setAttribute('aria-valuemin', '0');
    progress.setAttribute('aria-valuemax', String(options.progress.max));
    progress.setAttribute('aria-valuenow', String(current));
    progress.createDiv({ cls: 'rla-wb-stat-progress-value' }).style.width = `${(current / options.progress.max) * 100}%`;
  }
}

function renderEmpty(parent, text) {
  const empty = parent.createDiv({ cls: 'rla-wb-empty' });
  const svg = empty.createSvg('svg', {
    attr: {
      width: '64',
      height: '48',
      viewBox: '0 0 64 48',
      fill: 'none',
      'aria-hidden': 'true',
      focusable: 'false',
    },
  });
  svg.createSvg('path', {
    attr: {
      d: 'M8 13.5A5.5 5.5 0 0 1 13.5 8h12l5 5h20A5.5 5.5 0 0 1 56 18.5v17a5.5 5.5 0 0 1-5.5 5.5h-37A5.5 5.5 0 0 1 8 35.5v-22Z',
      stroke: 'currentColor',
      'stroke-width': '1.5',
      'stroke-linejoin': 'round',
    },
  });
  svg.createSvg('path', {
    attr: {
      d: 'M17 25h30M22 31h20',
      stroke: 'currentColor',
      'stroke-width': '1.5',
      'stroke-linecap': 'round',
    },
  });
  empty.createDiv({ cls: 'rla-wb-empty-text', text });
}

function renderWarnings(parent, title, warnings) {
  const list = (warnings || []).filter((item) => typeof item === 'string' && item);
  if (list.length === 0) return;
  const details = parent.createEl('details', { cls: 'rla-wb-warnings' });
  const summary = details.createEl('summary');
  summary.setText(`${title}（${list.length}）`);
  const ul = details.createEl('ul');
  for (const warning of list.slice(0, 100)) {
    const li = ul.createEl('li');
    li.setText(boundedText(warning, 1000));
  }
}

function renderJsonDetails(parent, summaryText, value, options = {}) {
  const details = parent.createEl('details', { cls: 'rla-wb-details' });
  if (typeof options.reviewKey === 'string' && options.reviewKey) {
    details.setAttribute('data-review-plan-detail', options.reviewKey);
    details.open = !!options.open;
  }
  const summary = details.createEl('summary');
  summary.setText(summaryText);
  const pre = details.createEl('pre', { cls: 'rla-wb-pre' });
  pre.setText(formatJson(value));
}

function renderPlanJsonDetails(parent, value, options = {}) {
  const result = formatPlanJson(value);
  const details = parent.createEl('details', { cls: 'rla-wb-details rla-wb-plan-raw-data' });
  details.setAttribute('data-complete', String(result.complete));
  details.setAttribute('data-bytes', String(result.bytes));
  details.setAttribute('data-review-plan-raw', 'true');
  details.open = !!options.open;
  details.createEl('summary', {
    text: result.complete
      ? `${options.summaryText || '查看原始计划数据'}（按字段名隐藏敏感值，正文按服务返回显示）`
      : `${options.summaryText || '计划数据'}未完整显示`,
  });
  details.createEl('pre', { cls: 'rla-wb-pre', text: result.text });
  return details;
}

function renderControlReasons(parent, controls, keys) {
  const reasons = [];
  for (const key of keys) {
    const control = controls[key];
    if (!control || control.enabled || !control.reason) continue;
    if (!reasons.includes(control.reason)) reasons.push(control.reason);
  }
  if (reasons.length === 0) return;
  const box = parent.createDiv({ cls: 'rla-wb-control-reasons' });
  for (const reason of reasons) {
    box.createDiv({ cls: 'rla-wb-control-reason', text: reason });
  }
}

function summarizeNotes(papers) {
  const stats = {
    available: 0,
    missing: 0,
    unavailable: 0,
    not_expected: 0,
    unknown: 0,
    unprovided: 0,
  };
  for (const paper of papers) {
    if (!paper.note) {
      stats.unprovided += 1;
      continue;
    }
    const status = paper.note.status;
    if (Object.prototype.hasOwnProperty.call(stats, status)) stats[status] += 1;
    else stats.unknown += 1;
  }
  return stats;
}

function summarizeAttachments(papers) {
  const stats = {
    available: 0,
    missing: 0,
    unavailable: 0,
    not_expected: 0,
    unknown: 0,
    unprovidedPapers: 0,
    noRecordPapers: 0,
    papersWithAvailable: 0,
  };
  for (const paper of papers) {
    if (paper.attachments === null) {
      stats.unprovidedPapers += 1;
      continue;
    }
    if (paper.attachments.length === 0) {
      stats.noRecordPapers += 1;
      continue;
    }
    let hasAvailable = false;
    for (const attachment of paper.attachments) {
      const status = attachment.status;
      if (Object.prototype.hasOwnProperty.call(stats, status)) stats[status] += 1;
      else stats.unknown += 1;
      if (status === 'available') hasAvailable = true;
    }
    if (hasAvailable) stats.papersWithAvailable += 1;
  }
  return stats;
}

function summarizeReading(reading, papers) {
  let read = 0;
  let deepRead = 0;
  for (const paper of papers) {
    const status = reading ? reading[paper.id] : null;
    if (status === 'read') read += 1;
    else if (status === 'deep_read') deepRead += 1;
  }
  return {
    read,
    deepRead,
    confirmed: read + deepRead,
    unconfirmed: Math.max(0, papers.length - read - deepRead),
  };
}

function countTasks(tasks) {
  const counts = {
    total: tasks.length,
    awaitingApproval: 0,
    running: 0,
    needsReview: 0,
    failed: 0,
    partial: 0,
    succeeded: 0,
    cancelled: 0,
    unknown: 0,
  };
  for (const task of tasks) {
    switch (task.status) {
      case 'awaiting_approval':
        counts.awaitingApproval += 1;
        break;
      case 'approved':
      case 'running':
      case 'waiting_for_acp':
        counts.running += 1;
        break;
      case 'needs_review':
        counts.needsReview += 1;
        break;
      case 'failed':
        counts.failed += 1;
        break;
      case 'partial':
        counts.partial += 1;
        break;
      case 'succeeded':
        counts.succeeded += 1;
        break;
      case 'cancelled':
      case 'cancel_requested':
        counts.cancelled += 1;
        break;
      default:
        counts.unknown += 1;
    }
  }
  return counts;
}

function noteStatusSummary(note) {
  if (!note) return { text: '未提供', tone: 'neutral' };
  if (note.status === 'available' && !note.path) {
    return { text: '可用但无路径', tone: 'warning' };
  }
  if (!note.status) return { text: '未知', tone: 'neutral' };
  return { text: attachmentStatusLabel(note.status), tone: noteTone(note) };
}

function attachmentStatusSummary(attachments) {
  if (attachments === null) return { text: '未提供', tone: 'neutral' };
  if (attachments.length === 0) return { text: '无', tone: 'neutral' };
  const counts = { available: 0, missing: 0, unavailable: 0, not_expected: 0, unknown: 0 };
  for (const attachment of attachments) {
    if (Object.prototype.hasOwnProperty.call(counts, attachment.status)) counts[attachment.status] += 1;
    else counts.unknown += 1;
  }
  const parts = [];
  if (counts.available) parts.push(`${counts.available} 可用`);
  if (counts.missing) parts.push(`${counts.missing} 缺失`);
  if (counts.unavailable) parts.push(`${counts.unavailable} 不可用`);
  if (counts.not_expected) parts.push(`${counts.not_expected} 未预设`);
  if (counts.unknown) parts.push(`${counts.unknown} 未知`);
  const tone = counts.missing > 0
    ? 'error'
    : counts.unavailable > 0 || counts.unknown > 0
      ? 'warning'
      : counts.available > 0
        ? 'success'
        : 'neutral';
  return { text: parts.join(' · ') || '无', tone };
}

function hasOwn(object, key) {
  return !!object && Object.prototype.hasOwnProperty.call(object, key);
}

/* ------------------------------------------------------------------ */
/* Confirmation modal                                                  */
/* ------------------------------------------------------------------ */

class RlaConfirmModal extends Modal {
  constructor(app, options) {
    super(app);
    this.options = options || {};
    this.busy = false;
    this.confirmLabel = this.options.confirmText || '确认';
    this.cancelButton = null;
    this.confirmButton = null;
    this.errorEl = null;
  }

  onOpen() {
    this.titleEl.setText(this.options.title || '确认操作');
    if (this.modalEl && this.modalEl.classList) {
      this.modalEl.classList.add('rla-wb-modal-shell');
    }
    this.contentEl.classList.add('rla-wb-modal');

    const message = this.contentEl.createEl('p', { cls: 'rla-wb-modal-message' });
    message.setText(this.options.message || '请确认是否继续。');

    if (this.options.details) {
      const details = this.contentEl.createEl('pre', { cls: 'rla-wb-pre rla-wb-modal-details' });
      details.setText(this.options.details);
    }

    this.errorEl = this.contentEl.createDiv({ cls: 'rla-wb-modal-error' });

    const actions = this.contentEl.createDiv({ cls: 'rla-wb-button-row rla-wb-modal-actions' });
    this.cancelButton = createButton(actions, '取消', () => this.close(), {
      cls: 'rla-wb-secondary',
      disabled: this.busy,
    });
    this.confirmButton = createButton(actions, this.confirmLabel, () => this.handleConfirm(), {
      cls: this.options.confirmTone === 'danger' ? 'rla-wb-danger' : 'rla-wb-primary',
      disabled: this.busy,
    });
  }

  async handleConfirm() {
    if (this.busy) return;
    this.busy = true;
    this.errorEl.setText('');
    this.confirmButton.disabled = true;
    this.confirmButton.setText('处理中…');
    if (this.cancelButton) this.cancelButton.disabled = true;
    try {
      await this.options.onConfirm();
      this.close();
    } catch (error) {
      this.busy = false;
      this.confirmButton.disabled = false;
      this.confirmButton.setText(this.confirmLabel);
      if (this.cancelButton) this.cancelButton.disabled = false;
      this.errorEl.setText(errorText(error));
    }
  }

  onClose() {
    this.contentEl.empty();
    const notifyClosed = this.options && this.options.onClosed;
    if (typeof notifyClosed !== 'function') return;
    try {
      notifyClosed();
    } catch (error) {
      // Focus restoration must never prevent the modal from closing.
    }
    // The host restores its own focus target as part of closing; re-assert
    // on the next task so focus lands back in the owning workbench view.
    if (typeof window !== 'undefined' && typeof window.setTimeout === 'function') {
      window.setTimeout(() => {
        try {
          notifyClosed();
        } catch (error) {
          // The view may have been closed in the meantime.
        }
      }, 0);
    }
  }
}

/* ------------------------------------------------------------------ */
/* Workbench view                                                      */
/* ------------------------------------------------------------------ */

class RlaWorkbenchView extends ItemView {
  constructor(leaf, plugin) {
    super(leaf);
    this.plugin = plugin;
    this.routes = [{ name: 'dashboard' }];
    this.search = '';
    this.notice = null;
    this.draftPort = String(DEFAULT_PORT);
    this.draftToken = '';
    this.resultDrafts = new Map();
    this.intakeDraft = emptyIntakeDraft();
    this.intakeDraftScope = null;
    this.openIntakePlanIds = new Set();
    this.intakeFocus = null;
    this.pendingRender = false;
    this.focusOutHandler = null;
    this.closed = false;
    this.mainEl = null;
    this.renderedRouteKey = null;
    this.reviewProgress = null;
    this.renderedReviewIdentity = null;
    this.paperProgress = null;
    this.renderedPaperIdentity = null;
    this.snapshotConflictProgress = null;
    this.renderedSnapshotConflictIdentity = null;
    this.menuState = initialMenuState();
    this.menuTimer = null;
    this.menuExitTimer = null;
    this.menuListeners = [];
    this.menuParentButtons = new Map();
    this.menuPanels = new Map();
    this.menuTrigger = null;
    this.menuLayer = null;
    this.menuSides = Object.create(null);
    this.menuStackParent = null;
    this.menuResizeObserver = null;
    this.intentListeners = [];
    this.intentTimers = new Set();
    this.intentPointerRegions = new Set();
    this.intentFocusedRegions = new Set();
    this.intentScrollRegions = new Set();
    this.intentRegionTimers = new Map();
    this.intentScrollTimer = null;
  }

  getViewType() {
    return VIEW_TYPE;
  }

  getDisplayText() {
    return 'RLA 工作台';
  }

  getIcon() {
    return 'book-open';
  }

  async onOpen() {
    this.closed = false;
    this.contentEl.classList.add('rla-wb-view');
    this.focusOutHandler = () => {
      if (!this.pendingRender) return;
      window.setTimeout(() => {
        if (this.pendingRender && !this.isEditing()) {
          this.pendingRender = false;
          this.render();
        }
      }, 0);
    };
    this.contentEl.addEventListener('focusout', this.focusOutHandler);
    this.render();
    if (this.plugin.session) {
      try {
        await this.plugin.readAll(false, { background: true });
      } catch (error) {
        // The plugin records the failure and broadcasts the disconnected state.
      }
    }
  }

  async onClose() {
    this.captureReviewProgress();
    this.capturePaperProgress();
    this.closed = true;
    this.cleanupMenu();
    this.cleanupIntentObservers();
    if (this.focusOutHandler) {
      this.contentEl.removeEventListener('focusout', this.focusOutHandler);
      this.focusOutHandler = null;
    }
    this.contentEl.empty();
    this.mainEl = null;
    this.renderedReviewIdentity = null;
    this.renderedPaperIdentity = null;
  }

  currentRoute() {
    return this.routes[this.routes.length - 1] || { name: 'dashboard' };
  }

  isEditing() {
    if (typeof document === 'undefined') return false;
    const active = document.activeElement;
    if (!active || !this.contentEl.contains(active)) return false;
    return active.tagName === 'INPUT' || active.tagName === 'TEXTAREA' || active.tagName === 'SELECT';
  }

  sameReviewIdentity(left, right) {
    return !!left && !!right
      && left.leaf === right.leaf
      && left.workspaceId === right.workspaceId
      && left.taskId === right.taskId
      && left.attemptId === right.attemptId
      && left.planSha256 === right.planSha256;
  }

  samePaperIdentity(left, right) {
    return !!left && !!right
      && left.leaf === right.leaf
      && left.workspaceId === right.workspaceId
      && left.paperId === right.paperId;
  }

  preparePaperProgress(route) {
    this.renderedPaperIdentity = null;
    const session = this.plugin.session;
    if (!session || !route || route.name !== 'paper' || !route.paperId) {
      this.paperProgress = null;
      return null;
    }
    const identity = {
      leaf: this.leaf || null,
      workspaceId: session.workspaceId,
      paperId: route.paperId,
    };
    if (!this.paperProgress || !this.samePaperIdentity(this.paperProgress.identity, identity)) {
      this.paperProgress = { identity, provenanceOpen: false };
    }
    this.renderedPaperIdentity = identity;
    return this.paperProgress;
  }

  capturePaperProgress() {
    if (!this.renderedPaperIdentity || !this.paperProgress
        || !this.samePaperIdentity(this.renderedPaperIdentity, this.paperProgress.identity)
        || !this.mainEl) return;
    const details = findElementsByClass(this.mainEl, 'rla-wb-provenance')[0];
    if (details) this.paperProgress.provenanceOpen = !!details.open;
  }

  captureIntakeProgress() {
    if (this.currentRoute().name !== 'intake' || !this.mainEl) return null;
    const intake = this.plugin.intake || emptyIntakeState();
    const openPlanIds = [];
    visitElements(this.mainEl, (element) => {
      if (!element || typeof element.getAttribute !== 'function' || !element.open) return;
      const planId = element.getAttribute('data-intake-plan-id');
      if (typeof planId === 'string' && planId) openPlanIds.push(planId);
    });
    this.openIntakePlanIds = new Set(openPlanIds);
    const active = this.currentDocumentActiveElement();
    const controlId = active && typeof active.getAttribute === 'function'
      ? active.getAttribute('data-intake-control')
      : null;
    this.intakeFocus = controlId ? {
      routeKey: this.renderedRouteKey,
      source: active,
      controlId,
      workspaceId: intake.workspaceId,
      intakeId: intake.intakeId,
    } : null;
    return this.intakeFocus;
  }

  restoreIntakeProgress(saved, previousRouteKey, routeKey) {
    if (!saved || saved.routeKey !== routeKey || previousRouteKey !== routeKey || !this.mainEl) return;
    const intake = this.plugin.intake || emptyIntakeState();
    if (intake.workspaceId !== saved.workspaceId || intake.intakeId !== saved.intakeId) return;
    const ownerDocument = this.contentEl && this.contentEl.ownerDocument;
    const active = this.currentDocumentActiveElement();
    const body = ownerDocument && ownerDocument.body;
    const documentElement = ownerDocument && ownerDocument.documentElement;
    if (active && active !== saved.source && active !== body && active !== documentElement) return;
    let target = null;
    visitElements(this.mainEl, (element) => {
      if (!target && element && typeof element.getAttribute === 'function'
          && element.getAttribute('data-intake-control') === saved.controlId) target = element;
    });
    if (!target || typeof target.focus !== 'function') return;
    try {
      target.focus({ preventScroll: true });
    } catch (error) {
      target.focus();
    }
  }

  currentDocumentActiveElement() {
    const ownerDocument = this.contentEl && this.contentEl.ownerDocument;
    if (ownerDocument && ownerDocument.activeElement !== undefined) return ownerDocument.activeElement;
    if (typeof document !== 'undefined') return document.activeElement || null;
    return null;
  }

  captureReviewFocus() {
    const active = this.currentDocumentActiveElement();
    if (!active || !this.contentEl || !this.contentEl.contains(active)) {
      return null;
    }
    const tagName = String(active.tagName || '').toUpperCase();
    if (tagName !== 'SUMMARY' && tagName !== 'BUTTON') return null;

    let scope = null;
    let attribute = null;
    let value = null;
    if (this.renderedPaperIdentity) {
      scope = { kind: 'paper', identity: this.renderedPaperIdentity };
      let current = active;
      let withinProvenance = false;
      while (current && current !== this.mainEl) {
        if (current.classList && current.classList.contains('rla-wb-provenance')) {
          withinProvenance = true;
          break;
        }
        current = current.parentElement || current.parent;
      }
      if (!withinProvenance) return null;
      if (tagName === 'SUMMARY') {
        const details = active.parentElement || active.parent;
        if (!details || String(details.tagName || '').toUpperCase() !== 'DETAILS'
            || typeof details.getAttribute !== 'function') return null;
        attribute = 'data-review-paper-detail';
        value = details.getAttribute(attribute);
      } else {
        attribute = 'data-review-paper-control';
        value = typeof active.getAttribute === 'function' ? active.getAttribute(attribute) : null;
      }
    } else if (this.renderedReviewIdentity) {
      scope = { kind: 'task', identity: this.renderedReviewIdentity };
      let current = active;
      let withinPlan = false;
      while (current && current !== this.mainEl) {
        if (current.classList && current.classList.contains('rla-wb-plan-card')) {
          withinPlan = true;
          break;
        }
        current = current.parentElement || current.parent;
      }
      if (!withinPlan) return null;
      if (tagName === 'SUMMARY') {
        const details = active.parentElement || active.parent;
        if (!details || String(details.tagName || '').toUpperCase() !== 'DETAILS'
            || typeof details.getAttribute !== 'function') return null;
        for (const candidate of [
          'data-review-file-diff-index',
          'data-review-full-file-diff-index',
          'data-review-plan-conflict-index',
          'data-review-plan-detail',
          'data-review-plan-raw',
        ]) {
          const candidateValue = details.getAttribute(candidate);
          if (candidateValue !== null) {
            attribute = candidate;
            value = candidateValue;
            break;
          }
        }
      } else {
        attribute = 'data-review-plan-control';
        value = typeof active.getAttribute === 'function' ? active.getAttribute(attribute) : null;
      }
    }
    if (!scope || !attribute || value === null || value === '') return null;
    return {
      routeKey: this.renderedRouteKey,
      source: active,
      tagName,
      scope,
      attribute,
      value,
    };
  }

  restoreReviewFocus(saved, previousRouteKey, routeKey) {
    if (!saved || saved.routeKey !== routeKey || previousRouteKey !== routeKey || !this.mainEl) return;
    const session = this.plugin.session;
    if (!session || session.workspaceId !== saved.scope.identity.workspaceId) return;
    const identity = saved.scope.kind === 'paper'
      ? this.renderedPaperIdentity
      : this.renderedReviewIdentity;
    const matches = saved.scope.kind === 'paper'
      ? this.samePaperIdentity(saved.scope.identity, identity)
      : this.sameReviewIdentity(saved.scope.identity, identity);
    if (!matches) return;

    const ownerDocument = this.contentEl && this.contentEl.ownerDocument;
    const active = this.currentDocumentActiveElement();
    const body = ownerDocument && ownerDocument.body;
    const documentElement = ownerDocument && ownerDocument.documentElement;
    if (active && active !== saved.source && active !== body && active !== documentElement) return;

    let target = null;
    visitElements(this.mainEl, (element) => {
      if (target || !element || String(element.tagName || '').toUpperCase() !== saved.tagName) return;
      if (saved.tagName === 'SUMMARY') {
        const details = element.parentElement || element.parent;
        if (details && typeof details.getAttribute === 'function'
            && details.getAttribute(saved.attribute) === saved.value) target = element;
      } else if (typeof element.getAttribute === 'function'
          && element.getAttribute(saved.attribute) === saved.value) {
        target = element;
      }
    });
    if (!target || typeof target.focus !== 'function') return;
    try {
      target.focus({ preventScroll: true });
    } catch (error) {
      target.focus();
    }
  }

  sameSnapshotConflictIdentity(left, right) {
    return !!left && !!right
      && left.leaf === right.leaf
      && left.workspaceId === right.workspaceId
      && left.routeKey === right.routeKey
      && left.evidenceSha256 === right.evidenceSha256;
  }

  prepareSnapshotConflictProgress(route) {
    this.renderedSnapshotConflictIdentity = null;
    const session = this.plugin.session;
    const envelope = this.plugin.data && this.plugin.data.envelope;
    const conflicts = envelope && Array.isArray(envelope.conflicts) ? envelope.conflicts : [];
    if (!session || !['dashboard', 'tasks'].includes(route && route.name) || conflicts.length === 0) {
      this.snapshotConflictProgress = null;
      return null;
    }
    const identity = {
      leaf: this.leaf || null,
      workspaceId: session.workspaceId,
      routeKey: route.name,
      evidenceSha256: snapshotConflictEvidenceSha256(conflicts),
    };
    if (!this.snapshotConflictProgress
        || !this.sameSnapshotConflictIdentity(this.snapshotConflictProgress.identity, identity)) {
      this.snapshotConflictProgress = {
        identity,
        displayedConflicts: PLAN_FILES_PAGE_SIZE,
        openConflictDiffs: [],
      };
    }
    this.renderedSnapshotConflictIdentity = identity;
    return this.snapshotConflictProgress;
  }

  prepareReviewProgress(route) {
    this.renderedReviewIdentity = null;
    const session = this.plugin.session;
    if (!session) {
      this.reviewProgress = null;
      return null;
    }
    if (this.reviewProgress
        && this.reviewProgress.identity.workspaceId !== session.workspaceId) {
      this.reviewProgress = null;
    }
    if (!route || route.name !== 'task') return null;
    const task = this.plugin.taskById(route.taskId);
    if (!task || !isSha256(task.planSha256)) {
      this.reviewProgress = null;
      return null;
    }
    const identity = {
      leaf: this.leaf || null,
      workspaceId: session.workspaceId,
      taskId: task.id,
      attemptId: task.attemptId || null,
      planSha256: task.planSha256,
    };
    if (!this.reviewProgress || !this.sameReviewIdentity(this.reviewProgress.identity, identity)) {
      this.reviewProgress = {
        identity,
        displayedFiles: PLAN_FILES_PAGE_SIZE,
        displayedConflicts: PLAN_FILES_PAGE_SIZE,
        openFileDiffs: [],
        openFileFullDiffs: [],
        openPlanConflictDiffs: [],
        openPlanDetails: [],
        rawPlanOpen: false,
      };
    }
    this.renderedReviewIdentity = identity;
    return this.reviewProgress;
  }

  captureReviewProgress() {
    this.captureSnapshotConflictProgress();
    if (!this.renderedReviewIdentity || !this.reviewProgress
        || !this.sameReviewIdentity(this.renderedReviewIdentity, this.reviewProgress.identity)
        || !this.mainEl) return;
    const planCard = findElementsByClass(this.mainEl, 'rla-wb-plan-card')[0];
    if (!planCard) return;

    const fileCards = findElementsByClass(planCard, 'rla-wb-diff-card');
    this.reviewProgress.displayedFiles = fileCards.length;
    const openFileDiffs = [];
    const openFileFullDiffs = [];
    const openPlanConflictDiffs = [];
    const openPlanDetails = [];
    let rawPlanOpen = false;
    visitElements(planCard, (element) => {
      const getReviewIndex = (attribute) => {
        if (!element || typeof element.getAttribute !== 'function') return null;
        const value = element.getAttribute(attribute);
        if (value === null) return null;
        const index = Number(value);
        return Number.isInteger(index) && index >= 0 ? index : null;
      };
      const fileDiffIndex = getReviewIndex('data-review-file-diff-index');
      if (fileDiffIndex !== null && element.open) openFileDiffs.push(fileDiffIndex);
      const fullDiffIndex = getReviewIndex('data-review-full-file-diff-index');
      if (fullDiffIndex !== null && element.open) openFileFullDiffs.push(fullDiffIndex);
      const conflictDiffIndex = getReviewIndex('data-review-plan-conflict-index');
      if (conflictDiffIndex !== null && element.open) openPlanConflictDiffs.push(conflictDiffIndex);
      if (element.getAttribute && element.open) {
        const planDetailKey = element.getAttribute('data-review-plan-detail');
        if (typeof planDetailKey === 'string' && planDetailKey) openPlanDetails.push(planDetailKey);
      }
      if (element.getAttribute && element.getAttribute('data-review-plan-raw') === 'true') {
        rawPlanOpen = !!element.open;
      }
      if (element.getAttribute && element.getAttribute('data-review-plan-conflicts') === 'true') {
        this.reviewProgress.displayedConflicts = element.children ? element.children.length : 0;
      }
    });
    this.reviewProgress.openFileDiffs = openFileDiffs;
    this.reviewProgress.openFileFullDiffs = openFileFullDiffs;
    this.reviewProgress.openPlanConflictDiffs = openPlanConflictDiffs;
    this.reviewProgress.openPlanDetails = openPlanDetails;
    this.reviewProgress.rawPlanOpen = rawPlanOpen;
  }

  captureSnapshotConflictProgress() {
    if (!this.renderedSnapshotConflictIdentity || !this.snapshotConflictProgress
        || !this.sameSnapshotConflictIdentity(
          this.renderedSnapshotConflictIdentity,
          this.snapshotConflictProgress.identity,
        )
        || !this.mainEl) return;
    let displayedConflicts = null;
    const openConflictDiffs = [];
    visitElements(this.mainEl, (element) => {
      if (!element || typeof element.getAttribute !== 'function') return;
      if (element.getAttribute('data-review-snapshot-conflicts') === 'true') {
        displayedConflicts = element.children ? element.children.length : 0;
      }
      const value = element.getAttribute('data-review-snapshot-conflict-index');
      if (value === null || !element.open) return;
      const index = Number(value);
      if (Number.isInteger(index) && index >= 0) openConflictDiffs.push(index);
    });
    if (displayedConflicts !== null) this.snapshotConflictProgress.displayedConflicts = displayedConflicts;
    this.snapshotConflictProgress.openConflictDiffs = openConflictDiffs;
  }

  requestRender(defer) {
    if (this.closed || !this.contentEl) return;
    if (defer && this.isEditing()) {
      this.pendingRender = true;
      return;
    }
    this.pendingRender = false;
    this.render();
  }

  render() {
    if (this.closed || !this.contentEl) return;
    this.captureReviewProgress();
    this.capturePaperProgress();
    const savedIntakeFocus = this.captureIntakeProgress();
    const previousRouteKey = this.renderedRouteKey;
    const savedReviewFocus = this.captureReviewFocus();
    this.cleanupMenu();
    this.cleanupIntentObservers();
    const route = this.currentRoute();
    const snapshotConflictProgress = this.prepareSnapshotConflictProgress(route);
    const reviewProgress = this.prepareReviewProgress(route);
    const paperProgress = this.preparePaperProgress(route);
    const routeKey = `${route.name}:${route.paperId || route.taskId || route.index || ''}`;
    const scrollTop = this.renderedRouteKey === routeKey && this.mainEl
      ? this.mainEl.scrollTop || 0
      : 0;
    this.mainEl = null;
    this.contentEl.empty();
    this.contentEl.classList.toggle('rla-wb-offline', this.plugin.state !== 'online');

    if (!this.plugin.session) {
      // Without a session the connect form comes first, but both it and the
      // read-only pending receipts must remain reachable by scrolling.
      const main = this.contentEl.createDiv({ cls: 'rla-wb-main' });
      this.mainEl = main;
      this.renderConnect(main);
      this.renderPublicationCheckBanner(main, null);
      this.renderPendingReceipts(main, { interactive: false });
      main.scrollTop = scrollTop;
      this.renderedRouteKey = routeKey;
      this.setupIntentObservers(main);
      return;
    }

    this.renderHeader(this.contentEl);
    this.renderBanners(this.contentEl);
    this.renderNotice(this.contentEl);

    const main = this.contentEl.createDiv({ cls: 'rla-wb-main' });
    this.mainEl = main;
    // This entry is independent of every task status and route, so a lost
    // approval, run, retry, cancel, create, or reading response stays visible
    // even when the latest task already reads approved/running/succeeded. It
    // lives at the top of the scrollable main area so a dense route cannot
    // flex-shrink the card and clip its buttons.
    this.renderPendingReceipts(main, { interactive: true });

    if (route.name === 'category') this.renderCategory(main, route);
    else if (route.name === 'paper') this.renderPaper(main, route, paperProgress);
    else if (route.name === 'tasks') this.renderTasks(main, snapshotConflictProgress);
    else if (route.name === 'task') this.renderTask(main, route, reviewProgress);
    else if (route.name === 'intake') this.renderIntake(main);
    else this.renderDashboard(main, snapshotConflictProgress);

    main.scrollTop = scrollTop;
    this.renderedRouteKey = routeKey;
    this.setupIntentObservers(main);
    this.restoreReviewFocus(savedReviewFocus, previousRouteKey, routeKey);
    this.restoreIntakeProgress(savedIntakeFocus, previousRouteKey, routeKey);
  }

  renderNotice(parent) {
    if (!this.notice) return;
    const kind = ['error', 'success', 'warning', 'info'].includes(this.notice.kind)
      ? this.notice.kind
      : 'info';
    const notice = parent.createDiv({ cls: 'rla-wb-notice-wrap' });
    const banner = notice.createDiv({ cls: `rla-wb-banner is-${kind}` });
    const text = banner.createDiv({ cls: 'rla-wb-banner-text' });
    text.setText(this.notice.text || '');
    createButton(banner, '关闭', () => {
      this.notice = null;
      this.render();
    }, { cls: 'rla-wb-banner-dismiss', title: '关闭提示' });
  }

  renderHeader(root) {
    const session = this.plugin.session;
    if (!session) return;
    const plugin = this.plugin;
    const envelope = plugin.data ? plugin.data.envelope : null;
    const header = root.createDiv({ cls: 'rla-wb-header' });
    const top = header.createDiv({ cls: 'rla-wb-header-top' });
    const titles = top.createDiv({ cls: 'rla-wb-header-titles' });
    titles.createEl('h2', { cls: 'rla-wb-title', text: 'RLA 文献工作台' });

    const connectionDetails = top.createEl('details', { cls: 'rla-wb-connection-details' });
    connectionDetails.createEl('summary', { text: '连接信息' });
    const connectionBody = connectionDetails.createDiv({ cls: 'rla-wb-connection-body' });
    createKvRow(connectionBody, '工作区 ID', session.workspaceId || '未提供', { code: true });
    createKvRow(connectionBody, '回环服务', `${HOST}:${session.port}`);
    createKvRow(connectionBody, '标记文件', session.markerPath || '未提供', { code: true });
    createKvRow(
      connectionBody,
      '最近成功读取',
      this.plugin.lastSuccessAt ? formatTimestamp(this.plugin.lastSuccessAt) : '未提供',
    );
    createKvRow(connectionBody, '认证状态', session.authFailed ? '需要重新连接' : '会话令牌保留于内存');

    const chips = top.createDiv({ cls: 'rla-wb-chips' });
    chips.classList.add('rla-wb-header-statuses');
    const stateLabel = plugin.state === 'online'
      ? '已连接'
      : plugin.state === 'connecting'
        ? '连接中'
        : '已断开';
    createBadge(
      chips,
      stateLabel,
      plugin.state === 'online' ? 'success' : plugin.state === 'connecting' ? 'info' : 'error',
    );
    const sourceStatus = envelope ? envelope.sourceStatus : 'unknown';
    createBadge(chips, `来源 ${sourceStatusLabel(sourceStatus)}`, sourceTone(sourceStatus));
    if (envelope && envelope.snapshot) {
      const snapshotPill = chips.createSpan({ cls: 'rla-wb-badge rla-wb-status-pill is-neutral rla-wb-snapshot-pill' });
      snapshotPill.createSpan({ cls: 'rla-wb-snapshot-label', text: '快照' });
      createHashChip(snapshotPill, envelope.snapshot.version, (value) => this.copyText(value));
    } else {
      createBadge(chips, '快照 未提供', 'neutral');
    }

    const nav = header.createDiv({ cls: 'rla-wb-nav' });
    const routeName = this.currentRoute().name;
    const literatureActive = routeName === 'dashboard' || routeName === 'category' || routeName === 'paper';
    const tasksActive = routeName === 'tasks' || routeName === 'task';
    const intakeActive = routeName === 'intake';
    createButton(nav, '文献', () => {
      this.routes = [{ name: 'dashboard' }];
      this.notice = null;
      this.render();
    }, {
      cls: `rla-wb-nav-button${literatureActive ? ' is-active' : ''}`,
      disabled: plugin.busy > 0,
      title: plugin.busy > 0 ? '正在处理上一个请求。' : '',
      icon: 'Book6',
    });
    createButton(nav, '任务中心', () => {
      this.routes = [{ name: 'tasks' }];
      this.notice = null;
      this.render();
    }, {
      cls: `rla-wb-nav-button${tasksActive ? ' is-active' : ''}`,
      disabled: plugin.busy > 0,
      title: plugin.busy > 0 ? '正在处理上一个请求。' : '',
      icon: 'Task',
    });
    createButton(nav, '导入', () => {
      this.routes = [{ name: 'intake' }];
      this.notice = null;
      this.render();
    }, {
      cls: `rla-wb-nav-button${intakeActive ? ' is-active' : ''}`,
      disabled: plugin.busy > 0,
      title: plugin.busy > 0 ? '正在处理上一个请求。' : '查看已绑定 P2 导入库，生成并审阅书目候选。',
      icon: 'Paperclip6',
    });
    const menuButton = createButton(nav, '菜单', null, {
      cls: 'rla-wb-nav-button rla-wb-menu-toggle',
      icon: 'More',
      title: '打开分类、刷新和任务操作菜单。',
    });
    this.listenMenu(menuButton, 'click', () => this.toggleMenu());
    menuButton.setAttribute('aria-haspopup', 'menu');
    menuButton.setAttribute('aria-expanded', 'false');
    menuButton.setAttribute('aria-controls', 'rla-wb-menu-primary');
    this.mountMenu(this.contentEl, menuButton);

    const actions = header.createDiv({ cls: 'rla-wb-actions rla-wb-intent-region' });
    const refreshLabel = plugin.state === 'online' ? '刷新数据' : '重试连接';
    createButton(actions, refreshLabel, () => this.runAction(async () => {
      await plugin.readAll(false);
      return plugin.state === 'online' ? '快照与任务已刷新。' : '';
    }), {
      disabled: plugin.busy > 0,
      title: plugin.busy > 0 ? '正在处理上一个请求。' : '重新读取快照和任务，不刷新来源。',
      intent: plugin.state === 'online',
      icon: 'Refresh3',
    });
    createButton(actions, '刷新来源', () => this.runAction(async () => {
      await plugin.readAll(true);
      const status = plugin.data ? plugin.data.envelope.sourceStatus : 'unknown';
      return status === 'fresh' ? '来源已刷新。' : `刷新请求已返回，来源状态：${sourceStatusLabel(status)}。`;
    }), {
      disabled: plugin.busy > 0 || plugin.state !== 'online',
      title: plugin.busy > 0
        ? '正在处理上一个请求。'
        : plugin.state !== 'online'
          ? '连接断开时不能刷新来源，请先重试连接。'
          : '检查来源并保留最近一次成功快照。',
      intent: true,
      icon: 'Refresh3',
    });
    createButton(actions, '断开', () => this.handleDisconnect(), {
      cls: 'rla-wb-secondary',
      disabled: plugin.busy > 0,
      title: plugin.busy > 0 ? '请等待当前请求结束再断开。' : '清除内存中的令牌并断开连接。',
      intent: true,
      icon: 'Xmark',
    });
  }

  listenMenu(element, type, listener) {
    element.addEventListener(type, listener);
    this.menuListeners.push({ element, type, listener });
  }

  mountMenu(root, trigger) {
    this.menuTrigger = trigger;
    this.menuLayer = root.createDiv({ cls: 'rla-wb-menu-layer is-hidden' });
    const primary = this.menuLayer.createDiv({
      cls: 'rla-wb-menu-panel rla-wb-menu-primary is-hidden',
    });
    primary.id = 'rla-wb-menu-primary';
    primary.setAttribute('role', 'menu');
    primary.setAttribute('aria-label', '工作台菜单');

    const categories = this.menuLayer.createDiv({
      cls: 'rla-wb-menu-panel rla-wb-menu-submenu is-hidden',
    });
    categories.id = 'rla-wb-menu-categories';
    categories.setAttribute('role', 'menu');
    categories.setAttribute('aria-label', '分类');

    const actions = this.menuLayer.createDiv({
      cls: 'rla-wb-menu-panel rla-wb-menu-submenu is-hidden',
    });
    actions.id = 'rla-wb-menu-actions';
    actions.setAttribute('role', 'menu');
    actions.setAttribute('aria-label', '操作与任务');

    this.menuPanels = new Map([
      ['primary', primary],
      ['categories', categories],
      ['actions', actions],
    ]);

    const categorySpecs = [];
    const snapshot = this.plugin.data && this.plugin.data.envelope
      ? this.plugin.data.envelope.snapshot
      : null;
    const categoryList = snapshot && Array.isArray(snapshot.categories)
      ? snapshot.categories
      : [];
    if (categoryList.length === 0) {
      categorySpecs.push({ label: '暂无分类', icon: 'Category', disabled: true });
    } else {
      categoryList.forEach((category, index) => {
        categorySpecs.push({
          label: `${category.name || '未命名分类'} · ${new Set(category.paperIds).size} 篇`,
          icon: 'Folder4',
          action: () => {
            this.closeMenu();
            this.routes = [{ name: 'dashboard' }, { name: 'category', index }];
            this.notice = null;
            this.render();
          },
        });
      });
    }

    const context = this.actionContext();
    const createControls = computeCreateControls(context, null);
    const actionSpecs = [
      {
        label: '刷新数据',
        icon: 'Refresh3',
        disabled: !context.online || context.busy,
        action: () => {
          this.closeMenu();
          return this.runAction(async () => {
            await this.plugin.readAll(false);
            return this.plugin.state === 'online' ? '快照与任务已刷新。' : '';
          });
        },
      },
      {
        label: '刷新来源',
        icon: 'Refresh3',
        disabled: !context.online || context.busy,
        action: () => {
          this.closeMenu();
          return this.runAction(async () => {
            await this.plugin.readAll(true);
            const status = this.plugin.data ? this.plugin.data.envelope.sourceStatus : 'unknown';
            return status === 'fresh'
              ? '来源已刷新。'
              : `刷新请求已返回，来源状态：${sourceStatusLabel(status)}。`;
          });
        },
      },
      {
        label: '新建生成发布任务',
        icon: 'Add',
        disabled: !createControls.publish.enabled,
        title: createControls.publish.reason,
        action: () => {
          this.closeMenu();
          this.openCreateTask('publish', null);
        },
      },
    ];
    const currentRoute = this.currentRoute();
    if (currentRoute.name === 'paper' && currentRoute.paperId) {
      const paper = this.findPaper(currentRoute.paperId);
      const paperControls = computeCreateControls(context, currentRoute.paperId);
      const paperName = paper ? (paper.title || paper.id) : shortId(currentRoute.paperId);
      actionSpecs.push(
        {
          label: `新建人工审计 · ${paperName}`,
          icon: 'EyeOpen',
          disabled: !paperControls.paperAudit.enabled,
          title: paperControls.paperAudit.reason,
          action: () => {
            this.closeMenu();
            this.openCreateTask('paper_audit', currentRoute.paperId);
          },
        },
        {
          label: `新建自动审计 · ${paperName}`,
          icon: 'Play3',
          disabled: !paperControls.paperAudit.enabled,
          title: paperControls.paperAudit.reason,
          action: () => {
            this.closeMenu();
            this.openCreateTask('paper_audit', currentRoute.paperId, 'synthetic-stdio-v1');
          },
        },
      );
    }

    const primaryItems = this.createMenuItems(primary, [
      { label: '分类', icon: 'Category', parentId: 'categories' },
      { label: '操作与任务', icon: 'Task', parentId: 'actions' },
    ], { level: 'root' });
    const [categoryParent, actionsParent] = primaryItems;
    this.menuParentButtons = new Map([
      ['categories', categoryParent],
      ['actions', actionsParent],
    ]);

    this.createMenuItems(categories, categorySpecs, {
      level: 'child',
      parentId: 'categories',
    });
    this.createMenuItems(actions, actionSpecs, {
      level: 'child',
      parentId: 'actions',
    });
    this.bindMenuPanel(primary, 'primary');
    this.bindMenuPanel(categories, 'categories');
    this.bindMenuPanel(actions, 'actions');

    this.listenMenu(this.menuLayer, 'pointerenter', () => {
      this.dispatchMenu({ type: 'ENTER_MENU' });
    });
    this.listenMenu(this.menuLayer, 'pointerleave', (event) => {
      const active = this.menuState.activeParent;
      const childPanel = active ? this.menuPanels.get(active) : null;
      const point = { x: event.clientX, y: event.clientY };
      this.dispatchMenu({
        type: 'LEAVE_MENU',
        point,
        apex: point,
        childRect: childPanel ? childPanel.getBoundingClientRect() : null,
        side: this.menuSides[active] || 'right',
      });
    });
    this.listenMenu(this.menuLayer, 'pointermove', (event) => {
      this.dispatchMenu({ type: 'POINTER_MOVE', point: { x: event.clientX, y: event.clientY } });
    });
    if (typeof window !== 'undefined' && window.addEventListener) {
      this.listenMenu(window, 'resize', () => this.positionMenuPanels());
    }
    if (typeof ResizeObserver === 'function') {
      this.menuResizeObserver = new ResizeObserver(() => this.positionMenuPanels());
      this.menuResizeObserver.observe(this.menuLayer);
    }
    this.syncMenu();
  }

  createMenuItem(panel, spec, context = null) {
    const button = panel.createEl('button', { cls: 'rla-wb-menu-item' });
    button.type = 'button';
    button.tabIndex = -1;
    button.disabled = !!spec.disabled;
    button.setAttribute('role', 'menuitem');
    if (spec.title) button.setAttribute('aria-label', `${spec.label}. ${spec.title}`);
    if (spec.parentId) {
      button.setAttribute('aria-haspopup', 'menu');
      button.setAttribute('aria-expanded', 'false');
      button.setAttribute('aria-controls', `rla-wb-menu-${spec.parentId}`);
    }
    if (spec.icon) createIcon(button, spec.icon);
    button.createSpan({ cls: 'rla-wb-menu-item-label', text: spec.label });
    if (spec.parentId) createIcon(button, 'ChevronRight');
    if (spec.action) {
      this.listenMenu(button, 'click', () => {
        if (button.disabled) return;
        spec.action();
      });
    }
    if (spec.parentId) {
      this.listenMenu(button, 'click', () => {
        if (button.disabled) return;
        this.dispatchMenu({ type: 'TOGGLE_PARENT', parent: spec.parentId });
      });
      this.listenMenu(button, 'pointerenter', (event) => {
        const child = this.menuPanels.get(spec.parentId);
        this.dispatchMenu({
          type: 'ENTER_PARENT',
          parent: spec.parentId,
          point: { x: event.clientX, y: event.clientY },
          childRect: child ? child.getBoundingClientRect() : null,
          side: this.menuSides[spec.parentId] || 'right',
        });
      });
      this.listenMenu(button, 'pointerleave', (event) => {
        const child = this.menuPanels.get(spec.parentId);
        const point = { x: event.clientX, y: event.clientY };
        this.dispatchMenu({
          type: 'LEAVE_PARENT',
          parent: spec.parentId,
          point,
          apex: point,
          childRect: child ? child.getBoundingClientRect() : null,
          side: this.menuSides[spec.parentId] || 'right',
        });
      });
    }
    if (context) {
      const { items, index, level, parentId } = context;
      this.listenMenu(button, 'keydown', (event) => {
        this.handleMenuKeydown(event, { items, index, level, parentId, button });
      });
    }
    return button;
  }

  createMenuItems(panel, specs, level) {
    const items = [];
    for (const spec of specs) items.push(this.createMenuItem(panel, spec));
    items.forEach((button, index) => {
      this.listenMenu(button, 'keydown', (event) => {
        this.handleMenuKeydown(event, { ...level, items, index, button });
      });
    });
    return items;
  }

  bindMenuPanel(panel, name) {
    if (name === 'primary') return;
    this.listenMenu(panel, 'pointerenter', (event) => {
      this.dispatchMenu({
        type: 'ENTER_CHILD',
        parent: name,
        point: { x: event.clientX, y: event.clientY },
      });
    });
  }

  handleMenuKeydown(event, context) {
    const enabledItems = context.items.filter((item) => !item.disabled);
    const currentIndex = enabledItems.indexOf(context.button);
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      if (enabledItems.length === 0) return;
      const direction = event.key === 'ArrowDown' ? 1 : -1;
      const nextIndex = (currentIndex + direction + enabledItems.length) % enabledItems.length;
      enabledItems[nextIndex].focus();
      return;
    }
    if (event.key === 'Home' || event.key === 'End') {
      event.preventDefault();
      const target = event.key === 'Home' ? enabledItems[0] : enabledItems[enabledItems.length - 1];
      if (target) target.focus();
      return;
    }
    if ((event.key === 'Enter' || event.key === ' ') && context.button.getAttribute('aria-haspopup') === 'menu') {
      event.preventDefault();
      this.activateMenuParent(context.button === this.menuParentButtons.get('categories')
        ? 'categories'
        : 'actions', true);
      return;
    }
    if (event.key === 'ArrowRight' && context.button.getAttribute('aria-haspopup') === 'menu') {
      event.preventDefault();
      const parentId = context.button === this.menuParentButtons.get('categories')
        ? 'categories'
        : 'actions';
      this.activateMenuParent(parentId, true);
      return;
    }
    if (event.key === 'ArrowLeft' || event.key === 'Escape') {
      event.preventDefault();
      if (context.level === 'child') {
        const parent = this.menuParentButtons.get(context.parentId);
        this.dispatchMenu({ type: 'TOGGLE_PARENT', parent: context.parentId });
        if (parent) parent.focus();
      } else {
        this.closeMenu(true);
      }
      return;
    }
    if (event.key === 'Tab') {
      this.clearMenuExitTimer();
      this.menuExitTimer = setTimeout(() => {
        this.menuExitTimer = null;
        this.closeMenu();
      }, 0);
    }
  }

  toggleMenu() {
    this.clearMenuExitTimer();
    if (this.menuState.open) {
      this.closeMenu();
      return;
    }
    this.dispatchMenu({ type: 'OPEN' });
    const first = this.menuPanels.get('primary').children[0];
    if (first && typeof first.focus === 'function') first.focus();
  }

  activateMenuParent(parentId, moveFocus = false) {
    this.dispatchMenu({ type: 'ENTER_PARENT', parent: parentId, immediate: true });
    if (moveFocus) {
      const panel = this.menuPanels.get(parentId);
      const first = panel && Array.from(panel.children || []).find((item) => !item.disabled);
      if (first && typeof first.focus === 'function') first.focus();
    }
  }

  closeMenu(returnFocus = false) {
    this.clearMenuExitTimer();
    if (this.menuTimer !== null) {
      clearTimeout(this.menuTimer);
      this.menuTimer = null;
    }
    this.menuState = reduceMenu(this.menuState, { type: 'CLOSE' }, Date.now());
    this.syncMenu();
    if (returnFocus && this.menuTrigger && typeof this.menuTrigger.focus === 'function') {
      this.menuTrigger.focus();
    }
  }

  dispatchMenu(event) {
    const previous = this.menuState;
    const next = reduceMenu(previous, event, Date.now());
    if (next === previous) return;
    this.menuState = next;
    this.syncMenu(previous);
  }

  clearMenuExitTimer() {
    if (this.menuExitTimer !== null) {
      clearTimeout(this.menuExitTimer);
      this.menuExitTimer = null;
    }
  }

  syncMenu(previousState = null) {
    if (!this.menuLayer || !this.menuPanels.size) return;
    this.menuLayer.classList.toggle('is-hidden', !this.menuState.open);
    this.menuTrigger.setAttribute('aria-expanded', this.menuState.open ? 'true' : 'false');
    for (const [parentId, button] of this.menuParentButtons) {
      button.setAttribute('aria-expanded', this.menuState.activeParent === parentId ? 'true' : 'false');
    }
    const root = this.menuPanels.get('primary');
    root.classList.toggle('is-hidden', !this.menuState.open);
    root.setAttribute('aria-hidden', this.menuState.open ? 'false' : 'true');
    for (const parentId of ['categories', 'actions']) {
      const panel = this.menuPanels.get(parentId);
      const visible = this.menuState.open && this.menuState.activeParent === parentId;
      panel.classList.toggle('is-hidden', !visible);
      panel.setAttribute('aria-hidden', visible ? 'false' : 'true');
    }
    if (this.menuState.open && (!previousState
        || !previousState.open
        || previousState.activeParent !== this.menuState.activeParent)) {
      this.positionMenuPanels();
    }
    this.scheduleMenuTimer();
  }

  scheduleMenuTimer() {
    if (this.menuTimer !== null) {
      clearTimeout(this.menuTimer);
      this.menuTimer = null;
    }
    const state = this.menuState;
    let type = null;
    let dueAt = null;
    if (state.openDueAt !== null) {
      type = 'OPEN_DUE';
      dueAt = state.openDueAt;
    }
    if (state.closeDueAt !== null && (dueAt === null || state.closeDueAt < dueAt)) {
      type = 'CLOSE_DUE';
      dueAt = state.closeDueAt;
    }
    if (type === null) return;
    const generation = state.generation;
    this.menuTimer = setTimeout(() => {
      this.menuTimer = null;
      this.dispatchMenu({ type, generation });
    }, Math.max(0, dueAt - Date.now()));
  }

  positionMenuPanels() {
    if (!this.menuState.open || !this.menuTrigger || typeof window === 'undefined') return;
    const viewport = { width: window.innerWidth || 1024, height: window.innerHeight || 768 };
    const root = this.menuPanels.get('primary');
    if (!root || !root.getBoundingClientRect) return;
    const layerRect = this.menuLayer && this.menuLayer.getBoundingClientRect
      ? this.menuLayer.getBoundingClientRect()
      : null;
    const layerWidth = layerRect && Number.isFinite(layerRect.width) && layerRect.width > 0
      ? layerRect.width
      : layerRect && Number.isFinite(layerRect.right - layerRect.left) && layerRect.right > layerRect.left
        ? layerRect.right - layerRect.left
        : 0;
    const layerHeight = layerRect && Number.isFinite(layerRect.height) && layerRect.height > 0
      ? layerRect.height
      : layerRect && Number.isFinite(layerRect.bottom - layerRect.top) && layerRect.bottom > layerRect.top
        ? layerRect.bottom - layerRect.top
        : 0;
    const hasLayerBounds = layerRect
      && Number.isFinite(layerRect.left)
      && Number.isFinite(layerRect.top)
      && layerWidth > 0
      && layerHeight > 0;
    const layerBounds = hasLayerBounds
      ? { left: layerRect.left, top: layerRect.top, width: layerWidth, height: layerHeight }
      : { left: 0, top: 0, width: viewport.width, height: viewport.height };
    const localRect = (rect) => ({
      left: rect.left - layerBounds.left,
      top: rect.top - layerBounds.top,
      right: rect.right - layerBounds.left,
      bottom: rect.bottom - layerBounds.top,
      width: rect.width || rect.right - rect.left,
      height: rect.height || rect.bottom - rect.top,
    });
    const bounds = { width: layerBounds.width, height: layerBounds.height };
    const availableWidth = Math.max(0, layerBounds.width - MENU_SAFE_EDGE * 2);
    const availableHeight = Math.max(0, layerBounds.height - MENU_SAFE_EDGE * 2);
    for (const panel of this.menuPanels.values()) {
      panel.style.maxWidth = `${Math.min(availableWidth, 360)}px`;
      panel.style.maxHeight = `${Math.min(availableHeight, 520)}px`;
      if (availableWidth < 224) {
        panel.style.minWidth = '0px';
        panel.style.width = `${availableWidth}px`;
      } else {
        panel.style.minWidth = '';
        panel.style.width = '';
      }
      panel.style.left = '';
      panel.style.top = '';
    }
    this.menuLayer.classList.remove('is-stacked');
    this.menuLayer.style.paddingTop = '';

    const measuredRootPlacement = menuPanelPlacement(
      localRect(this.menuTrigger.getBoundingClientRect()),
      root.getBoundingClientRect(),
      bounds,
      'root',
    );
    root.style.left = `${measuredRootPlacement.left}px`;
    root.style.top = `${measuredRootPlacement.top}px`;
    if (this.menuState.activeParent === null && this.menuStackParent !== null) {
      this.menuLayer.scrollTop = 0;
      this.menuStackParent = null;
    }
    for (const parentId of ['categories', 'actions']) {
      if (this.menuState.activeParent !== parentId) continue;
      const parent = this.menuParentButtons.get(parentId);
      const child = this.menuPanels.get(parentId);
      if (!parent || !child) continue;
      const parentRect = localRect(parent.getBoundingClientRect());
      const rootRect = localRect(root.getBoundingClientRect());
      const placement = menuPanelPlacement(
        {
          ...parentRect,
          left: rootRect.left,
          right: rootRect.right,
        },
        child.getBoundingClientRect(),
        bounds,
        'submenu',
      );
      if (placement.stacked) {
        const previousStackParent = this.menuStackParent;
        this.menuLayer.classList.add('is-stacked');
        for (const panel of this.menuPanels.values()) {
          panel.style.left = '';
          panel.style.top = '';
          panel.style.maxHeight = '';
        }
        const stackedRootPlacement = menuPanelPlacement(
          localRect(this.menuTrigger.getBoundingClientRect()),
          root.getBoundingClientRect(),
          bounds,
          'root',
        );
        this.menuLayer.style.paddingTop = `${stackedRootPlacement.top}px`;
        this.menuSides[parentId] = 'below';
        if (previousStackParent !== parentId) this.menuLayer.scrollTop = 0;
        this.menuStackParent = parentId;

        const currentLayerRect = this.menuLayer.getBoundingClientRect();
        const currentChildRect = child.getBoundingClientRect();
        const visibleTop = currentLayerRect.top + MENU_SAFE_EDGE;
        const visibleBottom = currentLayerRect.bottom - MENU_SAFE_EDGE;
        const currentScroll = Number.isFinite(this.menuLayer.scrollTop) ? this.menuLayer.scrollTop : 0;
        let nextScroll = currentScroll;
        if (currentChildRect.top < visibleTop) {
          nextScroll -= visibleTop - currentChildRect.top;
        } else if (currentChildRect.top > visibleBottom - 40) {
          nextScroll += currentChildRect.top - (visibleBottom - 40);
        }
        if (nextScroll !== currentScroll) this.menuLayer.scrollTop = Math.max(0, nextScroll);
        return;
      }
      if (this.menuStackParent !== null) this.menuLayer.scrollTop = 0;
      this.menuStackParent = null;
      child.style.left = `${placement.left}px`;
      child.style.top = `${placement.top}px`;
      this.menuSides[parentId] = placement.side;
    }
  }

  cleanupMenu() {
    this.clearMenuExitTimer();
    if (this.menuTimer !== null) {
      clearTimeout(this.menuTimer);
      this.menuTimer = null;
    }
    const listeners = Array.isArray(this.menuListeners) ? this.menuListeners : [];
    for (const { element, type, listener } of listeners) {
      element.removeEventListener(type, listener);
    }
    if (this.menuResizeObserver) {
      this.menuResizeObserver.disconnect();
      this.menuResizeObserver = null;
    }
    this.menuListeners = [];
    this.menuState = initialMenuState();
    this.menuParentButtons = new Map();
    this.menuPanels = new Map();
    this.menuTrigger = null;
    this.menuLayer = null;
    this.menuSides = Object.create(null);
    this.menuStackParent = null;
  }

  listenIntent(element, type, listener, options) {
    element.addEventListener(type, listener, options);
    this.intentListeners.push({ element, type, listener });
  }

  setIntentRegionClass(region) {
    const active = this.intentPointerRegions.has(region)
      || this.intentFocusedRegions.has(region)
      || this.intentScrollRegions.has(region);
    region.classList.toggle('is-intent-active', active);
  }

  scheduleIntentClear(region, delay = 720) {
    const previous = this.intentRegionTimers.get(region);
    if (previous !== undefined) {
      clearTimeout(previous);
      this.intentTimers.delete(previous);
    }
    const timer = setTimeout(() => {
      this.intentTimers.delete(timer);
      this.intentRegionTimers.delete(region);
      this.setIntentRegionClass(region);
    }, delay);
    this.intentTimers.add(timer);
    this.intentRegionTimers.set(region, timer);
  }

  setupIntentObservers(main) {
    if (!main || !main.addEventListener) return;
    if (!Array.isArray(this.intentListeners)) this.intentListeners = [];
    if (!(this.intentTimers instanceof Set)) this.intentTimers = new Set();
    if (!(this.intentPointerRegions instanceof Set)) this.intentPointerRegions = new Set();
    if (!(this.intentFocusedRegions instanceof Set)) this.intentFocusedRegions = new Set();
    if (!(this.intentScrollRegions instanceof Set)) this.intentScrollRegions = new Set();
    if (!(this.intentRegionTimers instanceof Map)) this.intentRegionTimers = new Map();
    const regions = [];
    const visit = (node) => {
      if (!node) return;
      if (node.classList && node.classList.contains('rla-wb-intent-region')) regions.push(node);
      for (const child of node.children || []) visit(child);
    };
    visit(main);
    const scrollHandler = () => {
      const mainRect = main.getBoundingClientRect();
      const center = mainRect.top + (mainRect.bottom - mainRect.top) / 2;
      const height = Math.max(0, mainRect.bottom - mainRect.top);
      const threshold = Math.max(128, Math.min(240, height * 0.3));
      for (const region of regions) {
        const rect = region.getBoundingClientRect();
        const regionCenter = rect.top + (rect.bottom - rect.top) / 2;
        if (Math.abs(regionCenter - center) <= threshold) this.intentScrollRegions.add(region);
        else this.intentScrollRegions.delete(region);
        this.setIntentRegionClass(region);
      }
      if (this.intentScrollTimer !== null) clearTimeout(this.intentScrollTimer);
      this.intentScrollTimer = setTimeout(() => {
        this.intentScrollTimer = null;
        for (const region of this.intentScrollRegions) this.intentScrollRegions.delete(region);
        for (const region of regions) this.setIntentRegionClass(region);
      }, 720);
    };
    this.listenIntent(main, 'scroll', scrollHandler, { passive: true });
    for (const region of regions) {
      this.listenIntent(region, 'pointerenter', () => {
        this.intentPointerRegions.add(region);
        this.setIntentRegionClass(region);
      });
      this.listenIntent(region, 'pointerleave', () => {
        this.intentPointerRegions.delete(region);
        this.setIntentRegionClass(region);
      });
      this.listenIntent(region, 'pointerdown', () => {
        this.intentPointerRegions.add(region);
        this.setIntentRegionClass(region);
        this.scheduleIntentClear(region, 900);
      });
      this.listenIntent(region, 'pointerup', () => {
        this.intentPointerRegions.delete(region);
        this.scheduleIntentClear(region, 360);
      });
      this.listenIntent(region, 'focusin', () => {
        this.intentFocusedRegions.add(region);
        this.setIntentRegionClass(region);
      });
      this.listenIntent(region, 'focusout', (event) => {
        const nextTarget = event.relatedTarget;
        if (nextTarget && region.contains && region.contains(nextTarget)) return;
        this.intentFocusedRegions.delete(region);
        this.setIntentRegionClass(region);
      });
      this.listenIntent(region, 'input', () => {
        this.intentFocusedRegions.add(region);
        this.setIntentRegionClass(region);
        this.scheduleIntentClear(region, 900);
      });
      this.listenIntent(region, 'keydown', () => {
        this.intentFocusedRegions.add(region);
        this.setIntentRegionClass(region);
      });
    }
  }

  cleanupIntentObservers() {
    const listeners = Array.isArray(this.intentListeners) ? this.intentListeners : [];
    for (const { element, type, listener } of listeners) {
      element.removeEventListener(type, listener);
    }
    this.intentListeners = [];
    const timers = this.intentTimers instanceof Set ? this.intentTimers : new Set();
    for (const timer of timers) clearTimeout(timer);
    this.intentTimers = new Set();
    if (this.intentRegionTimers instanceof Map) this.intentRegionTimers.clear();
    if (this.intentScrollTimer !== null) {
      clearTimeout(this.intentScrollTimer);
      this.intentScrollTimer = null;
    }
    const regions = new Set([
      ...(this.intentPointerRegions instanceof Set ? this.intentPointerRegions : []),
      ...(this.intentFocusedRegions instanceof Set ? this.intentFocusedRegions : []),
      ...(this.intentScrollRegions instanceof Set ? this.intentScrollRegions : []),
    ]);
    for (const region of regions) {
      region.classList.remove('is-intent-active');
    }
    this.intentPointerRegions = new Set();
    this.intentFocusedRegions = new Set();
    this.intentScrollRegions = new Set();
  }

  renderBanners(root) {
    const plugin = this.plugin;
    const session = plugin.session;
    if (!session) return;

    if (plugin.state !== 'online') {
      const banner = root.createDiv({ cls: 'rla-wb-banner is-error' });
      const connectivityCodes = ['network', 'timeout', 'redirect', 'unauthorized', 'forbidden'];
      const disconnected = connectivityCodes.includes(plugin.lastErrorCode);
      const heading = session.authFailed
        ? '服务拒绝了本次令牌'
        : disconnected
          ? '连接已断开'
          : '数据刷新失败，操作已暂停';
      const strong = banner.createEl('strong');
      strong.setText(heading);
      const detail = banner.createDiv({ cls: 'rla-wb-banner-detail' });
      detail.setText(
        plugin.lastSuccessAt
          ? `保留 ${formatTimestamp(plugin.lastSuccessAt)} 的最后成功快照；审批、执行、阅读确认和文件打开已禁用。`
          : '尚无成功快照；审批、执行、阅读确认和文件打开已禁用。',
      );
      if (plugin.lastError) {
        const errorEl = banner.createDiv({ cls: 'rla-wb-banner-detail rla-wb-error-text' });
        errorEl.setText(plugin.lastError);
      }
      if (session.authFailed) {
        const hint = banner.createDiv({ cls: 'rla-wb-banner-detail' });
        hint.setText('令牌只保存在内存中。请断开后重新输入本次服务的令牌。');
      }
      const actions = banner.createDiv({ cls: 'rla-wb-banner-actions' });
      createButton(actions, '重试连接', () => this.runAction(async () => {
        await plugin.readAll(false);
      }), {
        disabled: plugin.busy > 0,
        title: plugin.busy > 0 ? '正在处理上一个请求。' : '重新校验 Vault 标记并读取快照与任务。',
      });
      createButton(actions, '断开并清除令牌', () => this.handleDisconnect(), {
        cls: 'rla-wb-secondary',
        disabled: plugin.busy > 0,
        title: plugin.busy > 0 ? '请等待当前请求结束再断开。' : '清除内存中的令牌；保留上一次成功快照供只读查看。',
      });
    }

    this.renderPublicationCheckBanner(root, session);

    this.renderSourceBanner(root);
    if (plugin.contentLayoutAvailable === false) {
      const banner = root.createDiv({ cls: 'rla-wb-banner is-warning' });
      const strong = banner.createEl('strong');
      strong.setText('Vault 内容目录不完整');
      const detail = banner.createDiv({ cls: 'rla-wb-banner-detail' });
      detail.setText('未找到 Generated、Handwritten、Assets 三个目录，文件导航将不可用。');
    }
  }

  renderPublicationCheckBanner(root, session = this.plugin.session) {
    const plugin = this.plugin;
    const workspaceId = session
      ? session.workspaceId
      : plugin.lastObservedMarkerWorkspaceId;
    if (!workspaceId || (plugin.lastObservedMarkerWorkspaceId
        && plugin.lastObservedMarkerWorkspaceId !== workspaceId)) return;
    const publicationCheck = plugin.getPublicationCheck(workspaceId);
    if (!publicationCheck) return;

    const banner = root.createDiv({ cls: 'rla-wb-banner is-warning' });
    const heading = banner.createEl('strong');
    heading.setText('活动批次待核对');
    const detail = banner.createDiv({ cls: 'rla-wb-banner-detail' });
    const expected = publicationCheck.batchId || '未能从成功任务核实';
    detail.setText(`任务 ${publicationCheck.taskId}（尝试 ${publicationCheck.attemptId || '未提供'}）已成功，计划批次 ${expected} 尚未由只读快照核对。`);
    if (publicationCheck.lastError) {
      banner.createDiv({
        cls: 'rla-wb-banner-detail',
        text: '只读刷新失败；成功发布记录和任务状态仍已保留。',
      });
    }
    if (!session) {
      const reconnect = banner.createDiv({ cls: 'rla-wb-banner-detail' });
      reconnect.setText('请使用上方连接表单重新连接同一工作区，再只读刷新活动批次。');
      return;
    }

    const actions = banner.createDiv({ cls: 'rla-wb-banner-actions' });
    createButton(actions, '只读刷新批次', () => this.runAction(async () => {
      await plugin.readAll(false);
      return plugin.getPublicationCheck(publicationCheck.workspaceId)
        ? '已读取快照与任务；活动批次仍待核对。'
        : '活动批次已核对。';
    }), {
      disabled: plugin.busy > 0 || plugin.state !== 'online',
      title: plugin.busy > 0
        ? '正在处理上一个请求。'
        : plugin.state !== 'online'
          ? '请先恢复同一工作区的连接。'
          : '仅通过 GET 重新读取快照和任务，不刷新来源、不重发发布请求。',
      cls: 'rla-wb-secondary',
    });
  }

  renderSourceBanner(root) {
    const data = this.plugin.data;
    if (!data) return;
    const envelope = data.envelope;
    const status = envelope.sourceStatus;
    if (status === 'fresh' && envelope.snapshot) return;

    const tone = status === 'fresh' ? 'warning' : sourceTone(status) === 'neutral' ? 'warning' : sourceTone(status);
    const banner = root.createDiv({ cls: `rla-wb-banner is-${tone}` });
    const strong = banner.createEl('strong');
    if (status === 'stale') strong.setText('来源已过期');
    else if (status === 'unavailable') strong.setText('来源不可用');
    else if (status === 'fresh') strong.setText('来源刷新成功，但未返回快照');
    else strong.setText('来源状态未知');

    const detail = banner.createDiv({ cls: 'rla-wb-banner-detail' });
    const facts = [];
    if (envelope.refreshedAt) facts.push(`刷新时间 ${formatTimestamp(envelope.refreshedAt)}`);
    if (envelope.attemptedAt) facts.push(`尝试时间 ${formatTimestamp(envelope.attemptedAt)}`);
    facts.push(envelope.snapshot ? '下方显示最近一次成功快照。' : '尚无成功快照。');
    detail.setText(facts.join(' · '));

    if (envelope.error) {
      const errorEl = banner.createDiv({ cls: 'rla-wb-banner-detail rla-wb-error-text' });
      errorEl.setText(envelope.error);
    }

    if (this.plugin.state === 'online') {
      const actions = createIntentRegion(banner, 'rla-wb-banner-actions');
      createButton(actions, '刷新来源', () => this.runAction(async () => {
        await this.plugin.readAll(true);
        const latest = this.plugin.data ? this.plugin.data.envelope.sourceStatus : 'unknown';
        return latest === 'fresh' ? '来源已刷新。' : `刷新请求已返回，来源状态：${sourceStatusLabel(latest)}。`;
      }), {
        disabled: this.plugin.busy > 0,
        title: this.plugin.busy > 0 ? '正在处理上一个请求。' : '重新检查来源。',
        intent: true,
        icon: 'Refresh3',
      });
    }
  }

  renderPendingReceipts(parent, options = {}) {
    const plugin = this.plugin;
    const records = plugin.pendingOperations();
    if (records.length === 0) return;
    const section = createSection(parent, `待核对操作（${records.length}）`);
    const note = section.body.createDiv({ cls: 'rla-wb-note' });
    note.setText(
      '这些请求的响应在本地丢失。原幂等键与请求体只保留在本次 Obsidian 会话内存中；'
      + '重连同一工作区后可先做只读对账，或显式使用原键重放。插件不会自动重发。',
    );
    for (const record of records) {
      const card = section.body.createDiv({ cls: 'rla-wb-pending-card' });
      const title = card.createDiv({ cls: 'rla-wb-conflict-title' });
      let subject;
      if (record.action === 'create') subject = '新任务';
      else if (record.action === 'reading') {
        const paperId = isPlainObject(record.body) && record.body.paper_id
          ? record.body.paper_id
          : '未提供';
        subject = `论文 ${shortId(paperId)}`;
      } else subject = `任务 ${shortId(record.taskId)}`;
      title.setText(`${record.label} · ${subject}`);

      createKvRow(card, '请求', `POST ${record.path}`, { code: true });
      createKvRow(card, '发起时间', formatTimestamp(record.createdAt));
      createKvRow(card, '幂等键', shortId(record.key), { code: true });
      createKvRow(card, '请求体', formatJson(record.body), { pre: true });
      if (Array.isArray(record.candidates) && record.candidates.length > 0) {
        createKvRow(
          card,
          '候选线索',
          `${record.candidates.map((id) => shortId(id)).join('、')}`
            + '（可能由其他客户端创建；只有使用原键重放得到确切回执才结案。）',
        );
      }
      if (Array.isArray(record.clues) && record.clues.length > 0) {
        createKvRow(
          card,
          '候选线索',
          `${record.clues.map((clue) => boundedText(clue, 200)).join('、')}`
            + '（历史事件，不证明本次产物；只有使用原键重放得到确切回执才结案。）',
        );
      }
      if (record.lastError) {
        createKvRow(card, '最后一次错误', boundedText(record.lastError, 500));
      }

      const workspaceMatches = !!(plugin.session
        && plugin.session.workspaceId === record.workspaceId);
      let disabledReason = '';
      if (options.interactive === false) disabledReason = '重新连接后可用。';
      else if (!plugin.session) disabledReason = '尚未连接工作区。';
      else if (!workspaceMatches) disabledReason = '该操作属于其他工作区，当前连接不能核对。';
      else if (plugin.state !== 'online') disabledReason = '连接未处于可用状态，请先重试连接。';
      else if (plugin.busy > 0) disabledReason = '正在处理上一个请求。';
      const enabled = !disabledReason;

      const actions = card.createDiv({ cls: 'rla-wb-button-row' });
      createButton(actions, '查询回执', () => this.runAction(async () => {
        const outcome = await plugin.queryPendingReceipt(record.signature);
        return outcome.settled
          ? '只读对账已确认该操作完成。'
          : `只读对账尚未确认：${outcome.detail}`;
      }), {
        cls: 'rla-wb-secondary',
        disabled: !enabled,
        title: disabledReason || '只读取最新快照与任务，不重发原请求。',
        critical: true,
        icon: 'SearchNormal',
      });
      createButton(actions, '使用原键重放', () => this.openPendingReplay(record), {
        cls: 'rla-wb-danger',
        disabled: !enabled,
        title: disabledReason
          || '以相同方法、路径、请求体和原幂等键再次发送；服务已处理时只返回记录的回执。',
        critical: true,
        icon: 'Refresh3',
      });
    }
  }

  renderConnect(root) {
    this.renderNotice(root);

    const wrap = root.createDiv({ cls: 'rla-wb-connect' });
    const heading = wrap.createEl('h2', { cls: 'rla-wb-connect-title', text: 'RLA Workbench' });
    const card = createSection(wrap, '连接工作区');
    const body = card.body;
    body.classList.add('rla-wb-connect-body');

    const portLabel = body.createEl('label', { cls: 'rla-wb-field-label', text: '服务端口' });
    const portInput = body.createEl('input', { cls: 'rla-wb-input' });
    portInput.type = 'text';
    portInput.inputMode = 'numeric';
    portInput.autocomplete = 'off';
    portInput.spellcheck = false;
    portInput.value = this.draftPort;
    portInput.setAttribute('aria-label', '服务端口');
    portLabel.setAttribute('for', 'rla-wb-port');
    portInput.id = 'rla-wb-port';
    portInput.addEventListener('input', () => {
      this.draftPort = portInput.value;
    });

    const tokenLabel = body.createEl('label', { cls: 'rla-wb-field-label', text: '本次服务令牌' });
    const tokenInput = body.createEl('input', { cls: 'rla-wb-input' });
    tokenInput.type = 'password';
    tokenInput.autocomplete = 'off';
    tokenInput.spellcheck = false;
    tokenInput.value = this.draftToken;
    tokenInput.setAttribute('aria-label', '本次服务令牌');
    tokenLabel.setAttribute('for', 'rla-wb-token');
    tokenInput.id = 'rla-wb-token';
    tokenInput.addEventListener('input', () => {
      this.draftToken = tokenInput.value;
    });

    const onEnter = (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        void this.handleConnect();
      }
    };
    portInput.addEventListener('keydown', onEnter);
    tokenInput.addEventListener('keydown', onEnter);

    const actions = body.createDiv({ cls: 'rla-wb-button-row' });
    createButton(actions, this.plugin.busy > 0 ? '连接中…' : '连接工作区', () => this.handleConnect(), {
      cls: 'rla-wb-primary',
      disabled: this.plugin.busy > 0,
      title: this.plugin.busy > 0 ? '正在连接。' : '校验 Vault 标记并连接 127.0.0.1 上的服务。',
    });

    const security = card.section.createDiv({ cls: 'rla-wb-security' });
    const securityTitle = security.createEl('h3', { cls: 'rla-wb-card-title', text: '安全边界' });
    const list = security.createEl('ul', { cls: 'rla-wb-security-list' });
    for (const text of [
      '令牌只保存在内存中，不写入 Vault、插件数据或日志。',
      '只连接 127.0.0.1 的指定端口，不使用重定向、代理或云端回退。',
      '连接前核对当前 Vault 的 RLA-Workbench.json 标记。',
      '当前版本不写入 Vault，也不修改插件设置。',
    ]) {
      const li = list.createEl('li');
      li.setText(text);
    }

    if (heading && this.plugin.lastError && !this.notice) {
      const error = wrap.createDiv({ cls: 'rla-wb-banner is-error' });
      const errorTextEl = error.createDiv({ cls: 'rla-wb-banner-detail' });
      errorTextEl.setText(this.plugin.lastError);
    }

    if (this.plugin.data) this.renderRetainedSummary(wrap);
  }

  renderRetainedSummary(parent) {
    const data = this.plugin.data;
    const envelope = data ? data.envelope : null;
    if (!envelope) return;
    const snapshot = envelope.snapshot;
    const card = createSection(parent, '上次成功快照（内存保留，只读）', { cls: 'rla-wb-retained' });
    const body = card.body;
    createKvRow(body, '工作区', shortId(envelope.workspaceId));
    createKvRow(body, '最后成功时间', this.plugin.lastSuccessAt ? formatTimestamp(this.plugin.lastSuccessAt) : '未提供');
    createKvRow(body, '来源状态', sourceStatusLabel(envelope.sourceStatus));
    createKvRow(body, '快照版本', snapshot ? (snapshot.version || '未提供') : '未提供', { code: true });

    if (snapshot) {
      const stats = body.createDiv({ cls: 'rla-wb-summary-grid rla-wb-retained-grid' });
      createStat(stats, '论文', snapshot.papers.length, null);
      createStat(stats, '分类', snapshot.categories ? snapshot.categories.length : '未知', null);
      const notes = summarizeNotes(snapshot.papers);
      const attachments = summarizeAttachments(snapshot.papers);
      createStat(stats, '可读手写笔记', notes.available, `缺失 ${notes.missing} · 不可用 ${notes.unavailable} · 未提供 ${notes.unprovided}`);
      createStat(stats, '可用附件', attachments.available, `缺失 ${attachments.missing} · 不可用 ${attachments.unavailable}`);

      const details = body.createEl('details', { cls: 'rla-wb-details' });
      const summary = details.createEl('summary');
      summary.setText(`查看保留的论文列表（${snapshot.papers.length}）`);
      if (snapshot.papers.length === 0) renderEmpty(details, '快照未包含论文。');
      else {
        const ul = details.createEl('ul', { cls: 'rla-wb-retained-list' });
        for (const paper of snapshot.papers) {
          const li = ul.createEl('li');
          li.setText(paper.title || paper.id);
        }
      }
    } else {
      renderEmpty(body, '上次成功响应未包含快照。');
    }

    const note = body.createDiv({ cls: 'rla-wb-note' });
    note.setText('重新连接后可查看完整详情。审批、执行、阅读确认和文件打开在断开状态下不可用。');
  }

  async handleConnect() {
    if (this.plugin.busy > 0) return;
    this.notice = null;
    try {
      await this.plugin.connect({ port: this.draftPort, token: this.draftToken });
      this.draftToken = '';
      if (this.plugin.session) this.draftPort = String(this.plugin.session.port);
      this.routes = [{ name: 'dashboard' }];
    } catch (error) {
      this.notice = { kind: 'error', text: errorText(error) };
    }
    this.render();
  }

  handleDisconnect() {
    const port = this.plugin.session ? this.plugin.session.port : null;
    if (!this.plugin.disconnect()) {
      this.notice = { kind: 'warning', text: '请等待当前请求结束再断开。' };
      this.render();
      return;
    }
    if (port) this.draftPort = String(port);
    this.draftToken = '';
    this.routes = [{ name: 'dashboard' }];
    this.notice = {
      kind: 'info',
      text: '已断开连接，内存中的令牌已清除；上一次成功快照仍只读保留在内存中。',
    };
    this.render();
  }

  async runAction(fn) {
    this.notice = null;
    try {
      const message = await fn();
      if (typeof message === 'string' && message) {
        this.notice = { kind: 'success', text: message };
      }
    } catch (error) {
      this.notice = { kind: 'error', text: errorText(error) };
    }
    this.requestRender(false);
  }

  actionContext() {
    const envelope = this.plugin.data ? this.plugin.data.envelope : null;
    return {
      online: this.plugin.state === 'online',
      busy: this.plugin.busy > 0,
      screenFresh: !!(envelope && envelope.sourceStatus === 'fresh'),
      hasSnapshot: !!(envelope && envelope.snapshot),
      activeBatch: envelope ? envelope.activeBatch : null,
      activeBatchState: envelope ? envelope.activeBatchState || 'missing' : 'missing',
    };
  }

  findPaper(paperId) {
    const snapshot = this.plugin.data ? this.plugin.data.envelope.snapshot : null;
    if (!snapshot) return null;
    return snapshot.papers.find((paper) => paper.id === paperId) || null;
  }

  renderDashboard(parent, snapshotConflictProgress = null) {
    const data = this.plugin.data;
    if (!data) {
      const section = createSection(parent, '文献总览');
      renderEmpty(section.body, '尚无快照数据。');
      return;
    }
    const envelope = data.envelope;
    const snapshot = envelope.snapshot;
    const papers = snapshot ? snapshot.papers : [];
    const tasks = data.tasks;

    const headingRow = parent.createDiv({ cls: 'rla-wb-page-heading' });
    const heading = headingRow.createEl('h2', { text: '文献总览' });
    const sub = headingRow.createDiv({ cls: 'rla-wb-muted' });
    sub.setText(
      `最后成功更新 ${this.plugin.lastSuccessAt ? formatTimestamp(this.plugin.lastSuccessAt) : '未提供'}`,
    );

    if (!snapshot) {
      const section = createSection(parent, '尚无成功快照');
      renderEmpty(section.body, '服务尚未返回快照；不会显示推测的计数或论文。');
      if (envelope.error) {
        const errorEl = section.body.createDiv({ cls: 'rla-wb-error-text' });
        errorEl.setText(envelope.error);
      }
      this.renderTasksOverview(parent, data, snapshotConflictProgress);
      renderWarnings(parent, '刷新与任务提示', envelope.warnings.concat(data.taskWarnings));
      return;
    }

    const notes = summarizeNotes(papers);
    const attachments = summarizeAttachments(papers);
    const reading = summarizeReading(envelope.reading, papers);
    const partialCount = papers.filter((paper) => paper.partial).length;
    const taskCounts = countTasks(tasks);

    const stats = parent.createDiv({ cls: 'rla-wb-summary-grid' });
    createStat(
      stats,
      '唯一论文',
      papers.length,
      typeof snapshot.counts.papers !== 'number' || snapshot.counts.papers === papers.length
        ? null
        : `服务计数 ${snapshot.counts.papers}`,
      'neutral',
    );
    createStat(
      stats,
      '分类',
      snapshot.categories ? snapshot.categories.length : '未知',
      null,
      'neutral',
    );
    const noteHintParts = [];
    if (notes.missing) noteHintParts.push(`缺失 ${notes.missing}`);
    if (notes.unavailable) noteHintParts.push(`不可用 ${notes.unavailable}`);
    if (notes.unknown) noteHintParts.push(`未知 ${notes.unknown}`);
    if (notes.unprovided) noteHintParts.push(`未提供 ${notes.unprovided}`);
    createStat(
      stats,
      '可读手写笔记',
      notes.available,
      noteHintParts.length ? noteHintParts.join(' · ') : null,
      notes.missing ? 'error' : notes.unavailable || notes.unknown ? 'warning' : notes.available ? 'success' : 'neutral',
    );
    const attachmentHintParts = [];
    if (attachments.missing) attachmentHintParts.push(`缺失 ${attachments.missing}`);
    if (attachments.unavailable) attachmentHintParts.push(`不可用 ${attachments.unavailable}`);
    if (attachments.unknown) attachmentHintParts.push(`未知 ${attachments.unknown}`);
    if (attachments.not_expected) attachmentHintParts.push(`未预设 ${attachments.not_expected}`);
    if (attachments.unprovidedPapers) attachmentHintParts.push(`未提供 ${attachments.unprovidedPapers} 篇`);
    createStat(
      stats,
      '可用附件',
      attachments.available,
      attachmentHintParts.length
        ? attachmentHintParts.join(' · ')
        : null,
      attachments.missing
        ? 'warning'
        : attachments.unavailable || attachments.unknown
          ? 'warning'
          : attachments.available
            ? 'success'
            : 'neutral',
      { hintTone: attachments.missing ? 'warning' : null },
    );
    createStat(
      stats,
      '已确认阅读',
      reading.confirmed,
      `已读 ${reading.read} · 精读 ${reading.deepRead} · 未确认 ${reading.unconfirmed}`,
      reading.confirmed ? 'success' : 'neutral',
      { progress: { current: reading.confirmed, max: papers.length } },
    );
    createStat(
      stats,
      '部分结果',
      partialCount,
      null,
      partialCount ? 'warning' : 'neutral',
    );
    createStat(
      stats,
      '任务',
      taskCounts.total,
      `待批准 ${taskCounts.awaitingApproval} · 待核验 ${taskCounts.needsReview} · 失败 ${taskCounts.failed}`,
      taskCounts.failed ? 'error' : taskCounts.needsReview || taskCounts.awaitingApproval ? 'warning' : 'neutral',
      { hintTone: taskCounts.awaitingApproval ? 'warning' : null },
    );

    renderWarnings(parent, '刷新与任务提示', envelope.warnings.concat(data.taskWarnings));

    this.renderCategories(parent, snapshot);
    this.renderPapersSection(parent, papers);
    this.renderTasksOverview(parent, data, snapshotConflictProgress);
  }

  renderCategories(parent, snapshot) {
    const section = createSection(parent, '分类');
    const categories = snapshot.categories;
    if (categories === null) {
      renderEmpty(section.body, '服务未提供分类。');
      return;
    }
    if (categories.length === 0) {
      renderEmpty(section.body, '快照未包含分类。');
      return;
    }
    const grid = section.body.createDiv({ cls: 'rla-wb-category-grid' });
    const knownIds = new Set(snapshot.papers.map((paper) => paper.id));
    categories.forEach((category, index) => {
      const card = grid.createDiv({ cls: 'rla-wb-category' });
      card.dataset.tone = ['blue', 'violet', 'green'][index % 3];
      const button = card.createEl('button', { cls: 'rla-wb-category-button' });
      button.type = 'button';
      const nameEl = button.createEl('span', { cls: 'rla-wb-category-name' });
      nameEl.setText(category.name || '未命名分类');
      const uniqueIds = new Set(category.paperIds);
      const countEl = button.createEl('span', { cls: 'rla-wb-category-count' });
      countEl.setText(`${uniqueIds.size} 篇`);
      button.addEventListener('click', () => {
        this.routes.push({ name: 'category', index });
        this.notice = null;
        this.render();
      });
      let missing = 0;
      for (const paperId of uniqueIds) {
        if (!knownIds.has(paperId)) missing += 1;
      }
      if (missing > 0) {
        createBadge(card, `含 ${missing} 个未知引用`, 'warning');
      }
    });
  }

  renderPapersSection(parent, papers) {
    const section = createSection(parent, `文献（${papers.length}）`);
    if (papers.length === 0) {
      renderEmpty(section.body, '快照未包含论文。');
      return;
    }
    this.renderPapersTable(section.body, papers, {
      search: true,
      emptyText: '快照未包含论文。',
    });
  }

  renderPapersTable(container, papers, options = {}) {
    if (options.search) {
      const searchRow = container.createDiv({ cls: 'rla-wb-search' });
      const label = searchRow.createEl('label', { cls: 'rla-wb-field-label', text: '筛选' });
      const input = searchRow.createEl('input', { cls: 'rla-wb-input' });
      input.type = 'search';
      input.placeholder = '标题、作者、年份、DOI、标识或分类';
      input.value = this.search;
      input.spellcheck = false;
      input.setAttribute('aria-label', '筛选论文');
      label.setAttribute('for', 'rla-wb-search');
      input.id = 'rla-wb-search';
      input.addEventListener('input', () => {
        this.search = input.value;
        applyFilter();
      });
    }

    const { table, tbody } = createTable(container, [
      '论文',
      '分类',
      '阅读',
      '手写笔记',
      '附件',
      '部分',
      'Agent 任务',
    ]);
    table.classList.add('rla-wb-paper-table');

    const rows = [];
    for (const paper of papers) {
      const row = tbody.createEl('tr');
      const searchParts = [
        paper.title || '',
        paper.id,
        paper.authors || '',
        paper.year || '',
        paper.doi || '',
        paper.citationKey || '',
        ...(paper.categories || []),
      ];
      row.dataset.search = searchParts.join(' ').toLowerCase();

      const titleCell = setCellLabel(row.createEl('td', { cls: 'rla-wb-title-cell' }), '论文');
      const titleButton = titleCell.createEl('button', { cls: 'rla-wb-link rla-wb-title-button' });
      titleButton.type = 'button';
      titleButton.setText(paper.title || '（未提供标题）');
      titleButton.addEventListener('click', () => {
        this.routes.push({ name: 'paper', paperId: paper.id });
        this.notice = null;
        this.render();
      });
      const sub = titleCell.createDiv({ cls: 'rla-wb-row-sub' });
      const inlineMeta = [];
      if (paper.authors) {
        inlineMeta.push({ text: boundedText(paper.authors, 180), cls: 'rla-wb-row-authors' });
      }
      if (paper.year) inlineMeta.push({ text: String(paper.year), cls: 'rla-wb-row-year' });
      inlineMeta.push({ text: paper.id, cls: 'rla-wb-row-id', code: true });
      inlineMeta.forEach((part, index) => {
        if (index > 0) sub.createSpan({ cls: 'rla-wb-row-separator', text: '·' });
        const metaPart = sub.createEl(part.code ? 'code' : 'span', {
          cls: `${part.code ? 'rla-wb-code ' : ''}${part.cls}`,
        });
        metaPart.setText(part.text);
      });
      if (paper.partial) createBadge(sub, '部分', 'warning');

      const categoriesCell = setCellLabel(row.createEl('td', { cls: 'rla-wb-categories-cell' }), '分类');
      if (paper.categories === null) {
        const muted = categoriesCell.createSpan({ cls: 'rla-wb-muted', text: '未提供' });
      } else if (paper.categories.length === 0) {
        categoriesCell.createSpan({ cls: 'rla-wb-muted', text: '无' });
      } else {
        for (const category of paper.categories.slice(0, 3)) {
          createBadge(categoriesCell, category, 'neutral');
        }
        if (paper.categories.length > 3) {
          categoriesCell.createSpan({ cls: 'rla-wb-muted', text: `+${paper.categories.length - 3}` });
        }
      }

      const readingCell = setCellLabel(row.createEl('td'), '阅读');
      const readingStatus = this.plugin.data ? this.plugin.data.envelope.reading[paper.id] : null;
      createBadge(readingCell, readingLabel(readingStatus), readingTone(readingStatus));

      const noteCell = setCellLabel(row.createEl('td'), '手写笔记');
      const noteSummary = noteStatusSummary(paper.note);
      createBadge(noteCell, noteSummary.text, noteSummary.tone);

      const attachmentCell = setCellLabel(row.createEl('td'), '附件');
      const attachmentSummary = attachmentStatusSummary(paper.attachments);
      createBadge(attachmentCell, attachmentSummary.text, attachmentSummary.tone);

      const partialCell = setCellLabel(row.createEl('td'), '部分');
      if (paper.partial) createBadge(partialCell, '是', 'warning');
      else partialCell.createSpan({ cls: 'rla-wb-muted', text: '—' });

      const taskCell = setCellLabel(row.createEl('td'), 'Agent 任务');
      const paperTasks = this.plugin.tasksForPaper(paper.id);
      const latest = paperTasks[0] || null;
      const summary = taskCell.createDiv({ cls: 'rla-wb-task-summary' });
      summary.setText(`${paperTasks.length} 项 · ${latest ? taskStatusLabel(latest.status) : '无任务'}`);
      if (paperTasks.length === 0) {
        summary.classList.add('rla-wb-muted');
      } else {
        const actionRegion = createIntentRegion(taskCell, 'rla-wb-task-actions');
        createButton(actionRegion, '查看', () => {
          this.routes.push({ name: 'paper', paperId: paper.id });
          this.notice = null;
          this.render();
        }, {
          cls: 'rla-wb-link',
          title: '查看该论文的任务状态',
          intent: true,
        });
      }

      rows.push(row);
    }

    const noDataRow = tbody.createEl('tr');
    const noDataCell = noDataRow.createEl('td', { attr: { colspan: '7' } });
    renderEmpty(noDataCell, options.emptyText || '没有可显示的论文。');
    const noMatchRow = tbody.createEl('tr', { cls: 'is-hidden' });
    const noMatchCell = noMatchRow.createEl('td', { attr: { colspan: '7' } });
    renderEmpty(noMatchCell, '没有匹配当前筛选的论文。');

    const applyFilter = () => {
      const query = options.search ? (this.search || '').trim().toLowerCase() : '';
      let visible = 0;
      for (const row of rows) {
        const matches = !query || row.dataset.search.includes(query);
        row.classList.toggle('is-hidden', !matches);
        if (matches) visible += 1;
      }
      const hasRows = rows.length > 0;
      noDataRow.classList.toggle('is-hidden', hasRows);
      noMatchRow.classList.toggle('is-hidden', !(hasRows && visible === 0));
    };
    applyFilter();
  }

  renderTasksOverview(parent, data, snapshotConflictProgress = null) {
    const section = createSection(parent, '任务概览', { action: true });
    const tasks = data.tasks;
    const counts = countTasks(tasks);
    const envelope = data.envelope;
    if (envelope.activeBatch) {
      const batch = section.body.createDiv({ cls: 'rla-wb-note' });
      batch.setText(`活动批次：${envelope.activeBatch}`);
    }
    if (tasks.length === 0) {
      renderEmpty(section.body, '尚无任务。');
    } else {
      const chips = section.body.createDiv({ cls: 'rla-wb-chips' });
      const pairs = [
        ['待批准', counts.awaitingApproval, 'warning'],
        ['执行中', counts.running, 'info'],
        ['待核验', counts.needsReview, 'warning'],
        ['失败', counts.failed, 'error'],
        ['部分', counts.partial, 'warning'],
        ['成功', counts.succeeded, 'success'],
        ['已取消', counts.cancelled, 'neutral'],
        ['未知', counts.unknown, 'neutral'],
      ];
      for (const [label, count, tone] of pairs) {
        if (count > 0) createBadge(chips, `${label} ${count}`, tone);
      }
      const list = section.body.createDiv({ cls: 'rla-wb-task-list' });
      const paperTitles = new Map();
      if (envelope.snapshot) {
        for (const paper of envelope.snapshot.papers) paperTitles.set(paper.id, paper.title || paper.id);
      }
      for (const task of tasks.slice(0, 5)) {
        const row = list.createDiv({ cls: 'rla-wb-task-row' });
        const button = row.createEl('button', { cls: 'rla-wb-link' });
        button.type = 'button';
        const paperLabel = task.paperId ? (paperTitles.get(task.paperId) || shortId(task.paperId)) : '无特定论文';
        button.setText(`${kindLabel(task.kind)} · ${taskStatusLabel(task.status)} · ${paperLabel}`);
        button.addEventListener('click', () => {
          this.routes.push({ name: 'task', taskId: task.id });
          this.notice = null;
          this.render();
        });
      }
      if (tasks.length > 5) {
        const more = section.body.createDiv({ cls: 'rla-wb-muted' });
        more.setText(`其余 ${tasks.length - 5} 项请在任务中心查看。`);
      }
    }
    createButton(section.actionEl, '打开任务中心', () => {
      this.routes = [{ name: 'tasks' }];
      this.notice = null;
      this.render();
    }, {
      cls: 'rla-wb-secondary',
      title: '查看全部任务',
    });
    if (envelope.conflicts.length > 0) {
      this.renderConflicts(section.body, envelope.conflicts, snapshotConflictProgress);
    }
  }

  renderConflicts(parent, conflicts, reviewProgress = null) {
    if (!conflicts || conflicts.length === 0) return;
    const banner = parent.createDiv({ cls: 'rla-wb-banner is-warning' });
    const strong = banner.createEl('strong');
    strong.setText('服务报告冲突');
    const detail = banner.createDiv({ cls: 'rla-wb-banner-detail' });
    detail.setText(`${conflicts.length} 项只读对账冲突。`);
    const list = banner.createEl('ul', { cls: 'rla-wb-conflict-list' });
    list.setAttribute('data-review-snapshot-conflicts', 'true');
    renderPagedItems(list, conflicts, (conflict, index) => {
      const li = list.createEl('li');
      renderConflictRecord(li, conflict, (value) => this.copyText(value), {
        reviewIndex: index,
        reviewAttribute: 'data-review-snapshot-conflict-index',
        open: !!(reviewProgress && reviewProgress.openConflictDiffs.includes(index)),
      });
    }, {
      initialCount: reviewProgress ? reviewProgress.displayedConflicts : PLAN_FILES_PAGE_SIZE,
      paginationParent: banner,
      paginationClass: 'rla-wb-snapshot-conflict-pagination',
      buttonClass: 'rla-wb-snapshot-conflict-pagination-button',
      onDisplayed: (count) => {
        if (reviewProgress) reviewProgress.displayedConflicts = count;
      },
    });
  }

  renderIntake(parent) {
    const intake = this.plugin.intake || emptyIntakeState();
    const draftScope = intake.availability === 'bound'
      && intake.workspaceId && intake.intakeId
      ? `${intake.workspaceId}\u0000${intake.intakeId}`
      : null;
    if (draftScope && this.intakeDraftScope && draftScope !== this.intakeDraftScope) {
      this.intakeDraft = emptyIntakeDraft();
      this.openIntakePlanIds.clear();
    }
    if (draftScope) this.intakeDraftScope = draftScope;
    const headingRow = parent.createDiv({ cls: 'rla-wb-page-heading rla-wb-intake-heading' });
    headingRow.createEl('h2', { text: '导入' });
    createButton(headingRow, '刷新导入状态', () => this.runAction(async () => (
      this.plugin.refreshIntake()
    )), {
      cls: 'rla-wb-secondary',
      disabled: this.plugin.busy > 0 || this.plugin.state !== 'online',
      title: this.plugin.state !== 'online' ? '连接在线后才能读取 P2 状态。' : '只读重载导入库身份、Inbox 列表、计划和回执。',
      icon: 'Refresh3',
      attr: { 'data-intake-control': 'refresh' },
    });

    if (intake.availability !== 'bound') {
      const section = createSection(parent, 'P2 导入库');
      if (intake.availability === 'unbound') {
        renderEmpty(section.body, '当前服务未绑定 P2 导入库。此页面保持只读；旧版 P1 服务仍可正常使用。');
      } else if (intake.availability === 'error' || intake.availability === 'invalid') {
        const warning = section.body.createDiv({ cls: 'rla-wb-banner is-warning' });
        warning.createDiv({ cls: 'rla-wb-banner-detail', text: intake.error || '导入库身份尚未核验，所有导入操作均已隐藏。' });
      } else {
        renderEmpty(section.body, '连接后将只读查询是否绑定了 P2 合成导入库。');
      }
      const note = section.body.createDiv({ cls: 'rla-wb-note' });
      note.setText('绑定状态只通过 GET /v1/intake 判断；不会自动初始化或切换导入库。');
      return;
    }

    const summary = createSection(parent, '目标导入库');
    const status = summary.body.createDiv({ cls: 'rla-wb-intake-status', attr: { role: 'status', 'aria-live': 'polite' } });
    createKvRow(status, '工作区 ID', intake.workspaceId || '未提供', { code: true });
    createKvRow(status, '导入库 ID', intake.intakeId || '未提供', { code: true });
    createKvRow(status, '暂停', intake.paused ? '是' : '否');
    createKvRow(status, '恢复状态', intake.restoreState || '未提供');
    createKvRow(status, '已有分类', intake.categories.length ? intake.categories.join('、') : '无');
    if (intake.refreshedAt) createKvRow(status, '只读刷新时间', formatTimestamp(intake.refreshedAt));
    if (intakeWriteBlocked(intake)) {
      const warning = summary.body.createDiv({ cls: 'rla-wb-banner is-warning' });
      warning.createDiv({
        cls: 'rla-wb-banner-detail',
        text: '导入库暂停或处于恢复状态。候选、冻结、批准、执行和对账写入均已禁用。',
      });
    }
    if (intake.error) {
      const error = summary.body.createDiv({ cls: 'rla-wb-banner is-warning' });
      error.createDiv({ cls: 'rla-wb-banner-detail', text: `最近一次只读导入刷新失败：${intake.error}` });
    }

    this.renderIntakeForm(parent, intake);
    this.renderIntakeRecordSelection(parent, intake);
    this.renderIntakePending(parent);
    if (intake.candidate) this.renderIntakeCandidate(parent, intake, intake.candidate);
    this.renderIntakePlans(parent, intake);
  }

  renderIntakeForm(parent, intake) {
    const section = createSection(parent, '生成候选');
    const body = section.body;
    const draft = this.intakeDraft;
    if (draft.pdfName && !intake.inputs.pdfNames.includes(draft.pdfName)) draft.pdfName = '';
    if (draft.cslName && !intake.inputs.cslNames.includes(draft.cslName)) {
      draft.cslName = '';
      draft.index = '';
    }
    const online = this.plugin.state === 'online';
    const paused = intakeWriteBlocked(intake);
    const locked = this.plugin.busy > 0 || !online || paused;
    let indexInput = null;
    let refreshFormState = () => {};
    const options = (values, placeholder) => [
      { value: '', label: placeholder },
      ...values.map((value) => ({ value, label: value })),
    ];
    const makeSelect = (id, labelText, values, value, onChange, disabled = false) => {
      const label = body.createEl('label', { cls: 'rla-wb-field-label', text: labelText });
      const select = body.createEl('select', { cls: 'rla-wb-input rla-wb-intake-select' });
      select.id = id;
      select.setAttribute('aria-label', labelText);
      select.setAttribute('data-intake-control', id);
      label.setAttribute('for', id);
      for (const optionValue of values) {
        const option = select.createEl('option', { text: optionValue.label });
        option.value = optionValue.value;
      }
      select.value = value;
      select.disabled = disabled;
      const update = () => {
        onChange(select.value);
        refreshFormState();
      };
      select.addEventListener('change', update);
      select.addEventListener('input', update);
      return select;
    };
    const makeTextInput = (id, labelText, value, onInput, optionsValue = {}) => {
      const label = body.createEl('label', { cls: 'rla-wb-field-label', text: labelText });
      const input = body.createEl('input', { cls: `rla-wb-input${optionsValue.code ? ' rla-wb-code' : ''}` });
      input.id = id;
      input.type = optionsValue.type || 'text';
      input.autocomplete = 'off';
      input.spellcheck = false;
      input.value = value;
      if (optionsValue.placeholder) input.placeholder = optionsValue.placeholder;
      if (optionsValue.min != null) input.min = String(optionsValue.min);
      input.disabled = locked;
      input.setAttribute('aria-label', labelText);
      input.setAttribute('data-intake-control', id);
      label.setAttribute('for', id);
      const update = () => {
        onInput(input.value);
        refreshFormState();
      };
      input.addEventListener('input', update);
      input.addEventListener('change', update);
      return input;
    };

    const pdfSelect = makeSelect(
      'rla-wb-intake-pdf',
      'Inbox PDF（二选一）',
      options(intake.inputs.pdfNames, intake.inputs.pdfNames.length ? '选择 PDF' : 'Inbox 没有 PDF'),
      draft.pdfName,
      (value) => { draft.pdfName = value; },
      locked || intake.inputs.pdfNames.length === 0,
    );
    const doiInput = makeTextInput('rla-wb-intake-doi', 'DOI（二选一）', draft.doi, (value) => { draft.doi = value; }, {
      placeholder: '10.… 或 doi.org URL',
    });
    const cslSelect = makeSelect(
      'rla-wb-intake-csl',
      '可选 CSL JSON',
      options(intake.inputs.cslNames, intake.inputs.cslNames.length ? '不使用 CSL' : 'Inbox 没有 CSL JSON'),
      draft.cslName,
      (value) => {
        draft.cslName = value;
        if (!value) {
          draft.index = '';
          if (indexInput) indexInput.value = '';
        }
        if (indexInput) indexInput.disabled = locked || !value;
      },
      locked || intake.inputs.cslNames.length === 0,
    );
    indexInput = makeTextInput('rla-wb-intake-index', 'CSL 零基索引（选择 CSL 时必填）', draft.index, (value) => { draft.index = value; }, {
      type: 'number',
      min: 0,
    });
    indexInput.disabled = locked || !draft.cslName;
    makeSelect('rla-wb-intake-version', '版别', [
      { value: 'unknown', label: '未知' },
      { value: 'preprint', label: '预印本' },
      { value: 'accepted_manuscript', label: '作者接收稿' },
      { value: 'published', label: '已发表' },
    ], draft.version, (value) => { draft.version = value; }, locked);
    makeTextInput('rla-wb-intake-edition', '版次（可选）', draft.edition, (value) => { draft.edition = value; });

    const hintsLabel = body.createEl('label', { cls: 'rla-wb-field-label', text: '分类线索（每行一个，可选）' });
    const hints = body.createEl('textarea', { cls: 'rla-wb-input rla-wb-intake-textarea' });
    hints.id = 'rla-wb-intake-category-hints';
    hints.value = draft.categoryHints;
    hints.disabled = locked;
    hints.setAttribute('aria-label', '分类线索（每行一个，可选）');
    hints.setAttribute('data-intake-control', hints.id);
    hintsLabel.setAttribute('for', hints.id);
    hints.addEventListener('input', () => { draft.categoryHints = hints.value; });

    if (intake.inputs.truncated) {
      body.createDiv({ cls: 'rla-wb-note', text: 'Inbox 文件列表已截断；请从当前列出的直属文件中选择。' });
    }
    if (intake.inputs.pdfNames.length === 0 && intake.inputs.cslNames.length === 0) {
      body.createDiv({ cls: 'rla-wb-note', text: '当前 Inbox 列表为空；仍可使用 DOI 输入生成候选。' });
    }

    const actions = body.createDiv({ cls: 'rla-wb-button-row' });
    let scanReasonEl = null;
    const scanButton = createButton(actions, '生成候选', () => this.runAction(async () => {
      const categoryHints = draft.categoryHints.split(/\r?\n/).map((value) => value.trim()).filter(Boolean);
      await this.plugin.scanIntake({ ...draft, categoryHints });
      return '候选已生成；请核对字段、来源指纹、分类与重复线索。';
    }), {
      cls: 'rla-wb-primary',
      disabled: true,
      title: '请选择一个 Inbox PDF 或填写 DOI。',
      attr: { 'data-intake-control': 'scan' },
    });
    scanReasonEl = body.createDiv({ cls: 'rla-wb-control-reason' });
    refreshFormState = () => {
      const selectedFile = pdfSelect.value && intake.inputs.pdfNames.includes(pdfSelect.value);
      const doiEntered = typeof doiInput.value === 'string' && doiInput.value.trim().length > 0;
      const exactlyOneSource = !!selectedFile !== doiEntered;
      const cslValue = cslSelect.value || '';
      const indexValue = Number(indexInput.value);
      const indexValid = !cslValue || (intake.inputs.cslNames.includes(cslValue)
        && indexInput.value !== '' && Number.isInteger(indexValue) && indexValue >= 0);
      const reason = locked
        ? (paused ? '导入库暂停或正在恢复。' : this.plugin.busy > 0 ? '已有请求正在处理。' : '连接在线后才能扫描。')
        : !exactlyOneSource
          ? '请选择一个当前 Inbox PDF，或只填写 DOI。'
          : !indexValid
            ? 'CSL 文件和非负零基索引必须成对提供。'
            : '';
      scanButton.disabled = !!reason;
      scanButton.title = reason || '只使用当前 Inbox 直属文件或显式 DOI；不读取网络元数据。';
      scanButton.setAttribute('aria-label', reason || '生成候选');
      scanReasonEl.setText(reason);
    };
    refreshFormState();
  }

  renderIntakeRecordSelection(parent, intake) {
    const operations = Array.isArray(intake.planOperations) ? intake.planOperations : ['create'];
    const supportsUpdate = operations.includes('update');
    const supportsAttachment = operations.includes('link-attachment');
    if (!supportsUpdate && !supportsAttachment) return;

    const section = createSection(parent, '选择已有书目');
    const body = section.body;
    body.createDiv({
      cls: 'rla-wb-note',
      text: '选择会读取所选记录的当前详情。刷新列表或详情后，请重新核对记录 ID、修订和摘要；冻结请求绑定所显示的版本。',
    });
    const listActions = body.createDiv({ cls: 'rla-wb-button-row' });
    createButton(listActions, '刷新记录列表', () => this.runAction(async () => (
      this.plugin.refreshIntakeRecords()
    )), {
      cls: 'rla-wb-secondary',
      disabled: this.plugin.busy > 0 || this.plugin.state !== 'online',
      title: '只 GET 当前双库身份下的第一批记录。',
      attr: { 'data-intake-control': 'records-refresh' },
    });

    if (intake.recordsError) {
      const warning = body.createDiv({ cls: 'rla-wb-banner is-warning' });
      warning.createDiv({ cls: 'rla-wb-banner-detail', text: `已有书目列表不可用：${intake.recordsError}` });
    }
    const records = Array.isArray(intake.records) ? intake.records : [];
    if (!records.length) {
      renderEmpty(body, intake.recordsError ? '列表读取失败；不会沿用旧的记录选择。' : '当前记录列表为空。');
      return;
    }

    const selectLabel = body.createEl('label', { cls: 'rla-wb-field-label', text: '已有书目（按记录 ID 升序）' });
    const recordSelect = body.createEl('select', { cls: 'rla-wb-input rla-wb-intake-select' });
    recordSelect.id = 'rla-wb-intake-record';
    recordSelect.setAttribute('aria-label', '已有书目（按记录 ID 升序）');
    recordSelect.setAttribute('data-intake-control', 'record');
    selectLabel.setAttribute('for', recordSelect.id);
    const placeholder = recordSelect.createEl('option', { text: '清除选择或选择一条书目' });
    placeholder.value = '';
    for (const row of records) {
      const title = row.title || '（无标题）';
      const category = Array.isArray(row.category) ? row.category.join('、') : (row.category || '未分类');
      const version = row.version && row.version.kind
        ? `${row.version.kind}${row.version.edition ? ` (${row.version.edition})` : ''}`
        : '版别未知';
      const option = recordSelect.createEl('option', {
        text: `${boundedText(title, 140)} · ${row.recordId} · r${row.revision} · ${version} · ${boundedText(category, 100)}`,
      });
      option.value = row.recordId;
    }
    const selected = intake.selectedRecord || null;
    recordSelect.value = selected ? selected.recordId : '';
    recordSelect.disabled = this.plugin.busy > 0 || this.plugin.state !== 'online';
    recordSelect.addEventListener('change', () => this.runAction(async () => (
      this.plugin.selectIntakeRecord(recordSelect.value)
    )));

    if (intake.recordsNextAfter) {
      createButton(body, '加载更多书目', () => this.runAction(async () => (
        this.plugin.loadMoreIntakeRecords()
      )), {
        cls: 'rla-wb-secondary',
        disabled: this.plugin.busy > 0 || this.plugin.state !== 'online',
        title: '只读取当前游标后的下一页，最多 100 条。',
        attr: { 'data-intake-control': 'records-next' },
      });
    }

    if (!selected) return;
    const recordCard = body.createDiv({ cls: 'rla-wb-intake-record' });
    recordCard.createEl('h3', { text: selected.detail?.title || selected.row.title || '所选书目' });
    createKvRow(recordCard, '记录 ID', selected.recordId, { code: true });
    createKvRow(recordCard, '所选列表修订', selected.row.revision);
    createHashKvRow(recordCard, '所选列表记录 SHA-256', selected.row.recordSha256, (value) => this.copyText(value));

    const refreshActions = recordCard.createDiv({ cls: 'rla-wb-button-row' });
    createButton(refreshActions, '刷新所选记录详情', () => this.runAction(async () => (
      this.plugin.refreshSelectedIntakeRecord()
    )), {
      cls: 'rla-wb-secondary',
      disabled: this.plugin.busy > 0 || this.plugin.state !== 'online',
      title: '只 GET 当前所选记录；刷新后请重新核对新的修订和摘要。',
      attr: { 'data-intake-control': 'record-refresh' },
    });

    if (selected.loading) {
      recordCard.createDiv({ cls: 'rla-wb-muted', text: '正在读取所选书目详情…' });
    }
    if (selected.error) {
      const warning = recordCard.createDiv({ cls: 'rla-wb-banner is-warning' });
      warning.createDiv({ cls: 'rla-wb-banner-detail', text: selected.error });
    }
    if (selected.stale) {
      const warning = recordCard.createDiv({ cls: 'rla-wb-banner is-warning' });
      warning.createDiv({
        cls: 'rla-wb-banner-detail',
        text: '列表与详情的修订或 SHA-256 不一致。更新与附件计划已禁用；刷新所选记录后重新审阅当前版本。',
      });
    }

    const detail = selected.detail;
    if (!detail) return;
    createKvRow(recordCard, '当前修订', detail.revision);
    createHashKvRow(recordCard, '当前记录 SHA-256', detail.recordSha256, (value) => this.copyText(value));
    createKvRow(recordCard, 'DOI', detail.doi);
    createKvRow(recordCard, '分类', detail.category);
    createKvRow(recordCard, '版别与版次', detail.version);
    createKvRow(recordCard, '附件数量', `${detail.attachments.length} / 摘要 ${detail.attachmentCount}`);
    if (!detail.displayComplete) {
      const warning = recordCard.createDiv({ cls: 'rla-wb-banner is-warning' });
      warning.createDiv({
        cls: 'rla-wb-banner-detail',
        text: detail.displayProblem || '书目详情无法完整且安全显示；更新与附件计划已禁用。',
      });
    } else {
      const fields = recordCard.createDiv({ cls: 'rla-wb-intake-evidence' });
      fields.createEl('h3', { text: '当前完整书目字段' });
      const pre = fields.createEl('pre', { cls: 'rla-wb-pre rla-wb-intake-json' });
      pre.setText(formatPlanJson(detail.fields).text);
      if (detail.attachments.length) {
        const attachments = recordCard.createDiv({ cls: 'rla-wb-intake-evidence' });
        attachments.createEl('h3', { text: '当前附件关系' });
        for (const item of detail.attachments) {
          const row = attachments.createDiv({ cls: 'rla-wb-intake-source' });
          createKvRow(row, '角色', item.role === 'pdf' ? '原文 PDF' : '补充材料 SI');
          createKvRow(row, '来源文件名', item.source_name);
          createKvRow(row, '大小', formatByteCount(item.bytes));
          createHashKvRow(row, '源 SHA-256', item.sha256, (value) => this.copyText(value));
          if (item.package_path) createKvRow(row, '附件包相对路径', item.package_path, { code: true });
        }
      }
    }

    if (!supportsAttachment) return;
    const controls = recordCard.createDiv({ cls: 'rla-wb-intake-attachment-controls' });
    const roleLabel = controls.createEl('label', { cls: 'rla-wb-field-label', text: '附件角色' });
    const roleSelect = controls.createEl('select', { cls: 'rla-wb-input rla-wb-intake-select' });
    roleSelect.id = 'rla-wb-intake-attachment-role';
    roleSelect.setAttribute('aria-label', '附件角色');
    roleSelect.setAttribute('data-intake-control', 'attachment-role');
    roleLabel.setAttribute('for', roleSelect.id);
    for (const [value, label] of [['pdf', '原文 PDF'], ['si', '补充材料 SI']]) {
      const option = roleSelect.createEl('option', { text: label });
      option.value = value;
    }
    roleSelect.value = this.intakeDraft.attachmentRole || 'pdf';
    roleSelect.disabled = this.plugin.busy > 0 || this.plugin.state !== 'online' || intakeWriteBlocked(intake);

    const fileLabel = controls.createEl('label', { cls: 'rla-wb-field-label', text: 'Inbox 附件文件' });
    const fileSelect = controls.createEl('select', { cls: 'rla-wb-input rla-wb-intake-select' });
    fileSelect.id = 'rla-wb-intake-attachment-file';
    fileSelect.setAttribute('aria-label', 'Inbox 附件文件');
    fileSelect.setAttribute('data-intake-control', 'attachment-file');
    fileLabel.setAttribute('for', fileSelect.id);
    const availableNames = () => {
      const all = intake.inputs.attachmentNames || [];
      return roleSelect.value === 'pdf'
        ? all.filter((name) => name.toLowerCase().endsWith('.pdf'))
        : all;
    };
    const refreshFiles = () => {
      const available = availableNames();
      const oldValue = this.intakeDraft.attachmentName || '';
      fileSelect.empty();
      const emptyOption = fileSelect.createEl('option', {
        text: available.length ? '选择 Inbox 文件' : '当前角色没有可选 Inbox 文件',
      });
      emptyOption.value = '';
      for (const name of available) {
        const option = fileSelect.createEl('option', { text: name });
        option.value = name;
      }
      const nextValue = available.includes(oldValue) ? oldValue : '';
      if (nextValue !== oldValue) this.intakeDraft.attachmentName = '';
      fileSelect.value = nextValue;
      fileSelect.disabled = this.plugin.busy > 0 || this.plugin.state !== 'online'
        || intakeWriteBlocked(intake) || available.length === 0;
      refreshLinkState();
    };
    let linkReason = '';
    const linkActions = controls.createDiv({ cls: 'rla-wb-button-row' });
    const linkButton = createButton(linkActions, '冻结附件关联计划', () => this.runAction(async () => {
      await this.plugin.linkIntakeAttachmentPlan(selected.recordId, fileSelect.value, roleSelect.value);
      return '附件关联计划已冻结；请核对角色、来源指纹、目标修订和附件包摘要。';
    }), {
      cls: 'rla-wb-primary',
      disabled: true,
      title: '请选择当前 Inbox 中符合角色要求的附件。',
      attr: { 'data-intake-control': 'link-attachment-plan' },
    });
    const linkReasonEl = controls.createDiv({ cls: 'rla-wb-control-reason' });
    const selectionCurrent = !selected.loading && !selected.stale && !selected.error
      && detail.displayComplete === true && sameIntakeRecordSnapshot(selected.row, detail)
      && sameIntakeRecordSnapshot(records.find((row) => row.recordId === detail.recordId), selected.row);
    const refreshLinkState = () => {
      const fileName = fileSelect.value;
      const role = roleSelect.value;
      const validName = safeIntakeLeafName(fileName)
        && ['pdf', 'si'].includes(role)
        && (intake.inputs.attachmentNames || []).includes(fileName)
        && (role !== 'pdf' || fileName.toLowerCase().endsWith('.pdf'));
      linkReason = !selectionCurrent
        ? '先读取并刷新一条完整、当前的书目。'
        : this.plugin.busy > 0
          ? '已有请求正在处理。'
          : intakeWriteBlocked(intake)
            ? '导入库暂停或正在恢复。'
            : this.plugin.state !== 'online'
              ? '连接在线后才能冻结计划。'
              : !validName
                ? '请选择当前 Inbox 中符合角色要求的附件。'
                : '';
      linkButton.disabled = !!linkReason;
      linkButton.title = linkReason || '只冻结单项附件关联计划；不会批准或写入。';
      linkReasonEl.setText(linkReason);
    };
    roleSelect.addEventListener('change', () => {
      this.intakeDraft.attachmentRole = roleSelect.value;
      this.intakeDraft.attachmentName = '';
      refreshFiles();
    });
    fileSelect.addEventListener('change', () => {
      this.intakeDraft.attachmentName = fileSelect.value;
      refreshLinkState();
    });
    refreshFiles();
    if (intake.inputs.truncated) {
      controls.createDiv({ cls: 'rla-wb-note', text: 'Inbox 附件列表已截断；只能关联当前列出的直属普通文件。' });
    }
  }

  renderIntakeCandidate(parent, intake, candidate) {
    const section = createSection(parent, '候选证据');
    const body = section.body;
    const planOperations = Array.isArray(intake.planOperations) ? intake.planOperations : ['create'];
    const categories = Array.isArray(intake.categories) ? intake.categories : [];
    const sources = Array.isArray(candidate.sources) ? candidate.sources : [];
    const fieldDifferences = Array.isArray(candidate.fieldDifferences) ? candidate.fieldDifferences : [];
    const duplicateCandidates = Array.isArray(candidate.duplicateCandidates) ? candidate.duplicateCandidates : [];
    const categoryCandidates = Array.isArray(candidate.categoryCandidates) ? candidate.categoryCandidates : [];
    const reviewReasons = Array.isArray(candidate.reviewReasons) ? candidate.reviewReasons : [];
    const blockingReasons = Array.isArray(candidate.blockingReasons) ? candidate.blockingReasons : [];
    if (this.intakeDraft.updateCandidateId !== candidate.candidateId) {
      this.intakeDraft.updateCandidateId = candidate.candidateId;
      this.intakeDraft.updateCategory = '';
    }
    const header = body.createDiv({ cls: 'rla-wb-intake-candidate-head' });
    createBadge(header, candidate.status, candidate.status === 'ready' ? 'success' : 'warning');
    createKvRow(header, '候选 ID', candidate.candidateId, { code: true });
    body.createDiv({ cls: 'rla-wb-muted', text: candidate.canFreeze ? '服务端冻结门禁：允许' : '服务端冻结门禁：不允许' });

    const fields = body.createDiv({ cls: 'rla-wb-intake-evidence' });
    fields.createEl('h3', { text: '建议书目字段' });
    const fieldText = fields.createEl('pre', { cls: 'rla-wb-pre rla-wb-intake-json' });
    fieldText.setText(formatJson(candidate.fields));

    if (sources.length) {
      const sourceSection = body.createDiv({ cls: 'rla-wb-intake-evidence' });
      sourceSection.createEl('h3', { text: '来源指纹' });
      for (const source of sources) {
        const row = sourceSection.createDiv({ cls: 'rla-wb-intake-source' });
        createKvRow(row, '类型', source.kind);
        createKvRow(row, '文件名', source.name);
        createKvRow(row, '大小', formatByteCount(source.bytes));
        createKvRow(row, '状态', source.status);
        createHashKvRow(row, 'SHA-256', source.sha256, (value) => this.copyText(value));
      }
    }

    if (fieldDifferences.length) renderJsonDetails(body, '字段清洗差异（原值与建议值）', fieldDifferences);
    if (duplicateCandidates.length) {
      renderJsonDetails(body, `重复与版本线索（${duplicateCandidates.length}）`, duplicateCandidates);
      body.createDiv({
        cls: 'rla-wb-note',
        text: '重复与版本候选是人工复核证据；是否可冻结以服务端 can_freeze 和 blocking_reasons 为准。',
      });
    }
    if (categoryCandidates.length) renderJsonDetails(body, '分类候选', categoryCandidates);
    if (reviewReasons.length) renderJsonDetails(body, '待人工复核', reviewReasons);
    if (candidate.reviewProjection) {
      const currentReview = candidate.reviewProjection;
      renderJsonDetails(body, '本次复扫复核线索（不属于已准入候选摘要）', {
        status: currentReview.status,
        duplicate_candidates: currentReview.duplicateCandidates,
        category_candidates: currentReview.categoryCandidates,
        review_reasons: currentReview.reviewReasons,
        blocking_reasons: currentReview.blockingReasons,
      });
    }
    if (blockingReasons.length) {
      const blocked = body.createDiv({ cls: 'rla-wb-banner is-error' });
      blocked.createDiv({ cls: 'rla-wb-banner-detail', text: '存在阻断原因，当前候选不能冻结。' });
      renderJsonDetails(
        blocked,
        candidate.reviewProjection ? '当前新建阻断原因' : '阻断原因',
        blockingReasons,
      );
    }

    if (isSha256(candidate.candidateEvidenceSha256)) {
      createHashKvRow(body, '准入候选证据 SHA-256', candidate.candidateEvidenceSha256, (value) => this.copyText(value));
    }

    const hasDuplicateStatus = ['duplicate', 'duplicate_conflict'].includes(candidate.status);
    const canCreate = candidate.canFreeze === true
      && blockingReasons.length === 0
      && !hasDuplicateStatus
      && categories.length > 0
      && !intake.paused
      && !intakeWriteBlocked(intake)
      && this.plugin.state === 'online'
      && this.plugin.busy === 0;
    if (candidate.canFreeze && !hasDuplicateStatus && blockingReasons.length === 0) {
      const categoryLabel = body.createEl('label', { cls: 'rla-wb-field-label', text: '新记录分类' });
      const category = body.createEl('select', { cls: 'rla-wb-input rla-wb-intake-select' });
      category.id = 'rla-wb-intake-create-category';
      category.setAttribute('aria-label', '新记录分类');
      category.setAttribute('data-intake-control', category.id);
      category.disabled = this.plugin.busy > 0 || intakeWriteBlocked(intake);
      categoryLabel.setAttribute('for', category.id);
      const none = category.createEl('option', { text: '无指定分类' });
      none.value = '';
      for (const name of categories) {
        const option = category.createEl('option', { text: name });
        option.value = name;
      }
      category.value = this.intakeDraft.category;
      category.addEventListener('change', () => { this.intakeDraft.category = category.value; });
      const reason = !categories.length
        ? '目标库没有可选的既有分类。'
        : intakeWriteBlocked(intake)
          ? '导入库暂停或正在恢复。'
          : this.plugin.busy > 0
            ? '已有请求正在处理。'
            : this.plugin.state !== 'online'
              ? '连接在线后才能冻结计划。'
              : '';
      if (reason) body.createDiv({ cls: 'rla-wb-control-reason', text: reason });
      const actions = body.createDiv({ cls: 'rla-wb-button-row' });
      createButton(actions, '冻结新建计划', () => this.runAction(async () => {
        await this.plugin.createIntakePlan(candidate.candidateId, this.intakeDraft.category || null);
        return '冻结计划已创建；请打开计划并核对目标库、全部书目值、变更和摘要。';
      }), {
        cls: 'rla-wb-primary',
        disabled: !canCreate,
        title: reason || '只冻结一份新建计划；不会批准或执行。',
        attr: { 'data-intake-control': 'create-plan' },
      });
    } else {
      const reason = hasDuplicateStatus
        ? '服务将候选标记为重复冲突，不能创建计划。'
        : blockingReasons.length
          ? '阻断原因未清除，不能创建计划。'
          : '服务端 can_freeze 未允许冻结计划。';
      body.createDiv({ cls: 'rla-wb-control-reason', text: reason });
    }

    if (planOperations.includes('update')) {
      const updateSection = body.createDiv({ cls: 'rla-wb-intake-update-controls' });
      updateSection.createEl('h3', { text: '更新已选书目' });
      const updateReasons = Array.isArray(candidate.updateBlockingReasons)
        ? candidate.updateBlockingReasons : [];
      const selected = intake.selectedRecord;
      const listed = selected && intake.records.find((row) => row.recordId === selected.recordId);
      const currentTarget = !!selected
        && selected.workspaceId === intake.workspaceId
        && selected.intakeId === intake.intakeId
        && !selected.loading && !selected.stale && !selected.error
        && selected.detail && selected.detail.displayComplete === true
        && sameIntakeRecordSnapshot(selected.row, selected.detail)
        && listed && sameIntakeRecordSnapshot(listed, selected.row);
      const updateAdmitted = candidate.canUpdate === true
        && isSha256(candidate.candidateEvidenceSha256)
        && updateReasons.length === 0;
      if (updateReasons.length) renderJsonDetails(updateSection, '更新阻断原因', updateReasons);
      if (updateAdmitted) {
        const categoryLabel = updateSection.createEl('label', {
          cls: 'rla-wb-field-label',
          text: '更新后的分类',
        });
        const category = updateSection.createEl('select', { cls: 'rla-wb-input rla-wb-intake-select' });
        category.id = 'rla-wb-intake-update-category';
        category.setAttribute('aria-label', '更新后的分类');
        category.setAttribute('data-intake-control', 'update-category');
        categoryLabel.setAttribute('for', category.id);
        const keep = category.createEl('option', { text: '保留当前分类' });
        keep.value = '';
        for (const name of categories) {
          const option = category.createEl('option', { text: name });
          option.value = name;
        }
        category.value = this.intakeDraft.updateCategory;
        category.disabled = this.plugin.busy > 0 || intakeWriteBlocked(intake)
          || this.plugin.state !== 'online';
        category.addEventListener('change', () => { this.intakeDraft.updateCategory = category.value; });
        const reason = !currentTarget
          ? '请先从当前双库记录列表选择并刷新一条完整书目。'
          : intakeWriteBlocked(intake)
            ? '导入库暂停或正在恢复。'
            : this.plugin.busy > 0
              ? '已有请求正在处理。'
              : this.plugin.state !== 'online'
                ? '连接在线后才能冻结计划。'
                : '';
        if (reason) updateSection.createDiv({ cls: 'rla-wb-control-reason', text: reason });
        const actions = updateSection.createDiv({ cls: 'rla-wb-button-row' });
        createButton(actions, '冻结更新计划', () => this.runAction(async () => {
          await this.plugin.updateIntakePlan(
            candidate.candidateId,
            this.intakeDraft.updateCategory || null,
          );
          return '更新计划已冻结；请核对所选记录的前后字段、分类、来源和完整摘要。';
        }), {
          cls: 'rla-wb-primary',
          disabled: !currentTarget || !!reason,
          title: reason || '只冻结当前记录修订的更新计划；不会批准或执行。',
          attr: { 'data-intake-control': 'update-plan' },
        });
      } else {
        const reason = updateReasons.length
          ? '服务端更新门禁存在阻断原因。'
          : !isSha256(candidate.candidateEvidenceSha256)
            ? '候选缺少 HTTP 准入持久证据 SHA-256；请重新扫描。'
            : '服务端 can_update 未允许冻结更新计划。';
        updateSection.createDiv({ cls: 'rla-wb-control-reason', text: reason });
      }
    }
  }

  renderIntakePending(parent) {
    const pending = this.plugin.intakePendingForCurrent();
    if (!pending.length) return;
    const section = createSection(parent, `待核对导入请求（${pending.length}）`);
    section.body.setAttribute('role', 'status');
    section.body.setAttribute('aria-live', 'polite');
    for (const record of pending) {
      const card = section.body.createDiv({ cls: 'rla-wb-intake-pending' });
      card.createEl('h3', { text: record.label });
      const requestStatus = record.requestStatus === 'unknown'
        ? 'unknown（服务尚未记录）'
        : record.requestStatus === 'in_progress'
          ? 'in_progress（服务仍在处理）'
          : record.requestStatus === 'recorded'
            ? 'recorded（已取回回执）'
            : '待查询';
      createKvRow(card, '请求状态', requestStatus);
      createKvRow(card, '原幂等键', record.key, { code: true });
      if (record.planId) createKvRow(card, '计划 ID', record.planId, { code: true });
      if (record.planStatus) createKvRow(card, '服务端计划状态', record.planStatus);
      if (record.recoveryAction) createKvRow(card, '服务端恢复建议', record.recoveryAction);
      if (record.requestStatus === 'in_progress' && record.recoveryAction === 'inspect_plan') {
        card.createDiv({
          cls: 'rla-wb-note',
          text: '计划状态仅作旁证；只有原键 GET 返回 recorded 才能结案，检查计划不会证明原请求成功。',
        });
      }
      if (record.requestStatus === 'in_progress' && record.recoveryAction === 'verify_effect') {
        card.createDiv({
          cls: 'rla-wb-note',
          text: '服务已发现提交证据，仍需只读核验；请继续查询同一原键。此状态不允许重放，也不允许启动新的对账写入。',
        });
      }
      if (record.lastError) card.createDiv({ cls: 'rla-wb-warning-text', text: record.lastError });
      const actions = card.createDiv({ cls: 'rla-wb-button-row' });
      createButton(actions, '查询原键', () => this.runAction(async () => (
        this.plugin.queryIntakeReceipt(record.signature)
      )), {
        cls: 'rla-wb-secondary',
        disabled: this.plugin.busy > 0 || this.plugin.state !== 'online',
        title: '只 GET /requests/{key}，不会重发 POST。',
        attr: { 'data-intake-control': `query:${record.signature}` },
      });
      const canReplay = record.requestStatus === 'unknown'
        || (record.requestStatus === 'in_progress' && record.recoveryAction === 'retry_same_request');
      if (canReplay) {
        const retrying = record.requestStatus === 'in_progress';
        createButton(actions, retrying ? '按服务指示重试原请求' : '使用原键重放', () => this.openIntakeReplay(record), {
          cls: 'rla-wb-danger',
          disabled: this.plugin.busy > 0 || this.plugin.state !== 'online'
            || intakeWriteBlocked(this.plugin.intake),
          title: retrying
            ? '服务端 GET 明确允许 retry_same_request；确认后才会以原键和原请求体重试。'
            : '只在再次核对后，以完全相同的请求体和原键显式重放。',
          attr: { 'data-intake-control': `replay:${record.signature}` },
        });
      }
      if (record.requestStatus === 'in_progress'
          && ['inspect_plan', 'reconcile_plan'].includes(record.recoveryAction)
          && record.planId) {
        const inspectOnly = record.recoveryAction === 'inspect_plan';
        createButton(actions, inspectOnly ? '检查最终计划' : '读取关联计划', () => this.runAction(async () => {
          await this.plugin.readIntakePlan(record.planId);
          return inspectOnly
            ? '已读取最终计划；原请求仍未由原键回执确认。'
            : '已读取关联计划；请在计划卡核对摘要后单独确认对账。';
        }), {
          cls: 'rla-wb-secondary',
          disabled: this.plugin.busy > 0 || this.plugin.state !== 'online',
          title: inspectOnly
            ? '只 GET 最终计划；不会将其他客户端的执行标记为原键回执。'
            : '只 GET 关联计划；对账仍需在完整计划卡中单独确认。',
          attr: { 'data-intake-control': `inspect-plan:${record.signature}` },
        });
      }
    }
  }

  intakePlanSummary(plan) {
    const intake = this.plugin.intake;
    const projection = formatIntakePlanProjection(plan, intake);
    const review = intakePlanReviewStatus(plan, intake);
    if (!review.complete) {
      return {
        ...projection,
        complete: false,
        error: review.error,
      };
    }
    return projection;
  }

  renderIntakePlans(parent, intake) {
    const section = createSection(parent, `近期冻结计划（${intake.plans.length}）`);
    if (intake.plansTruncated) {
      section.body.createDiv({ cls: 'rla-wb-note', text: '服务端计划列表已截断；已显示返回的近期项目。' });
    }
    if (!intake.plans.length) {
      renderEmpty(section.body, '尚无计划；候选扫描不会批准或执行任何计划。');
      return;
    }
    for (const listed of intake.plans) {
      const plan = intake.planDetails instanceof Map
        ? intake.planDetails.get(listed.planId) || listed
        : listed;
      const details = section.body.createEl('details', { cls: 'rla-wb-details rla-wb-intake-plan' });
      details.setAttribute('data-intake-plan-id', plan.planId);
      details.open = this.openIntakePlanIds.has(plan.planId);
      details.addEventListener('toggle', () => {
        if (details.open) this.openIntakePlanIds.add(plan.planId);
        else this.openIntakePlanIds.delete(plan.planId);
      });
      const summary = details.createEl('summary');
      const isNoOp = plan.changed === false;
      summary.setText(`计划 ${shortId(plan.planId)} · ${plan.status}${isNoOp ? ` · changed:false / ${plan.noOp || 'no_op 缺失'}` : ''}`);
      const card = details.createDiv({ cls: 'rla-wb-intake-plan-body' });
      if (isNoOp) {
        createKvRow(card, '记录状态', plan.status);
      }
      createKvRow(card, '目标工作区', intake.workspaceId, { code: true });
      createKvRow(card, '目标导入库', intake.intakeId, { code: true });
      createKvRow(card, '计划 ID', plan.planId, { code: true });
      createHashKvRow(card, '完整计划 SHA-256', plan.planSha256, (value) => this.copyText(value));
      createKvRow(card, '操作', plan.operation);
      createKvRow(card, '记录 ID', plan.recordId, { code: true });
      createKvRow(card, '修订', `${plan.revisionBefore == null ? '未提供' : plan.revisionBefore} → ${plan.revisionAfter == null ? '未提供' : plan.revisionAfter}`);
      createKvRow(card, '计划状态', plan.status);
      if (plan.target) createKvRow(card, '目标相对路径', plan.target, { code: true });
      if (plan.backup) createKvRow(card, '备份相对路径', plan.backup, { code: true });
      createKvRow(card, '冻结后分类', plan.category);
      if (plan.operation === 'update' || plan.operation === 'link-attachment') {
        createKvRow(card, '冻结前分类', plan.categoryBefore);
        createHashKvRow(card, '冻结前记录 SHA-256', plan.recordSha256Before, (value) => this.copyText(value));
      }
      if (plan.operation === 'update') {
        createHashKvRow(
          card,
          '准入候选证据 SHA-256',
          plan.candidateEvidenceSha256,
          (value) => this.copyText(value),
        );
        const sources = card.createDiv({ cls: 'rla-wb-intake-evidence' });
        sources.createEl('h3', { text: '冻结来源证据' });
        for (const source of plan.sources || []) {
          const sourceCard = sources.createDiv({ cls: 'rla-wb-intake-source' });
          createKvRow(sourceCard, '类型', source.kind);
          createKvRow(sourceCard, '来源名', source.name);
          createKvRow(sourceCard, '大小', formatByteCount(source.bytes));
          createKvRow(sourceCard, '状态', source.status);
          createHashKvRow(sourceCard, '源 SHA-256', source.sha256, (value) => this.copyText(value));
        }
      }
      if (plan.operation === 'link-attachment' && plan.attachment) {
        const attachment = card.createDiv({ cls: 'rla-wb-intake-evidence' });
        attachment.createEl('h3', { text: '冻结附件证据' });
        createKvRow(attachment, '角色', plan.attachment.role === 'pdf' ? '原文 PDF' : '补充材料 SI');
        createKvRow(attachment, '来源文件名', plan.attachment.name);
        createKvRow(attachment, '大小', formatByteCount(plan.attachment.bytes));
        createHashKvRow(attachment, '源 SHA-256', plan.attachment.sha256, (value) => this.copyText(value));
        createKvRow(attachment, '包相对路径', plan.attachment.packagePath, { code: true });
        createHashKvRow(
          attachment,
          '子计划 SHA-256',
          plan.attachment.planSha256,
          (value) => this.copyText(value),
        );
      }
      if (plan.approval) {
        createHashKvRow(card, '批准绑定 SHA-256', plan.approval.planSha256, (value) => this.copyText(value));
        if (plan.approval.approvedAt) createKvRow(card, '批准时间', plan.approval.approvedAt);
      } else {
        createKvRow(card, '批准状态', '未批准');
      }
      if (plan.execution) renderPlanJsonDetails(card, plan.execution, { summaryText: '执行回执' });
      if (plan.operation === 'link-attachment' && plan.execution) {
        const effect = intakeExecutionLinkEffect(plan.execution);
        if (effect) {
          const matchesFrozenSource = shaEqual(effect.payload_sha256, plan.attachment?.sha256)
            && effect.package_path === plan.attachment?.packagePath;
          const effectCard = card.createDiv({
            cls: matchesFrozenSource ? 'rla-wb-intake-evidence' : 'rla-wb-banner is-error',
          });
          effectCard.createEl('h3', { text: '已核验附件关联效果' });
          createHashKvRow(effectCard, '实读载荷 SHA-256', effect.payload_sha256, (value) => this.copyText(value));
          createKvRow(effectCard, '实读包相对路径', effect.package_path, { code: true });
          createKvRow(effectCard, '冻结源摘要比对', matchesFrozenSource ? '一致' : '不一致');
        }
      }

      const fullSummary = this.intakePlanSummary(plan);
      const complete = fullSummary.complete && intakePlanActionable(plan, intake);
      if (complete) {
        if (plan.operation === 'update' || plan.operation === 'link-attachment') {
          const before = card.createDiv({ cls: 'rla-wb-intake-evidence' });
          before.createEl('h3', { text: '冻结前的完整书目字段' });
          const beforeFields = before.createEl('pre', { cls: 'rla-wb-pre rla-wb-intake-json' });
          beforeFields.setText(formatPlanJson(plan.fieldsBefore).text);
        }
        const fields = card.createDiv({ cls: 'rla-wb-intake-evidence' });
        fields.createEl('h3', { text: '冻结后的完整书目值' });
        const pre = fields.createEl('pre', { cls: 'rla-wb-pre rla-wb-intake-json' });
        pre.setText(formatPlanJson(plan.fieldsAfter).text);
        renderPlanJsonDetails(card, plan.changes, { summaryText: '完整计划变更' });
        const readActions = card.createDiv({ cls: 'rla-wb-button-row' });
        createButton(readActions, '刷新计划详情', () => this.runAction(async () => {
          await this.plugin.readIntakePlan(plan.planId);
          return '已读取服务端最新计划详情、批准和执行回执。';
        }), {
          cls: 'rla-wb-secondary',
          disabled: this.plugin.busy > 0 || this.plugin.state !== 'online',
          title: '只 GET 当前导入库中的最新计划详情与回执。',
          attr: { 'data-intake-control': `read-plan:${plan.planId}` },
        });
      } else {
        const hasFrozenContent = isPlainObject(plan.fieldsAfter) && Array.isArray(plan.changes);
        card.createDiv({
          cls: 'rla-wb-note',
          text: hasFrozenContent
            ? `${fullSummary.error || fullSummary.text} 批准、执行和对账已禁用。`
            : '此列表项是安全摘要；读取计划详情后才会显示完整字段值并允许批准或执行。',
        });
        const readActions = card.createDiv({ cls: 'rla-wb-button-row' });
        createButton(readActions, '读取完整计划', () => this.runAction(async () => {
          await this.plugin.readIntakePlan(plan.planId);
          return '已读取计划详情；请核对完整书目字段和变更。';
        }), {
          cls: 'rla-wb-secondary',
          disabled: this.plugin.busy > 0 || this.plugin.state !== 'online',
          title: '只 GET 当前导入库中的计划详情。',
          attr: { 'data-intake-control': `read-plan:${plan.planId}` },
        });
      }
      if (!fullSummary.complete) {
        card.createDiv({ cls: 'rla-wb-warning-text', text: fullSummary.error || fullSummary.text });
      }

      const duplicate = plan.duplicate || ['duplicate', 'duplicate_conflict'].includes(plan.status);
      const pendingRecords = this.plugin.intakePendingForCurrent()
        .filter((record) => record.planId === plan.planId);
      const pending = pendingRecords.length > 0;
      const pendingReconcileAuthorized = pendingRecords.length === 1
        && intakePendingReconcileMatches(
          pendingRecords[0],
          plan,
          intake.workspaceId,
          intake.intakeId,
          this.plugin.intakePath(intake.intakeId, 'plans', plan.planId, 'apply'),
        );
      const writable = this.plugin.state === 'online' && this.plugin.busy === 0
        && !intakeWriteBlocked(intake) && !duplicate && !pending && complete
        && intakePlanWritable(plan, intake);
      const terminal = ['applied', 'complete', 'unchanged', 'succeeded'].includes(plan.status)
        || !!(plan.execution && ['applied', 'complete', 'unchanged', 'succeeded'].includes(plan.execution.status));
      const approvalMatches = !!(plan.approval && shaEqual(plan.approval.planSha256, plan.planSha256));
      const controls = card.createDiv({ cls: 'rla-wb-button-row rla-wb-intake-plan-actions' });
      if (isNoOp) {
        card.createDiv({
          cls: 'rla-wb-note',
          text: `此计划没有书目或附件变化（${plan.noOp || 'no_op 未提供'}）；可查看冻结摘要和刷新详情，但不能批准、执行或对账。`,
        });
      } else if (duplicate) {
        card.createDiv({ cls: 'rla-wb-control-reason', text: '服务端将此计划标记为重复冲突；没有批准或执行入口。' });
      } else {
        if (!plan.approval && ['planned', 'unchanged'].includes(plan.status)) {
          createButton(controls, '批准计划', () => this.openIntakeApprove(plan), {
            cls: 'rla-wb-primary',
            disabled: !writable,
            title: !complete ? '先读取完整计划。' : pending ? '原请求回执待核对。' : '只记录对完整计划摘要的批准，不会执行。',
            attr: { 'data-intake-control': `approve:${plan.planId}` },
          });
        }
        if (approvalMatches && !plan.execution && ['planned', 'unchanged', 'approved'].includes(plan.status)) {
          createButton(controls, '执行已批准计划', () => this.openIntakeApply(plan), {
            disabled: !writable,
            title: !complete ? '先读取完整计划。' : pending ? '原请求回执待核对。' : '单独确认后执行当前批准的计划。',
            attr: { 'data-intake-control': `apply:${plan.planId}` },
          });
        }
        const reconcileStates = ['applying', 'partial', 'aborted', 'needs_review'];
        const needsReconcile = approvalMatches && !terminal
          && (reconcileStates.includes(plan.status)
            || !!(plan.execution && reconcileStates.includes(plan.execution.status)));
        if (needsReconcile) {
          const reconcileWritable = this.plugin.state === 'online' && this.plugin.busy === 0
            && !intakeWriteBlocked(intake) && !duplicate && complete
            && (!pending || pendingReconcileAuthorized);
          createButton(controls, '对账执行状态', () => this.openIntakeReconcile(plan), {
            cls: 'rla-wb-secondary',
            disabled: !reconcileWritable,
            title: pending && !pendingReconcileAuthorized
              ? '当前待核对请求尚未授权计划对账；请先查询原键。'
              : '独立确认一次可能补记修订的 P2 对账操作；原请求键仍需单独查询。',
            attr: { 'data-intake-control': `reconcile:${plan.planId}` },
          });
        }
      }
      if (pending) card.createDiv({ cls: 'rla-wb-control-reason', text: '此计划存在待核对请求；先查询原键，不能批准、执行或对账。' });
    }
  }

  openIntakeReplay(record) {
    const retrying = !!record && record.requestStatus === 'in_progress'
      && record.recoveryAction === 'retry_same_request';
    if (!record || (record.requestStatus !== 'unknown' && !retrying)
        || !this.plugin.session || this.plugin.session.workspaceId !== record.workspaceId
        || this.plugin.session.intakeId !== record.intakeId) {
      this.notice = { kind: 'warning', text: '只能在原双库身份下，对 GET unknown 或明确允许 retry_same_request 的请求显式重放。' };
      this.render();
      return;
    }
    this.openConfirm({
      title: '显式重放导入请求',
      message: retrying
        ? 'GET /requests/{key} 返回 in_progress，且服务端明确给出 retry_same_request。确认后将使用完全相同的 POST 路径、请求体和原幂等键；不会生成新键。'
        : '回执查询返回 unknown。确认后将使用完全相同的 POST 路径、请求体和原幂等键；不会生成新键。',
      confirmText: retrying ? '重试原请求' : '重放原请求',
      confirmTone: 'danger',
      details: `操作：${record.label}\n目标导入库：${record.intakeId}\n计划：${record.planId || '未提供'}\n原幂等键：${record.key}\nPOST ${record.path}\n\n请求体：\n${formatJson(record.body)}`,
      onConfirm: async () => {
        await this.plugin.replayIntakeReceipt(record.signature);
        this.notice = { kind: 'success', text: '已用原键显式重放；请查看服务记录的回执和计划状态。' };
        this.render();
      },
    });
  }

  openIntakeApprove(plan) {
    const summary = this.intakePlanSummary(plan);
    if (plan.changed === false || plan.noOp != null
        || !summary.complete || !isPlainObject(plan.fieldsAfter)) {
      this.notice = { kind: 'error', text: '完整计划摘要不可用，不能批准。' };
      this.render();
      return;
    }
    this.openConfirm({
      title: '批准导入冻结计划',
      message: '批准只记录对以下目标、修订、书目值和完整计划摘要的用户确认；不会执行写入。',
      confirmText: '批准此计划',
      details: summary.text,
      onConfirm: async () => {
        await this.plugin.approveIntakePlan(plan.planId, plan.planSha256);
        this.notice = { kind: 'success', text: '已记录批准。执行仍需针对同一摘要单独确认。' };
        this.render();
      },
    });
  }

  openIntakeApply(plan) {
    const summary = this.intakePlanSummary(plan);
    if (plan.changed === false || plan.noOp != null
        || !summary.complete || !isPlainObject(plan.fieldsAfter)
        || !plan.approval || !shaEqual(plan.approval.planSha256, plan.planSha256)) {
      this.notice = { kind: 'error', text: '完整计划或匹配批准不可用，不能执行。' };
      this.render();
      return;
    }
    const operationMessage = plan.operation === 'update'
      ? `将向上方明确显示的 P2 合成库已有书目写入新修订（修订 ${plan.revisionAfter}）。`
      : plan.operation === 'link-attachment'
        ? `将在上方明确显示的 P2 合成库记录中关联 ${plan.attachment.role === 'pdf' ? 'PDF 原文' : 'SI 补充材料'}“${plan.attachment.name}”，并生成新修订（修订 ${plan.revisionAfter}）。`
        : '将向上方明确显示的 P2 合成库新建书目。PDF 仅作为来源证据；不会关联附件。';
    this.openConfirm({
      title: '执行已批准导入计划',
      message: operationMessage,
      confirmText: '执行此计划',
      confirmTone: 'danger',
      details: summary.text,
      onConfirm: async () => {
        await this.plugin.applyIntakePlan(plan.planId, plan.planSha256);
        this.notice = { kind: 'success', text: '已提交执行；请核对服务回执、记录标识和目标修订。' };
        this.render();
      },
    });
  }

  openIntakeReconcile(plan) {
    const summary = this.intakePlanSummary(plan);
    if (plan.changed === false || plan.noOp != null || !summary.complete) {
      this.notice = { kind: 'error', text: '完整计划摘要不可用，不能对账。' };
      this.render();
      return;
    }
    this.openConfirm({
      title: '对账导入执行状态',
      message: '这是独立 P2 对账操作，可能补记已核实的修订。先确认目标身份和完整计划摘要。',
      confirmText: '确认对账',
      confirmTone: 'danger',
      details: summary.text,
      onConfirm: async () => {
        await this.plugin.reconcileIntakePlan(plan.planId, plan.planSha256);
        const originalApply = this.plugin.intakePendingForCurrent().find((record) =>
          record.action === 'apply' && record.planId === plan.planId);
        this.notice = originalApply
          ? {
            kind: 'warning',
            text: `独立对账已返回，但原 apply 键尚未得到匹配的 recorded 回执（${originalApply.recoveryAction || originalApply.requestStatus}）；原键仍待核对，未重发。`,
          }
          : { kind: 'success', text: '对账已完成；计划详情和原键回执已刷新。' };
        this.render();
      },
    });
  }

  renderCategory(parent, route) {
    const backRow = parent.createDiv({ cls: 'rla-wb-back-row' });
    createButton(backRow, '← 返回总览', () => this.backRoute(), { cls: 'rla-wb-secondary' });

    const snapshot = this.plugin.data ? this.plugin.data.envelope.snapshot : null;
    const categories = snapshot ? snapshot.categories : null;
    const index = route.index;
    if (!snapshot || !categories || !Number.isInteger(index) || index < 0 || index >= categories.length) {
      const section = createSection(parent, '分类不可用');
      renderEmpty(section.body, '当前快照中没有这个分类。');
      return;
    }

    const category = categories[index];
    const heading = parent.createEl('h2', { text: category.name || '未命名分类' });
    const meta = parent.createDiv({ cls: 'rla-wb-muted' });
    meta.setText(`${new Set(category.paperIds).size} 篇`);
    if (!category.name) {
      const warning = parent.createDiv({ cls: 'rla-wb-banner is-warning' });
      warning.createDiv({ cls: 'rla-wb-banner-detail', text: '服务未提供分类名称。' });
    }

    const byId = new Map(snapshot.papers.map((paper) => [paper.id, paper]));
    const seen = new Set();
    const papers = [];
    let missing = 0;
    for (const paperId of category.paperIds) {
      if (seen.has(paperId)) continue;
      seen.add(paperId);
      const paper = byId.get(paperId);
      if (paper) papers.push(paper);
      else missing += 1;
    }
    if (missing > 0) {
      const warning = parent.createDiv({ cls: 'rla-wb-banner is-warning' });
      const detail = warning.createDiv({ cls: 'rla-wb-banner-detail' });
      detail.setText(`${missing} 个分类引用不在当前快照中。`);
    }
    if (papers.length === 0) {
      const section = createSection(parent, '分类文献');
      renderEmpty(section.body, '该分类没有可显示的论文。');
      return;
    }
    const section = createSection(parent, `分类文献（${papers.length}）`);
    this.renderPapersTable(section.body, papers, {
      search: false,
      emptyText: '该分类没有可显示的论文。',
    });
  }

  renderPaper(parent, route, paperProgress = null) {
    const backRow = parent.createDiv({ cls: 'rla-wb-back-row' });
    createButton(backRow, '← 返回', () => this.backRoute(), { cls: 'rla-wb-secondary' });

    const paper = this.findPaper(route.paperId);
    const snapshot = this.plugin.data ? this.plugin.data.envelope.snapshot : null;
    if (!paper || !snapshot) {
      const section = createSection(parent, '论文不可用');
      renderEmpty(section.body, '当前快照中没有这篇论文。');
      return;
    }

    const envelope = this.plugin.data.envelope;
    const currentReading = envelope.reading[paper.id] || null;
    const paperHead = parent.createDiv({ cls: 'rla-wb-paper-head-card' });
    const headingRow = paperHead.createDiv({ cls: 'rla-wb-page-heading rla-wb-paper-heading' });
    const heading = headingRow.createEl('h2', { text: paper.title || '（未提供标题）' });
    if (paper.partial) {
      const chips = headingRow.createDiv({ cls: 'rla-wb-chips' });
      createBadge(chips, '部分结果', 'warning');
    }

    const paperMeta = paperHead.createDiv({ cls: 'rla-wb-paper-meta' });
    if (paper.authors) paperMeta.createSpan({ text: boundedText(paper.authors, 500) });
    if (paper.year) paperMeta.createSpan({ text: String(paper.year) });
    if (paper.doi) {
      const doiLink = paperMeta.createEl('a', {
        cls: 'rla-wb-paper-doi',
        text: `DOI ${paper.doi}`,
      });
      const doiPath = encodeURIComponent(String(paper.doi)).replace(/%2F/gi, '/');
      doiLink.setAttribute('href', `https://doi.org/${doiPath}`);
      doiLink.setAttribute('target', '_blank');
      doiLink.setAttribute('rel', 'noopener noreferrer');
    }
    if (paper.categories && paper.categories.length > 0) {
      const categoryPills = paperMeta.createDiv({ cls: 'rla-wb-paper-categories' });
      for (const category of paper.categories) createBadge(categoryPills, category, 'neutral');
    }
    this.renderPaperReading(paperHead, paper, currentReading);

    const grid = parent.createDiv({ cls: 'rla-wb-paper-grid' });
    this.renderPaperAttachments(grid, paper);
    this.renderPaperNote(grid, paper);
    this.renderPaperTasks(grid, paper);
    this.renderPaperProvenance(grid, paper, snapshot, paperProgress);
    this.renderBibliography(grid, paper);
  }

  renderBibliography(parent, paper) {
    const section = createSection(parent, '书目信息');
    const body = section.body;
    createKvRow(body, '类型', paper.type);
    createKvRow(body, 'Citation key', paper.citationKey);
    createKvRow(body, '论文标识', paper.id, { code: true });
  }

  renderPaperProvenance(parent, paper, snapshot, paperProgress = null) {
    const details = parent.createEl('details', { cls: 'rla-wb-card rla-wb-provenance' });
    details.setAttribute('data-review-paper-detail', 'provenance');
    details.open = !!(paperProgress && paperProgress.provenanceOpen);
    details.createEl('summary', { text: '来源与出处' });
    const body = details.createDiv({ cls: 'rla-wb-card-body' });
    const addPaperHashRow = (label, value, key) => {
      const row = createHashKvRow(body, label, value, (hash) => this.copyText(hash));
      markHashReviewControl(row, 'data-review-paper-control', key);
    };
    createKvRow(body, '来源标签', snapshot.source.label);
    addPaperHashRow('导出 SHA-256', snapshot.source.sha256, 'source-export-sha256');
    addPaperHashRow('清单 SHA-256', snapshot.source.manifestSha256, 'source-manifest-sha256');
    addPaperHashRow('快照版本', snapshot.version, 'snapshot-version-sha256');

    const provenance = paper.provenance;
    if (provenance === null) {
      const empty = body.createDiv({ cls: 'rla-wb-muted' });
      empty.setText('服务未提供单篇出处。');
      return;
    }
    if (isPlainObject(provenance)) {
      const known = new Set();
      if (hasOwn(provenance, 'export_sha256')) {
        known.add('export_sha256');
        addPaperHashRow('记录导出 SHA-256', provenance.export_sha256, 'record-export-sha256');
      }
      if (hasOwn(provenance, 'index')) {
        known.add('index');
        createKvRow(body, '记录索引', formatTextValue(provenance.index));
      }
      const rest = Object.create(null);
      for (const key of Object.keys(provenance)) {
        if (!known.has(key)) rest[key] = provenance[key];
      }
      if (Object.keys(rest).length > 0) renderJsonDetails(body, '其他出处字段', rest);
    } else {
      createKvRow(body, '单篇出处', formatTextValue(provenance), { pre: true });
    }
  }

  renderPaperReading(parent, paper, currentReading) {
    const control = parent.createDiv({ cls: 'rla-wb-reading-control' });
    const controls = computeReadingControls(paper.id, currentReading, this.actionContext());
    const segments = control.createDiv({ cls: 'rla-wb-reading-segments', attr: { role: 'group', 'aria-label': '阅读确认状态' } });
    const choices = [
      { value: null, label: '未确认', enabled: false, reason: '阅读确认只向前记录，不能从此界面清除。' },
      { value: 'read', label: '已读', enabled: controls.read.enabled, reason: controls.read.reason },
      { value: 'deep_read', label: '精读', enabled: controls.deepRead.enabled, reason: controls.deepRead.reason },
    ];
    for (const choice of choices) {
      const button = segments.createEl('button', {
        cls: `rla-wb-reading-segment${choice.value === currentReading ? ' is-active' : ''}`,
      });
      button.type = 'button';
      button.setText(choice.label);
      button.disabled = !choice.enabled;
      button.setAttribute('aria-pressed', String(choice.value === currentReading));
      if (choice.reason) button.title = choice.reason;
      if (choice.value) button.addEventListener('click', () => this.openReading(paper, choice.value));
    }
    renderControlReasons(control, controls, ['read', 'deepRead']);
  }

  renderPaperTasks(parent, paper) {
    const section = createSection(parent, 'Agent 任务', { action: true });
    const body = section.body;
    const createControls = computeCreateControls(this.actionContext(), paper.id);
    createButton(section.actionEl, '新建人工审计任务', () => this.openCreateTask('paper_audit', paper.id), {
      cls: 'rla-wb-secondary',
      disabled: !createControls.paperAudit.enabled,
      title: createControls.paperAudit.reason,
      intent: true,
    });
    createButton(section.actionEl, '新建自动审计任务', () => this.openCreateTask('paper_audit', paper.id, 'synthetic-stdio-v1'), {
      disabled: !createControls.paperAudit.enabled,
      title: createControls.paperAudit.reason,
      intent: true,
    });
    const tasks = this.plugin.tasksForPaper(paper.id);
    if (tasks.length === 0) {
      renderEmpty(body, '该论文尚无任务。');
    } else {
      const list = body.createDiv({ cls: 'rla-wb-task-list' });
      for (const task of tasks) {
        const row = list.createDiv({ cls: 'rla-wb-task-row' });
        const summary = row.createDiv({ cls: 'rla-wb-task-summary' });
        summary.setText(`${kindLabel(task.kind)} · ${taskStatusLabel(task.status)}`);
        const attempt = row.createEl('code', { cls: 'rla-wb-code' });
        attempt.setText(task.attemptId ? shortId(task.attemptId) : '未提供尝试');
        const actionRegion = createIntentRegion(row, 'rla-wb-task-actions');
        createButton(actionRegion, '查看', () => {
          this.routes.push({ name: 'task', taskId: task.id });
          this.notice = null;
          this.render();
        }, {
          cls: 'rla-wb-link',
          title: '查看任务详情',
          intent: true,
        });
      }
    }
  }

  renderPaperNote(parent, paper) {
    const section = createSection(parent, '手写笔记');
    const body = section.body;
    const note = paper.note;
    if (!note) {
      renderEmpty(body, '快照未提供手写笔记。');
      return;
    }
    const summary = noteStatusSummary(note);
    this.renderFileRow(body, {
      title: '手写笔记',
      icon: 'Book6',
      path: note.path,
      status: summary.text,
      tone: summary.tone,
      sha256: note.sha256,
      available: note.status === 'available',
    });
  }

  renderPaperAttachments(parent, paper) {
    const section = createSection(parent, '附件', { cls: 'rla-wb-span-2' });
    const body = section.body;
    const attachments = paper.attachments;
    if (attachments === null) {
      renderEmpty(body, '快照未提供附件清单。');
      return;
    }
    if (attachments.length === 0) {
      renderEmpty(body, '该论文没有附件记录。');
      return;
    }
    const list = body.createDiv({ cls: 'rla-wb-file-list' });
    for (const attachment of attachments) {
      this.renderFileRow(list, {
        title: roleLabel(attachment.role),
        icon: attachment.role === 'original' ? 'Book6' : 'Paperclip6',
        path: attachment.path,
        status: attachmentStatusLabel(attachment.status),
        tone: attachmentTone(attachment.status),
        sha256: attachment.sha256,
        bytes: attachment.bytes,
        available: attachment.status === 'available',
      });
    }
  }

  renderFileRow(parent, file) {
    const row = parent.createDiv({ cls: 'rla-wb-file-row' });
    createIcon(row, file.icon || 'Paperclip6');
    const main = row.createDiv({ cls: 'rla-wb-file-main' });
    const head = main.createDiv({ cls: 'rla-wb-file-head' });
    head.createDiv({ cls: 'rla-wb-file-title', text: file.title });
    createBadge(head, file.status, file.tone);
    main.createEl('code', {
      cls: 'rla-wb-file-path rla-wb-code',
      text: file.path || '路径未提供',
    });
    const meta = main.createDiv({ cls: 'rla-wb-file-meta' });
    if (file.bytes !== undefined && file.bytes !== null) {
      meta.createSpan({ text: formatByteCount(file.bytes) });
    }
    meta.createSpan({ cls: 'rla-wb-file-hash-label', text: 'SHA-256' });
    createHashChip(meta, file.sha256, (value) => this.copyText(value));

    const actions = createIntentRegion(row, 'rla-wb-file-actions');
    if (!file.available) {
      actions.createSpan({ cls: 'rla-wb-muted', text: '—' });
      return row;
    }
    if (!file.path) {
      actions.createSpan({ cls: 'rla-wb-warning-text', text: '无路径' });
      return row;
    }
    const located = this.plugin.locateVaultFile(file.path);
    if (!located.ok) {
      actions.createSpan({
        cls: 'rla-wb-warning-text',
        text: `不可打开：${boundedText(located.reason, 160)}`,
      });
      return row;
    }
    createButton(actions, '打开', () => this.handleOpenFile(file.path), {
      disabled: this.plugin.busy > 0 || this.plugin.state !== 'online',
      title: this.plugin.busy > 0 ? '正在处理上一个请求。' : '只打开已索引的当前 Vault 文件。',
      intent: true,
      icon: 'EyeOpen',
    });
    return row;
  }

  handleOpenFile(rawPath, expectedSha256 = null) {
    return this.runAction(async () => {
      const opened = await this.plugin.openVaultFile(rawPath, expectedSha256);
      return `已在当前 Vault 打开 ${opened}。`;
    });
  }

  renderTasks(parent, snapshotConflictProgress = null) {
    const data = this.plugin.data;
    if (!data) {
      const section = createSection(parent, '任务中心');
      renderEmpty(section.body, '尚无任务数据。');
      return;
    }
    const envelope = data.envelope;
    const tasks = data.tasks;
    const headingRow = parent.createDiv({ cls: 'rla-wb-page-heading rla-wb-task-center-heading' });
    headingRow.createEl('h2', { text: '任务中心' });
    const createControls = computeCreateControls(this.actionContext(), null);
    createButton(headingRow, '新建生成发布任务', () => this.openCreateTask('publish', null), {
      disabled: !createControls.publish.enabled,
      title: createControls.publish.reason,
      cls: 'rla-wb-primary',
      icon: 'Add',
    });

    if (envelope.activeBatch) {
      const banner = parent.createDiv({ cls: 'rla-wb-banner is-info' });
      const detail = banner.createDiv({ cls: 'rla-wb-banner-detail' });
      detail.setText(`活动批次：${envelope.activeBatch}`);
    }
    this.renderConflicts(parent, envelope.conflicts, snapshotConflictProgress);
    renderWarnings(parent, '任务提示', data.taskWarnings);

    const counts = countTasks(tasks);
    const stats = parent.createDiv({ cls: 'rla-wb-summary-grid' });
    createStat(stats, '任务总数', counts.total, `待批准 ${counts.awaitingApproval}`);
    createStat(stats, '待核验', counts.needsReview, `执行中 ${counts.running}`, counts.needsReview ? 'warning' : 'neutral');
    createStat(stats, '失败', counts.failed, `部分 ${counts.partial}`, counts.failed ? 'error' : 'neutral');
    createStat(stats, '已成功', counts.succeeded, `已取消 ${counts.cancelled}`, counts.succeeded ? 'success' : 'neutral');

    const listCard = createSection(parent, `任务列表（${tasks.length}）`, { action: true });
    const refreshRegion = createIntentRegion(listCard.actionEl);
    createButton(refreshRegion, '刷新任务', () => this.runAction(async () => {
      await this.plugin.refreshTasks();
      return '任务列表已刷新。';
    }), {
      cls: 'rla-wb-secondary',
      disabled: this.plugin.busy > 0 || this.plugin.state !== 'online',
      title: this.plugin.state !== 'online' ? '连接断开时不能刷新任务。' : '只重新读取任务列表。',
      intent: true,
      icon: 'Refresh3',
    });

    if (tasks.length === 0) {
      renderEmpty(listCard.body, '尚无任务。');
      return;
    }

    const paperTitles = new Map();
    if (envelope.snapshot) {
      for (const paper of envelope.snapshot.papers) paperTitles.set(paper.id, paper.title || paper.id);
    }
    const timeline = listCard.body.createDiv({ cls: 'rla-wb-timeline' });
    for (const task of tasks) {
      const row = timeline.createDiv({ cls: 'rla-wb-timeline-item' });
      row.dataset.tone = taskStatusTone(task.status);
      row.createDiv({ cls: 'rla-wb-timeline-marker', attr: { 'aria-hidden': 'true' } });
      const content = row.createDiv({ cls: 'rla-wb-timeline-content' });
      const head = content.createDiv({ cls: 'rla-wb-timeline-head' });
      head.createDiv({ cls: 'rla-wb-timeline-kind', text: kindLabel(task.kind) });
      createBadge(head, taskStatusLabel(task.status), taskStatusTone(task.status));
      const time = head.createEl('time', { cls: 'rla-wb-timeline-time' });
      const eventAt = taskLatestEventAt(task);
      time.setText(formatRelativeTime(eventAt));
      if (eventAt) {
        time.setAttribute('datetime', eventAt);
        time.title = formatTimestamp(eventAt);
      }

      const meta = content.createDiv({ cls: 'rla-wb-timeline-meta' });
      meta.createSpan({ text: task.paperId ? (paperTitles.get(task.paperId) || `快照外标识 ${shortId(task.paperId)}`) : '无特定论文' });
      const attempt = meta.createSpan({ cls: 'rla-wb-timeline-attempt' });
      attempt.createSpan({ text: '尝试 ' });
      attempt.createEl('code', { cls: 'rla-wb-code', text: task.attemptId || '未提供' });
      if (task.planSha256) {
        const planHash = meta.createDiv({ cls: 'rla-wb-timeline-hash' });
        planHash.createSpan({ text: '计划 ' });
        createHashChip(planHash, task.planSha256, (value) => this.copyText(value));
      }
      if (task.error) {
        content.createDiv({ cls: 'rla-wb-error-text rla-wb-timeline-error', text: boundedText(task.error, 240) });
      }

      const actions = createIntentRegion(row, 'rla-wb-timeline-actions');
      createButton(actions, '查看', () => {
        this.routes.push({ name: 'task', taskId: task.id });
        this.notice = null;
        this.render();
      }, { cls: 'rla-wb-link', critical: true, icon: 'EyeOpen' });
    }
  }

  renderTask(parent, route, reviewProgress = null) {
    const backRow = parent.createDiv({ cls: 'rla-wb-back-row' });
    createButton(backRow, '← 返回任务中心', () => this.backRoute(), { cls: 'rla-wb-secondary' });

    const task = this.plugin.taskById(route.taskId);
    if (!task) {
      const section = createSection(parent, '任务不可用');
      renderEmpty(section.body, '当前任务列表中没有这个任务。');
      return;
    }
    const data = this.plugin.data;
    const envelope = data ? data.envelope : null;
    const snapshot = envelope ? envelope.snapshot : null;
    const paper = task.paperId && snapshot
      ? snapshot.papers.find((item) => item.id === task.paperId) || null
      : null;
    const preview = this.plugin.previews.get(task.id) || null;
    const context = { ...this.actionContext(), preview };
    const controls = computeTaskControls(task, context);

    const headingRow = parent.createDiv({ cls: 'rla-wb-page-heading' });
    const heading = headingRow.createEl('h2', { text: `${kindLabel(task.kind)} · ${paper ? (paper.title || paper.id) : '无特定论文'}` });
    const chips = headingRow.createDiv({ cls: 'rla-wb-chips' });
    createBadge(chips, taskStatusLabel(task.status), taskStatusTone(task.status));
    if (preview && task.planSha256 && shaEqual(preview.planSha, task.planSha256)) {
      createBadge(chips, '计划已预览', 'success');
    }
    if (task.approval) createBadge(chips, '有批准记录', 'info');
    if (task.handoff) createBadge(chips, '有交接载荷', 'warning');
    const taskConflicts = planConflicts(task.plan);
    if (taskConflicts.length > 0) createBadge(chips, `${taskConflicts.length} 项冲突`, 'error');

    const idMeta = parent.createDiv({ cls: 'rla-wb-meta' });
    idMeta.setText(`任务 ${task.id} · 尝试 ${task.attemptId || '未提供'}`);

    if (task.error) {
      const banner = parent.createDiv({ cls: 'rla-wb-banner is-error' });
      const detail = banner.createDiv({ cls: 'rla-wb-banner-detail rla-wb-error-text' });
      detail.setText(task.error);
    }

    const grid = parent.createDiv({ cls: 'rla-wb-task-grid' });
    this.renderApproval(grid, task);
    this.renderExecution(grid, task);
    this.renderPlanCard(parent, task, preview, reviewProgress);
    this.renderHandoffCard(parent, task, controls);
    this.renderEvents(parent, task);
    this.renderEffects(parent, task);
    this.renderTaskActions(parent, task, controls);
  }

  renderApproval(parent, task) {
    const section = createSection(parent, '用户批准（与执行分离）');
    const body = section.body;
    if (!task.approval) {
      const empty = body.createDiv({ cls: 'rla-wb-note' });
      empty.setText('服务记录为 null：尚未记录用户批准。');
    } else {
      const approvalHash = approvalPlanHash(task.approval);
      if (approvalHash && task.planSha256 && !shaEqual(approvalHash, task.planSha256)) {
        const warning = body.createDiv({ cls: 'rla-wb-warning-text' });
        warning.setText('批准记录的计划摘要与当前任务计划摘要不一致。');
      }
      renderJsonDetails(body, '查看批准记录', task.approval);
    }
  }

  renderExecution(parent, task) {
    const section = createSection(parent, 'Agent 执行状态');
    const body = section.body;
    createKvRow(body, '状态', taskStatusLabel(task.status));
    createKvRow(body, '尝试', task.attemptId, { code: true });
    createHashKvRow(body, '输入 SHA-256', task.inputSha256, (value) => this.copyText(value));
    createHashKvRow(body, '计划 SHA-256', task.planSha256, (value) => this.copyText(value));
    createKvRow(
      body,
      '最近事件',
      taskLatestEventAt(task) ? formatTimestamp(taskLatestEventAt(task)) : null,
    );
    createKvRow(body, '事件数', task.events === null ? '未提供' : String(task.events.length));
    createKvRow(body, '效果数', task.effects === null ? '未提供' : String(task.effects.length));
  }

  renderPlanFileCard(parent, file, index, reviewProgress) {
    const card = parent.createDiv({ cls: 'rla-wb-diff-card' });
    card.createEl('code', { cls: 'rla-wb-diff-path rla-wb-code', text: file.path });
    if (file.beforePath) {
      const beforePath = card.createDiv({ cls: 'rla-wb-diff-before-path' });
      beforePath.createSpan({ text: '变更前路径 ' });
      beforePath.createEl('code', { cls: 'rla-wb-code', text: file.beforePath });
    }
    const hashes = card.createDiv({ cls: 'rla-wb-diff-hashes' });
    const beforeHash = hashes.createDiv({ cls: 'rla-wb-diff-hash' });
    beforeHash.createSpan({ text: '变更前' });
    const beforeButton = createHashChip(beforeHash, file.before, (value) => this.copyText(value));
    if (beforeButton.tagName === 'BUTTON') {
      beforeButton.setAttribute('data-review-plan-control', `file:${index}:before`);
    }
    const afterHash = hashes.createDiv({ cls: 'rla-wb-diff-hash' });
    afterHash.createSpan({ text: '变更后' });
    const afterButton = createHashChip(afterHash, file.after, (value) => this.copyText(value));
    if (afterButton.tagName === 'BUTTON') {
      afterButton.setAttribute('data-review-plan-control', `file:${index}:after`);
    }

    const confidence = planDiffConfidence(file);
    if (confidence.ok) {
      const count = confidence.diff;
      if (confidence.unchanged) {
        createBadge(card, '内容相同', 'success');
      } else {
        const countText = `+${count.additions} · −${count.deletions}`;
        const countPill = createBadge(card, countText, 'info');
        countPill.classList.add('rla-wb-diff-count');
      }
      if (file.diff && !confidence.unchanged) {
        renderLazyDiffDetails(
          card,
          '查看差异',
          file.diff,
          `查看全部服务返回文本（+${count.additions} · −${count.deletions}）`,
          {
            reviewIndex: index,
            open: !!(reviewProgress && reviewProgress.openFileDiffs.includes(index)),
            fullOpen: !!(reviewProgress && reviewProgress.openFileFullDiffs.includes(index)),
          },
        );
      }
    } else if (file.diff) {
      card.createDiv({ cls: 'rla-wb-warning-text rla-wb-diff-warning', text: confidence.reason });
      renderLazyDiffDetails(
        card,
        '查看服务差异文本',
        file.diff,
        '查看全部服务返回文本',
        {
          reviewIndex: index,
          open: !!(reviewProgress && reviewProgress.openFileDiffs.includes(index)),
          fullOpen: !!(reviewProgress && reviewProgress.openFileFullDiffs.includes(index)),
        },
      );
    } else {
      card.createDiv({ cls: 'rla-wb-muted', text: confidence.reason });
    }
    return card;
  }

  renderPlanCard(parent, task, preview, reviewProgress = null) {
    const section = createSection(parent, '冻结计划与预览', { cls: 'rla-wb-plan-card' });
    const body = section.body;
    const currentVersion = this.plugin.data && this.plugin.data.envelope.snapshot
      ? this.plugin.data.envelope.snapshot.version
      : null;
    const sourceVersion = planSourceVersion(task.plan, this.plugin.data ? this.plugin.data.envelope : null);
    const versionGroup = body.createDiv({ cls: 'rla-wb-plan-version-group' });
    if (isSha256(sourceVersion)) {
      const row = createHashKvRow(versionGroup, '计划来源版本', sourceVersion, (value) => this.copyText(value));
      markHashReviewControl(row, 'data-review-plan-control', 'plan:source-version');
    } else {
      createKvRow(versionGroup, '计划来源版本', sourceVersion);
    }
    const planHashRow = createHashKvRow(versionGroup, '计划 SHA-256', task.planSha256, (value) => this.copyText(value));
    markHashReviewControl(planHashRow, 'data-review-plan-control', 'plan:sha256');

    if (preview) {
      const planMatches = !!task.planSha256 && shaEqual(preview.planSha, task.planSha256);
      const versionMatches = !!currentVersion && preview.sourceVersion === currentVersion;
      const matches = planMatches && versionMatches;
      const banner = body.createDiv({
        cls: `rla-wb-banner ${matches ? 'is-success' : 'is-warning'} rla-wb-preview-banner`,
      });
      banner.createDiv({
        cls: matches ? 'rla-wb-banner-text' : 'rla-wb-banner-detail',
        text: matches
          ? '预览与当前计划及来源版本匹配。'
          : '预览与当前计划或来源版本不一致；请重新预览。',
      });
      if (!matches) {
        const comparison = body.createDiv({ cls: 'rla-wb-plan-preview-comparison' });
        const previewHashRow = createHashKvRow(comparison, '预览计划 SHA-256', preview.planSha, (value) => this.copyText(value));
        markHashReviewControl(previewHashRow, 'data-review-plan-control', 'preview:sha256');
        createKvRow(comparison, '预览来源版本', preview.sourceVersion || '未提供');
      }
    }

    if (task.plan === null || task.plan === undefined) {
      const empty = body.createDiv({ cls: 'rla-wb-note' });
      empty.setText('服务未提供冻结计划内容。');
      return;
    }

    const conflicts = planConflicts(task.plan);
    if (conflicts.length > 0) {
      const banner = body.createDiv({ cls: 'rla-wb-banner is-error' });
      const detail = banner.createDiv({ cls: 'rla-wb-banner-detail rla-wb-error-text' });
      detail.setText(
        `冻结计划记录了 ${conflicts.length} 项冲突；服务不会执行该计划。请先处理冲突，再重新预览。`,
      );
      const { tbody } = createTable(body, [
        '区域',
        '路径',
        '类型',
        '期望 SHA-256',
        '实际 SHA-256',
        '差异',
      ]);
      tbody.setAttribute('data-review-plan-conflicts', 'true');
      renderPagedItems(tbody, conflicts, (conflict, index) => {
        const row = tbody.createEl('tr');
        setCellLabel(row.createEl('td', { text: conflict.area }), '区域');
        setCellLabel(row.createEl('td'), '路径').createEl('code', { cls: 'rla-wb-code', text: conflict.path || '未提供' });
        setCellLabel(row.createEl('td', { text: conflict.kind }), '类型');
        const expectedHash = createHashChip(setCellLabel(row.createEl('td'), '期望 SHA-256'), conflict.expected, (value) => this.copyText(value));
        if (expectedHash.tagName === 'BUTTON') {
          expectedHash.setAttribute('data-review-plan-control', `conflict:${index}:expected`);
        }
        const observedHash = createHashChip(setCellLabel(row.createEl('td'), '实际 SHA-256'), conflict.observed, (value) => this.copyText(value));
        if (observedHash.tagName === 'BUTTON') {
          observedHash.setAttribute('data-review-plan-control', `conflict:${index}:observed`);
        }
        const diffCell = setCellLabel(row.createEl('td'), '差异');
        if (conflict.diff) renderConflictDiff(diffCell, conflict.diff, {
          reviewIndex: index,
          open: !!(reviewProgress && reviewProgress.openPlanConflictDiffs.includes(index)),
        });
        else diffCell.setText('未提供');
      }, {
        paginationParent: body,
        initialCount: reviewProgress ? reviewProgress.displayedConflicts : PLAN_FILES_PAGE_SIZE,
        paginationClass: 'rla-wb-plan-conflict-pagination',
        buttonClass: 'rla-wb-plan-conflict-pagination-button',
        reviewFocusKey: 'plan:conflict-pagination',
        onDisplayed: (count) => {
          if (reviewProgress) reviewProgress.displayedConflicts = count;
        },
      });
    }

    const sections = planSections(task.plan);
    for (const planSection of sections) {
      if (planSection.label === '变更内容' || planSection.label === '来源版本') continue;
      if (planSection.label === '恢复' && isPlainObject(task.plan.recovery)) {
        const recovery = task.plan.recovery;
        const recoveryBlock = body.createDiv({ cls: 'rla-wb-plan-section rla-wb-recovery-summary' });
        recoveryBlock.createEl('h4', { text: '恢复位置' });
        for (const [label, key] of [
          ['目标目录', 'target_dir'],
          ['备份目录', 'backup_dir'],
          ['恢复目录', 'restore_dir'],
        ]) {
          if (typeof recovery[key] === 'string' && recovery[key]) {
            createKvRow(recoveryBlock, label, recovery[key], { code: true });
          }
        }
        if (hasOwn(recovery, 'rollback')) renderJsonDetails(recoveryBlock, '查看恢复说明', recovery.rollback, {
          reviewKey: 'recovery-rollback',
          open: !!(reviewProgress && reviewProgress.openPlanDetails.includes('recovery-rollback')),
        });
        continue;
      }
      const block = body.createDiv({ cls: 'rla-wb-plan-section' });
      const heading = block.createEl('h4');
      heading.setText(planSection.label);
      if (planSection.rawValue && typeof planSection.rawValue === 'object') {
        const details = block.createEl('details', { cls: 'rla-wb-details' });
        const reviewKey = `section:${planSection.label}`;
        details.setAttribute('data-review-plan-detail', reviewKey);
        details.open = !!(reviewProgress && reviewProgress.openPlanDetails.includes(reviewKey));
        details.createEl('summary', { text: `查看${planSection.label}` });
        details.createEl('pre', { cls: 'rla-wb-pre', text: planSection.value });
      } else {
        block.createEl('pre', { cls: 'rla-wb-pre', text: planSection.value });
      }
    }

    const files = extractPlanFiles(task.plan);
    if (files.length > 0) {
      const filesSection = body.createDiv({ cls: 'rla-wb-diff-section' });
      filesSection.createEl('h4', { text: '逐文件差异' });
      renderPagedItems(filesSection, files, (file, index) => {
        this.renderPlanFileCard(filesSection, file, index, reviewProgress);
      }, {
        initialCount: reviewProgress ? reviewProgress.displayedFiles : PLAN_FILES_PAGE_SIZE,
        paginationClass: 'rla-wb-file-pagination',
        buttonClass: 'rla-wb-file-pagination-button',
        reviewFocusKey: 'plan:file-pagination',
        onDisplayed: (count) => {
          if (reviewProgress) reviewProgress.displayedFiles = count;
        },
      });
    }

    renderPlanJsonDetails(body, task.plan, {
      open: !!(reviewProgress && reviewProgress.rawPlanOpen),
    });
  }

  renderTaskActions(parent, task, controls) {
    const section = createSection(parent, '任务操作', { cls: 'rla-wb-task-actions-card' });
    const body = section.body;
    const row = createIntentRegion(body, 'rla-wb-button-row');
    createButton(row, '获取/刷新预览', () => this.runAction(async () => {
      await this.plugin.previewTask(task.id);
      return '';
    }), {
      disabled: !controls.preview.enabled,
      title: controls.preview.reason || '读取当前冻结计划并记录预览摘要。',
      critical: true,
      icon: 'EyeOpen',
    });
    createButton(row, '批准计划', () => this.openApprove(task), {
      cls: 'rla-wb-primary',
      disabled: !controls.approve.enabled,
      title: controls.approve.reason || '只记录用户批准，不执行任务。',
    });
    createButton(row, '执行已批准计划', () => this.openRun(task), {
      disabled: !controls.run.enabled,
      title: controls.run.reason || '按当前冻结计划执行；执行状态以服务返回为准。',
    });
    createButton(row, '重试', () => this.openRetry(task), {
      cls: 'rla-wb-secondary',
      disabled: !controls.retry.enabled,
      title: controls.retry.reason || '为失败、部分完成、待人工核验、已取消或等待人工的任务请求新的尝试。',
      intent: true,
      icon: 'Refresh3',
    });
    createButton(row, '取消任务', () => this.openCancel(task), {
      cls: 'rla-wb-danger',
      disabled: !controls.cancel.enabled,
      title: controls.cancel.reason || '请求取消并查看服务回执效果；不会删除或回滚文件。',
      intent: true,
      icon: 'Xmark',
    });
    renderControlReasons(body, controls, ['preview', 'approve', 'run', 'retry', 'cancel']);
  }

  renderHandoffCard(parent, task, controls) {
    const section = createSection(parent, '人工交接与结果回传');
    const body = section.body;
    const handoff = task.handoff;
    const automatic = task.plan && task.plan.executor === 'synthetic-stdio-v1';

    if (!handoff) {
      const actions = body.createDiv({ cls: 'rla-wb-button-row' });
      createButton(actions, '获取交接信息', () => this.runAction(async () => {
        const received = await this.plugin.handoffTask(task.id);
        return received ? '已获取交接信息。' : '服务未返回交接信息。';
      }), {
        disabled: !controls.handoff.enabled,
        title: controls.handoff.reason || '获取预留产物位置和人工处理说明。',
      });
      renderControlReasons(body, controls, ['handoff']);
      return;
    }

    const binding = handoffBinding(task);
    if (!binding.ok) {
      const warning = body.createDiv({ cls: 'rla-wb-warning-text' });
      warning.setText(binding.reason);
    }
    createKvRow(body, '交接任务', handoff.taskId, { code: true });
    createKvRow(body, '交接尝试', handoff.attemptId, { code: true });
    createHashKvRow(body, '交接输入 SHA-256', handoff.inputSha256, (value) => this.copyText(value));
    createKvRow(body, '预留产物位置', handoff.artifactPath, { code: true });
    if (automatic && handoff.leaseExpiresAt) {
      createKvRow(body, '执行租约截止', handoff.leaseExpiresAt, { code: true });
    }
    if (automatic) {
      const session = this.plugin.session;
      const command = session
        ? `python -m rla workbench drive-once --port ${session.port} --workspace-id ${session.workspaceId} --task-id ${task.id} --attempt-id ${task.attemptId} --input-sha256 ${task.inputSha256} --plan-sha256 ${task.planSha256} --executor synthetic-stdio-v1`
        : '';
      const instructions = body.createDiv({ cls: 'rla-wb-plan-section' });
      instructions.createEl('h4').setText('受限本机 worker 命令');
      const pre = instructions.createEl('pre', { cls: 'rla-wb-pre' });
      pre.setText(command || '请连接同一工作区后重新读取任务。');
      if (command) {
        const actions = createIntentRegion(body, 'rla-wb-button-row');
        createButton(actions, '复制命令', () => this.runAction(async () => {
          await this.copyText(command);
          return 'drive-once 命令已复制。';
        }), {
          cls: 'rla-wb-secondary',
          title: '复制只引用当前批准任务绑定的本机命令；令牌仍从服务环境读取。',
          intent: true,
          icon: 'Copy3',
        });
      }
    } else if (handoff.instructions) {
      const instructions = body.createDiv({ cls: 'rla-wb-plan-section' });
      instructions.createEl('h4').setText('人工处理说明');
      const pre = instructions.createEl('pre', { cls: 'rla-wb-pre' });
      pre.setText(handoff.instructions);
      const actions = createIntentRegion(body, 'rla-wb-button-row');
      createButton(actions, '复制说明', () => this.runAction(async () => {
        await this.copyText(handoff.instructions);
        return '交接说明已复制到剪贴板。';
      }), {
        cls: 'rla-wb-secondary',
        title: '复制服务提供的交接说明。',
        intent: true,
        icon: 'Copy3',
      });
    }
    if (handoff.input !== null && handoff.input !== undefined) {
      renderJsonDetails(body, '交接输入', handoff.input);
    }

    const refreshRow = createIntentRegion(body, 'rla-wb-button-row');
    createButton(refreshRow, '刷新交接信息', () => this.runAction(async () => {
      const received = await this.plugin.handoffTask(task.id);
      return received ? '已刷新交接信息。' : '服务未返回交接信息。';
    }), {
      cls: 'rla-wb-secondary',
      disabled: !controls.handoff.enabled,
      title: controls.handoff.reason || '重新读取当前尝试的交接载荷。',
      intent: true,
      icon: 'Refresh3',
    });
    renderControlReasons(body, controls, ['handoff']);

    if (!automatic) this.renderResultForm(body, task, controls, binding);
  }

  renderResultForm(parent, task, controls, binding) {
    const block = parent.createDiv({ cls: 'rla-wb-result-form' });
    const heading = block.createEl('h4');
    heading.setText('提交产物摘要');
    const note = block.createDiv({ cls: 'rla-wb-note' });
    note.setText('产物必须位于上述预留位置。服务会独立核验产物，插件不会写入该路径。');

    if (!binding.ok) {
      const warning = block.createDiv({ cls: 'rla-wb-warning-text' });
      warning.setText('交接载荷未通过任务/尝试/输入绑定，不能提交结果。');
      return;
    }

    const label = block.createEl('label', { cls: 'rla-wb-field-label', text: '实际产物 SHA-256' });
    const input = block.createEl('input', { cls: 'rla-wb-input rla-wb-code' });
    input.type = 'text';
    input.autocomplete = 'off';
    input.spellcheck = false;
    input.placeholder = '64 位十六进制 SHA-256';
    input.value = this.resultDrafts.get(task.id) || '';
    input.setAttribute('aria-label', '实际产物 SHA-256');
    label.setAttribute('for', 'rla-wb-artifact-sha');
    input.id = 'rla-wb-artifact-sha';

    const feedback = block.createDiv({ cls: 'rla-wb-feedback is-neutral' });
    const actions = block.createDiv({ cls: 'rla-wb-button-row' });
    let submitButton = null;

    const update = () => {
      const raw = input.value;
      let normalized = normalizeShaInput(raw);
      if (raw.trim() === '') {
        feedback.setText('请输入服务核验后的 64 位 SHA-256。');
        feedback.className = 'rla-wb-feedback is-neutral';
      } else if (normalized) {
        feedback.setText('格式有效；提交前请核对任务、尝试、输入摘要和预留位置。');
        feedback.className = 'rla-wb-feedback is-success';
      } else {
        feedback.setText('摘要必须是 64 位十六进制字符。');
        feedback.className = 'rla-wb-feedback is-error';
      }
      if (submitButton) submitButton.disabled = !normalized || !controls.result.enabled;
    };

    input.addEventListener('input', () => {
      this.resultDrafts.set(task.id, input.value);
      update();
    });

    submitButton = createButton(actions, '提交产物摘要', () => {
      const normalized = normalizeShaInput(input.value);
      if (!normalized) {
        update();
        return;
      }
      this.resultDrafts.set(task.id, input.value);
      this.openResult(task, normalized);
    }, {
      cls: 'rla-wb-primary',
      disabled: !normalizeShaInput(input.value) || !controls.result.enabled,
      title: controls.result.reason || '提交实际产物摘要供服务独立核验。',
    });
    update();
    renderControlReasons(block, controls, ['result']);
  }

  renderEvents(parent, task) {
    const section = createSection(parent, '事件');
    const body = section.body;
    if (task.events === null) {
      renderEmpty(body, '服务未提供事件记录。');
      return;
    }
    if (task.events.length === 0) {
      renderEmpty(body, '尚无事件。');
      return;
    }
    const list = body.createDiv({ cls: 'rla-wb-event-list' });
    for (const event of task.events.slice(0, 200)) {
      const item = list.createDiv({ cls: 'rla-wb-event' });
      const head = item.createDiv({ cls: 'rla-wb-event-head' });
      const time = head.createEl('time', { cls: 'rla-wb-event-time' });
      time.setText(formatRelativeTime(event.at));
      if (event.at) {
        time.setAttribute('datetime', event.at);
        time.title = formatTimestamp(event.at);
      }
      const type = head.createEl('span', { cls: 'rla-wb-event-type' });
      type.setText(event.type || '未知事件');
      if (event.details !== null && event.details !== undefined) {
        const details = Object.assign({}, event.details);
        delete details.type;
        delete details.at;
        if (Object.keys(details).length > 0) renderJsonDetails(item, '查看事件字段', details);
      }
    }
    if (task.events.length > 200) {
      const more = body.createDiv({ cls: 'rla-wb-muted' });
      more.setText(`仅显示前 200 条事件，共 ${task.events.length} 条。`);
    }
  }

  renderEffects(parent, task) {
    const dashboardReceipt = publishedDashboardReceipt(task);
    const locatedDashboard = dashboardReceipt
      ? this.plugin.locateVaultFile(dashboardReceipt.path)
      : null;
    const section = createSection(parent, '已记录效果', { action: !!(locatedDashboard && locatedDashboard.ok) });
    if (locatedDashboard && locatedDashboard.ok) {
      createButton(section.actionEl, '打开生成总览', () => this.handleOpenFile(
        dashboardReceipt.path,
        dashboardReceipt.sha256,
      ), {
        cls: 'rla-wb-secondary',
        disabled: this.plugin.busy > 0 || this.plugin.state !== 'online',
        title: '只打开当前 Vault 索引中、由本次成功发布记录的 Dashboard.md。',
        intent: true,
        icon: 'EyeOpen',
      });
    }
    const body = section.body;
    if (task.effects === null) {
      renderEmpty(body, '服务未提供效果记录。');
      return;
    }
    if (task.effects.length === 0) {
      renderEmpty(body, '无已记录效果。');
      return;
    }
    const ul = body.createEl('ul', { cls: 'rla-wb-effect-list' });
    for (const effect of task.effects) {
      const li = ul.createEl('li');
      li.setText(boundedText(effect, 2000));
    }
  }

  backRoute() {
    if (this.routes.length > 1) this.routes.pop();
    else this.routes = [{ name: 'dashboard' }];
    this.notice = null;
    this.render();
  }

  openConfirm(options) {
    const modalOptions = Object.assign({}, options, {
      onClosed: () => this.restoreInteractionFocus(),
    });
    new RlaConfirmModal(this.app, modalOptions).open();
  }

  restoreInteractionFocus() {
    if (this.closed) return;
    const workspace = (this.app && this.app.workspace)
      || (this.plugin && this.plugin.app && this.plugin.app.workspace);
    const leaf = this.leaf;
    if (!workspace || !leaf || typeof workspace.getLeavesOfType !== 'function') return;
    const leaves = workspace.getLeavesOfType(VIEW_TYPE);
    // Respect a workbench closed or detached while the modal was open.
    if (!Array.isArray(leaves) || !leaves.includes(leaf)) return;
    if (typeof document !== 'undefined' && this.contentEl && document.activeElement
        && this.contentEl.contains(document.activeElement)) {
      return;
    }
    void revealAndFocusLeaf(workspace, leaf);
  }

  openApprove(task) {
    const preview = this.plugin.previews.get(task.id);
    if (!preview) {
      this.notice = { kind: 'error', text: '请先获取并核对计划预览。' };
      this.render();
      return;
    }
    this.openConfirm({
      title: '批准冻结计划',
      message: '批准只记录你对以下冻结计划的确认，不会立即执行。执行需要另一个明确动作。',
      confirmText: '批准此计划',
      details: `任务：${task.id}\n计划 SHA-256：${task.planSha256 || '未提供'}\n\n${planSummaryText(task.plan)}`,
      onConfirm: async () => {
        await this.plugin.approveTask(task.id, preview.planSha);
        this.notice = { kind: 'success', text: '已提交批准；执行状态以服务记录为准，任务尚未自动执行。' };
        this.render();
      },
    });
  }

  openRun(task) {
    const preview = this.plugin.previews.get(task.id);
    if (!preview) {
      this.notice = { kind: 'error', text: '请先获取并核对计划预览。' };
      this.render();
      return;
    }
    this.openConfirm({
      title: '执行已批准计划',
      message: '将按当前冻结计划请求执行。执行结果与效果由服务记录；请确认来源仍是最新状态。',
      confirmText: '执行此计划',
      details: `任务：${task.id}\n尝试：${task.attemptId || '未提供'}\n计划 SHA-256：${task.planSha256 || '未提供'}\n\n${planSummaryText(task.plan)}`,
      onConfirm: async () => {
        await this.plugin.runTask(task.id, preview.planSha);
        this.notice = { kind: 'success', text: '已提交执行请求；请以 Agent 执行状态和事件为准。' };
        this.render();
      },
    });
  }

  openRetry(task) {
    this.openConfirm({
      title: '重试任务',
      message: '重试会由服务创建新的尝试。之前的批准不会被当作新尝试的批准；请重新核对预览和计划摘要。',
      confirmText: '请求重试',
      details: `任务：${task.id}\n当前尝试：${task.attemptId || '未提供'}\n当前状态：${taskStatusLabel(task.status)}\n错误：${task.error || '未提供'}`,
      onConfirm: async () => {
        await this.plugin.retryTask(task.id);
        this.notice = { kind: 'success', text: '已请求重试；请重新预览新尝试的计划。' };
        this.render();
      },
    });
  }

  openCancel(task) {
    let effectText = '服务未提供效果记录。';
    if (task.effects !== null) {
      effectText = task.effects.length === 0
        ? '无已记录效果。'
        : task.effects.map((effect) => `• ${boundedText(effect, 400)}`).join('\n');
    }
    this.openConfirm({
      title: '取消任务',
      message: '取消请求由服务处理，取消回执会记录已观测的文件和状态。界面不会删除、覆盖或回滚任何文件。',
      confirmText: '请求取消',
      confirmTone: 'danger',
      details: `任务：${task.id}\n尝试：${task.attemptId || '未提供'}\n当前状态：${taskStatusLabel(task.status)}\n\n已记录效果：\n${effectText}`,
      onConfirm: async () => {
        await this.plugin.cancelTask(task.id);
        this.notice = { kind: 'success', text: '已提交取消请求；请查看任务回执和已记录效果。' };
        this.render();
      },
    });
  }

  openPendingReplay(record) {
    const workspaceMatches = !!(this.plugin.session
      && this.plugin.session.workspaceId === record.workspaceId);
    if (!workspaceMatches || this.plugin.state !== 'online') {
      this.notice = { kind: 'warning', text: '只能在原工作区的在线连接中重放该操作。' };
      this.render();
      return;
    }
    this.openConfirm({
      title: '使用原键重放待核对操作',
      message: '重放会以完全相同的方法、路径、请求体和本次会话内存中的原幂等键再次发送。'
        + '如果服务已经处理过，只会返回当时记录的回执，不会重复执行；原键已丢失时会拒绝重放。',
      confirmText: '重放原请求',
      confirmTone: 'danger',
      details: `操作：${record.label}\n原请求：POST ${record.path}\n`
        + `幂等键：${shortId(record.key)}\n请求体：${formatJson(record.body)}`
        + (Array.isArray(record.candidates) && record.candidates.length > 0
          ? `\n候选线索：${record.candidates.join('、')}（不视为本次请求的回执）`
          : '')
        + (Array.isArray(record.clues) && record.clues.length > 0
          ? `\n候选线索：${record.clues.join('、')}（历史事件，不证明本次产物）`
          : ''),
      onConfirm: async () => {
        await this.plugin.replayPendingReceipt(record.signature);
        this.notice = { kind: 'success', text: '重放已完成；服务返回的记录已合并，请刷新数据核对。' };
        this.render();
      },
    });
  }

  openCreateTask(kind, paperId, executor = null) {
    const controls = computeCreateControls(this.actionContext(), paperId);
    const control = kind === 'publish' ? controls.publish : controls.paperAudit;
    if (!control.enabled) {
      this.notice = { kind: 'warning', text: control.reason };
      this.render();
      return;
    }
    const paper = paperId ? this.findPaper(paperId) : null;
    const subject = kind === 'publish'
      ? '生成发布'
      : `论文审计：${paper ? (paper.title || paper.id) : paperId}`;
    const context = this.actionContext();
    const details = [`类型：${kindLabel(kind)}`, `对象：${subject}`];
    if (executor) details.push(`执行器：${executor}`);
    if (kind === 'publish') {
      const publicationCheck = this.plugin.session
        ? this.plugin.getPublicationCheck(this.plugin.session.workspaceId)
        : null;
      const publicationCheckForWorkspace = !!publicationCheck;
      let baseline;
      if (context.activeBatch) {
        baseline = `基线：活动批次 ${context.activeBatch}（预览会展示逐文件变更与恢复位置）`;
      } else if (publicationCheckForWorkspace) {
        baseline = '基线：活动批次待核对；当前不能按首批发布处理。';
      } else if (context.activeBatchState === 'empty') {
        baseline = '基线：尚无活动批次（首批发布）';
      } else {
        baseline = '基线：活动批次未知，不能按首批发布处理；请先核对当前快照。';
      }
      details.push(baseline);
      if (publicationCheckForWorkspace) {
        details.push(
          `提示：此前成功任务 ${publicationCheck.taskId} 的活动批次仍待核对。`
            + (context.activeBatch ? '当前基线来自最近一次有效快照。' : '')
            + '建议取消此窗口并使用“只读刷新批次”确认当前基线。',
        );
      }
    }
    this.openConfirm({
      title: '新建任务',
      message: '服务将创建任务并准备冻结计划；创建不会执行任何写入。之后需要预览、批准和执行。',
      confirmText: '创建任务',
      details: details.join('\n'),
      onConfirm: async () => {
        const created = await this.plugin.createTask(kind, paperId, executor);
        this.routes.push({ name: 'task', taskId: created.id });
        this.notice = { kind: 'success', text: '任务已创建；请先预览冻结计划。' };
        this.render();
      },
    });
  }

  openReading(paper, status) {
    const current = this.plugin.data ? this.plugin.data.envelope.reading[paper.id] || null : null;
    const controls = computeReadingControls(paper.id, current, this.actionContext());
    const control = status === 'read' ? controls.read : controls.deepRead;
    if (!control.enabled) {
      this.notice = { kind: 'warning', text: control.reason };
      this.render();
      return;
    }
    const label = readingLabel(status);
    this.openConfirm({
      title: `确认${label}`,
      confirmText: `记录为${label}`,
      details: `论文：${paper.title || paper.id}\n标识：${paper.id}\n状态：${label}`,
      onConfirm: async () => {
        await this.plugin.markReading(paper.id, status);
        this.notice = { kind: 'success', text: `已将阅读状态记录为${label}。` };
        this.render();
      },
    });
  }

  openResult(task, artifactSha) {
    const binding = handoffBinding(task);
    if (!binding.ok) {
      this.notice = { kind: 'error', text: binding.reason };
      this.render();
      return;
    }
    this.openConfirm({
      title: '提交产物摘要',
      message: '服务会读取预留位置并独立核验产物。请确认任务、尝试、输入摘要和实际产物摘要一致。',
      confirmText: '提交摘要',
      details: `任务：${task.id}\n尝试：${task.attemptId}\n输入 SHA-256：${task.handoff.inputSha256}\n产物位置：${task.handoff.artifactPath}\n产物 SHA-256：${artifactSha}`,
      onConfirm: async () => {
        await this.plugin.submitResult(task.id, artifactSha);
        this.resultDrafts.delete(task.id);
        this.notice = { kind: 'success', text: '已提交产物摘要；服务核验结果以任务记录为准。' };
        this.render();
      },
    });
  }

  async copyText(text) {
    if (!text) fail('nothing_to_copy', '没有可复制的文本。');
    if (typeof navigator === 'undefined' || !navigator.clipboard || typeof navigator.clipboard.writeText !== 'function') {
      fail('clipboard_unavailable', '当前环境不支持剪贴板。');
    }
    try {
      await navigator.clipboard.writeText(text);
    } catch (error) {
      fail('clipboard_unavailable', '无法写入剪贴板。');
    }
  }
}

/* ------------------------------------------------------------------ */
/* Plugin                                                              */
/* ------------------------------------------------------------------ */

function emptyIntakeDraft() {
  return {
    pdfName: '',
    doi: '',
    cslName: '',
    index: '',
    version: 'unknown',
    edition: '',
    categoryHints: '',
    category: '',
    updateCandidateId: null,
    updateCategory: '',
    attachmentRole: 'pdf',
    attachmentName: '',
  };
}

function emptyIntakeState() {
  return {
    availability: 'unknown',
    workspaceId: null,
    intakeId: null,
    categories: [],
    planOperations: ['create'],
    paused: null,
    restoreState: null,
    inputs: { pdfNames: [], cslNames: [], attachmentNames: [], truncated: false },
    records: [],
    recordsNextAfter: null,
    recordsError: null,
    selectedRecord: null,
    plans: [],
    plansTruncated: false,
    planDetails: new Map(),
    candidate: null,
    error: null,
    refreshedAt: null,
  };
}

function sameIntakeRecordSnapshot(left, right) {
  return !!left && !!right && left.recordId === right.recordId
    && left.revision === right.revision
    && shaEqual(left.recordSha256, right.recordSha256);
}

function intakeRecordSummary(detail) {
  if (!detail) return null;
  return {
    recordId: detail.recordId,
    revision: detail.revision,
    recordSha256: detail.recordSha256,
    title: detail.title,
    doi: detail.doi,
    category: detail.category,
    version: detail.version,
    attachmentCount: detail.attachmentCount,
  };
}

function intakeWriteBlocked(intake) {
  return !intake || intake.paused !== false
    || !['none', 'complete'].includes(intake.restoreState);
}

function intakePendingReconcileMatches(record, plan, workspaceId, intakeId, applyPath) {
  return !!record
    && record.action === 'apply'
    && record.workspaceId === workspaceId
    && record.intakeId === intakeId
    && record.path === applyPath
    && record.planId === plan.planId
    && isPlainObject(record.body)
    && record.body.workspace_id === workspaceId
    && shaEqual(record.body.plan_sha256, plan.planSha256)
    && record.requestStatus === 'in_progress'
    && record.recoveryAction === 'reconcile_plan'
    && ['applying', 'partial'].includes(record.planStatus);
}

class RlaWorkbenchPlugin extends Plugin {
  constructor(app, manifest) {
    super(app, manifest);
    this.session = null;
    this.data = null;
    this.state = 'offline';
    this.busy = 0;
    this.lastError = null;
    this.lastErrorCode = null;
    this.lastSuccessAt = null;
    this.markerOk = false;
    this.markerPath = null;
    this.lastObservedMarkerWorkspaceId = null;
    this.contentPrefix = '';
    this.contentLayoutAvailable = null;
    this.publicationChecks = new Map();
    this.previews = new Map();
    this.keys = new KeyRing();
    // POSTs whose response was lost. The record holds the original key, path,
    // and request body in memory only, so a reconnect to the same workspace
    // can reconcile without guessing and without resending automatically.
    this.pending = new Map();
    this.pendingWorkspaceId = null;
    this.intake = emptyIntakeState();
    this.intakePending = new Map();
  }

  async onload() {
    this.registerView(VIEW_TYPE, (leaf) => new RlaWorkbenchView(leaf, this));

    const ribbon = this.addRibbonIcon('book-open', '打开 RLA 工作台', () => {
      void this.activateView();
    });
    ribbon.classList.add('rla-wb-ribbon');

    this.addCommand({
      id: 'open-workbench',
      name: '打开 RLA 工作台',
      callback: () => {
        void this.activateView();
      },
    });

    if (typeof window !== 'undefined' && typeof window.setInterval === 'function') {
      const timer = window.setInterval(() => {
        void this.poll();
      }, POLL_INTERVAL_MS);
      this.registerInterval(timer);
    }
  }

  onunload() {
    this.disconnect();
  }

  async activateView() {
    try {
      const workspace = this.app.workspace;
      const leaves = workspace.getLeavesOfType(VIEW_TYPE);
      let leaf;
      if (leaves.length > 0) {
        // Reuse the existing tab, but bring it forward and focus it. A
        // background leaf renders without client rects and cannot be used.
        leaf = leaves[0];
      } else {
        leaf = workspace.getLeaf(true);
        if (!leaf) throw new WorkbenchError('vault_unavailable', '无法创建 Obsidian 视图。');
        await leaf.setViewState({ type: VIEW_TYPE, active: true });
      }
      await revealAndFocusLeaf(workspace, leaf);
    } catch (error) {
      new Notice(`无法打开 RLA 工作台：${errorText(error)}`);
    }
  }

  requireSession() {
    if (!this.session) fail('not_connected', '尚未连接工作区。');
    if (this.session.authFailed) fail('unauthorized', '服务拒绝了本次令牌，请断开后重新输入。');
    return this.session;
  }

  requireOnlineSession() {
    const session = this.requireSession();
    if (this.state !== 'online') {
      fail('disconnected', '连接未处于可用状态，请先重试连接。');
    }
    return session;
  }

  noteRequestError(error) {
    if (!(error instanceof WorkbenchError)) return;
    this.lastErrorCode = error.code;
    this.lastError = error.message;
    const offline = error.code === 'network'
      || error.code === 'timeout'
      || error.code === 'redirect'
      || error.code === 'unauthorized'
      || error.code === 'forbidden'
      || (error.code === 'http_error' && typeof error.status === 'number' && error.status >= 500);
    if (offline) {
      this.state = 'offline';
      if ((error.code === 'unauthorized' || error.code === 'forbidden') && this.session) {
        this.session.authFailed = true;
      }
    }
  }

  async getJson(path) {
    const session = this.requireSession();
    try {
      const response = await httpRequest({
        port: session.port,
        token: session.token,
        method: 'GET',
        path,
      });
      return response.body;
    } catch (error) {
      this.noteRequestError(error);
      throw error;
    }
  }

  currentIntakeSession(session, intakeId = null) {
    return !!(session && this.session === session
      && session.workspaceId
      && (!intakeId || session.intakeId === intakeId));
  }

  async intakeGetJson(path, session = this.requireSession()) {
    if (!session || typeof session.token !== 'string' || !session.token) {
      fail('not_connected', '尚未连接导入服务。');
    }
    assertApiPath(path);
    const response = await httpRequest({
      port: session.port,
      token: session.token,
      method: 'GET',
      path,
    });
    return response.body;
  }

  requireIntake() {
    const session = this.requireOnlineSession();
    const intake = this.intake;
    if (!intake || intake.availability !== 'bound'
        || intake.workspaceId !== session.workspaceId
        || intake.intakeId !== session.intakeId) {
      fail('intake_unavailable', '当前服务未绑定可核对身份的 P2 导入库。');
    }
    return { session, intake };
  }

  requireWritableIntake() {
    const context = this.requireIntake();
    if (intakeWriteBlocked(context.intake)) {
      fail('intake_paused', '导入库处于暂停或恢复状态；本页只允许只读核对。');
    }
    return context;
  }

  intakePath(intakeId, ...segments) {
    return buildApiPath('intake', intakeId, ...segments);
  }

  async loadIntake(session = this.session) {
    if (!session || !session.token) return;
    let rawBinding;
    try {
      rawBinding = await this.intakeGetJson(buildApiPath('intake'), session);
    } catch (error) {
      if (error instanceof WorkbenchError && error.code === 'http_error' && error.status === 404) {
        if (!this.currentIntakeSession(session)) return;
        session.intakeId = null;
        this.intake = { ...emptyIntakeState(), availability: 'unbound' };
        return;
      }
      if (!this.currentIntakeSession(session)) return;
      session.intakeId = null;
      this.intake = {
        ...emptyIntakeState(),
        availability: 'error',
        error: errorText(error),
      };
      return;
    }

    let binding;
    try {
      binding = normalizeIntakeBinding(rawBinding, session.workspaceId);
    } catch (error) {
      if (!this.currentIntakeSession(session)) return;
      session.intakeId = null;
      this.intake = {
        ...emptyIntakeState(),
        availability: 'invalid',
        error: errorText(error),
      };
      return;
    }
    if (!this.currentIntakeSession(session)) return;

    const previous = this.intake;
    const sameScope = previous && previous.workspaceId === binding.workspaceId
      && previous.intakeId === binding.intakeId;
    session.intakeId = binding.intakeId;
    this.intake = {
      ...(sameScope ? previous : emptyIntakeState()),
      ...binding,
      availability: 'bound',
      error: null,
    };

    await this.reconcileIntakePending(session, binding.intakeId);
    if (!this.currentIntakeSession(session, binding.intakeId)) return;
    await this.readIntakeLists(session, binding.intakeId);
  }

  async readIntakeLists(session, intakeId) {
    if (!this.currentIntakeSession(session, intakeId)) return false;
    const previous = this.intake;
    try {
      const [inputsRaw, plansRaw] = await Promise.all([
        this.intakeGetJson(this.intakePath(intakeId, 'inputs'), session),
        this.intakeGetJson(this.intakePath(intakeId, 'plans'), session),
      ]);
      if (!this.currentIntakeSession(session, intakeId)
          || this.intake.workspaceId !== session.workspaceId
          || this.intake.intakeId !== intakeId) return false;
      const inputs = normalizeIntakeInputs(inputsRaw, session.workspaceId, intakeId);
      const plans = normalizeIntakePlans(plansRaw, session.workspaceId, intakeId);
      const planDetails = new Map();
      for (const plan of plans.plans) {
        const old = previous.planDetails instanceof Map ? previous.planDetails.get(plan.planId) : null;
        const merged = mergeIntakePlanSummary(old, plan);
        if (merged) planDetails.set(plan.planId, merged);
        else if (plan.fieldsAfter) planDetails.set(plan.planId, plan);
      }
      this.intake = {
        ...this.intake,
        inputs,
        plans: plans.plans,
        plansTruncated: plans.truncated,
        planDetails,
        error: null,
        refreshedAt: nowIso(),
      };
      const supportsRecordActions = this.intake.planOperations.includes('update')
        || this.intake.planOperations.includes('link-attachment');
      if (!supportsRecordActions) {
        this.intake = {
          ...this.intake,
          records: [],
          recordsNextAfter: null,
          recordsError: null,
          selectedRecord: null,
        };
        return true;
      }
      try {
        await this.readIntakeRecordsPageInternal(session, intakeId, null);
      } catch (error) {
        if (this.currentIntakeSession(session, intakeId)
            && this.intake.workspaceId === session.workspaceId
            && this.intake.intakeId === intakeId) {
          this.intake = {
            ...this.intake,
            records: [],
            recordsNextAfter: null,
            recordsError: errorText(error),
            selectedRecord: null,
          };
        }
      }
      return true;
    } catch (error) {
      if (this.currentIntakeSession(session, intakeId)
          && this.intake.workspaceId === session.workspaceId
          && this.intake.intakeId === intakeId) {
        this.intake = { ...this.intake, error: errorText(error) };
      }
      return false;
    }
  }

  async readIntakeRecordsPageInternal(session, intakeId, after = null) {
    if (!this.currentIntakeSession(session, intakeId)
        || this.intake.workspaceId !== session.workspaceId
        || this.intake.intakeId !== intakeId) {
      fail('intake_identity_mismatch', '当前双库身份已变化，不能读取已有书目。');
    }
    if (after !== null && (!/^[0-9a-f]{32}$/i.test(after)
        || after !== this.intake.recordsNextAfter)) {
      fail('invalid_request', '已有书目分页游标已过期；请刷新记录列表。');
    }
    const path = after === null
      ? this.intakePath(intakeId, 'records')
      : this.intakePath(intakeId, 'records', 'after', after);
    const raw = await this.intakeGetJson(path, session);
    if (!this.currentIntakeSession(session, intakeId)
        || this.intake.workspaceId !== session.workspaceId
        || this.intake.intakeId !== intakeId) return false;
    const page = normalizeIntakeRecords(raw, session.workspaceId, intakeId);
    const currentRows = after === null ? [] : this.intake.records;
    if (after !== null && currentRows.length > 0
        && page.records.length > 0
        && currentRows[currentRows.length - 1].recordId >= page.records[0].recordId) {
      fail('invalid_response', '后续书目页没有严格递增；已拒绝合并。');
    }
    const existingIds = new Set(currentRows.map((row) => row.recordId));
    if (page.records.some((row) => existingIds.has(row.recordId))) {
      fail('invalid_response', '后续书目页与已读记录重复；已拒绝合并。');
    }
    if (after !== null && page.nextAfter === after) {
      fail('invalid_response', '后续书目页返回了重复游标。');
    }
    const records = currentRows.concat(page.records);
    let selectedRecord = this.intake.selectedRecord;
    if (selectedRecord) {
      const listed = records.find((row) => row.recordId === selectedRecord.recordId);
      if (after === null && !listed) {
        selectedRecord = null;
      } else if (listed && !sameIntakeRecordSnapshot(listed, selectedRecord.row)) {
        selectedRecord = { ...selectedRecord, stale: true };
      }
    }
    this.intake = {
      ...this.intake,
      records,
      recordsNextAfter: page.nextAfter,
      recordsError: null,
      selectedRecord,
    };
    return true;
  }

  async refreshIntakeRecords() {
    return this.withBusy(async () => {
      const { session, intake } = this.requireIntake();
      if (!intake.planOperations.some((operation) => ['update', 'link-attachment'].includes(operation))) {
        fail('unsupported_operation', '此服务只支持新建书目。');
      }
      await this.readIntakeRecordsPageInternal(session, intake.intakeId, null);
      return '已有书目列表已只读刷新；如修订或摘要变化，请重新核对所选记录。';
    });
  }

  async loadMoreIntakeRecords() {
    return this.withBusy(async () => {
      const { session, intake } = this.requireIntake();
      if (!intake.recordsNextAfter) fail('records_complete', '当前已有书目列表已到末页。');
      const after = intake.recordsNextAfter;
      await this.readIntakeRecordsPageInternal(session, intake.intakeId, after);
      return '已读取下一页已有书目。';
    });
  }

  async readIntakeRecordInternal(recordId, session = this.session, intakeId = session && session.intakeId) {
    if (!session || !intakeId || !this.currentIntakeSession(session, intakeId)
        || !safeIntakeRecordId(recordId)) {
      fail('intake_identity_mismatch', '当前双库身份或记录标识无效。');
    }
    const raw = await this.intakeGetJson(this.intakePath(intakeId, 'records', recordId), session);
    if (!this.currentIntakeSession(session, intakeId)) {
      fail('intake_identity_mismatch', '收到来自过时导入库的书目详情，已丢弃。');
    }
    return normalizeIntakeRecordDetail(raw, session.workspaceId, intakeId, recordId);
  }

  async selectIntakeRecord(recordId) {
    return this.withBusy(async () => {
      const { session, intake } = this.requireIntake();
      if (!recordId) {
        this.intake = { ...intake, selectedRecord: null };
        return '已清除所选已有书目。';
      }
      const row = intake.records.find((entry) => entry.recordId === recordId);
      if (!row || !intake.planOperations.some((operation) => ['update', 'link-attachment'].includes(operation))) {
        fail('record_missing', '请从当前双库身份下已读取的记录列表中选择书目。');
      }
      const selection = {
        recordId,
        workspaceId: session.workspaceId,
        intakeId: intake.intakeId,
        row,
        detail: null,
        loading: true,
        stale: false,
        error: null,
      };
      this.intake = { ...intake, selectedRecord: selection };
      try {
        const detail = await this.readIntakeRecordInternal(recordId, session, intake.intakeId);
        if (!this.currentIntakeSession(session, intake.intakeId)
            || this.intake.selectedRecord !== selection) {
          return '书目选择期间双库身份或选择已变化，已丢弃过时响应。';
        }
        this.intake = {
          ...this.intake,
          selectedRecord: {
            ...selection,
            detail,
            loading: false,
            stale: !sameIntakeRecordSnapshot(row, detail),
            error: null,
          },
        };
        return sameIntakeRecordSnapshot(row, detail)
          ? '已读取所选书目的完整字段和附件关系。'
          : '所选书目的修订或摘要已变化；请刷新所选记录并重新核对后再冻结计划。';
      } catch (error) {
        if (this.currentIntakeSession(session, intake.intakeId)
            && this.intake.selectedRecord === selection) {
          this.intake = {
            ...this.intake,
            selectedRecord: { ...selection, loading: false, stale: true, error: errorText(error) },
          };
        }
        throw error;
      }
    });
  }

  async refreshSelectedIntakeRecord() {
    return this.withBusy(async () => {
      const { session, intake } = this.requireIntake();
      const selection = intake.selectedRecord;
      if (!selection || selection.workspaceId !== session.workspaceId || selection.intakeId !== intake.intakeId) {
        fail('record_missing', '请先从当前记录列表选择一条书目。');
      }
      const loadingSelection = { ...selection, loading: true, error: null };
      this.intake = { ...intake, selectedRecord: loadingSelection };
      try {
        const detail = await this.readIntakeRecordInternal(selection.recordId, session, intake.intakeId);
        if (!this.currentIntakeSession(session, intake.intakeId)
            || this.intake.selectedRecord !== loadingSelection) {
          return '书目刷新期间双库身份或选择已变化，已丢弃过时响应。';
        }
        const row = intakeRecordSummary(detail);
        const records = this.intake.records.map((entry) => entry.recordId === row.recordId ? row : entry);
        this.intake = {
          ...this.intake,
          records,
          selectedRecord: {
            ...loadingSelection,
            row,
            detail,
            loading: false,
            stale: false,
            error: null,
          },
        };
        return '已显式刷新所选书目的当前修订、字段和附件关系；请重新核对后冻结计划。';
      } catch (error) {
        if (this.currentIntakeSession(session, intake.intakeId)
            && this.intake.selectedRecord === loadingSelection) {
          this.intake = {
            ...this.intake,
            selectedRecord: { ...loadingSelection, loading: false, stale: true, error: errorText(error) },
          };
        }
        throw error;
      }
    });
  }

  requireSelectedIntakeRecord(session, intake) {
    const selected = intake && intake.selectedRecord;
    const listed = selected && intake.records.find((row) => row.recordId === selected.recordId);
    if (!selected || selected.workspaceId !== session.workspaceId || selected.intakeId !== intake.intakeId
        || selected.loading || selected.stale || selected.error || !selected.detail
        || selected.detail.displayComplete !== true
        || !sameIntakeRecordSnapshot(selected.row, selected.detail)
        || !listed || !sameIntakeRecordSnapshot(listed, selected.row)) {
      fail('record_selection_stale', '请从当前双库记录列表选择并刷新一条完整、当前的书目。');
    }
    return selected.detail;
  }

  async readIntakePlanInternal(planId, session = this.session, intakeId = session && session.intakeId) {
    if (!session || !intakeId || !this.currentIntakeSession(session, intakeId)) {
      fail('intake_identity_mismatch', '当前导入库已变化，已丢弃计划响应。');
    }
    const raw = await this.intakeGetJson(this.intakePath(intakeId, 'plans', planId), session);
    if (!this.currentIntakeSession(session, intakeId)) {
      fail('intake_identity_mismatch', '当前导入库已变化，已丢弃过时计划响应。');
    }
    const plan = normalizeIntakePlan(raw, session.workspaceId, intakeId);
    const details = new Map(this.intake.planDetails instanceof Map ? this.intake.planDetails : []);
    details.set(plan.planId, plan);
    const plans = this.intake.plans.filter((entry) => entry.planId !== plan.planId);
    plans.unshift(plan);
    this.intake = { ...this.intake, plans, planDetails: details };
    return plan;
  }

  async refreshIntake() {
    return this.withBusy(async () => {
      const session = this.requireOnlineSession();
      await this.loadIntake(session);
      return this.intake.availability === 'bound'
        ? '导入库状态、Inbox 列表和近期计划已只读刷新。'
        : this.intake.availability === 'unbound'
          ? '服务未绑定 P2 导入库。'
          : '导入状态已检查；请查看导入页提示。';
    });
  }

  async readIntakePlan(planId) {
    return this.withBusy(async () => {
      const { session, intake } = this.requireIntake();
      return this.readIntakePlanInternal(planId, session, intake.intakeId);
    });
  }

  intakeMutationValue(raw, action, workspaceId, intakeId, record) {
    if (action === 'scan') return normalizeIntakeCandidate(raw, workspaceId, intakeId);
    if (['create', 'update', 'link-attachment'].includes(action)) {
      const plan = normalizeIntakePlan(raw, workspaceId, intakeId);
      const body = record && isPlainObject(record.body) ? record.body : null;
      if (!body || plan.operation !== action) {
        fail('invalid_response', '冻结计划回执的操作与原请求不匹配。');
      }
      if (action === 'create' && plan.candidateId !== body.candidate_id) {
        fail('invalid_response', '新建计划回执的候选与原请求不匹配。');
      }
      if (action === 'update'
          && (plan.recordId !== body.record_id
            || plan.revisionBefore !== body.expected_revision
            || !shaEqual(plan.recordSha256Before, body.expected_record_sha256)
            || plan.candidateId !== body.candidate_id
            || !shaEqual(plan.candidateEvidenceSha256, body.candidate_evidence_sha256))) {
        fail('invalid_response', '更新计划回执与原书目版本或准入候选摘要不匹配。');
      }
      if (action === 'link-attachment'
          && (plan.recordId !== body.record_id
            || plan.revisionBefore !== body.expected_revision
            || !shaEqual(plan.recordSha256Before, body.expected_record_sha256)
            || !plan.attachment || plan.attachment.name !== body.file_name
            || plan.attachment.role !== body.role)) {
        fail('invalid_response', '附件计划回执与所选书目版本、文件或角色不匹配。');
      }
      return plan;
    }
    assertIntakeResponseIdentity(raw, workspaceId, intakeId);
    if (typeof raw.status !== 'string'
        || (record && record.planId && raw.plan_id !== record.planId)
        || (record && record.body.plan_sha256 && raw.plan_sha256 !== record.body.plan_sha256)) {
      fail('invalid_response', '导入操作回执与冻结计划不一致。');
    }
    if (action === 'approve') {
      const approval = normalizeIntakeApproval(raw.approval || {
        plan_sha256: raw.plan_sha256,
        approved_at: raw.approved_at,
      });
      if (!approval || !shaEqual(approval.planSha256, raw.plan_sha256)) {
        fail('invalid_response', '批准回执缺少匹配的计划摘要。');
      }
      return {
        planId: raw.plan_id,
        planSha256: raw.plan_sha256.toLowerCase(),
        status: boundedText(raw.status, 80),
        approval,
      };
    }
    return {
      planId: raw.plan_id,
      planSha256: raw.plan_sha256.toLowerCase(),
      status: boundedText(raw.status, 80),
      execution: normalizeIntakeExecution(raw.execution || raw),
    };
  }

  storeIntakeMutation(record, value) {
    if (!record || !value || !this.intake
        || this.intake.workspaceId !== record.workspaceId
        || this.intake.intakeId !== record.intakeId) return;
    if (record.action === 'scan') {
      this.intake = { ...this.intake, candidate: value };
      return;
    }
    const details = new Map(this.intake.planDetails instanceof Map ? this.intake.planDetails : []);
    if (['create', 'update', 'link-attachment'].includes(record.action)) {
      details.set(value.planId, value);
      const plans = this.intake.plans.filter((plan) => plan.planId !== value.planId);
      plans.unshift(value);
      this.intake = { ...this.intake, plans, planDetails: details };
      return;
    }
    const old = details.get(value.planId)
      || this.intake.plans.find((plan) => plan.planId === value.planId);
    if (!old) return;
    const updated = record.action === 'approve'
      ? { ...old, status: value.status, approval: value.approval }
      : { ...old, status: value.status, execution: value.execution };
    details.set(updated.planId, updated);
    this.intake = {
      ...this.intake,
      plans: this.intake.plans.map((plan) => plan.planId === updated.planId ? updated : plan),
      planDetails: details,
    };
  }

  async postIntakeJson(path, body, { action, label, planId = null, replay = null } = {}) {
    const session = this.requireOnlineSession();
    const { intake } = this.requireWritableIntake();
    if (!isPlainObject(body) || body.workspace_id !== session.workspaceId) {
      fail('invalid_request', '导入 POST 必须绑定当前工作区身份。');
    }
    const prefix = this.intakePath(intake.intakeId);
    if (!path.startsWith(`${prefix}/`)) fail('invalid_request', '导入请求路径与当前库不一致。');
    const guardedAction = action || (replay && replay.action);
    if (['approve', 'apply', 'reconcile'].includes(guardedAction)) {
      const guardedPlanId = planId || (replay && replay.planId);
      const guardedPlan = this.intakePlanForAction(guardedPlanId, body.plan_sha256);
      if (!intakePlanActionable(guardedPlan, intake)) {
        fail('plan_incomplete', '冻结计划不能完整且安全显示；已拒绝批准、执行或对账请求。');
      }
    }
    const signature = actionSignature('POST', path, body);
    let record = replay;
    if (replay) {
      const replayAuthorized = replay.requestStatus === 'unknown'
        || (replay.requestStatus === 'in_progress' && replay.recoveryAction === 'retry_same_request');
      if (this.intakePending.get(signature) !== replay
          || replay.signature !== signature
          || replay.workspaceId !== session.workspaceId
          || replay.intakeId !== intake.intakeId
          || replay.path !== path
          || !replayAuthorized) {
        fail('invalid_request', '导入重放未通过原请求、状态或双库身份核对。');
      }
    } else {
      if (this.intakePending.has(signature)) {
        fail('pending_receipt', '该导入请求尚未核对回执；请先查询原键。');
      }
      record = {
        signature,
        key: this.keys.keyFor(signature),
        path,
        body: JSON.parse(JSON.stringify(body)),
        action,
        label: label || '导入操作',
        planId,
        workspaceId: session.workspaceId,
        intakeId: intake.intakeId,
        createdAt: nowIso(),
        lastError: null,
        requestStatus: null,
        recoveryAction: null,
        planStatus: null,
        result: null,
      };
    }
    const requestKey = replay ? replay.key : record.key;
    if (typeof requestKey !== 'string' || !requestKey) {
      fail('pending_key_missing', '原幂等键未保留，已拒绝重放。');
    }
    try {
      const response = await httpRequest({
        port: session.port,
        token: session.token,
        method: 'POST',
        path,
        body: replay ? replay.body : body,
        idempotencyKey: requestKey,
      });
      if (!this.currentIntakeSession(session, intake.intakeId)) {
        fail('intake_identity_mismatch', '收到来自过时工作区的导入响应，已丢弃。');
      }
      const value = this.intakeMutationValue(
        response.body,
        action || record.action,
        session.workspaceId,
        intake.intakeId,
        record,
      );
      this.keys.settle(signature, true);
      this.intakePending.delete(signature);
      this.storeIntakeMutation(record, value);
      return value;
    } catch (error) {
      if (replay || shouldRetainKeyAfterError(error)) {
        record.lastError = errorText(error);
        // Any prior recovery action authorized only the POST that just failed.
        // Query the original key again before exposing another retry.
        record.requestStatus = 'unqueried';
        record.recoveryAction = null;
        record.planStatus = null;
        record.result = null;
        this.intakePending.set(signature, record);
      } else {
        this.keys.settle(signature, true);
        this.intakePending.delete(signature);
      }
      throw error;
    }
  }

  async queryIntakeReceiptInternal(record, session = this.session) {
    if (!record || !session || !this.currentIntakeSession(session, record.intakeId)
        || record.workspaceId !== session.workspaceId) {
      fail('intake_identity_mismatch', '待核对请求不属于当前双库身份。');
    }
    const raw = await this.intakeGetJson(
      this.intakePath(record.intakeId, 'requests', record.key),
      session,
    );
    if (!this.currentIntakeSession(session, record.intakeId)) {
      fail('intake_identity_mismatch', '收到来自过时导入库的回执，已丢弃。');
    }
    const receipt = normalizeIntakeRequest(raw, session.workspaceId, record.intakeId);
    assertIntakeRequestMatches(record, receipt, session.workspaceId, record.intakeId);
    const value = receipt.requestStatus === 'recorded'
      ? this.intakeMutationValue(
        receipt.result,
        record.action,
        session.workspaceId,
        record.intakeId,
        record,
      )
      : null;
    if (!record.planId && receipt.planId) record.planId = receipt.planId;
    record.requestStatus = receipt.requestStatus;
    record.recoveryAction = receipt.recoveryAction;
    record.planStatus = receipt.planStatus;
    record.result = receipt.result;
    if (receipt.requestStatus !== 'recorded') return receipt;

    this.storeIntakeMutation(record, value);
    this.keys.settle(record.signature, true);
    this.intakePending.delete(record.signature);
    const planId = receipt.planId || record.planId || value.planId || null;
    if (planId && record.action !== 'scan') {
      await this.readIntakePlanInternal(planId, session, record.intakeId);
    }
    return receipt;
  }

  async reconcileIntakePending(session, intakeId) {
    const matching = Array.from(this.intakePending.values()).filter((record) => record
      && record.workspaceId === session.workspaceId && record.intakeId === intakeId);
    for (const record of matching) {
      try {
        await this.queryIntakeReceiptInternal(record, session);
      } catch (error) {
        if (this.currentIntakeSession(session, intakeId)) record.lastError = errorText(error);
      }
    }
  }

  intakePendingForCurrent() {
    const session = this.session;
    const intake = this.intake;
    if (!session || !intake || intake.availability !== 'bound'
        || intake.workspaceId !== session.workspaceId || intake.intakeId !== session.intakeId) return [];
    return Array.from(this.intakePending.values()).filter((record) => record
      && record.workspaceId === session.workspaceId && record.intakeId === intake.intakeId);
  }

  async queryIntakeReceipt(signature) {
    return this.withBusy(async () => {
      const record = this.intakePending.get(signature);
      if (!record) fail('pending_missing', '没有找到该导入请求的原键。');
      const receipt = await this.queryIntakeReceiptInternal(record);
      if (receipt.requestStatus === 'unknown') return '服务尚未记录原键；未重发请求。';
      if (receipt.requestStatus === 'in_progress') {
        if (receipt.recoveryAction === 'retry_same_request') {
          return '服务仍在处理原键，并明确允许使用同一请求键重试；需单独确认。';
        }
        if (receipt.recoveryAction === 'verify_effect') {
          return '服务已发现提交证据，仍需只读核验；请继续查询同一原键。未重放请求或启动对账写入。';
        }
        if (receipt.recoveryAction === 'reconcile_plan') {
          return '原键仍在处理中；服务建议独立核对关联计划，原请求尚未结案。';
        }
        if (receipt.recoveryAction === 'inspect_plan') {
          return '原键仍在处理中；服务建议只读检查最终计划，不能据此认定原请求成功。';
        }
        return '服务仍在处理原键；未重发请求。';
      }
      await this.readIntakeLists(this.session, this.session.intakeId);
      return '已按原键取回服务记录的回执，并刷新了计划状态。';
    });
  }

  async replayIntakeReceipt(signature) {
    return this.withBusy(async () => {
      const record = this.intakePending.get(signature);
      if (!record) fail('pending_missing', '没有找到该导入请求的原键。');
      const value = await this.postIntakeJson(record.path, record.body, { replay: record });
      if (record.action !== 'scan') {
        await this.readIntakeLists(this.session, record.intakeId);
        const planId = record.planId || value.planId;
        if (planId) await this.readIntakePlanInternal(planId, this.session, record.intakeId);
      }
      return value;
    });
  }

  async scanIntake(input) {
    return this.withBusy(async () => {
      const { session, intake } = this.requireWritableIntake();
      if (!isPlainObject(input)) fail('invalid_request', '候选输入无效。');
      const pdfName = typeof input.pdfName === 'string' ? input.pdfName : '';
      const doi = typeof input.doi === 'string' ? input.doi.trim() : '';
      if (!!pdfName === !!doi) fail('invalid_request', '请选择一个 Inbox PDF 或填写 DOI，不能同时提交。');
      if (pdfName && !intake.inputs.pdfNames.includes(pdfName)) fail('invalid_request', '所选 PDF 不在当前 Inbox 列表中。');
      const cslName = typeof input.cslName === 'string' ? input.cslName : '';
      if (cslName && !intake.inputs.cslNames.includes(cslName)) fail('invalid_request', '所选 CSL 文件不在当前 Inbox 列表中。');
      if (!cslName && input.index !== '' && input.index != null
          && String(input.index).trim() !== '') fail('invalid_request', 'CSL 文件与零基索引必须成对提供。');
      const body = { workspace_id: session.workspaceId };
      if (pdfName) body.pdf_name = pdfName;
      if (doi) body.doi = doi;
      if (cslName) {
        const index = typeof input.index === 'number' ? input.index : Number(input.index);
        if (!Number.isInteger(index) || index < 0) fail('invalid_request', 'CSL 零基索引必须是非负整数。');
        body.csl_name = cslName;
        body.index = index;
      }
      if (typeof input.version === 'string' && input.version && input.version !== 'unknown') body.version = input.version;
      if (typeof input.edition === 'string' && input.edition.trim()) body.edition = input.edition.trim();
      if (Array.isArray(input.categoryHints) && input.categoryHints.length) {
        body.category_hints = Array.from(new Set(input.categoryHints
          .filter((item) => typeof item === 'string')
          .map((item) => item.trim()).filter(Boolean)));
      }
      const value = await this.postIntakeJson(
        this.intakePath(intake.intakeId, 'scan'),
        body,
        { action: 'scan', label: '生成导入候选' },
      );
      return value;
    });
  }

  async createIntakePlan(candidateId, category = null) {
    return this.withBusy(async () => {
      const { session, intake } = this.requireWritableIntake();
      if (!intake.planOperations.includes('create')) {
        fail('unsupported_operation', '当前服务未开放新建书目计划。');
      }
      const candidate = intake.candidate;
      if (!candidate || candidate.candidateId !== candidateId) fail('candidate_missing', '请先生成并核对当前候选。');
      if (candidate.canFreeze !== true || candidate.blockingReasons.length > 0
          || ['duplicate', 'duplicate_conflict'].includes(candidate.status)) {
        fail('candidate_blocked', '候选未通过冻结门禁；请先处理阻断证据。');
      }
      if (category !== null && (typeof category !== 'string' || !intake.categories.includes(category))) {
        fail('unknown_category', '分类必须是当前导入库已有分类，或选择“无指定分类”。');
      }
      const body = {
        workspace_id: session.workspaceId,
        operation: 'create',
        candidate_id: candidateId,
        category,
      };
      return this.postIntakeJson(
        this.intakePath(intake.intakeId, 'plans'),
        body,
        { action: 'create', label: '冻结新建计划' },
      );
    });
  }

  markSelectedIntakeRecordStale(recordId) {
    const selected = this.intake && this.intake.selectedRecord;
    if (selected && selected.recordId === recordId) {
      this.intake = { ...this.intake, selectedRecord: { ...selected, stale: true } };
    }
  }

  async updateIntakePlan(candidateId, category = null) {
    return this.withBusy(async () => {
      const { session, intake } = this.requireWritableIntake();
      if (!intake.planOperations.includes('update')) {
        fail('unsupported_operation', '当前服务未开放已有书目更新计划。');
      }
      const candidate = intake.candidate;
      if (!candidate || candidate.candidateId !== candidateId
          || candidate.canUpdate !== true || !isSha256(candidate.candidateEvidenceSha256)
          || candidate.updateBlockingReasons.length > 0) {
        fail('candidate_blocked', '候选没有通过服务端更新门禁或缺少持久候选证据摘要。');
      }
      if (category !== null && (typeof category !== 'string' || !intake.categories.includes(category))) {
        fail('unknown_category', '分类必须是当前导入库已有分类，或选择“保留当前分类”。');
      }
      const record = this.requireSelectedIntakeRecord(session, intake);
      const body = {
        workspace_id: session.workspaceId,
        operation: 'update',
        candidate_id: candidate.candidateId,
        candidate_evidence_sha256: candidate.candidateEvidenceSha256,
        category,
        record_id: record.recordId,
        expected_revision: record.revision,
        expected_record_sha256: record.recordSha256,
      };
      try {
        return await this.postIntakeJson(
          this.intakePath(intake.intakeId, 'plans'),
          body,
          { action: 'update', label: '冻结已有书目更新计划' },
        );
      } catch (error) {
        if (error && error.serverCode === 'target_changed') this.markSelectedIntakeRecordStale(record.recordId);
        throw error;
      }
    });
  }

  async linkIntakeAttachmentPlan(recordId, fileName, role) {
    return this.withBusy(async () => {
      const { session, intake } = this.requireWritableIntake();
      if (!intake.planOperations.includes('link-attachment')) {
        fail('unsupported_operation', '当前服务未开放附件关联计划。');
      }
      const record = this.requireSelectedIntakeRecord(session, intake);
      if (record.recordId !== recordId) fail('record_selection_stale', '所选书目已变化，请重新核对。');
      if (!['pdf', 'si'].includes(role) || !safeIntakeLeafName(fileName)
          || !intake.inputs.attachmentNames.includes(fileName)
          || (role === 'pdf' && !fileName.toLowerCase().endsWith('.pdf'))) {
        fail('invalid_request', '请选择当前 Inbox 中符合角色要求的普通附件文件。');
      }
      const body = {
        workspace_id: session.workspaceId,
        operation: 'link-attachment',
        record_id: record.recordId,
        expected_revision: record.revision,
        expected_record_sha256: record.recordSha256,
        file_name: fileName,
        role,
      };
      try {
        return await this.postIntakeJson(
          this.intakePath(intake.intakeId, 'plans'),
          body,
          { action: 'link-attachment', label: role === 'pdf' ? '冻结原文关联计划' : '冻结 SI 关联计划' },
        );
      } catch (error) {
        if (error && error.serverCode === 'target_changed') this.markSelectedIntakeRecordStale(record.recordId);
        throw error;
      }
    });
  }

  intakePlanForAction(planId, planSha256) {
    const plan = this.intake.planDetails instanceof Map ? this.intake.planDetails.get(planId) : null;
    if (!plan || !shaEqual(plan.planSha256, planSha256)) fail('plan_changed', '请先读取并核对当前完整计划。');
    if (!['create', 'update', 'link-attachment'].includes(plan.operation) || plan.duplicate) {
      fail('plan_blocked', '当前工作台不支持此计划操作或服务标记了重复冲突。');
    }
    if (!intakePlanActionable(plan, this.intake)) {
      fail('plan_incomplete', '冻结计划不能完整且安全显示；已拒绝批准、执行或对账请求。');
    }
    if (!intakePlanWritable(plan, this.intake)) {
      fail('no_changes', '此计划没有可执行变更；不提供批准、执行或对账入口。');
    }
    return plan;
  }

  async approveIntakePlan(planId, planSha256) {
    return this.withBusy(async () => {
      const { session, intake } = this.requireWritableIntake();
      let plan = this.intakePlanForAction(planId, planSha256);
      plan = await this.readIntakePlanInternal(planId, session, intake.intakeId);
      if (!intakePlanActionable(plan, intake)) {
        fail('plan_incomplete', '重新读取的冻结计划不完整；已拒绝批准请求。');
      }
      if (!shaEqual(plan.planSha256, planSha256) || plan.approval
          || !['planned', 'unchanged'].includes(plan.status)) {
        fail('plan_state', '当前计划状态不允许批准；请重新读取计划。');
      }
      const body = { workspace_id: session.workspaceId, plan_sha256: planSha256 };
      const value = await this.postIntakeJson(
        this.intakePath(intake.intakeId, 'plans', planId, 'approve'),
        body,
        { action: 'approve', label: '批准导入计划', planId },
      );
      await this.readIntakeLists(session, intake.intakeId);
      await this.readIntakePlanInternal(planId, session, intake.intakeId);
      return value;
    });
  }

  async applyIntakePlan(planId, planSha256) {
    return this.withBusy(async () => {
      const { session, intake } = this.requireWritableIntake();
      let plan = this.intakePlanForAction(planId, planSha256);
      plan = await this.readIntakePlanInternal(planId, session, intake.intakeId);
      if (!intakePlanActionable(plan, intake)) {
        fail('plan_incomplete', '重新读取的冻结计划不完整；已拒绝执行请求。');
      }
      if (!shaEqual(plan.planSha256, planSha256)
          || !plan.approval || !shaEqual(plan.approval.planSha256, planSha256)
          || plan.execution || !['planned', 'unchanged', 'approved'].includes(plan.status)) {
        fail('plan_state', '计划尚未获得匹配批准、已执行或状态不允许执行。');
      }
      const body = { workspace_id: session.workspaceId, plan_sha256: planSha256 };
      const value = await this.postIntakeJson(
        this.intakePath(intake.intakeId, 'plans', planId, 'apply'),
        body,
        { action: 'apply', label: '执行已批准导入计划', planId },
      );
      await this.readIntakeLists(session, intake.intakeId);
      await this.readIntakePlanInternal(planId, session, intake.intakeId);
      return value;
    });
  }

  async reconcileIntakePlan(planId, planSha256) {
    return this.withBusy(async () => {
      const { session, intake } = this.requireWritableIntake();
      let plan = this.intakePlanForAction(planId, planSha256);
      const pendingRecords = this.intakePendingForCurrent()
        .filter((record) => record.planId === planId);
      const pendingReconcileAuthorized = pendingRecords.length === 1
        && intakePendingReconcileMatches(
          pendingRecords[0],
          plan,
          session.workspaceId,
          intake.intakeId,
          this.intakePath(intake.intakeId, 'plans', planId, 'apply'),
        );
      if (pendingRecords.length > 0 && !pendingReconcileAuthorized) {
        fail('pending_receipt', '请先查询原请求键；未决请求期间不提供对账入口。');
      }
      plan = await this.readIntakePlanInternal(planId, session, intake.intakeId);
      if (!intakePlanActionable(plan, intake)) {
        fail('plan_incomplete', '重新读取的冻结计划不完整；已拒绝对账请求。');
      }
      if (!shaEqual(plan.planSha256, planSha256) || !plan.approval
          || ['applied', 'complete', 'unchanged', 'succeeded'].includes(plan.status)
          || (plan.execution && ['applied', 'complete', 'unchanged', 'succeeded'].includes(plan.execution.status))) {
        fail('plan_state', '当前计划没有待核对的获批执行状态。');
      }
      if (!['applying', 'partial', 'aborted', 'needs_review'].includes(plan.status)
          && !(plan.execution && ['applying', 'partial', 'aborted', 'needs_review'].includes(plan.execution.status))) {
        fail('plan_state', '计划详情没有可对账的执行状态。');
      }
      const body = { workspace_id: session.workspaceId, plan_sha256: planSha256 };
      const value = await this.postIntakeJson(
        this.intakePath(intake.intakeId, 'plans', planId, 'reconcile'),
        body,
        { action: 'reconcile', label: '对账导入执行状态', planId },
      );
      await this.readIntakeLists(session, intake.intakeId);
      await this.readIntakePlanInternal(planId, session, intake.intakeId);
      if (pendingReconcileAuthorized) {
        const originalApply = pendingRecords[0];
        try {
          // Reconciliation is a distinct confirmed operation. Only the original
          // apply key's recorded response can settle its pending receipt.
          await this.queryIntakeReceiptInternal(originalApply, session);
        } catch (error) {
          if (this.intakePending.get(originalApply.signature) === originalApply
              && this.currentIntakeSession(session, intake.intakeId)) {
            originalApply.lastError = `对账后查询原键失败：${errorText(error)}`;
          }
        }
      }
      return value;
    });
  }

  rememberPendingOperation(signature, path, body, session, options) {
    const existing = this.pending.get(signature);
    if (existing) return existing;
    const operation = pendingOperationFor(path, body);
    if (!operation) return null;
    const meta = options && isPlainObject(options.pending) ? options.pending : {};
    let storedBody;
    try {
      storedBody = JSON.parse(JSON.stringify(body));
    } catch (error) {
      storedBody = { unavailable: true };
    }
    const record = {
      signature,
      key: this.keys.keyFor(signature),
      path,
      body: storedBody,
      action: operation.action,
      label: operation.label,
      taskId: operation.taskId,
      workspaceId: session.workspaceId,
      createdAt: nowIso(),
      lastError: null,
      attemptId: typeof meta.attemptId === 'string' ? meta.attemptId : null,
      previousAttemptId: typeof meta.previousAttemptId === 'string' ? meta.previousAttemptId : null,
      // Without a pre-request baseline a read-only task-list comparison could
      // mistake an older task for the one this request created.
      baselineTaskIds: operation.action === 'create'
        ? (this.data && Array.isArray(this.data.tasks)
          ? this.data.tasks.map((task) => task.id).filter((id) => typeof id === 'string').slice(0, 5000)
          : null)
        : null,
    };
    this.pending.set(signature, record);
    return record;
  }

  settlePendingOperation(signature) {
    this.keys.settle(signature, true);
    this.pending.delete(signature);
  }

  clearPendingOperations() {
    this.keys.clear();
    this.pending.clear();
    this.pendingWorkspaceId = null;
  }

  pendingOperations() {
    return Array.from(this.pending.values());
  }

  async postJson(path, body, options = {}) {
    const session = this.requireSession();
    // Pending requests belong to one authenticated workspace. A different
    // workspace must never see or replay them.
    if (this.pendingWorkspaceId !== null && this.pendingWorkspaceId !== session.workspaceId) {
      this.clearPendingOperations();
    }
    this.pendingWorkspaceId = session.workspaceId;
    const signature = actionSignature('POST', path, body);
    const replay = options && options.pendingReplay ? options.pendingReplay : null;
    let idempotencyKey;
    let pendingRecord = null;
    if (replay) {
      // Only the dedicated, user-confirmed replay passes this option. It must
      // still name the exact pending record and the exact saved request.
      if (this.pending.get(signature) !== replay
        || replay.signature !== signature
        || replay.workspaceId !== session.workspaceId
        || replay.path !== path) {
        fail('invalid_request', '重放请求与待核对记录不一致，已拒绝发送。');
      }
      if (typeof replay.key !== 'string' || !replay.key) {
        fail('pending_key_missing', '待核对记录未保留原幂等键，不能安全重放。');
      }
      idempotencyKey = replay.key;
      pendingRecord = replay;
    } else {
      // Every ordinary entry point is blocked while a receipt is pending.
      // This check runs before key generation, so a normal button can neither
      // resend the request nor create a replacement key (including after the
      // KeyRing evicted the pending key under capacity pressure).
      if (this.pending.has(signature)) {
        fail(
          'pending_receipt',
          '该请求的上一次回执尚未确认；普通入口不会重发，也不会生成新的幂等键。'
            + '请在“待核对操作”中查询回执或显式使用原键重放。',
        );
      }
      idempotencyKey = this.keys.keyFor(signature);
      pendingRecord = this.rememberPendingOperation(signature, path, body, session, options);
    }
    const requestOptions = {
      port: session.port,
      token: session.token,
      method: 'POST',
      path,
      // A replay sends exactly the bytes saved with the pending record.
      body: replay ? replay.body : body,
      idempotencyKey,
    };
    // Only an explicitly supplied budget replaces the default; the token and
    // destination stay fixed by this method.
    if (options && options.timeoutMs != null) requestOptions.timeoutMs = options.timeoutMs;
    let response;
    try {
      response = await httpRequest(requestOptions);
    } catch (error) {
      if (replay) {
        // A failed replay keeps the pending record and the exact same key so
        // another explicit attempt can be made; it never falls back to a new
        // key or an ordinary resend.
        pendingRecord.lastError = errorText(error);
        this.noteRequestError(error);
        throw error;
      }
      if (shouldRetainKeyAfterError(error)) {
        if (pendingRecord) pendingRecord.lastError = errorText(error);
      } else {
        this.settlePendingOperation(signature);
      }
      this.noteRequestError(error);
      throw error;
    }
    // The replay caller settles only after it has consumed the response, so
    // a malformed reply cannot silently discard the pending record.
    if (!replay) this.settlePendingOperation(signature);
    return response.body;
  }

  async connect({ port, token }) {
    if (this.busy > 0) fail('busy', '已有请求正在进行。');
    const validatedPort = validatePort(port);
    const validatedToken = validateToken(token);

    this.busy += 1;
    this.state = 'connecting';
    this.markerOk = false;
    this.markerPath = null;
    this.contentPrefix = '';
    this.contentLayoutAvailable = null;
    this.lastError = null;
    this.lastErrorCode = null;
    this.previews.clear();
    this.intake = emptyIntakeState();
    this.broadcast();

    let readTaskData = null;
    let reconciledPublicationTask = null;
    let readWorkspaceId = null;
    try {
      const marker = await inspectVaultMarker(this.app.vault.adapter);
      readWorkspaceId = marker.workspaceId;
      this.lastObservedMarkerWorkspaceId = marker.workspaceId;
      // Keys and pending receipts survive a disconnect/reconnect only while
      // the marker identifies the same authenticated workspace.
      if (this.pendingWorkspaceId !== null && this.pendingWorkspaceId !== marker.workspaceId) {
        this.clearPendingOperations();
      }
      this.session = {
        port: validatedPort,
        token: validatedToken,
        workspaceId: marker.workspaceId,
        markerPath: marker.markerPath,
        authFailed: false,
        lastSuccessAt: null,
      };
      this.contentPrefix = marker.contentPrefix;
      this.contentLayoutAvailable = marker.hasContentLayout;

      const snapshotBody = await this.getJson(buildApiPath('snapshot'));
      let envelope = normalizeSnapshotPayload(snapshotBody, marker.workspaceId);
      const tasksBody = await this.getJson(buildApiPath('tasks'));
      let taskData = normalizeTasksPayload(tasksBody);
      readTaskData = taskData;
      reconciledPublicationTask = this.reconcileSuccessfulPublishRunReceipts(
        taskData.tasks,
        marker.workspaceId,
      );
      const publicationCheckPending = !!this.getPublicationCheck(marker.workspaceId);
      if (publicationCheckPending || reconciledPublicationTask) {
        // For a pending publish receipt, read the identity-bound snapshot last:
        // another client may have advanced the batch while tasks were fetched.
        const latestSnapshotBody = await this.getJson(buildApiPath('snapshot'));
        envelope = normalizeSnapshotPayload(latestSnapshotBody, marker.workspaceId);
      }
      const publicationCheckResolved = this.reconcilePublicationCheck(envelope, marker.workspaceId);
      const publicationCheckUnresolved = !!this.getPublicationCheck(marker.workspaceId);
      const retainCachedEnvelope = publicationCheckUnresolved && !publicationCheckResolved
        && this.data && this.data.envelope
        && this.data.envelope.workspaceId === marker.workspaceId;
      const readEnvelope = retainCachedEnvelope ? this.data.envelope : envelope;
      this.reconcilePendingReceipts({
        envelope: readEnvelope,
        tasks: taskData.tasks,
        taskWarnings: taskData.warnings,
      }, marker.workspaceId);
      const publicationReceipt = this.getPublicationRecord(marker.workspaceId);
      if (publicationReceipt) {
        taskData = retainSuccessfulPublicationTask(
          taskData.tasks,
          taskData.warnings,
          this.data && this.data.envelope
            && this.data.envelope.workspaceId === marker.workspaceId
            ? this.data.tasks
            : null,
          publicationReceipt,
        );
        readTaskData = taskData;
      }

      this.data = {
        envelope: readEnvelope,
        tasks: taskData.tasks,
        taskWarnings: taskData.warnings,
      };
      await this.loadIntake(this.session);
      this.markerOk = true;
      this.markerPath = marker.markerPath;
      this.state = 'online';
      this.lastSuccessAt = nowIso();
      this.session.lastSuccessAt = this.lastSuccessAt;
      this.lastError = null;
      this.lastErrorCode = null;
      this.reconcilePreviews();
    } catch (error) {
      if (readTaskData && reconciledPublicationTask) {
        this.preservePublicationRunReadback(
          readTaskData,
          reconciledPublicationTask,
          readWorkspaceId,
          error,
        );
      }
      const finalError = error instanceof WorkbenchError
        ? error
        : new WorkbenchError('connect_failed', errorText(error));
      if (this.session) this.session.token = null;
      this.session = null;
      this.state = 'offline';
      this.markerOk = false;
      this.lastError = finalError.message;
      this.lastErrorCode = finalError.code;
      this.previews.clear();
      throw finalError;
    } finally {
      this.busy = Math.max(0, this.busy - 1);
      this.broadcast();
    }
  }

  disconnect() {
    if (this.busy > 0) return false;
    if (this.session) this.session.token = null;
    this.session = null;
    this.state = 'offline';
    this.markerOk = false;
    this.markerPath = null;
    this.contentPrefix = '';
    this.contentLayoutAvailable = null;
    this.lastError = null;
    this.lastErrorCode = null;
    this.previews.clear();
    // Idempotency keys and pending receipts stay in this plugin's memory: the
    // same workspace can reconnect without duplicating a lost request. The
    // bearer token itself is cleared above.
    // The last successful snapshot and timestamp intentionally remain in memory
    // for a read-only disconnected summary.
    this.broadcast();
    return true;
  }

  currentEnvelope() {
    return this.data ? this.data.envelope : null;
  }

  async readAll(useRefresh = true, options = {}) {
    if (this.busy > 0) fail('busy', '已有请求正在进行。');
    const session = this.requireSession();
    const background = !!options.background;
    const markerSession = session;

    this.busy += 1;
    if (!background) this.broadcast();
    let markerValidated = false;
    let taskDataForRead = null;
    let reconciledPublicationTask = null;
    try {
      const marker = await inspectVaultMarker(this.app.vault.adapter);
      this.lastObservedMarkerWorkspaceId = marker.workspaceId;
      if (marker.workspaceId !== markerSession.workspaceId) {
        fail('workspace_mismatch', '当前 Vault 标记与服务连接的工作区不一致，操作已拒绝。');
      }
      markerValidated = true;
      this.markerOk = true;
      this.markerPath = marker.markerPath;
      this.contentPrefix = marker.contentPrefix;
      this.contentLayoutAvailable = marker.hasContentLayout;

      const path = buildApiPath('snapshot');
      let envelopeBody;
      if (useRefresh) {
        envelopeBody = await this.postJson(buildApiPath('refresh'), {});
      } else {
        envelopeBody = await this.getJson(path);
      }
      let envelope = normalizeSnapshotPayload(envelopeBody, markerSession.workspaceId);

      const tasksBody = await this.getJson(buildApiPath('tasks'));
      let taskData = normalizeTasksPayload(tasksBody);
      taskDataForRead = taskData;
      reconciledPublicationTask = this.reconcileSuccessfulPublishRunReceipts(
        taskData.tasks,
        markerSession.workspaceId,
      );
      const publicationCheckPending = !!this.getPublicationCheck(markerSession.workspaceId);
      if (publicationCheckPending || reconciledPublicationTask) {
        // Resolve against the newest workspace-validated snapshot, not the
        // one read before the task list while another client may be publishing.
        const latestSnapshotBody = await this.getJson(path);
        envelope = normalizeSnapshotPayload(latestSnapshotBody, markerSession.workspaceId);
      }
      const publicationCheckResolved = this.reconcilePublicationCheck(envelope, markerSession.workspaceId);
      const publicationCheckUnresolved = !!this.getPublicationCheck(markerSession.workspaceId);
      const retainCachedEnvelope = publicationCheckUnresolved && !publicationCheckResolved
        && this.data && this.data.envelope
        && this.data.envelope.workspaceId === markerSession.workspaceId;
      const readEnvelope = retainCachedEnvelope ? this.data.envelope : envelope;
      this.reconcilePendingReceipts({
        envelope: readEnvelope,
        tasks: taskData.tasks,
        taskWarnings: taskData.warnings,
      }, markerSession.workspaceId);
      const publicationReceipt = this.getPublicationRecord(markerSession.workspaceId);
      if (publicationReceipt) {
        taskData = retainSuccessfulPublicationTask(
          taskData.tasks,
          taskData.warnings,
          this.data && this.data.envelope
            && this.data.envelope.workspaceId === markerSession.workspaceId
            ? this.data.tasks
            : null,
          publicationReceipt,
        );
        taskDataForRead = taskData;
      }

      this.data = retainCachedEnvelope
        ? { ...this.data, envelope: readEnvelope, tasks: taskData.tasks, taskWarnings: taskData.warnings }
        : { envelope: readEnvelope, tasks: taskData.tasks, taskWarnings: taskData.warnings };
      this.state = 'online';
      await this.loadIntake(markerSession);
      this.lastSuccessAt = nowIso();
      this.markerSessionSuccess(markerSession);
      this.lastError = null;
      this.lastErrorCode = null;
      this.reconcilePreviews();
    } catch (error) {
      if (taskDataForRead && reconciledPublicationTask) {
        this.preservePublicationRunReadback(
          taskDataForRead,
          reconciledPublicationTask,
          markerSession.workspaceId,
          error,
        );
      }
      if (!markerValidated) this.markerOk = false;
      this.state = 'offline';
      this.lastError = errorText(error);
      this.lastErrorCode = error instanceof WorkbenchError ? error.code : 'read_failed';
      if (error instanceof WorkbenchError
        && (error.code === 'unauthorized' || error.code === 'forbidden')
        && this.session) {
        this.session.authFailed = true;
      }
      throw error;
    } finally {
      this.busy = Math.max(0, this.busy - 1);
      this.broadcast();
    }
  }

  markerSessionSuccess(session) {
    if (!session) return;
    session.lastSuccessAt = this.lastSuccessAt;
  }

  getPublicationRecord(workspaceId) {
    if (!workspaceId) return null;
    return this.publicationChecks.get(workspaceId) || null;
  }

  getPublicationCheck(workspaceId) {
    const record = this.getPublicationRecord(workspaceId);
    return record && record.status === 'pending' ? record : null;
  }

  get publicationCheck() {
    const workspaceId = this.session && this.session.workspaceId
      ? this.session.workspaceId
      : this.lastObservedMarkerWorkspaceId;
    return this.getPublicationCheck(workspaceId);
  }

  storePublicationCheck(check) {
    if (!check || !check.workspaceId) return false;
    this.publicationChecks.set(check.workspaceId, check);
    return true;
  }

  reconcilePublicationCheck(envelope, workspaceId) {
    const check = this.getPublicationCheck(workspaceId);
    if (!check || check.workspaceId !== workspaceId || !envelope
        || envelope.workspaceId !== workspaceId
        || envelope.activeBatchState !== 'present'
        || typeof envelope.activeBatch !== 'string'
        || envelope.activeBatch.length === 0) return false;
    // A verified latest snapshot is the authoritative baseline, even when a
    // different client has advanced it since this task succeeded. Keep the
    // successful task proof for later bounded task-list refreshes.
    this.storePublicationCheck({ ...check, status: 'verified', lastError: null });
    return true;
  }

  setPublicationCheck(task, workspaceId) {
    if (!task || task.kind !== 'publish' || task.status !== 'succeeded'
        || !workspaceId || !task.id) return false;
    this.storePublicationCheck({
      workspaceId,
      taskId: task.id,
      attemptId: task.attemptId || null,
      batchId: publishBatchId(task),
      // Preserve the verified normalized task if another workspace replaces
      // the shared task cache before this workspace is reconciled.
      successfulTask: task,
      status: 'pending',
      observedBatch: this.data && this.data.envelope
        && this.data.envelope.workspaceId === workspaceId
        ? this.data.envelope.activeBatch
        : null,
      lastError: null,
    });
    return true;
  }

  hasPendingRunReceipt(workspaceId) {
    return Array.from(this.pending.values()).some((record) => record
      && record.action === 'run'
      && record.workspaceId === workspaceId);
  }

  reconcileSuccessfulPublishRunReceipts(tasks, workspaceId) {
    if (!Array.isArray(tasks) || !workspaceId) return null;
    const tasksById = new Map(tasks.filter((task) => task && task.id).map((task) => [task.id, task]));
    let reconciledTask = null;
    for (const record of Array.from(this.pending.values())) {
      if (!record || record.action !== 'run' || record.workspaceId !== workspaceId) continue;
      const task = tasksById.get(record.taskId);
      const body = isPlainObject(record.body) ? record.body : {};
      if (!task || task.kind !== 'publish' || task.status !== 'succeeded'
          || !runRecordedForAttempt(task, body.plan_sha256, record.attemptId)) continue;
      this.setPublicationCheck(task, workspaceId);
      this.settlePendingOperation(record.signature);
      reconciledTask = task;
    }
    return reconciledTask;
  }

  preservePublicationRunReadback(taskData, task, workspaceId, error) {
    if (taskData && Array.isArray(taskData.tasks) && this.data && this.data.envelope
        && this.data.envelope.workspaceId === workspaceId) {
      this.data = {
        ...this.data,
        tasks: taskData.tasks,
        taskWarnings: taskData.warnings,
      };
    }
    const check = this.getPublicationCheck(workspaceId);
    if (check && task && check.workspaceId === workspaceId
        && check.taskId === task.id && check.attemptId === (task.attemptId || null)) {
      this.storePublicationCheck({ ...check, lastError: errorText(error) });
    }
  }

  async refreshPublishedSnapshot(task) {
    if (!task || task.kind !== 'publish' || task.status !== 'succeeded') return;
    const session = this.session;
    if (!session || !session.workspaceId) return;
    this.setPublicationCheck(task, session.workspaceId);
    try {
      // This is read-only and reuses readAll's Vault-marker and workspace
      // identity checks. A failed read cannot change the successful POST.
      await this.readAll(false);
    } catch (error) {
      const check = this.getPublicationCheck(session.workspaceId);
      if (check && check.taskId === task.id
          && check.attemptId === (task.attemptId || null)) {
        this.storePublicationCheck({
          ...check,
          lastError: errorText(error),
        });
      }
      this.broadcast();
    }
  }

  async poll() {
    if (!this.session || this.busy > 0 || this.session.authFailed) return;
    try {
      if (this.app.workspace.getLeavesOfType(VIEW_TYPE).length === 0) return;
    } catch (error) {
      return;
    }
    try {
      await this.readAll(false, { background: true });
    } catch (error) {
      // readAll already records and broadcasts the failure.
    }
  }

  async withBusy(fn) {
    if (this.busy > 0) fail('busy', '已有请求正在进行。');
    this.busy += 1;
    this.broadcast();
    try {
      return await fn();
    } finally {
      this.busy = Math.max(0, this.busy - 1);
      this.broadcast();
    }
  }

  broadcast() {
    try {
      if (!this.app || !this.app.workspace) return;
      const leaves = this.app.workspace.getLeavesOfType(VIEW_TYPE);
      for (const leaf of leaves) {
        const view = leaf.view;
        if (view && typeof view.requestRender === 'function') view.requestRender(true);
      }
    } catch (error) {
      // A closed workspace must not break plugin operations.
    }
  }

  upsertTask(task) {
    if (!this.data || !task) return;
    const index = this.data.tasks.findIndex((item) => item.id === task.id);
    if (index >= 0) this.data.tasks[index] = task;
    else this.data.tasks.unshift(task);
  }

  taskById(taskId) {
    if (!this.data) return null;
    return this.data.tasks.find((task) => task.id === taskId) || null;
  }

  tasksForPaper(paperId) {
    if (!this.data || !paperId) return [];
    return this.data.tasks.filter((task) => task.paperId === paperId);
  }

  reconcilePreviews() {
    if (!this.data) {
      this.previews.clear();
      return;
    }
    for (const [taskId, preview] of this.previews) {
      const task = this.data.tasks.find((item) => item.id === taskId);
      if (!task || !task.planSha256 || !shaEqual(preview.planSha, task.planSha256)) {
        this.previews.delete(taskId);
      }
    }
  }

  evaluatePendingReceipt(record, data = this.data) {
    if (!record || !data) return { settled: false, detail: '尚无最新快照与任务数据。' };
    const body = isPlainObject(record.body) ? record.body : {};
    if (record.action === 'create') {
      if (!Array.isArray(record.baselineTaskIds)) {
        return {
          settled: false,
          candidates: [],
          detail: '缺少创建前的任务基线，无法只读判断；请显式使用原键重放。',
        };
      }
      const baseline = new Set(record.baselineTaskIds);
      const candidates = data.tasks.filter((task) => {
        if (baseline.has(task.id)) return false;
        if (typeof body.kind === 'string' && task.kind !== body.kind) return false;
        if (body.kind === 'paper_audit'
          && typeof body.paper_id === 'string'
          && task.paperId !== body.paper_id) return false;
        return true;
      });
      // Another client can create a task of the same kind for the same paper,
      // so a read-only list match is only a clue, never an exact receipt.
      // Keep the pending record and its original key until the user replays
      // the original request and the service answers that exact key.
      if (candidates.length > 0) {
        const ids = candidates.map((task) => task.id).join('、');
        return {
          settled: false,
          candidates: candidates.map((task) => task.id),
          detail: `任务列表出现 ${candidates.length} 个候选任务（${ids}），可能来自其他客户端；`
            + '只有使用原键重放得到确切回执才结案。',
        };
      }
      return {
        settled: false,
        candidates: [],
        detail: '任务列表中尚未出现本次请求创建的任务；请显式使用原键重放核对。',
      };
    }
    if (record.action === 'reading') {
      const reading = data.envelope && isPlainObject(data.envelope.reading)
        ? data.envelope.reading
        : {};
      return reading[body.paper_id] === body.status
        ? { settled: true, detail: `快照已记录论文 ${body.paper_id} 的阅读状态。` }
        : { settled: false, detail: '快照尚未显示该阅读状态。' };
    }
    const task = record.taskId
      ? data.tasks.find((item) => item && item.id === record.taskId) || null
      : null;
    if (!task) return { settled: false, detail: '该任务不在当前任务列表中。' };
    const planSha = typeof body.plan_sha256 === 'string' ? body.plan_sha256 : null;
    if (record.action === 'approve') {
      return approvalRecorded(task, planSha)
        ? { settled: true, detail: '已确认同一计划摘要的批准记录。', task }
        : { settled: false, detail: '尚未确认同一计划摘要的批准记录。', task };
    }
    if (record.action === 'run') {
      return runRecordedForAttempt(task, planSha, record.attemptId)
        ? { settled: true, detail: `已确认该尝试的执行结果：${taskStatusLabel(task.status)}。`, task }
        : { settled: false, detail: '尚未确认该尝试的执行结果。', task };
    }
    if (record.action === 'retry') {
      if (record.previousAttemptId && task.attemptId && task.attemptId !== record.previousAttemptId) {
        return { settled: true, detail: `服务已创建新尝试 ${task.attemptId}。`, task };
      }
      return { settled: false, detail: '尚未确认新的尝试。', task };
    }
    if (record.action === 'cancel') {
      return task.status === 'cancelled'
        ? { settled: true, detail: '已确认服务将任务记录为已取消。', task }
        : { settled: false, detail: '尚未确认取消回执。', task };
    }
    if (record.action === 'handoff') {
      return task.handoff
        ? { settled: true, detail: '已确认任务包含交接载荷。', task }
        : { settled: false, detail: '尚未确认交接载荷。', task };
    }
    if (record.action === 'result') {
      const attemptId = typeof body.attempt_id === 'string' ? body.attempt_id : null;
      const artifactSha = typeof body.artifact_sha256 === 'string'
        ? body.artifact_sha256.toLowerCase()
        : null;
      const verifiedEvents = (Array.isArray(task.events) ? task.events : []).filter((event) => {
        if (!isPlainObject(event) || event.type !== 'result_verified') return false;
        const details = isPlainObject(event.details) ? event.details : {};
        if (attemptId && details.attempt_id !== attemptId && event.attempt_id !== attemptId) {
          return false;
        }
        return true;
      });
      if (verifiedEvents.length > 0) {
        // The event carries only the attempt and plan, never the artifact
        // digest, so it cannot prove this request's artifact. Keep the key and
        // show the event as a clue; only the original-key replay is exact.
        return {
          settled: false,
          clues: verifiedEvents.slice(0, 5).map((event) => {
            const details = isPlainObject(event.details) ? event.details : {};
            const at = typeof event.at === 'string' && event.at ? `，${event.at}` : '';
            const plan = typeof details.plan_sha256 === 'string' && details.plan_sha256
              ? `，计划 ${shortSha(details.plan_sha256)}`
              : '';
            return `result_verified${at}${plan}`;
          }),
          detail: `历史 result_verified 事件不含产物摘要${artifactSha ? '，不能证明本次提交的产物' : ''}；`
            + '请显式使用原键重放核对。',
          task,
        };
      }
      return { settled: false, detail: '尚未确认产物核验事件；请显式使用原键重放核对。', task };
    }
    return { settled: false, detail: '无法只读确认该操作；请显式使用原键重放。', task };
  }

  // Read-only reconciliation over the latest snapshot and task list. It
  // settles a receipt when the service state proves the request took effect;
  // it never sends the original approval or write again.
  reconcilePendingReceipts(data = this.data, workspaceId = this.session && this.session.workspaceId) {
    if (!workspaceId || !data) return 0;
    let settled = 0;
    for (const record of Array.from(this.pending.values())) {
      if (record.workspaceId !== workspaceId) continue;
      const outcome = this.evaluatePendingReceipt(record, data);
      if (outcome.settled) {
        if (record.action === 'run' && outcome.task
            && outcome.task.kind === 'publish' && outcome.task.status === 'succeeded') {
          this.setPublicationCheck(outcome.task, record.workspaceId);
        }
        this.settlePendingOperation(record.signature);
        settled += 1;
      } else if (Array.isArray(outcome.candidates) || Array.isArray(outcome.clues)) {
        // Clues only; the record and its key stay pending.
        record.candidates = Array.isArray(outcome.candidates) ? outcome.candidates : [];
        record.clues = Array.isArray(outcome.clues) ? outcome.clues : [];
        record.lastDetail = outcome.detail;
      }
    }
    return settled;
  }

  async queryPendingReceipt(signature) {
    const record = this.pending.get(signature);
    if (!record) fail('not_found', '待核对操作不存在或已经结算。');
    const session = this.requireOnlineSession();
    if (record.workspaceId !== session.workspaceId) {
      fail('workspace_mismatch', '待核对操作属于其他工作区，当前连接不能核对。');
    }
    // readAll owns the busy counter; nesting this inside withBusy would fail.
    await this.readAll(false);
    const latest = this.pending.get(signature);
    if (!latest) return { settled: true, detail: '只读刷新已确认该操作完成。' };
    const outcome = this.evaluatePendingReceipt(latest);
    if (outcome.settled) {
      this.settlePendingOperation(signature);
      this.broadcast();
    } else if (Array.isArray(outcome.candidates) || Array.isArray(outcome.clues)) {
      latest.candidates = Array.isArray(outcome.candidates) ? outcome.candidates : [];
      latest.clues = Array.isArray(outcome.clues) ? outcome.clues : [];
      latest.lastDetail = outcome.detail;
      this.broadcast();
    }
    return {
      settled: outcome.settled,
      detail: outcome.detail,
      candidates: Array.isArray(outcome.candidates) ? outcome.candidates : [],
      clues: Array.isArray(outcome.clues) ? outcome.clues : [],
    };
  }

  async replayPendingReceipt(signature) {
    let publicationTask = null;
    const result = await this.withBusy(async () => {
      const session = this.requireOnlineSession();
      const record = this.pending.get(signature);
      if (!record) fail('not_found', '待核对操作不存在或已经结算。');
      if (record.workspaceId !== session.workspaceId) {
        fail('workspace_mismatch', '待核对操作属于其他工作区，当前连接不能重放。');
      }
      // The pending record owns the original key; the KeyRing may have
      // evicted it under capacity pressure. Never generate a replacement.
      if (typeof record.key !== 'string' || !record.key) {
        fail('pending_key_missing', '待核对记录未保留原幂等键，不能安全重放；请先查询回执。');
      }
      if (this.keys.has(signature) && this.keys.keyFor(signature) !== record.key) {
        fail('pending_key_missing', '幂等键与待核对记录不一致，已拒绝重放；请先查询回执。');
      }
      // A replayed publish run may be the write that timed out, so it keeps
      // the same dedicated budget as a normal synchronous execution. Other
      // requests keep the default budget.
      let replayOptions;
      if (record.action === 'run') {
        const known = record.taskId ? this.taskById(record.taskId) : null;
        // An unknown task could be a publish run; allow the bounded budget.
        replayOptions = known
          ? (runRequestOptions(known) || undefined)
          : { timeoutMs: PUBLISH_RUN_TIMEOUT_MS };
      }
      const response = await this.postJson(record.path, record.body, {
        ...(replayOptions || {}),
        pendingReplay: record,
      });
      let task = null;
      if (record.action !== 'reading') {
        const recorded = normalizeTaskResponse(response);
        if (record.action === 'run' && recorded.kind === 'publish' && recorded.status === 'succeeded') {
          publicationTask = recorded;
        }
        task = recorded;
        // The recorded response predates any later progress. Prefer the
        // current task record and refresh it read-only instead of
        // overwriting the screen with the historical receipt.
        if (this.taskById(recorded.id)) {
          task = this.taskById(recorded.id);
        } else {
          this.upsertTask(recorded);
        }
        const refreshId = record.taskId || recorded.id;
        if (refreshId) {
          try {
            task = await this.fetchTask(refreshId);
            this.upsertTask(task);
            if (record.action === 'run' && task.kind === 'publish' && task.status === 'succeeded') {
              publicationTask = task;
            }
          } catch (error) {
            // Keep the current or response-shaped task when the read fails.
          }
        }
      } else if (this.data && isPlainObject(record.body)
        && READING_STATUSES.includes(record.body.status)) {
        const paperId = record.body.paper_id;
        const current = this.data.envelope.reading[paperId];
        // Never let a historical receipt regress the current snapshot.
        if (!READING_STATUSES.includes(current)) {
          this.data.envelope.reading[paperId] = record.body.status;
        }
      }
      this.settlePendingOperation(signature);
      return { record, task };
    });
    if (publicationTask) await this.refreshPublishedSnapshot(publicationTask);
    return result;
  }

  async fetchTask(taskId) {
    const path = buildApiPath('tasks', taskId);
    const body = await this.getJson(path);
    return normalizeTaskResponse(body);
  }

  async previewTask(taskId) {
    return this.withBusy(async () => {
      this.requireOnlineSession();
      const envelope = this.currentEnvelope();
      if (!envelope) fail('not_connected', '尚无可用快照。');
      // The service re-freezes the plan at preview time. Reading the task
      // alone would show a stale plan and skip the conflict re-check.
      const body = await this.postJson(buildApiPath('tasks', taskId, 'preview'), {});
      const task = normalizeTaskResponse(body);
      this.upsertTask(task);
      if (!task.planSha256 || !isSha256(task.planSha256)) {
        fail('preview_unavailable', '任务未提供有效的计划摘要，不能预览。');
      }
      if (task.plan === null || task.plan === undefined) {
        fail('preview_unavailable', '服务未提供冻结计划内容，不能预览或批准。');
      }
      const screenVersion = envelope.snapshot ? envelope.snapshot.version : null;
      const preview = {
        planSha: task.planSha256,
        attemptId: task.attemptId,
        // Bind the preview to the source version frozen into the plan, not
        // just the version this screen happened to load.
        sourceVersion: planSourceVersionValue(task.plan) || screenVersion,
        conflicts: planConflicts(task.plan).length,
        at: nowIso(),
      };
      this.previews.set(task.id, preview);
      return preview;
    });
  }

  previewStillValid(task, preview) {
    if (!preview) return false;
    if (!task.planSha256 || !shaEqual(preview.planSha, task.planSha256)) return false;
    const envelope = this.currentEnvelope();
    const currentVersion = envelope && envelope.snapshot ? envelope.snapshot.version : null;
    return preview.sourceVersion === currentVersion;
  }

  // Recover a request whose response was lost without resending it. The
  // latest task is read once; if it proves the request took effect the key is
  // settled. Otherwise the user must choose the explicit replay control.
  // Local state checks are deliberately skipped here: a task that already
  // moved past the requested state is exactly what a lost response leaves
  // behind, and it must not block reading the recorded outcome.
  async reconcilePendingTaskRequest(taskId, signature, recorded) {
    const task = await this.fetchTask(taskId);
    this.upsertTask(task);
    if (recorded(task)) {
      this.settlePendingOperation(signature);
      return task;
    }
    fail(
      'pending_receipt',
      '上一次请求的回执尚未确认；请在“待核对操作”中查询回执或显式使用原键重放。',
    );
  }

  async approveTask(taskId, planSha) {
    return this.withBusy(async () => {
      this.requireOnlineSession();
      if (!isSha256(planSha)) fail('invalid_request', '计划摘要无效。');
      const path = buildApiPath('tasks', taskId, 'approve');
      const requestBody = { plan_sha256: planSha };
      const signature = actionSignature('POST', path, requestBody);
      // A pending record still supports read-only reconciliation even when
      // the KeyRing evicted its key; only the dedicated replay may resend.
      if (this.pending.has(signature) || this.keys.has(signature)) {
        return this.reconcilePendingTaskRequest(
          taskId,
          signature,
          (task) => approvalRecorded(task, planSha),
        );
      }
      const envelope = this.currentEnvelope();
      if (!envelope || envelope.sourceStatus !== 'fresh') {
        fail('stale_source', '来源不是最新状态，请先刷新来源再批准。');
      }
      const task = await this.fetchTask(taskId);
      this.upsertTask(task);
      if (task.status !== 'awaiting_approval') {
        fail('task_state', `任务状态为“${taskStatusLabel(task.status)}”，不能批准。`);
      }
      if (!task.planSha256 || !shaEqual(task.planSha256, planSha)) {
        fail('plan_changed', '任务计划摘要已变化，请重新预览。');
      }
      const conflicts = planConflicts(task.plan);
      if (conflicts.length > 0) {
        fail('plan_conflicts', `冻结计划记录了 ${conflicts.length} 项冲突，不能批准；请先处理冲突并重新预览。`);
      }
      const preview = this.previews.get(task.id);
      if (!this.previewStillValid(task, preview)) {
        fail('preview_required', '请先预览当前计划，并确认来源版本没有变化。');
      }
      const body = await this.postJson(path, requestBody);
      const updated = normalizeTaskResponse(body);
      this.upsertTask(updated);
      return updated;
    });
  }

  async runTask(taskId, planSha) {
    const updated = await this.withBusy(async () => {
      this.requireOnlineSession();
      if (!isSha256(planSha)) fail('invalid_request', '计划摘要无效。');
      const path = buildApiPath('tasks', taskId, 'run');
      const requestBody = { plan_sha256: planSha };
      const signature = actionSignature('POST', path, requestBody);
      // A pending record still supports read-only reconciliation even when
      // the KeyRing evicted its key; only the dedicated replay may resend.
      if (this.pending.has(signature) || this.keys.has(signature)) {
        const preview = this.previews.get(taskId);
        const pendingRecord = this.pending.get(signature);
        // After a reconnect the preview is gone; the pending record still
        // remembers which attempt the lost request was for.
        const attemptId = pendingRecord && pendingRecord.attemptId
          ? pendingRecord.attemptId
          : (preview ? preview.attemptId : null);
        return this.reconcilePendingTaskRequest(
          taskId,
          signature,
          (task) => runRecordedForAttempt(task, planSha, attemptId),
        );
      }
      const envelope = this.currentEnvelope();
      if (!envelope || envelope.sourceStatus !== 'fresh') {
        fail('stale_source', '来源不是最新状态，请先刷新来源再执行。');
      }
      const task = await this.fetchTask(taskId);
      this.upsertTask(task);
      if (task.status !== 'approved') {
        fail('task_state', `任务状态为“${taskStatusLabel(task.status)}”，不能执行。`);
      }
      if (!task.planSha256 || !shaEqual(task.planSha256, planSha)) {
        fail('plan_changed', '任务计划摘要已变化，请重新预览。');
      }
      const conflicts = planConflicts(task.plan);
      if (conflicts.length > 0) {
        fail('plan_conflicts', `冻结计划记录了 ${conflicts.length} 项冲突，服务不会执行；请先处理冲突并重新预览。`);
      }
      const preview = this.previews.get(task.id);
      if (!this.previewStillValid(task, preview)) {
        fail('preview_required', '请先预览当前计划，并确认来源版本没有变化。');
      }
      const body = await this.postJson(path, requestBody, {
        ...(runRequestOptions(task) || {}),
        pending: { attemptId: preview.attemptId },
      });
      const updated = normalizeTaskResponse(body);
      this.upsertTask(updated);
      return updated;
    });
    if (updated.kind === 'publish' && updated.status === 'succeeded') {
      await this.refreshPublishedSnapshot(updated);
    }
    return updated;
  }

  async retryTask(taskId) {
    return this.withBusy(async () => {
      this.requireOnlineSession();
      const task = await this.fetchTask(taskId);
      this.upsertTask(task);
      if (!RETRYABLE_TASK_STATUSES.includes(task.status)) {
        fail('task_state', `任务状态为“${taskStatusLabel(task.status)}”，不能重试。`);
      }
      const body = await this.postJson(buildApiPath('tasks', task.id, 'retry'), {}, {
        pending: { previousAttemptId: task.attemptId },
      });
      const updated = normalizeTaskResponse(body);
      this.upsertTask(updated);
      this.previews.delete(updated.id);
      return updated;
    });
  }

  async cancelTask(taskId) {
    return this.withBusy(async () => {
      this.requireOnlineSession();
      const task = await this.fetchTask(taskId);
      this.upsertTask(task);
      if (!CANCELABLE_TASK_STATUSES.includes(task.status)) {
        fail('task_state', `任务状态为“${taskStatusLabel(task.status)}”，不能取消。`);
      }
      const body = await this.postJson(buildApiPath('tasks', task.id, 'cancel'), {});
      const updated = normalizeTaskResponse(body);
      this.upsertTask(updated);
      this.previews.delete(updated.id);
      return updated;
    });
  }

  async handoffTask(taskId) {
    return this.withBusy(async () => {
      this.requireOnlineSession();
      const body = await this.postJson(buildApiPath('tasks', taskId, 'handoff'), {});
      const updated = normalizeTaskResponse(body);
      this.upsertTask(updated);
      return updated.handoff;
    });
  }

  async submitResult(taskId, artifactSha) {
    return this.withBusy(async () => {
      this.requireOnlineSession();
      if (!isSha256(artifactSha)) fail('invalid_request', '产物 SHA-256 无效。');
      const task = await this.fetchTask(taskId);
      this.upsertTask(task);
      const binding = handoffBinding(task);
      if (!binding.ok) fail('handoff_invalid', binding.reason);
      if (!HANDOFF_TASK_STATUSES.includes(task.status)) {
        fail('task_state', `任务状态为“${taskStatusLabel(task.status)}”，不能提交产物摘要。`);
      }
      const body = await this.postJson(buildApiPath('tasks', task.id, 'result'), {
        task_id: task.id,
        attempt_id: task.attemptId,
        input_sha256: task.handoff.inputSha256,
        artifact_sha256: artifactSha.toLowerCase(),
      });
      const updated = normalizeTaskResponse(body);
      this.upsertTask(updated);
      return updated;
    });
  }

  async createTask(kind, paperId, executor = null) {
    return this.withBusy(async () => {
      this.requireOnlineSession();
      if (kind !== 'publish' && kind !== 'paper_audit') {
        fail('invalid_request', '任务类型无效。');
      }
      const envelope = this.currentEnvelope();
      if (kind === 'publish' && (!envelope || !envelope.snapshot)) {
        fail('source_unavailable', '来源不可用，暂无可用快照；请先刷新来源。');
      }
      if (kind === 'paper_audit' && !paperId) {
        fail('invalid_request', '论文审计任务需要论文标识。');
      }
      if (executor !== null && (kind !== 'paper_audit' || executor !== 'synthetic-stdio-v1')) {
        fail('invalid_request', '执行器无效。');
      }
      const body = { kind };
      if (kind === 'paper_audit') body.paper_id = paperId;
      if (executor !== null) body.executor = executor;
      const response = await this.postJson(buildApiPath('tasks'), body);
      const task = normalizeTaskResponse(response);
      this.upsertTask(task);
      return task;
    });
  }

  async markReading(paperId, status) {
    return this.withBusy(async () => {
      this.requireOnlineSession();
      if (!paperId) fail('invalid_request', '论文标识无效。');
      if (!READING_STATUSES.includes(status)) fail('invalid_request', '阅读状态无效。');
      await this.postJson(buildApiPath('reading-events'), {
        paper_id: paperId,
        status,
      });
      if (this.data) this.data.envelope.reading[paperId] = status;
      return status;
    });
  }

  async refreshTasks() {
    const session = this.requireOnlineSession();
    const publicationCheckPending = !!this.getPublicationCheck(session.workspaceId);
    if (publicationCheckPending || this.hasPendingRunReceipt(session.workspaceId)) {
      await this.readAll(false);
      return this.data ? this.data.tasks : [];
    }
    return this.withBusy(async () => {
      this.requireOnlineSession();
      const body = await this.getJson(buildApiPath('tasks'));
      let taskData = normalizeTasksPayload(body);
      if (!this.data) fail('not_connected', '尚无可用快照。');
      this.reconcilePendingReceipts({
        envelope: this.data.envelope,
        tasks: taskData.tasks,
        taskWarnings: taskData.warnings,
      }, session.workspaceId);
      const publicationReceipt = this.getPublicationRecord(session.workspaceId);
      if (publicationReceipt) {
        const cachedTasks = this.data.envelope
          && this.data.envelope.workspaceId === session.workspaceId
          ? this.data.tasks
          : null;
        taskData = retainSuccessfulPublicationTask(
          taskData.tasks,
          taskData.warnings,
          cachedTasks,
          publicationReceipt,
        );
      }
      this.data.tasks = taskData.tasks;
      this.data.taskWarnings = taskData.warnings;
      this.reconcilePreviews();
      return taskData.tasks;
    });
  }

  locateVaultFile(rawPath) {
    if (!this.session) {
      return { ok: false, reason: '尚未连接工作区。' };
    }
    if (!this.markerOk) {
      return { ok: false, reason: 'Vault 标记尚未通过本次连接校验，文件导航已禁用。' };
    }
    try {
      const vaultPath = resolveContentPath(rawPath, this.contentPrefix);
      const file = fileForPath(this.app, vaultPath);
      if (!file) {
        return { ok: false, reason: `当前 Vault 索引中没有 ${vaultPath}。` };
      }
      return { ok: true, path: vaultPath, file };
    } catch (error) {
      return { ok: false, reason: errorText(error) };
    }
  }

  async openVaultFile(rawPath, expectedSha256 = null) {
    const located = this.locateVaultFile(rawPath);
    if (!located.ok) fail('file_unavailable', located.reason);
    if (expectedSha256 !== null) {
      if (!isSha256(expectedSha256)) {
        fail('invalid_request', '无法核验文件：预期 SHA-256 无效，文件未打开。');
      }
      const vault = this.app && this.app.vault;
      if (!vault || typeof vault.readBinary !== 'function') {
        fail('file_unavailable', '当前 Vault 不支持读取文件内容以核验 SHA-256，文件未打开。');
      }
      let binary;
      try {
        binary = await vault.readBinary(located.file);
      } catch (error) {
        fail('file_unavailable', '无法读取当前 Vault 文件以核验 SHA-256，文件未打开。');
      }
      if (!(binary instanceof ArrayBuffer) && !ArrayBuffer.isView(binary)) {
        fail('file_unavailable', 'Vault 未返回可核验的二进制文件内容，文件未打开。');
      }
      const bytes = binary instanceof ArrayBuffer
        ? Buffer.from(binary)
        : Buffer.from(binary.buffer, binary.byteOffset, binary.byteLength);
      const actualSha256 = crypto.createHash('sha256').update(bytes).digest('hex');
      if (!shaEqual(actualSha256, expectedSha256)) {
        fail('file_changed', '当前 Vault 文件与成功发布计划中的 Dashboard SHA-256 不符，文件未打开。');
      }
    }
    const leaf = this.app.workspace.getLeaf(true);
    if (!leaf || typeof leaf.openFile !== 'function') {
      fail('vault_unavailable', '当前工作区无法打开文件。');
    }
    await leaf.openFile(located.file);
    return located.path;
  }
}

function normalizeTaskResponse(body) {
  if (isPlainObject(body) && isPlainObject(body.task)) return normalizeTask(body.task);
  // A paper-audit run returns the frozen handoff envelope around the task.
  if (isPlainObject(body) && isPlainObject(body.task_body)) return normalizeTask(body.task_body);
  return normalizeTask(body);
}

function publishBatchId(task) {
  if (!task || task.kind !== 'publish' || !isPlainObject(task.plan)
      || task.plan.kind !== 'rla_workbench_publish_plan') return null;
  const batchId = task.plan.batch_id;
  return isPublishBatchId(batchId) ? batchId : null;
}

function publishedDashboardReceipt(task) {
  if (!task || task.id == null || task.kind !== 'publish' || task.status !== 'succeeded'
      || !task.attemptId || !isSha256(task.planSha256)) return null;
  const batchId = publishBatchId(task);
  if (!batchId || !Array.isArray(task.plan.changes) || !Array.isArray(task.effects)) return null;
  const path = `Generated/${batchId}/Dashboard.md`;
  const dashboardChanges = task.plan.changes.filter((change) => isPlainObject(change) && change.path === path);
  const receipt = task.dashboardReceipt;
  if (dashboardChanges.length !== 1 || !receipt || receipt.path !== path
      || !isSha256(receipt.sha256)
      || !shaEqual(dashboardChanges[0].after_sha256, receipt.sha256)) return null;
  return { path, sha256: receipt.sha256.toLowerCase() };
}

function publishedDashboardPath(task) {
  const receipt = publishedDashboardReceipt(task);
  return receipt ? receipt.path : null;
}

module.exports = RlaWorkbenchPlugin;
module.exports.RlaWorkbenchPlugin = RlaWorkbenchPlugin;
module.exports.RlaWorkbenchView = RlaWorkbenchView;
module.exports.RlaConfirmModal = RlaConfirmModal;
module.exports.__test = {
  WorkbenchError,
  fail,
  isPlainObject,
  isSha256,
  shaEqual,
  normalizeShaInput,
  shortId,
  shortSha,
  formatTimestamp,
  formatRelativeTime,
  formatByteCount,
  sanitizeJson,
  formatJson,
  formatPlanJson,
  formatTextValue,
  validatePort,
  validateToken,
  makeIdempotencyKey,
  actionSignature,
  pendingOperationFor,
  encodePathSegment,
  buildApiPath,
  assertApiPath,
  shouldRetainKeyAfterError,
  extractServerError,
  validateHttpOptions,
  httpRequest,
  KeyRing,
  revealAndFocusLeaf,
  parseMarkerText,
  chooseContentPrefix,
  inspectVaultMarker,
  normalizeVaultPath,
  resolveContentPath,
  fileForPath,
  normalizeSnapshotPayload,
  normalizeSnapshot,
  normalizeConflicts,
  conflictRecord,
  diffExcerpt,
  renderConflictRecord,
  renderConflictDiff,
  normalizePaper,
  normalizeTask,
  normalizeTaskResponse,
  publishBatchId,
  publishedDashboardPath,
  normalizeTasksPayload,
  handoffBinding,
  approvalPlanHash,
  approvalRecorded,
  runRecordedForAttempt,
  RUN_RECORDED_STATUSES,
  taskLatestEventAt,
  computeTaskControls,
  computeCreateControls,
  computeReadingControls,
  planSections,
  extractPlanFiles,
  parseUnifiedDiff,
  planDiffConfidence,
  planSourceVersion,
  planSourceVersionValue,
  planConflicts,
  planSummaryText,
  renderPlanJsonDetails,
  taskStatusLabel,
  kindLabel,
  createIcon,
  createButton,
  createBadge,
  createHashChip,
  createSection,
  renderUnifiedDiffLines,
  createIntentRegion,
  isPointInSafeTriangle,
  initialMenuState,
  reduceMenu,
  menuPanelPlacement,
  MENU_OPEN_DELAY_MS,
  MENU_CLOSE_DELAY_MS,
  REICON_OUTLINE_PATHS,
  roleLabel,
  attachmentStatusLabel,
  readingLabel,
  sourceStatusLabel,
  statusLabel,
  summarizeNotes,
  summarizeAttachments,
  summarizeReading,
  countTasks,
  noteStatusSummary,
  attachmentStatusSummary,
  TASK_STATUS_LABELS,
  KIND_LABELS,
  ROLE_LABELS,
  ATTACHMENT_STATUS_LABELS,
  READING_LABELS,
  SOURCE_STATUS_LABELS,
  READING_STATUSES,
  SOURCE_STATUSES,
  PREVIEW_TASK_STATUSES,
  CANCELABLE_TASK_STATUSES,
  HANDOFF_TASK_STATUSES,
  RETRYABLE_TASK_STATUSES,
  PENDING_ACTION_LABELS,
  DIFF_EXCERPT_MAX_LINES,
  DIFF_EXCERPT_MAX_CHARS,
  VIEW_TYPE,
  HOST,
  DEFAULT_PORT,
  MARKER_CANDIDATES,
  MARKER_KIND,
  CONTENT_DIRS,
  MAX_RESPONSE_BYTES,
  REQUEST_TIMEOUT_MS,
  PUBLISH_RUN_TIMEOUT_MS,
  runRequestOptions,
  POLL_INTERVAL_MS,
};
