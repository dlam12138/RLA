<img width="2400" height="800" alt="RLA Workbench" src="docs/assets/header.jpg" />

### RLA

**Keep what you read.** A local-first research library and PDF reading workbench built with Rust and Tauri 2.

[简体中文](README.md) · [Architecture](ARCHITECTURE.md) · [Contributing](CONTRIBUTING.md) · [Design Doc](docs/RUST_WORKBENCH_DESIGN.md) · [Brand Notice](BRAND.md) · [License](LICENSE)

---

#### Highlights

- **Quiet Desk & Edge-Slot Canvas**: A continuous workspace featuring center search, four edge-peek shelves (`Library` / `Inbox` / `Reading` / `Starred`), and a distraction-free PDF reader. Includes procedural WebGL2/Canvas2D themes (Living-ASCII grass/ocean/koi, meadow, optical gradients, warm paper, and custom local media) with light, dark, and system polarity.
- **Global UI Font-Size Scaling (12–20 px)**: Adjust interface typography across the app with a `12–20 px` slider, five quick presets (`12 / 14 / 16 / 18 / 20`), live preview card scaling, and global shortcuts `Cmd/Ctrl +` / `Cmd/Ctrl -` / `Cmd/Ctrl 0` (leaving native window controls and PDF text layers untouched).
- **Native Window Feel**: Native rounded corners, transparent `Overlay` titlebar, and AppKit traffic lights on macOS; lightweight borderless chrome with 8-direction resize handles on Windows and Linux.
- **Offline PDF Reading & Bilingual Side-by-Side**: Bundled offline `pdfjs-dist` with continuous multi-page scroll, 4-color anchored highlights & notes, fit-width zoom, and hand panning. Optional isolated sidecar subprocesses enable bilingual PDF translation (`Side-by-side | Translation | Original`) with synchronized scrolling.
- **Local-First & Separate Ownership**: Library data, SQLite WAL/FTS5 indexes, notes, and highlights stay inside your local workspace (default `~/Documents/RLA`) with zero external font CDN calls. Handwritten notes (`Handwritten/`) stay isolated from generated output (`Generated/`), with exports to Markdown, print-ready HTML/PDF, BibTeX, CSL JSON, and themed high-DPI PNG reading briefs (with the RLA icon and name).
- **Streaming Scientific AI Companion, Local Gateways & Capability-Safe Core**: Dynamically discovers local gateways such as Magpie, CC Switch, and Ollama (alongside direct OpenAI / Anthropic endpoints and ACP local agents `dsh`, `claude`, `codex`, `gemini`). Supports cached PDF text & page-image multimodal Q&A, borderless streaming scientific Markdown (GFM tables, `KaTeX + mhchem` math/chemistry formulas, syntax-highlighted code, lazy Mermaid diagrams) interleaved with theme-matched Open Intelligent UI components, plus optional OpenAlex / arXiv online lookup and `science-skills`. `rla-ai` depends **only** on `rla-domain` at compile time, emitting `Proposal` values executed through a snapshot-and-undo write gateway.
- **Optional Zotero 10 Connector, Signed Updates & On-Demand Tray Hibernation**: Works 100% standalone without Zotero; optionally previews (default-filtering plugin/placeholder records) and copies PDFs from Zotero's read-only `127.0.0.1` Local API. Includes Ed25519-verified in-app updates via `tauri-plugin-updater` and opt-in two-stage system-tray hibernation.

#### Screenshots

| Home Canvas (Native macOS Window) | PDF Reader & Notes Sidebar |
| :---: | :---: |
| ![RLA Home](docs/assets/screenshot-home.jpg) | ![RLA Reading](docs/assets/screenshot-reading.jpg) |

#### Architecture

`rust/` uses a strict 8-crate directed acyclic dependency graph. The Tauri desktop shell (`rust/apps/desktop`) communicates with the core exclusively over explicit Typed IPC without exposing a workspace HTTP server:

