# 贡献与验证指南

感谢关注 RLA！本仓库为纯 Rust + Tauri 2 工作区，源码遵循 `AGPL-3.0-only`（[LICENSE](LICENSE)），品牌与图标资源详见 [BRAND.md](BRAND.md)。

## 开发环境准备

- **Rust**：`1.85+`（推荐安装 `clippy` 组件：`rustup component add clippy`）
- **Node.js**：`20+`（含 `npm`）
- **平台依赖**：
  - **macOS**：Xcode Command Line Tools（用于编译与打包 `.app` / `Assets.car`）
  - **Windows**：Visual Studio Build Tools（MSVC）与 WebView2 运行时
  - **Linux（Ubuntu/Debian）**：`libwebkit2gtk-4.1-dev libappindicator3-dev librsvg2-dev patchelf build-essential libssl-dev libgtk-3-dev libxdo-dev`

## 本地验证命令

请在仓库根目录运行以下命令：

```bash
# 1. 前端依赖、类型检查、离线打包与零外链校验
npm --prefix rust/apps/desktop ci
npm --prefix rust/apps/desktop run typecheck
npm --prefix rust/apps/desktop run build

# 2. Rust 无头 8-crate 工作区单测与严格 Clippy
cargo test --manifest-path rust/Cargo.toml --workspace --locked
cargo clippy --manifest-path rust/Cargo.toml --workspace --all-targets -- -D warnings

# 3. Tauri 桌面端单测、严格 Clippy 与构建
cargo test --manifest-path rust/apps/desktop/src-tauri/Cargo.toml
cargo clippy --manifest-path rust/apps/desktop/src-tauri/Cargo.toml --all-targets -- -D warnings
cargo build --manifest-path rust/apps/desktop/src-tauri/Cargo.toml

# 4. 可选：构建原生桌面安装包（macOS .app / Windows .msi / Linux .deb 等）
npm --prefix rust/apps/desktop run tauri -- build
```

离线资源自检（确认打包了 `220` 枚 `.woff2` 字体且无外部 CDN 引用）：

```bash
node -e '
const fs = require("fs");
const path = require("path");
const dist = path.join("rust", "apps", "desktop", "dist");
const assets = path.join(dist, "assets");
const files = fs.readdirSync(assets);
const woff2 = files.filter((f) => f.endsWith(".woff2")).length;
const cdnRe = /https?:\/\/(fonts\.|cdn\.|unpkg\.|jsdelivr\.)/gi;
const targets = [path.join(dist, "index.html"), ...files.filter((f) => /\.(css|js)$/.test(f)).map((f) => path.join(assets, f))];
const cdnHits = targets.reduce((n, f) => n + ((fs.readFileSync(f, "utf8").match(cdnRe) || []).length), 0);
console.log({ woff2, cdnHits });
if (woff2 !== 220 || cdnHits !== 0) process.exit(1);
'
```

## CLI 演练

可在独立临时目录快速体验无头核心：

```bash
cargo run --manifest-path rust/Cargo.toml -p rla-cli -- init --workspace /tmp/rla-demo
cargo run --manifest-path rust/Cargo.toml -p rla-cli -- doctor --workspace /tmp/rla-demo
cargo run --manifest-path rust/Cargo.toml -p rla-cli -- search --workspace /tmp/rla-demo --query '$in:inbox'
cargo run --manifest-path rust/Cargo.toml -p rla-cli -- history --workspace /tmp/rla-demo
```

## 文档与规范检查

1. 确认 [CLAUDE.md](CLAUDE.md) 仅包含 `@AGENTS.md`。
2. 运行以下只读脚本校验所有 Markdown 的本地链接与锚点：

```bash
python3 - <<'PY'
from html import unescape
from pathlib import Path
from urllib.parse import unquote
import os, re, sys

root = Path.cwd()
skip_dirs = {".git", "node_modules", "target", "dist"}
docs = []
for cur, dirs, files in os.walk(root):
    dirs[:] = [d for d in dirs if d not in skip_dirs]
    for f in files:
        if f.lower().endswith(".md"):
            docs.append(Path(cur) / f)
docs.sort()

tick = chr(96)
inline_code = re.compile("(" + re.escape(tick) + r"+)(.*?)\1", re.S)
link_re = re.compile(r"(?<!!)\[([^\]\n]*)\]\((<[^>\n]+>|[^)\s]+)(?:\s+[^)]*)?\)")
heading_re = re.compile(r"(?m)^[ \t]{0,3}#{1,6}[ \t]+(.+?)[ \t]*#*[ \t]*$")
cache = {}

def strip_fences(text):
    out, marker, n = [], None, 0
    for line in text.splitlines():
        s = line.lstrip()
        if marker is None:
            if s.startswith(tick * 3) or s.startswith("~~~"):
                marker = s[0]
                n = len(s) - len(s.lstrip(marker))
                continue
            out.append(line)
        elif s.startswith(marker * n) and not s[n:].strip(marker + " \t"):
            marker, n = None, 0
    return re.sub(r"(?s)<!--.*?-->", "", "\n".join(out))

def slug(t):
    t = inline_code.sub(lambda m: m.group(2), t)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"<[^>]+>", "", t)
    t = unescape(t).strip().lower()
    t = re.sub(r"[^\w\- ]", "", t, flags=re.UNICODE)
    return re.sub(r"\s+", "-", t.strip())

def anchors(p):
    p = p.resolve()
    if p not in cache:
        txt = strip_fences(p.read_text(encoding="utf-8"))
        seen, res = {}, set()
        for m in heading_re.finditer(txt):
            b = slug(m.group(1))
            i = seen.get(b, 0)
            seen[b] = i + 1
            res.add(b if i == 0 else f"{b}-{i}")
        cache[p] = res
    return cache[p]

errors = []
for doc in docs:
    body = inline_code.sub("", strip_fences(doc.read_text(encoding="utf-8")))
    for m in link_re.finditer(body):
        dst = m.group(2).strip("<>")
        if not dst or dst.startswith("//") or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", dst):
            continue
        p_part, sep, frag = dst.partition("#")
        p_part = p_part.split("?", 1)[0]
        target = doc if not p_part else (doc.parent / unquote(p_part)).resolve()
        if not target.exists():
            errors.append(f"BROKEN PATH {doc.relative_to(root)}: {dst}")
            continue
        if sep and frag and target.suffix.lower() == ".md":
            if unquote(frag).lower() not in anchors(target):
                errors.append(f"BROKEN FRAGMENT {doc.relative_to(root)}: {dst}")

if errors:
    print("\n".join(errors))
    sys.exit(1)
print(f"PASS: {len(docs)} Markdown files verified")
PY
```

## GitHub Actions

仓库提供手动触发（`workflow_dispatch`）的跨平台 CI 工作流 [desktop-cross-platform.yml](.github/workflows/desktop-cross-platform.yml)，覆盖 `windows-2025`、`macos-15` 与 `ubuntu-24.04`，并可选通过 `build_bundle` 生成平台安装包。

## 提交与安全约定

- 保持改动范围聚焦，不提交本机路径、凭据、工作区数据库或用户文献。
- 涉及安全边界（如 `rla-ai` 依赖约束、手写笔记隔离、外发白名单）或架构变更时，请同步更新 [ARCHITECTURE.md](ARCHITECTURE.md)、[CHANGELOG.md](CHANGELOG.md) 及对应文档。
- 提交前请如实说明实际运行的测试与未验证项。
