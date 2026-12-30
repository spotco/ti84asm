#!/usr/bin/env python3
"""
Interactive Live TI-84 Plus SE Z80 Emulator window for .8xp ASM programs.
Runs real Z80 machine code on z80.Z80Machine with T6A04 96x64 LCD + keyboard matrix.

Controls:
  Arrow keys : Calculator Up / Down / Left / Right
  Escape/C   : Calculator CLEAR (exit)
  M          : Calculator MODE
"""

from __future__ import annotations

import sys
import time
import tkinter as tk
from pathlib import Path
from PIL import ImageTk

sys.path.insert(0, str(Path(__file__).resolve().parent))
from emu_run import TI84SEEmulator, vram_to_image
from ti84usb import parse_8x_file


KEY_MAP = {
    "Down":  (0x01, 0x01),
    "Left":  (0x01, 0x02),
    "Right": (0x01, 0x04),
    "Up":    (0x01, 0x08),
    "Escape": (0x02, 0x40),  # CLEAR
    "c":     (0x02, 0x40),   # CLEAR
    "m":     (0x40, 0x40),   # MODE
}


def main() -> int:
    if len(sys.argv) < 2:
        prog_path = Path(__file__).resolve().parent.parent / "build" / "SAVER.8xp"
    else:
        prog_path = Path(sys.argv[1])

    entries = parse_8x_file(prog_path)
    code = entries[0].data[4:]
    emu = TI84SEEmulator(code)

    root = tk.Tk()
    root.title(f"TI-84 Plus SE Z80 Emulator - {entries[0].name}.8xp")
    root.configure(bg="#1d2226")
    root.resizable(False, False)

    scale = 6
    canvas_w, canvas_h = 96 * scale, 64 * scale

    frame = tk.Frame(root, bg="#2b3238", padx=14, pady=14, relief="ridge", bd=2)
    frame.pack(padx=12, pady=(12, 6))

    lbl = tk.Label(frame, bg="#a8b898", width=canvas_w, height=canvas_h)
    lbl.pack()

    status = tk.Label(
        root,
        text="Arrows: Scene / Invert(Up) / Pause(Down)  |  Esc: CLEAR (Exit)",
        fg="#cdd8c8",
        bg="#1d2226",
        font=("Consolas", 10),
    )
    status.pack(pady=(2, 10))

    held: set[str] = set()

    def sync_keys() -> None:
        m: dict[int, int] = {}
        for k in held:
            if k in KEY_MAP:
                g, b = KEY_MAP[k]
                m[g] = m.get(g, 0) | b
        emu.pressed_keys = m

    def on_key_down(ev: tk.Event) -> None:
        if ev.keysym in KEY_MAP:
            held.add(ev.keysym)
            sync_keys()

    def on_key_up(ev: tk.Event) -> None:
        held.discard(ev.keysym)
        sync_keys()

    root.bind("<KeyPress>", on_key_down)
    root.bind("<KeyRelease>", on_key_up)

    photo_ref = [None]
    last_ts = [time.perf_counter()]
    fps_ema = [30.0]

    def tick() -> None:
        frames = emu.run_frames(1)
        if emu.cpu.pc == 0x0000:
            status.config(text="Program exited cleanly to TI-OS (PC=0x0000). Closing...")
            root.after(600, root.destroy)
            return
        if frames:
            vram, dt = frames[-1]
            img = vram_to_image(vram, scale=scale, palette="ti84")
            photo = ImageTk.PhotoImage(img)
            photo_ref[0] = photo
            lbl.config(image=photo)
            hw_fps = 15_000_000.0 / dt if dt > 0 else 0.0
            now = time.perf_counter()
            wall_dt = max(1e-4, now - last_ts[0])
            last_ts[0] = now
            fps_ema[0] = 0.85 * fps_ema[0] + 0.15 * (1.0 / wall_dt)
            spd = "15 MHz" if emu.cpu_speed else "6 MHz"
            status.config(
                text=f"TI-84+ SE ({spd}) | HW: {hw_fps:4.1f} FPS | Left/Right: Scene | Up: Invert | Down: Pause | Esc: Exit"
            )
        root.after(28, tick)

    root.after(10, tick)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
