#!/usr/bin/env python3
"""
Cycle-accurate Z80 + TI-84 Plus SE hardware emulator runner for testing .8xp ASM programs
and capturing authentic 96x64 T6A04 LCD frames / animated GIFs / FPS benchmarks.
"""

from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

from PIL import Image, ImageDraw
import z80

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ti84usb import parse_8x_file


class TI84SEEmulator:
    def __init__(self, prog_bytes: bytes):
        self.cpu = z80.Z80Machine()
        self.mem = self.cpu.memory

        # LCD T6A04 state (96x64 = 12 cols x 64 rows)
        self.lcd_vram = bytearray(12 * 64)
        self.lcd_row = 0       # X: 0..63
        self.lcd_col = 0       # Y: 0..15 (visible 0..11)
        self.lcd_mode = 5      # 4=X-, 5=X+, 6=Y-, 7=Y+
        self.lcd_writes = 0
        self.frames: list[tuple[bytes, int]] = []  # (vram_snapshot, frame_ticks)
        self._last_frame_ticks = 0
        self.total_ticks = 0

        # Hardware state
        self.cpu_speed = 0     # 0 = 6 MHz, 1 = 15 MHz
        self.key_group = 0xFF
        # Active keys: map group_bit_mask -> pressed bitmask (1 = pressed)
        self.pressed_keys: dict[int, int] = {}

        # Load program into userMem ($9D95)
        self.mem[0x9D95 : 0x9D95 + len(prog_bytes)] = prog_bytes

        # Stub rst $28 (bcall): pops return addr, adds 2 to skip .dw bcall_id, pushes back, ret
        # 0028: pop hl; inc hl; inc hl; push hl; ret  (E1 23 23 E5 C9)
        self.mem[0x0028:0x002D] = bytes([0xE1, 0x23, 0x23, 0xE5, 0xC9])
        # Stub $000B (LCD_BUSY_QUICK): ret (C9)
        self.mem[0x000B] = 0xC9
        # Exit sentinel at $0000: halt (76)
        self.mem[0x0000] = 0x76

        # Initial TI-OS registers for Asm() execution
        self.cpu.pc = 0x9D95
        self.cpu.sp = 0xFE00
        self.mem[0xFE00] = 0x00
        self.mem[0xFE01] = 0x00
        self.cpu.iy = 0x89F0
        self.cpu.iff1 = 1
        self.cpu.iff2 = 1

        self.cpu.set_input_callback(self._port_in)
        self.cpu.set_output_callback(self._port_out)
        self.cpu.set_breakpoint(0x0000)

    def _port_in(self, port: int) -> int:
        p = port & 0xFF
        if p == 0x01:
            res = 0xFF
            for grp_mask, key_bits in self.pressed_keys.items():
                if (self.key_group & grp_mask) == 0:
                    res &= (~key_bits) & 0xFF
            return res
        if p == 0x02:
            return 0x80  # Bit 7 set = TI-83+ SE / TI-84+ SE (15 MHz capable)
        if p == 0x10:
            return 0x00  # Bit 7 clear = LCD ready
        if p == 0x20:
            return self.cpu_speed
        return 0x00

    def _port_out(self, port: int, val: int) -> None:
        p = port & 0xFF
        v = val & 0xFF
        if p == 0x01:
            self.key_group = v
        elif p == 0x20:
            self.cpu_speed = v & 0x03
        elif p == 0x10:
            if 0x04 <= v <= 0x07:
                self.lcd_mode = v
            elif 0x20 <= v <= 0x2F:
                self.lcd_col = v - 0x20
            elif 0x80 <= v <= 0xBF:
                self.lcd_row = v - 0x80
        elif p == 0x11:
            if 0 <= self.lcd_col < 12 and 0 <= self.lcd_row < 64:
                self.lcd_vram[self.lcd_row * 12 + self.lcd_col] = v
                self.lcd_writes += 1
                # Detect end of full 12x64 fastCopy (col 11, row 63)
                if self.lcd_col == 11 and self.lcd_row == 63 and self.lcd_writes >= 768:
                    now = self.total_ticks + self.cpu.frame_tick
                    dt = now - self._last_frame_ticks
                    self._last_frame_ticks = now
                    self.frames.append((bytes(self.lcd_vram), dt))
                    self.lcd_writes = 0
            # Auto-increment LCD cursor
            if self.lcd_mode == 4:
                self.lcd_row = (self.lcd_row - 1) & 63
            elif self.lcd_mode == 5:
                self.lcd_row = (self.lcd_row + 1) & 63
            elif self.lcd_mode == 6:
                self.lcd_col = (self.lcd_col - 1) & 15
            elif self.lcd_mode == 7:
                self.lcd_col = (self.lcd_col + 1) & 15

    def run_ticks(self, ticks: int) -> int:
        target = self.total_ticks + ticks
        ev = 0
        while self.total_ticks < target:
            rem = target - self.total_ticks
            self.cpu.ticks_to_stop = self.cpu.frame_tick + rem
            before = self.cpu.frame_tick
            ev = self.cpu.run()
            after = self.cpu.frame_tick
            if after >= before:
                self.total_ticks += after - before
            else:
                # frame_tick wrapped at _END_OF_FRAME
                self.total_ticks += 69888 - before + after
            if ev & self.cpu._BREAKPOINT_HIT:
                break
        return ev

    def run_frames(self, count: int, max_ticks_per_frame: int = 2_000_000) -> list[tuple[bytes, int]]:
        start = len(self.frames)
        while len(self.frames) - start < count:
            before = len(self.frames)
            ev = self.run_ticks(max_ticks_per_frame)
            if ev & self.cpu._BREAKPOINT_HIT:
                break
            if len(self.frames) == before:
                # Try one more slice if frame was mid-render
                ev = self.run_ticks(max_ticks_per_frame)
                if len(self.frames) == before or (ev & self.cpu._BREAKPOINT_HIT):
                    break
        return self.frames[start:]


