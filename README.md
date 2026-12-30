# ti84asm

Z80 assembly programs, cycle-accurate 96×64 T6A04 LCD emulator harness, and direct USB (DUSB) CLI tooling for the **TI-84 Plus / TI-84 Plus Silver Edition**.

## Contents

- `src/hello.asm` — Minimal TI-84 Plus SE hello-world `.8xp`.
- `src/apd.asm` / `src/noapd.asm` — Toggle Auto Power Down (APD).
- `src/saver.asm` — **HYPERFLUX**: 3-scene 15 MHz Z80 demoscene screensaver (4D Tesseract + 3D Starfield, 3D Warp Tunnel, 4×4 Bayer-dithered Liquid Plasma).
- `src/cavenoir.asm` — **Cave Noire** TI-84 Plus SE asset-driven prototype (96×64 title screen with optional `-DCAVE_NOIRE_ENHANCED`, `10×8` dungeon viewport + `16×64` right-hand HUD, and 26-monster / 26-item asset gallery).
- `include/ti83plus.inc`, `include/saver_luts.inc` — TI-83+/84+ hardware/ROM equates and sine LUTs.
- `tools/ti84usb.py` — Pure-Python TI DUSB USB transfer/control CLI (`info`, `ls`, `send`, `run`, `key`, `delete`, `screenshot`, `dumprom`, `inspect`).
- `tools/emu_run.py` / `tools/live_emu.py` — Headless & live Z80 + T6A04 96×64 monochrome LCD emulator runner (`z80` + Pillow).
- `build.ps1` — PowerShell wrapper to assemble `.asm` -> `build/<NAME>.8xp`, inspect, and optionally `-Send` / `-Run` over USB.

## External Dependencies (Not Committed)

Download/place these locally (all gitignored):
1. **SPASM-ng Z80 Assembler** (`tools/spasm.exe`) — https://github.com/alberthdev/spasm-ng
2. **Python `.venv`** (for `tools/ti84usb.py` & `tools/emu_run.py`):
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\pip install -r requirements.txt
   ```
3. **Optional USB/Desktop Emulation Tools:**
   - **Zadig** (`tools/zadig-2.9.exe`, WinUSB driver for direct USB transfer via `pyusb`)
   - **Wabbitemu** (`tools/Wabbitemu.exe`) + your own dumped calculator ROM in `rom/` (via `tools/romdump84p.8xp`)
4. **Cave Noire Assets** (`include/cavenoire_assets/`, required only to build `src/cavenoir.asm`):
   Generate from `spotco/cave-noire-decomp`:
   ```powershell
   python tools/export_assets_ti84.py --out E:\dev\ti84asm\include\cavenoire_assets
   ```

## Quick Build & Emulate

```powershell
# Assemble a program to build/<NAME>.8xp
.\build.ps1 src\saver.asm
.\build.ps1 src\cavenoir.asm

# Emulate headless & render 96x64 LCD preview
.\.venv\Scripts\python.exe tools\emu_run.py build\SAVER.8xp

# Send and run on a connected TI-84 Plus / SE over USB
.\build.ps1 src\saver.asm -Send -Run
```
