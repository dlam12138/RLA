/**
 * Streaming markdown healing and paced CJK/Latin reveal buffer (kubai-design-tips 030).
 * Keeps partial tokens valid during live updates and drains backlog smoothly within 300ms of end.
 */
const STREAM_UNIT_RE = /[\u3400-\u9fff\uf900-\ufaff]|[A-Za-z0-9_]+|\s+|./gu;
const BASE_PACE_UNITS_PER_SEC = 0.4 * 120; // 48 CJK chars or Latin words/sec floor

/**
 * Closes open markdown fences/bold/italic/inline-code tokens and hides dangling partial markers
 * so streaming renders never flash raw syntax characters.
 */
export function healStreamingMarkdown(raw: string): string {
  if (!raw) return "";
  let text = raw.replace(/\r\n/g, "\n");

  const fenceMatches = text.match(/```/g);
  const insideFence = Boolean(fenceMatches && fenceMatches.length % 2 === 1);
  if (insideFence) {
    // Keep partial code block closed cleanly without stripping code contents
    return `${text}\n\`\`\``;
  }

  // Defer unclosed trailing display math blocks ($$ ... or \[ ...) outside code fences/spans
  const outsideCode = text.replace(/```[\s\S]*?```/g, (m) => " ".repeat(m.length));
  const ddMatches = [...outsideCode.matchAll(/\$\$/g)];
  if (ddMatches.length % 2 === 1) {
    const lastIdx = ddMatches[ddMatches.length - 1].index ?? -1;
    if (lastIdx >= 0) {
      const before = text.slice(0, lastIdx);
      const pending = text.slice(lastIdx + 2).replace(/\r/g, "");
      if (!pending.trim()) {
        text = before;
      } else {
        // Keep streaming math visible as calm plain preformatted text until closing $$ arrives
        text = `${before}\n\n\`\`\`text\n${pending}\n\`\`\``;
      }
      return text;
    }
  }

  // Hide lone dangling marker at very tail outside fences
  if (text.endsWith("\\(") || text.endsWith("\\[")) {
    text = text.slice(0, -2);
  } else if (text.endsWith("**") || text.endsWith("``") || text.endsWith("$$")) {
    text = text.slice(0, -2);
  } else if (text.endsWith("`") || text.endsWith("*")) {
    const prev = text.slice(-2, -1);
    if (prev !== "\\" && (prev === "" || /\s/.test(prev))) {
      text = text.slice(0, -1);
    }
  }

  // Balance inline backticks outside fences
  const tickCount = (text.match(/`/g) ?? []).length;
  if (tickCount % 2 === 1) {
    text += "`";
  }

  // Balance bold markers outside code spans
  const withoutInlineCode = text.replace(/`[^`\n]*`/g, "");
  const boldCount = (withoutInlineCode.match(/\*\*/g) ?? []).length;
  if (boldCount % 2 === 1) {
    text += "**";
  }

  return text;
}

function splitStreamUnits(text: string): string[] {
  return text.match(STREAM_UNIT_RE) ?? [];
}

export class StreamPaceBuffer {
  private sourceText = "";
  private units: string[] = [];
  private revealedCount = 0;
  private finished = false;
  private finishStartMs = 0;
  private rafId: number | null = null;
  private lastTickMs = 0;
  private accUnits = 0;
  private readonly onFrame: (displayedText: string, fullyDrained: boolean) => void;

  constructor(onFrame: (displayedText: string, fullyDrained: boolean) => void) {
    this.onFrame = onFrame;
  }

  reset(initialText = ""): void {
    this.stop();
    this.sourceText = initialText;
    this.units = splitStreamUnits(initialText);
    this.revealedCount = this.units.length;
    this.finished = false;
    this.finishStartMs = 0;
    this.accUnits = 0;
  }

  pushFullText(nextFullText: string): void {
    if (nextFullText === this.sourceText) return;
    if (!nextFullText.startsWith(this.sourceText)) {
      this.sourceText = nextFullText;
      this.units = splitStreamUnits(nextFullText);
      this.revealedCount = Math.min(this.revealedCount, this.units.length);
    } else {
      const delta = nextFullText.slice(this.sourceText.length);
      this.sourceText = nextFullText;
      const added = splitStreamUnits(delta);
      this.units.push(...added);
    }
    this.ensureLoop();
  }

  markFinished(): void {
    if (this.finished) return;
    this.finished = true;
    this.finishStartMs = performance.now();
    if (this.revealedCount >= this.units.length) {
      this.stop();
      this.onFrame(this.sourceText, true);
      return;
    }
    this.ensureLoop();
  }

  flushNow(): void {
    this.stop();
    this.revealedCount = this.units.length;
    this.finished = true;
    this.onFrame(this.sourceText, true);
  }

  stop(): void {
    if (this.rafId !== null) {
      window.cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
  }

  private ensureLoop(): void {
    if (this.rafId !== null) return;
    this.lastTickMs = performance.now();
    this.rafId = window.requestAnimationFrame((now) => this.tick(now));
  }

  private tick(nowMs: number): void {
    this.rafId = null;
    const backlog = this.units.length - this.revealedCount;
    if (backlog <= 0) {
      this.onFrame(this.sourceText, this.finished);
      return;
    }

    const dtSec = Math.min(0.05, Math.max(0.008, (nowMs - this.lastTickMs) / 1000));
    this.lastTickMs = nowMs;

    // Drain smoothly during streaming, and guarantee completion <= 300ms after markFinished()
    if (this.finished && nowMs - this.finishStartMs >= 260) {
      this.revealedCount = this.units.length;
      this.onFrame(this.sourceText, true);
      return;
    }

    const targetRate = Math.max(BASE_PACE_UNITS_PER_SEC, backlog / 0.35);
    this.accUnits += targetRate * dtSec;
    const step = Math.max(1, Math.floor(this.accUnits));
    this.accUnits -= step;
    this.revealedCount = Math.min(this.units.length, this.revealedCount + step);

    const displayed =
      this.revealedCount >= this.units.length
        ? this.sourceText
        : this.units.slice(0, this.revealedCount).join("");
    const done = this.finished && this.revealedCount >= this.units.length;
    this.onFrame(displayed, done);

    if (!done && this.revealedCount < this.units.length) {
      this.rafId = window.requestAnimationFrame((t) => this.tick(t));
    }
  }
}
