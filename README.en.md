<img width="2400" height="800" alt="RLA Workbench" src="docs/assets/header.jpg" />

### RLA

**Keep what you read.** A local-first research library and PDF reading workbench built with Rust and Tauri 2.

[简体中文](README.md) · [Architecture](ARCHITECTURE.md) · [Contributing](CONTRIBUTING.md) · [Design Doc](docs/RUST_WORKBENCH_DESIGN.md) · [Brand Notice](BRAND.md) · [License](LICENSE)

> [!NOTE]
> **Early Alpha**: RLA is developed as a pure Rust 8-crate workspace with a Tauri 2 desktop shell (Windows / macOS / Linux), built and verified natively on macOS `arm64` and Windows `x64`. See [CONTRIBUTING.md](CONTRIBUTING.md) for local build and verification instructions.

---

#### Highlights

- **Quiet Desk & Edge-Slot Canvas**: A continuous workspace featuring center search, four edge-peek shelves (`Library` / `Inbox` / `Reading` / `Starred`), and a distraction-free PDF reader. Includes procedural WebGL2/Canvas2D themes (Living-ASCII grass/ocean/koi, meadow, optical gradients, warm paper, and custom local media) with light, dark, and system polarity.
- **Global UI Font-Size Scaling (12–20 px)**: Adjust interface typography across the app with a `12–20 px` slider, five quick presets (`12 / 14 / 16 / 18 / 20`), live preview card scaling, and global shortcuts `Cmd/Ctrl +` / `Cmd/Ctrl -` / `Cmd/Ctrl 0` (leaving native window controls and PDF text layers untouched).
- **Native Window Feel**: Native rounded corners, transparent `Overlay` titlebar, and AppKit traffic lights on macOS; lightweight borderless chrome with 8-direction resize handles on Windows and Linux.
- **Offline PDF Reading & Bilingual Side-by-Side**: Bundled offline `pdfjs-dist` with continuous multi-page scroll, 4-color anchored highlights & notes, fit-width zoom, and hand panning. Optional isolated sidecar subprocesses enable bilingual PDF translation (`Side-by-side | Translation | Original`) with synchronized scrolling.
- **Local-First & Separate Ownership**: Library data, SQLite WAL/FTS5 indexes, notes, and highlights stay inside your local workspace (default `~/Documents/RLA`) with zero external font CDN calls. Handwritten notes (`Handwritten/`) stay isolated from generated output (`Generated/`), with exports to Markdown, print-ready HTML/PDF, BibTeX, and CSL JSON.
- **Optional Zotero 10 Connector & Capability-Safe AI**: Works 100% standalone without Zotero; optionally previews and copies PDFs from Zotero's read-only `127.0.0.1` Local API. Supports ACP local agents (`dsh`, `claude`, `codex`, `gemini`), local models, and OpenAI-compatible endpoints. `rla-ai` depends **only** on `rla-domain` at compile time, emitting `Proposal` values executed through a snapshot-and-undo write gateway.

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

#### Inspiration & Credits

- **UI Inspiration & Boundary**: The quiet landing canvas, edge-peek shelves, and paired serif typography were inspired by [caelyreth/incipit](https://github.com/caelyreth/incipit). No source code, icons, or brand assets from Incipit were copied.
- **Icon Inspiration**: The original monochrome night-study desk/laptop icon ([AppIcon.icon](rust/apps/desktop/src-tauri/icons/AppIcon.icon/icon.json)) was inspired by Ryusuke Hamaguchi's film *Drive My Car*（ドライブ・マイ・カー / 《驾驶我的车》）, independently illustrated in warm ivory on deep charcoal for Apple Icon Composer Liquid Glass.
- **Visual Theme Credits**: `ascii-grass` and `ascii-ocean` thank [yusen-dev/living-ascii](https://github.com/yusen-dev/living-ascii) (MIT); `ascii-koi` thanks Kailash (`@kail_designs` · ASCII Magic); `meadow` thanks Koshish Shrestha ([Desmosy/ranch-component](https://github.com/Desmosy/ranch-component), MIT, [koshish.dev/ranch/leaf-shadow](https://koshish.dev/ranch/leaf-shadow), [garden.koshish.dev](https://garden.koshish.dev)) and Jony (`@JonyChen95`). All shaders and palettes are independently implemented for RLA.
- **Bundled Fonts (SIL OFL-1.1)**: `Source Serif 4`, `Noto Serif SC`, `Noto Sans SC`, `Geist`, and `JetBrains Mono` are bundled locally via `@fontsource-variable/*` with zero external CDN requests.

#### License

- Source code is licensed under **GNU Affero General Public License v3.0 only (`AGPL-3.0-only`)** — see [LICENSE](LICENSE).
- The **RLA** name, original application icons, and showcase artwork (`rust/apps/desktop/src-tauri/icons/`, `docs/assets/`) are reserved — please replace the name and icons when distributing modified builds. See [BRAND.md](BRAND.md).
- Bundled fonts remain licensed under the **SIL Open Font License 1.1**.