```text
rust/
├── crates/
│   ├── rla-domain/       # Pure domain types, error codes, and policy contracts (zero IO)
│   ├── rla-storage/      # SQLite (WAL / FTS5), pre-write snapshots, and schema guards
│   ├── rla-gateway/      # Snapshot → write → SHA-256 verify → one-click undo gateway
│   ├── rla-pdf/          # PDF text extraction and two-column layout abstractions
│   ├── rla-ai/           # Multi-paper taxonomy organizer (depends only on rla-domain)
│   ├── rla-connectors/   # Zotero Local API / Obsidian / multi-format exporters
│   ├── rla-app/          # Headless application facade (Command -> Event)
│   └── rla-cli/          # Thin CLI and `doctor` diagnostics entry point
└── apps/
    └── desktop/          # Tauri 2 + modular TypeScript + offline PDF.js desktop shell
```

See [ARCHITECTURE.md](ARCHITECTURE.md), [docs/RUST_WORKBENCH_DESIGN.md](docs/RUST_WORKBENCH_DESIGN.md), and [ADR-0021](docs/adr/0021-standalone-rust-workbench.md) for details.

#### Local Development

Requirements: Node.js 20+, Rust 1.85+, and platform Tauri 2 prerequisites (Xcode Command Line Tools on macOS; WebKitGTK/GTK3 packages on Linux — see [CONTRIBUTING.md](CONTRIBUTING.md)).

```bash
# 1. Install and build the offline frontend
npm --prefix rust/apps/desktop ci
npm --prefix rust/apps/desktop run typecheck
npm --prefix rust/apps/desktop run build

# 2. Run headless Rust workspace tests and strict Clippy
cargo test --manifest-path rust/Cargo.toml --workspace --locked
cargo clippy --manifest-path rust/Cargo.toml --workspace --all-targets -- -D warnings

# 3. Run desktop tests and build native bundle
cargo test --manifest-path rust/apps/desktop/src-tauri/Cargo.toml
cargo clippy --manifest-path rust/apps/desktop/src-tauri/Cargo.toml --all-targets -- -D warnings
npm --prefix rust/apps/desktop run tauri -- build
```

#### Plugins & Integrations

