# RigForge — Multi-Region PC Building Studio

A feature-packed, zero-dependency PC building studio for designing, optimizing, benchmarking, and price-comparing custom PCs across India (`INR`) and global regions (`USD`, `GBP`, `EUR`), backed by **100% authentic live-synced store listings** (zero synthetic parts or placeholder prices).

## Live Web App & Hybrid Local Engine

- **GitHub Pages Live Site**: `https://codevibing2.github.io/RigForge/`
  - Auto-updated every **6 hours** via GitHub Actions using direct Pages artifact deployment (`actions/upload-pages-artifact` + `actions/deploy-pages`) — keeping fresh live Indian store prices & stock snapshots without bloating Git history.
  - Full client-side compatibility engine, physical clearance checks, 10-game FPS & bottleneck scoring, Local AI/LLM VRAM estimator, Smart Budget Auto-Builder, and `localStorage` saved builds work standalone in any browser.
  - **Hybrid Local Engine**: When `RigForge.exe` or `rigforge.pyz` is running locally on `http://127.0.0.1:8765`, the GitHub Pages site automatically connects to it (via Private Network Access CORS) to unlock live on-demand store scraping and direct product URL imports!
- **GitHub Releases**: Download prebuilt `RigForge.exe` (Windows) and `rigforge.pyz` (cross-platform) from the [Releases](https://github.com/codevibing2/RigForge/releases) page.

## Quick Start

Runs directly on Python 3 stdlib (no `pip`, no `node`/`npm` required):

**Linux / macOS:**

```bash
cd pc-builder
./run.sh
# or
./app.py --port 8765 --open
```

**Windows:**

Double-click `run.bat` (auto-detects `py -3`, `python3`, or `python`, enables UTF-8 output, and opens your browser), or run:

```bat
run.bat
```

Then open **http://127.0.0.1:8765** (opened automatically by `run.sh` / `run.bat`).

## Standalone Executables

Prebuilt executables live in `dist/` (rebuild anytime with `python build.py` on Windows using built-in .NET `csc.exe`, or `./build.py` on Linux using Wine Mono):

- **Windows (`dist/RigForge.exe`)**: Native Windows PE32 GUI launcher (`.NET Framework 4.x`, built into Windows 10/11) with `rigforge.pyz` and the RigForge icon embedded inside. Double-click to launch a compact control window that starts the local server with UTF-8 enabled, opens your browser, stores data in `%LOCALAPPDATA%\RigForge\rigforge.db`, and cleanly stops the entire Python process tree on exit. Requires Python 3.8+ on Windows (prompts with download/`winget` instructions if missing).
- **Linux (`dist/rigforge`)**: Single-file self-contained executable bundling `app.py`, `backend/`, and `frontend/` (Python zipapp). Move it anywhere and run `./rigforge` — it picks a free port automatically (starting at `8765`), opens your browser, and stores your SQLite database in `~/.local/share/rigforge/rigforge.db` (or `$XDG_DATA_HOME/rigforge/rigforge.db`). Pass `--no-open`, `--port`, or `--db` to customize.
- **Cross-platform (`dist/rigforge.pyz`)**: Runs on Linux, macOS, or Windows with `python3 rigforge.pyz`.
- **Optional zero-Python Windows bundle**: Run `packaging\build_windows.bat` on a Windows machine with Python 3 to build `dist\RigForge-Standalone.exe` via PyInstaller (`packaging/rigforge.spec`).

To rebuild:

```bash
./build.py                  # Linux/macOS (uses Wine Mono for RigForge.exe)
./build.py --skip-windows   # Linux zipapp only
./build.py --export-static  # Sync live stores & export static GitHub Pages snapshot (default: docs/, or --static-out DIR)
python build.py             # Windows (uses built-in .NET Framework csc.exe)
```

## Feature Highlights

- **PC Builder Workspace**
  - All core slots (`CPU`, `GPU`, `Motherboard`, `RAM`, `Primary Storage`, unlimited `Extra Storage`, `PSU`, `Case`, `CPU Cooler`) + collapsible `Monitor` & `Peripherals` (`Keyboard`, `Mouse`, `Headset`).
  - Inline store offer switcher per part, stock badges, lock-for-auto-builder toggle, and paste-any-URL importer.
  - **Live Compatibility & Physical Clearance HUD**: socket, DDR4/DDR5, BIOS update checks, VRM tier, GPU length vs case mm, air cooler height & RAM clearance, AIO radiator mount support, ATX/SFX PSU fit, and **ATX 3.0/3.1 transient spike wattage**.
  - **Interactive SVG Case Clearance & Airflow Blueprint** right in the builder sidebar.
  - **Multi-Store Cart Optimizer**: Split-Store vs Single-Store ranking with shipping fees, free-shipping thresholds, GST/sales tax %, and combo discount sliders.
- **Smart Budget Auto-Builder**
  - Enter any budget and pick a use case (`1080p Esports`, `1440p AAA`, `4K Ultra`, `Local AI / LLM`, `Video & 3D`, `Quiet Workstation`, `SFF / ITX`, `Starter PC`).
  - Priority sliders (`GPU vs CPU`, `Quiet & Thermals`, `Future-Proofing`, `Aesthetics`), brand/theme filters (`All-White`, `Stealth Black`, `RGB`, `Wood`, `SFF`), optional Monitor & Peripherals, and honor locked parts.
  - Generates **3 distinct compatible builds**: *Balanced Best-Value*, *Max Performance*, and *Future-Proof Platform*.
  - Built-in **Upgrade Path Advisor** for your current build.
- **Part Catalog & Deal Hunter**
  - 100% authentic live store listings across 13 categories (including dedicated Laptops view) with verified clickable product URLs and stock status.
  - Dynamic spec filters, **Compatible-Only**, **In-Stock Only**, **Hot Deals Only**, and sort by Value / Cost-per-FPS / Discount.
  - Slide-over **Part Detail Drawer**: full spec sheet, multi-store offer comparison, interactive **30-day Price History SVG chart** with Min/Avg/Max & Deal badges, and **Target Price Drop Alerts**.
- **Performance, Bottleneck & AI Lab**
  - 1080p / 1440p / 4K switcher + DLSS/FSR Upscaling + Frame Gen toggles.
  - CPU/GPU Bottleneck gauge, **10-game FPS estimator**, **Local AI / LLM VRAM tokens/sec matrix** (`8B`, `14B`, `32B`, `70B`), Creator benchmarks (`Cinebench`, `Blender`, `4K Editing`), Thermal & Acoustic telemetry, Aesthetic Cohesion meter, and Smart Monitor & Peripheral Matcher.
- **Compare, Checklist & Exports**
  - Side-by-side comparison of 2–3 saved builds.
  - Saved builds manager with JSON import/export, Reddit/PCPartPicker Markdown export, CSV shopping list, and Print view.
  - **Dynamic Part-Aware Assembly & BIOS Checklist** (injects AM5 EXPO, Intel 0x12B, 12V-2x6 bend clearance, AIO pump header, dual-channel A2/B2, and monitor Hz reminders).
- **Live Store Connectors & Global Dataset**
  - Preconfigured Shopify Storefront JSON (`EliteHubs`, `Vishal Peripherals`), WooCommerce Store API (`PrimeABGB`, `Variety Infotech`, `SCL Gaming`, `EZPZ Solutions`), HTML JSON-LD (`MDComputers`, `Vedant Computers`, `Computech Store`), plus the GitHub `docyx/pc-part-dataset` importer for 2,000+ global parts!
  - Add your own custom Shopify or WooCommerce store URL, or paste any product URL directly.
  - Live currency FX rates via `open.er-api.com` / `api.frankfurter.dev` (no API key needed).