def vram_to_image(vram: bytes, scale: int = 4, palette: str = "ti84") -> Image.Image:
    # Authentic reflective TI-84 Plus SE monochrome LCD colors
    if palette == "ti84":
        bg = (168, 184, 152)  # classic sage-silver LCD background
        fg = (22, 30, 20)     # crisp dark LCD pixel
    else:
        bg = (232, 236, 228)
        fg = (18, 22, 18)

    img = Image.new("RGB", (96, 64), bg)
    px = img.load()
    for y in range(64):
        row_off = y * 12
        for x in range(96):
            if (vram[row_off + (x >> 3)] >> (7 - (x & 7))) & 1:
                px[x, y] = fg
    if scale > 1:
        img = img.resize((96 * scale, 64 * scale), Image.NEAREST)
    return img


def main() -> int:
    parser = argparse.ArgumentParser(description="Run TI-84+ SE .8xp ASM in Z80 emulator")
    parser.add_argument("file", type=Path, help="Path to .8xp file")
    parser.add_argument("--out-gif", type=Path, default=Path("build/saver_preview.gif"))
    parser.add_argument("--out-sheet", type=Path, default=Path("build/saver_showcase.png"))
    args = parser.parse_args()

    entries = parse_8x_file(args.file)
    e = entries[0]
    if e.data[2:4] != b"\xBB\x6D":
        raise SystemExit("Not a compiled Z80 ASM program (missing BB 6D header)")
    code = e.data[4:]

    emu = TI84SEEmulator(code)

    # Capture Scene 0 (4D Tesseract + Starfield): 45 frames
    s0 = emu.run_frames(45)
    # Press RIGHT (group bit 0 = $01 -> bit 2 = $04) for 2 frames to switch to Scene 1
    emu.pressed_keys = {0x01: 0x04}
    emu.run_frames(2)
    emu.pressed_keys = {}
    s1 = emu.run_frames(45)

    # Press RIGHT to switch to Scene 2 (Liquid Plasma)
    emu.pressed_keys = {0x01: 0x04}
    emu.run_frames(2)
    emu.pressed_keys = {}
    s2 = emu.run_frames(45)

    # Test UP (invert mode toggle) on Scene 0 for 10 frames!
    emu.pressed_keys = {0x01: 0x04}  # wrap back to Scene 0
    emu.run_frames(2)
    emu.pressed_keys = {0x01: 0x08}  # UP = light mode!
    emu.run_frames(2)
    emu.pressed_keys = {}
    s0_light = emu.run_frames(15)

    # Test clean exit with CLEAR (group bit 1 = $02 -> bit 6 = $40)
    emu.pressed_keys = {0x02: 0x40}
    emu.run_ticks(500_000)
    emu.pressed_keys = {}  # release CLEAR
    ev = emu.run_ticks(500_000)
    exited_cleanly = bool(ev & emu.cpu._BREAKPOINT_HIT) and emu.cpu.pc == 0x0000

    def avg_fps(frames: list[tuple[bytes, int]]) -> float:
        dts = [dt for _, dt in frames[1:] if dt > 0]
        if not dts:
            return 0.0
        avg_t = sum(dts) / len(dts)
        return 15_000_000.0 / avg_t

    print(f"Scene 0 (4D Tesseract + Stars): {len(s0)} frames, ~{avg_fps(s0):.1f} FPS @ 15 MHz")
    print(f"Scene 1 (3D Warp Tunnel):       {len(s1)} frames, ~{avg_fps(s1):.1f} FPS @ 15 MHz")
    print(f"Scene 2 (Bayer Liquid Plasma):  {len(s2)} frames, ~{avg_fps(s2):.1f} FPS @ 15 MHz")
    print(f"Clean CLEAR exit: {exited_cleanly} (PC=0x{emu.cpu.pc:04X}, speed={emu.cpu_speed}, iff1={emu.cpu.iff1})")

    # Build animated GIF across all 3 scenes + light mode preview
    gif_frames = []
    for grp in (s0[:36], s1[:36], s2[:36], s0_light[:12]):
        for vram, _ in grp:
            gif_frames.append(vram_to_image(vram, scale=4))
    args.out_gif.parent.mkdir(parents=True, exist_ok=True)
    gif_frames[0].save(
        args.out_gif,
        save_all=True,
        append_images=gif_frames[1:],
        duration=45,
        loop=0,
    )
    print(f"Wrote animated GIF: {args.out_gif} ({len(gif_frames)} frames)")

    # Build 3x3 showcase contact sheet (3 scenes x 3 timestamps)
    scale = 3
    w, h = 96 * scale, 64 * scale
    pad = 16
    hdr_h = 26
    sheet_w = pad * 4 + w * 3
    sheet_h = pad * 4 + (h + hdr_h) * 3
    sheet = Image.new("RGB", (sheet_w, sheet_h), (24, 28, 32))
    draw = ImageDraw.Draw(sheet)

    rows = [
        ("Scene 1: 4D Rotating Tesseract + 3D Starfield", [s0[5][0], s0[20][0], s0_light[8][0]]),
        ("Scene 2: 3D Twisting Curving Warp Tunnel", [s1[5][0], s1[18][0], s1[34][0]]),
        ("Scene 3: 96x64 4x4 Bayer-Dithered Liquid Plasma", [s2[5][0], s2[20][0], s2[35][0]]),
    ]
    for r_idx, (title, snaps) in enumerate(rows):
        y0 = pad + r_idx * (h + hdr_h + pad)
        draw.text((pad, y0 + 4), title, fill=(220, 235, 210))
        for c_idx, vram in enumerate(snaps):
            x0 = pad + c_idx * (w + pad)
            tile = vram_to_image(vram, scale=scale)
            draw.rectangle([x0 - 2, y0 + hdr_h - 2, x0 + w + 1, y0 + hdr_h + h + 1], outline=(90, 105, 85), width=2)
            sheet.paste(tile, (x0, y0 + hdr_h))

    sheet.save(args.out_sheet)
    print(f"Wrote showcase sheet: {args.out_sheet}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