- **Tauri 2 Official Plugins**: `tauri-plugin-dialog` / `@tauri-apps/plugin-dialog` (native file/directory pickers and exclusive save dialogs), desktop `tauri-plugin-updater` / `@tauri-apps/plugin-updater` (Ed25519/minisign-verified in-app updates via GitHub Releases `latest.json`), and `tauri-plugin-process` / `@tauri-apps/plugin-process` (clean relaunch after update installation).
- **Frontend Core & Scientific Rendering Stack**: `pdfjs-dist` (offline continuous multi-page PDF rendering and selectable text layer) and `@fontsource-variable/*` (5 locally bundled SIL OFL-1.1 variable font families); hybrid AI chat rendering powered by [Open Intelligent UI](https://github.com/wzc520pyfm/open-intelligent-ui) (`@open-intelligent-ui/web` / `@open-intelligent-ui/core`, MIT) on [Vercel UI SDK](https://github.com/vercel-labs/ui) (`@ui-sdk/web` / `@ui-sdk/core`, Apache-2.0), together with [markdown-it](https://github.com/markdown-it/markdown-it) (MIT), [KaTeX](https://github.com/KaTeX/KaTeX) + `mhchem` (MIT, bundled offline math fonts), [highlight.js](https://github.com/highlightjs/highlight.js) (BSD-3-Clause), [Mermaid](https://github.com/mermaid-js/mermaid) (MIT, lazy SVG diagrams with interactive zoom lightbox), and [idiomorph](https://github.com/bigskysoftware/idiomorph) (0BSD, incremental streaming DOM morphing).
- **Rust Storage Engine**: `rusqlite` (bundled SQLite WAL + FTS5 full-text search).
- **Local Gateways, External Subprocesses & Academic APIs**: Dynamic loopback discovery for [Magpie](https://github.com/yetone/magpie) (MIT), [CC Switch](https://github.com/farion1231/cc-switch) (MIT), and [Ollama](https://github.com/ollama/ollama) (MIT); isolated bilingual translation sidecars via [PDFMathTranslate](https://github.com/PDFMathTranslate/PDFMathTranslate) (`pdf2zh`, AGPL-3.0) and [PDFMathTranslate-next](https://github.com/PDFMathTranslate/PDFMathTranslate-next) (`pdf2zh-next`, AGPL-3.0); optional [google-deepmind/science-skills](https://github.com/google-deepmind/science-skills) (Apache-2.0), public [OpenAlex](https://openalex.org) & [arXiv](https://arxiv.org) search/metadata APIs, ACP adapters (`@deepseek-ai/dsh`, `@agentclientprotocol/claude-agent-acp`, `@agentclientprotocol/codex-acp`, `@google/gemini-cli`), and Zotero 7/10 read-only loopback Local API v3.
- **Motion & Interaction Craft Reference**: `kubai-design-tips` ([vibedesign.tips](https://vibedesign.tips) / [kubai087/vibedesign-skills](https://github.com/kubai087/vibedesign-skills)).

#### Inspiration & Credits

- **UI Inspiration & Boundary**: The quiet landing canvas, edge-peek shelves, and paired serif typography were inspired by [caelyreth/incipit](https://github.com/caelyreth/incipit). No source code, icons, or brand assets from Incipit were copied.
- **Icon Inspiration**: The original monochrome night-study desk/laptop icon ([AppIcon.icon](rust/apps/desktop/src-tauri/icons/AppIcon.icon/icon.json)) was inspired by Ryusuke Hamaguchi's film *Drive My Car*（ドライブ・マイ・カー / 《驾驶我的车》）, independently illustrated in warm ivory on deep charcoal for Apple Icon Composer Liquid Glass.
- **Visual Theme Credits**: `ascii-grass` and `ascii-ocean` thank [yusen-dev/living-ascii](https://github.com/yusen-dev/living-ascii) (MIT); `ascii-koi` thanks Kailash (`@kail_designs` · ASCII Magic); `meadow` thanks Koshish Shrestha ([Desmosy/ranch-component](https://github.com/Desmosy/ranch-component), MIT, [koshish.dev/ranch/leaf-shadow](https://koshish.dev/ranch/leaf-shadow), [garden.koshish.dev](https://garden.koshish.dev)) and Jony (`@JonyChen95`). All shaders and palettes are independently implemented for RLA.
- **Interaction & Motion Craft Credits**: Thanks to Kubai's **Vibe Design Tips** (`kubai-design-tips`, [vibedesign.tips](https://vibedesign.tips) / [kubai087/vibedesign-skills](https://github.com/kubai087/vibedesign-skills)), whose guidelines inspired RLA's tactile recessed segmented controls, bidirectional smooth sliding thumbs, custom dark scrollbars, streaming text pacing, and layout rhythm.
- **AI Companion & Local Ecosystem Credits**: Inline generative UI components are integrated and theme-adapted from [wzc520pyfm/open-intelligent-ui](https://github.com/wzc520pyfm/open-intelligent-ui) (MIT, built on [vercel-labs/ui](https://github.com/vercel-labs/ui) / Apache-2.0); zero-key dynamic local gateway discovery draws on the local proxy ecosystem represented by [yetone/magpie](https://github.com/yetone/magpie) (MIT) and [farion1231/cc-switch](https://github.com/farion1231/cc-switch) (MIT); optional research workflow skills thank [google-deepmind/science-skills](https://github.com/google-deepmind/science-skills) (Apache-2.0).
- **Bundled Fonts (SIL OFL-1.1 / MIT)**: `Source Serif 4`, `Noto Serif SC`, `Noto Sans SC`, `Geist`, and `JetBrains Mono` (SIL OFL-1.1) are bundled locally via `@fontsource-variable/*`, alongside locally bundled `KaTeX` math fonts (MIT), with zero external CDN requests.

#### License

- Source code is licensed under **GNU Affero General Public License v3.0 only (`AGPL-3.0-only`)** — see [LICENSE](LICENSE).
- The **RLA** name, original application icons, and showcase artwork (`rust/apps/desktop/src-tauri/icons/`, `docs/assets/`) are reserved — please replace the name and icons when distributing modified builds. See [BRAND.md](BRAND.md).
- Bundled fonts remain licensed under the **SIL Open Font License 1.1**.
