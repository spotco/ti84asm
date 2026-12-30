#!/usr/bin/env python3
"""
TI-84 Plus / TI-84 Plus Silver Edition Direct USB (DUSB) CLI tool.
Implements the TI DUSB protocol (matching libticalcs) over pyusb + libusb-package.

Commands:
  info                      Query calculator model, OS/boot version, memory, battery
  ls                        List variables and apps on calculator
  send <file.8xp> [...]     Send .8xp/.8xv/.8x* file(s) to calculator
  run <NAME> [--prgm|--asm] Remotely execute a program on calculator
  key <CODE>                Send a remote keypress (hex or decimal TI keycode)
  delete <NAME> [--type T]  Delete a variable from calculator
  screenshot [out.png]      Capture 96x64 monochrome LCD screenshot (PNG + ASCII)
  dumprom <out.rom>         Dump TI-84 Plus SE ROM over USB using romdump84p.8xp
  keepalive [--interval S]  Periodically ping calculator over USB to keep it awake
  inspect <file.8xp>        Inspect/validate a local TI-83+/84+ .8x* file
"""

from __future__ import annotations

import argparse
import struct
import sys
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import libusb_package
import usb.core
import usb.util

TI_VENDOR_ID = 0x0451
TI_PIDS = {
    0xE003: "TI-84 Plus",
    0xE008: "TI-84 Plus Silver Edition / CSE / CE",
}

# Raw packet types
RPKT_BUF_SIZE_REQ = 1
RPKT_BUF_SIZE_ALLOC = 2
RPKT_VIRT_DATA = 3
RPKT_VIRT_DATA_LAST = 4
RPKT_VIRT_DATA_ACK = 5

# Virtual packet types
VPKT_PING = 0x0001
VPKT_PARM_REQ = 0x0007
VPKT_PARM_DATA = 0x0008
VPKT_DIR_REQ = 0x0009
VPKT_VAR_HDR = 0x000A
VPKT_RTS = 0x000B
VPKT_VAR_REQ = 0x000C
VPKT_VAR_CNTS = 0x000D
VPKT_PARM_SET = 0x000E
VPKT_MODIF_VAR = 0x0010
VPKT_EXECUTE = 0x0011
VPKT_MODE_SET = 0x0012
VPKT_DATA_ACK = 0xAA00
VPKT_DELAY_ACK = 0xBB00
VPKT_EOT = 0xDD00
VPKT_ERROR = 0xEE00

# Parameter IDs
PID_PRODUCT_NUMBER = 0x0001
PID_PRODUCT_NAME = 0x0002
PID_MAIN_PART_ID = 0x0003
PID_HW_VERSION = 0x0004
PID_DEVICE_TYPE = 0x0008
PID_BOOT_VERSION = 0x0009
PID_OS_MODE = 0x000A
PID_OS_VERSION = 0x000B
PID_PHYS_RAM = 0x000C
PID_USER_RAM = 0x000D
PID_FREE_RAM = 0x000E
PID_PHYS_FLASH = 0x000F
PID_USER_FLASH = 0x0010
PID_FREE_FLASH = 0x0011
PID_COLOR_AVAILABLE = 0x001B
PID_BITS_PER_PIXEL = 0x001D
PID_LCD_WIDTH = 0x001E
PID_LCD_HEIGHT = 0x001F
PID_SCREENSHOT = 0x0022
PID_BATTERY_ENOUGH = 0x002D
PID_HOMESCREEN = 0x0037
PID_BUSY = 0x0038

# Attribute IDs
AID_VAR_SIZE = 0x0001
AID_VAR_TYPE = 0x0002
AID_ARCHIVED = 0x0003
AID_VAR_VERSION = 0x0008
AID_DATATYPE = 0x0011

# Execute IDs
EID_PRGM = 0x00
EID_ASM = 0x01
EID_APP = 0x02
EID_KEY = 0x03

VAR_TYPE_NAMES = {
    0x00: "Real",
    0x01: "List",
    0x02: "Matrix",
    0x03: "Y-Var",
    0x04: "String",
    0x05: "Program",
    0x06: "ProtectedProg",
    0x07: "Pic",
    0x08: "GDB",
    0x0C: "Complex",
    0x0D: "CList",
    0x15: "AppVar",
    0x17: "Group",
    0x24: "FlashApp",
}

DUSB_ERROR_NAMES = {
    0x0004: "Invalid parameter / not supported",
    0x0006: "Out of memory",
    0x0008: "Variable not found / invalid name",
    0x0009: "Calculator busy (not on home screen)",
    0x000C: "Invalid variable type / attribute",
    0x000D: "Mode not supported",
    0x000E: "Invalid command",
    0x0011: "Calculator in menu / cannot execute",
    0x0012: "Operation refused / write-protected",
    0x001C: "Variable archived or locked",
    0x001D: "Out of Flash archive memory",
    0x0022: "Garbage collect required",
}


class DUSBError(RuntimeError):
    pass


@dataclass
class TI8xEntry:
    name: str
    var_type: int
    version: int
    archived: bool
    data: bytes


def parse_8x_file(path: Path) -> list[TI8xEntry]:
    raw = path.read_bytes()
    if len(raw) < 57 or raw[:8] != b"**TI83F*" or raw[8:11] != b"\x1a\x0a\x00":
        raise ValueError(f"{path} is not a valid TI-83+/84+ (**TI83F*) file")

    data_sec_len = struct.unpack_from("<H", raw, 53)[0]
    expected_len = 55 + data_sec_len + 2
    if len(raw) != expected_len:
        raise ValueError(
            f"{path}: length mismatch (file={len(raw)}, expected={expected_len})"
        )

    data_sec = raw[55 : 55 + data_sec_len]
    csum_file = struct.unpack_from("<H", raw, 55 + data_sec_len)[0]
    csum_calc = sum(data_sec) & 0xFFFF
    if csum_file != csum_calc:
        raise ValueError(
            f"{path}: checksum mismatch (file=0x{csum_file:04X}, calc=0x{csum_calc:04X})"
        )

    entries: list[TI8xEntry] = []
    pos = 0
    while pos < len(data_sec):
        hdr_len = struct.unpack_from("<H", data_sec, pos)[0]
        if hdr_len not in (0x000B, 0x000D):
            raise ValueError(f"{path}: unsupported entry header length 0x{hdr_len:04X}")
        vlen1 = struct.unpack_from("<H", data_sec, pos + 2)[0]
        vtype = data_sec[pos + 4]
        vname_raw = data_sec[pos + 5 : pos + 13]
        vname = vname_raw.split(b"\x00", 1)[0].decode("latin1")
        if hdr_len == 0x000D:
            version = data_sec[pos + 13]
            flag = data_sec[pos + 14]
            archived = bool(flag & 0x80)
            off = pos + 15
        else:
            version = 0
            archived = False
            off = pos + 13
        vlen2 = struct.unpack_from("<H", data_sec, off)[0]
        if vlen1 != vlen2:
            raise ValueError(f"{path}: entry length mismatch ({vlen1} != {vlen2})")
        vdata = data_sec[off + 2 : off + 2 + vlen2]
        entries.append(
            TI8xEntry(
                name=vname,
                var_type=vtype,
                version=version,
                archived=archived,
                data=vdata,
            )
        )
        pos = off + 2 + vlen2

    return entries


class TI84DUSB:
    def __init__(self, timeout_ms: int = 5000, verbose: bool = False):
        self.timeout_ms = timeout_ms
        self.verbose = verbose
        self.dev: Optional[usb.core.Device] = None
        self.ep_in = None
        self.ep_out = None
        self.max_pkt_size = 64
        self.rpkt_maxlen = 250
        self._rx_buf = bytearray()

    def _log(self, msg: str) -> None:
        if self.verbose:
            print(f"[dusb] {msg}", file=sys.stderr)

    def open(self) -> None:
        backend = libusb_package.get_libusb1_backend()
        if backend is None:
            raise DUSBError("libusb-1.0 backend not found")

        dev = None
        for pid in (0xE008, 0xE003):
            dev = usb.core.find(idVendor=TI_VENDOR_ID, idProduct=pid, backend=backend)
            if dev is not None:
                break
        if dev is None:
            raise DUSBError(
                "No TI-84 Plus / SE calculator found via libusb.\n"
                "Make sure the calculator is powered ON, plugged in via USB, and bound to WinUSB via Zadig."
            )

        self.dev = dev
        self._log(f"Found VID=0x{dev.idVendor:04X} PID=0x{dev.idProduct:04X}")

        try:
            dev.set_configuration()
        except usb.core.USBError as e:
            raise DUSBError(
                f"Found TI calculator (VID=0x{dev.idVendor:04X} PID=0x{dev.idProduct:04X}) "
                f"but could not open/configure it: {e}\n"
                "Ensure the WinUSB driver is installed for this device in Zadig."
            ) from e

        cfg = dev.get_active_configuration()
        intf = cfg[(0, 0)]
        usb.util.claim_interface(dev, intf.bInterfaceNumber)

        self.ep_out = usb.util.find_descriptor(
            intf,
            custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress)
            == usb.util.ENDPOINT_OUT,
        )
        self.ep_in = usb.util.find_descriptor(
            intf,
            custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress)
            == usb.util.ENDPOINT_IN,
        )
        if self.ep_in is None or self.ep_out is None:
            raise DUSBError("Could not locate bulk IN/OUT endpoints")

        self.max_pkt_size = self.ep_in.wMaxPacketSize or 64
        self._rx_buf.clear()
        self._log(
            f"Endpoints IN=0x{self.ep_in.bEndpointAddress:02X} "
            f"OUT=0x{self.ep_out.bEndpointAddress:02X} maxpkt={self.max_pkt_size}"
        )

    def close(self) -> None:
        if self.dev is not None:
            try:
                usb.util.dispose_resources(self.dev)
            except Exception:
                pass
            self.dev = None

    def __enter__(self) -> "TI84DUSB":
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # --- Low-level USB bulk I/O ---

    def _usb_write(self, data: bytes) -> None:
        self._log(f"TX {len(data)}B: {data[:32].hex()}{'...' if len(data) > 32 else ''}")
        self.ep_out.write(data, timeout=self.timeout_ms)

    def _usb_read_exact(self, n: int) -> bytes:
        while len(self._rx_buf) < n:
            chunk = self.ep_in.read(self.max_pkt_size * 16, timeout=self.timeout_ms)
            if not chunk:
                continue
            self._rx_buf.extend(chunk)
        out = bytes(self._rx_buf[:n])
        del self._rx_buf[:n]
        return out

    def _consume_zlp_if_needed(self, wire_len: int) -> None:
        if wire_len > 0 and (wire_len % self.max_pkt_size) == 0 and not self._rx_buf:
            try:
                chunk = self.ep_in.read(self.max_pkt_size, timeout=150)
                if chunk:
                    self._rx_buf.extend(chunk)
            except usb.core.USBTimeoutError:
                pass

    # --- Raw packets ---

    def send_rpkt(self, rtype: int, payload: bytes) -> None:
        pkt = struct.pack(">IB", len(payload), rtype) + payload
        self._usb_write(pkt)

    def recv_rpkt(self) -> tuple[int, bytes]:
        hdr = self._usb_read_exact(5)
        size, rtype = struct.unpack(">IB", hdr)
        payload = self._usb_read_exact(size) if size else b""
        self._log(f"RX rpkt type={rtype} size={size}")
        self._consume_zlp_if_needed(5 + size)
        return rtype, payload

    def negotiate_buf_size(self, requested: int = 1024) -> int:
        self.send_rpkt(RPKT_BUF_SIZE_REQ, struct.pack(">I", requested))
        rtype, data = self.recv_rpkt()
        if rtype != RPKT_BUF_SIZE_ALLOC or len(data) != 4:
            raise DUSBError(
                f"Expected BUF_SIZE_ALLOC, got type={rtype} len={len(data)}"
            )
        alloc = struct.unpack(">I", data)[0]
        if alloc > 1018:
            alloc = 1018
        self.rpkt_maxlen = alloc
        self._log(f"Negotiated rpkt_maxlen={alloc}")
        return alloc

    def send_ack(self) -> None:
        self.send_rpkt(RPKT_VIRT_DATA_ACK, b"\xE0\x00")

    def recv_ack(self) -> None:
        rtype, data = self.recv_rpkt()
        if rtype == RPKT_BUF_SIZE_REQ and len(data) == 4:
            req_size = struct.unpack(">I", data)[0]
            self.rpkt_maxlen = req_size
            self.send_rpkt(RPKT_BUF_SIZE_ALLOC, struct.pack(">I", req_size))
            rtype, data = self.recv_rpkt()
        if rtype != RPKT_VIRT_DATA_ACK or len(data) != 2:
            raise DUSBError(f"Expected VIRT_DATA_ACK, got type={rtype} data={data.hex()}")

    # --- Virtual packets ---

    def send_vpkt(self, vtype: int, data: bytes = b"") -> None:
        vsize = len(data)
        hdr = struct.pack(">IH", vsize, vtype)
        maxlen = self.rpkt_maxlen

        if vsize <= maxlen - 6:
            payload = hdr + data
            self.send_rpkt(RPKT_VIRT_DATA_LAST, payload)
            if vsize > 244 and (vsize % 250) == 244:
                self._usb_write(b"")
            self.recv_ack()
        else:
            first_take = maxlen - 6
            self.send_rpkt(RPKT_VIRT_DATA, hdr + data[:first_take])
            self.recv_ack()
            offset = first_take
            rem = vsize - offset
            q, r = divmod(rem, maxlen)
            for _ in range(q):
                chunk = data[offset : offset + maxlen]
                offset += maxlen
                self.send_rpkt(RPKT_VIRT_DATA, chunk)
                self.recv_ack()
            self.send_rpkt(RPKT_VIRT_DATA_LAST, data[offset : offset + r])
            self.recv_ack()

    def recv_vpkt(self) -> tuple[int, bytes]:
        out = bytearray()
        vtype = 0
        first = True
        while True:
            rtype, raw = self.recv_rpkt()
            if rtype not in (RPKT_VIRT_DATA, RPKT_VIRT_DATA_LAST):
                raise DUSBError(f"Unexpected raw packet type {rtype} while receiving vpkt")
            if first:
                if len(raw) < 6:
                    raise DUSBError(f"First vpkt fragment too small ({len(raw)} bytes)")
                _declared_size, vtype = struct.unpack_from(">IH", raw, 0)
                out.extend(raw[6:])
                first = False
            else:
                out.extend(raw)
            self.send_ack()
            if rtype == RPKT_VIRT_DATA_LAST:
                break
        return vtype, bytes(out)

    def recv_vpkt_skip_delay(self) -> tuple[int, bytes]:
        while True:
            vtype, data = self.recv_vpkt()
            if vtype == VPKT_DELAY_ACK:
                delay_us = struct.unpack(">I", data)[0] if len(data) >= 4 else 100000
                delay_us = min(delay_us, 400000)
                self._log(f"DELAY_ACK {delay_us} us")
                time.sleep(delay_us / 1_000_000.0)
                continue
            if vtype == VPKT_ERROR:
                code = struct.unpack(">H", data[:2])[0] if len(data) >= 2 else 0
                desc = DUSB_ERROR_NAMES.get(code, "Unknown calculator error")
                raise DUSBError(f"Calculator returned error 0x{code:04X}: {desc}")
            return vtype, data

    # --- High-level commands ---

    def set_mode_normal(self) -> None:
        self.negotiate_buf_size(1024)
        self.send_vpkt(VPKT_PING, struct.pack(">5H", 3, 1, 0, 0, 0x07D0))
        vtype, _ = self.recv_vpkt_skip_delay()
        if vtype != VPKT_MODE_SET:
            raise DUSBError(f"Expected MODE_SET ack (0x0012), got 0x{vtype:04X}")

    def get_params(self, pids: list[int]) -> dict[int, Optional[bytes]]:
        payload = struct.pack(">H", len(pids)) + b"".join(
            struct.pack(">H", p) for p in pids
        )
        self.send_vpkt(VPKT_PARM_REQ, payload)
        vtype, data = self.recv_vpkt_skip_delay()
        if vtype != VPKT_PARM_DATA:
            raise DUSBError(f"Expected PARM_DATA (0x0008), got 0x{vtype:04X}")

        nparams = struct.unpack_from(">H", data, 0)[0]
        pos = 2
        result: dict[int, Optional[bytes]] = {}
        for _ in range(nparams):
            pid = struct.unpack_from(">H", data, pos)[0]
            status = data[pos + 2]
            pos += 3
            if status == 0:
                size = struct.unpack_from(">H", data, pos)[0]
                pos += 2
                result[pid] = data[pos : pos + size]
                pos += size
            else:
                result[pid] = None
        return result

    def get_info(self) -> dict[str, object]:
        pids = [
            PID_PRODUCT_NAME,
            PID_PRODUCT_NUMBER,
            PID_HW_VERSION,
            PID_BOOT_VERSION,
            PID_OS_VERSION,
            PID_OS_MODE,
            PID_FREE_RAM,
            PID_USER_RAM,
            PID_FREE_FLASH,
            PID_USER_FLASH,
            PID_LCD_WIDTH,
            PID_LCD_HEIGHT,
            PID_BITS_PER_PIXEL,
            PID_COLOR_AVAILABLE,
            PID_BATTERY_ENOUGH,
            PID_HOMESCREEN,
            PID_BUSY,
        ]
        p = self.get_params(pids)
        info: dict[str, object] = {}
        if p.get(PID_PRODUCT_NAME):
            info["product_name"] = p[PID_PRODUCT_NAME].rstrip(b"\x00").decode("latin1")
        if p.get(PID_PRODUCT_NUMBER) and len(p[PID_PRODUCT_NUMBER]) == 4:
            info["product_id"] = f"0x{p[PID_PRODUCT_NUMBER][3]:02X}"
        if p.get(PID_HW_VERSION) and len(p[PID_HW_VERSION]) == 2:
            info["hw_version"] = struct.unpack(">H", p[PID_HW_VERSION])[0]
        if p.get(PID_BOOT_VERSION) and len(p[PID_BOOT_VERSION]) >= 3:
            b = p[PID_BOOT_VERSION]
            info["boot_version"] = f"{b[1]}.{b[2]:02d}"
        if p.get(PID_OS_VERSION) and len(p[PID_OS_VERSION]) >= 3:
            b = p[PID_OS_VERSION]
            info["os_version"] = f"{b[1]}.{b[2]:02d}"
        if p.get(PID_FREE_RAM) and len(p[PID_FREE_RAM]) == 8:
            info["free_ram"] = struct.unpack(">Q", p[PID_FREE_RAM])[0]
        if p.get(PID_USER_RAM) and len(p[PID_USER_RAM]) == 8:
            info["user_ram"] = struct.unpack(">Q", p[PID_USER_RAM])[0]
        if p.get(PID_FREE_FLASH) and len(p[PID_FREE_FLASH]) == 8:
            info["free_flash"] = struct.unpack(">Q", p[PID_FREE_FLASH])[0]
        if p.get(PID_USER_FLASH) and len(p[PID_USER_FLASH]) == 8:
            info["user_flash"] = struct.unpack(">Q", p[PID_USER_FLASH])[0]
        if p.get(PID_LCD_WIDTH) and p.get(PID_LCD_HEIGHT):
            w = struct.unpack(">H", p[PID_LCD_WIDTH])[0]
            h = struct.unpack(">H", p[PID_LCD_HEIGHT])[0]
            bpp = p[PID_BITS_PER_PIXEL][0] if p.get(PID_BITS_PER_PIXEL) else 1
            color = bool(p[PID_COLOR_AVAILABLE][0]) if p.get(PID_COLOR_AVAILABLE) else False
            info["lcd"] = f"{w}x{h} ({bpp}bpp, {'color' if color else 'mono'})"
        if p.get(PID_BATTERY_ENOUGH):
            info["battery_ok"] = bool(p[PID_BATTERY_ENOUGH][0])
        if p.get(PID_HOMESCREEN):
            info["on_homescreen"] = bool(p[PID_HOMESCREEN][0])
        if p.get(PID_BUSY):
            info["busy"] = bool(p[PID_BUSY][0])
        return info

    def dirlist(self) -> list[dict[str, object]]:
        aids = [AID_VAR_SIZE, AID_VAR_TYPE, AID_ARCHIVED]
        payload = (
            struct.pack(">I", len(aids))
            + b"".join(struct.pack(">H", a) for a in aids)
            + bytes([0x00, 0x01, 0x00, 0x01, 0x00, 0x01, 0x01])
        )
        self.send_vpkt(VPKT_DIR_REQ, payload)
        items: list[dict[str, object]] = []
        while True:
            vtype, data = self.recv_vpkt_skip_delay()
            if vtype == VPKT_EOT:
                break
            if vtype != VPKT_VAR_HDR:
                raise DUSBError(f"Expected VAR_HDR/EOT, got 0x{vtype:04X}")
            pos = 0
            fld_len = data[pos]
            pos += 1
            folder = ""
            if fld_len:
                folder = data[pos : pos + fld_len].decode("latin1")
                pos += fld_len + 1
            var_len = data[pos]
            pos += 1
            name = ""
            if var_len:
                name = data[pos : pos + var_len].decode("latin1")
                pos += var_len + 1
            nattr = struct.unpack_from(">H", data, pos)[0]
            pos += 2
            attrs: dict[int, bytes] = {}
            for _ in range(nattr):
                aid = struct.unpack_from(">H", data, pos)[0]
                status = data[pos + 2]
                pos += 3
                if status == 0:
                    alen = struct.unpack_from(">H", data, pos)[0]
                    pos += 2
                    attrs[aid] = data[pos : pos + alen]
                    pos += alen
            size = struct.unpack(">I", attrs[AID_VAR_SIZE])[0] if AID_VAR_SIZE in attrs else 0
            vt = attrs[AID_VAR_TYPE][3] if AID_VAR_TYPE in attrs and len(attrs[AID_VAR_TYPE]) >= 4 else 0
            archived = bool(attrs[AID_ARCHIVED][0]) if AID_ARCHIVED in attrs else False
            items.append(
                {
                    "folder": folder,
                    "name": name,
                    "type": vt,
                    "type_name": VAR_TYPE_NAMES.get(vt, f"0x{vt:02X}"),
                    "size": size,
                    "archived": archived,
                }
            )
        return items

    def send_entry(self, entry: TI8xEntry, archived_override: Optional[bool] = None) -> None:
        archived = entry.archived if archived_override is None else archived_override
        name_bytes = entry.name.encode("latin1")
        attrs = [
            (AID_VAR_TYPE, bytes([0xF0, 0x0B, 0x00, entry.var_type])),
            (AID_ARCHIVED, bytes([1 if archived else 0])),
            (AID_VAR_VERSION, bytes([0x00, 0x00, 0x00, entry.version])),
        ]
        rts = bytearray()
        rts.append(0)  # empty folder
        rts.append(len(name_bytes))
        rts.extend(name_bytes)
        rts.append(0)  # null terminator
        rts.extend(struct.pack(">IB", len(entry.data), 0x01))  # size + silent mode
        rts.extend(struct.pack(">H", len(attrs)))
        for aid, aval in attrs:
            rts.extend(struct.pack(">HH", aid, len(aval)))
            rts.extend(aval)

        self.send_vpkt(VPKT_RTS, bytes(rts))
        vtype, _ = self.recv_vpkt_skip_delay()
        if vtype != VPKT_DATA_ACK:
            raise DUSBError(f"Expected DATA_ACK after RTS, got 0x{vtype:04X}")

        self.send_vpkt(VPKT_VAR_CNTS, entry.data)
        vtype, _ = self.recv_vpkt_skip_delay()
        if vtype != VPKT_DATA_ACK:
            raise DUSBError(f"Expected DATA_ACK after VAR_CNTS, got 0x{vtype:04X}")

        self.send_vpkt(VPKT_EOT, b"")
        time.sleep(0.05)

    def delete_var(self, name: str, var_type: int = 0x05) -> None:
        name_bytes = name.encode("latin1")
        src_attr = (AID_DATATYPE, bytes([0xF0, 0x0B, 0x00, var_type]))
        pkt = bytearray()
        pkt.append(0)  # src folder
        pkt.append(len(name_bytes))
        pkt.extend(name_bytes)
        pkt.append(0)
        pkt.extend(struct.pack(">H", 1))
        pkt.extend(struct.pack(">HH", src_attr[0], len(src_attr[1])))
        pkt.extend(src_attr[1])
        pkt.append(0x01)  # ignore protection
        pkt.append(0)  # dst folder
        pkt.append(0)  # dst name (empty = delete)
        pkt.extend(struct.pack(">H", 0))  # 0 dst attrs
        self.send_vpkt(VPKT_MODIF_VAR, bytes(pkt))
        vtype, _ = self.recv_vpkt_skip_delay()
        if vtype != VPKT_DATA_ACK:
            raise DUSBError(f"Expected DATA_ACK after delete, got 0x{vtype:04X}")

    def execute(self, name: str, action: int = EID_ASM, args: str = "") -> None:
        name_bytes = name.encode("latin1")
        args_bytes = args.encode("latin1")
        pkt = bytearray()
        pkt.append(0)  # empty folder
        pkt.append(len(name_bytes))
        if name_bytes:
            pkt.extend(name_bytes)
            pkt.append(0)
        pkt.append(action)
        pkt.extend(args_bytes)
        self.send_vpkt(VPKT_EXECUTE, bytes(pkt))
        vtype, _ = self.recv_vpkt_skip_delay()
        if vtype != VPKT_DATA_ACK:
            raise DUSBError(f"Expected DATA_ACK after execute, got 0x{vtype:04X}")

    def send_key(self, code: int) -> None:
        pkt = bytearray([0, 0, EID_KEY])
        if (code >> 8) == 0:
            pkt.extend([(code >> 8) & 0xFF, code & 0xFF])
        else:
            pkt.extend([code & 0xFF, (code >> 8) & 0xFF])
        self.send_vpkt(VPKT_EXECUTE, bytes(pkt))
        vtype, _ = self.recv_vpkt_skip_delay()
        if vtype != VPKT_DATA_ACK:
            raise DUSBError(f"Expected DATA_ACK after send_key, got 0x{vtype:04X}")

    def screenshot(self) -> bytes:
        params = self.get_params([PID_SCREENSHOT])
        raw = params.get(PID_SCREENSHOT)
        if not raw:
            raise DUSBError("Calculator refused screenshot request")
        return raw

    def dump_rom(self, dumper_8xp: Path, out_rom: Path) -> int:
        """Send romdump84p.8xp, execute it, stream the full ROM over raw USB, and clean up."""
        entries = parse_8x_file(dumper_8xp)
        if not entries:
            raise DUSBError(f"No entries in {dumper_8xp}")
        entry = entries[0]
        print(f"Sending {entry.name} ({len(entry.data)}B)...", flush=True)
        self.send_entry(entry, archived_override=False)
        print(f"Launching {entry.name}...", flush=True)
        self.execute(entry.name, action=EID_ASM)
        time.sleep(1.5)
        self._rx_buf.clear()

        CMD_IS_READY = 0xAA55
        CMD_OK = 0x0001
        CMD_EXIT = 0x0002
        CMD_REQ_SIZE = 0x0003
        CMD_REQ_BLOCK = 0x0005
        CMD_DATA1 = 0x0006
        CMD_DATA2 = 0x0007

        def rd_send(cmd: int, payload: bytes = b"") -> None:
            body = struct.pack("<HH", cmd, len(payload)) + payload
            csum = sum(body) & 0xFFFF
            self._usb_write(body + struct.pack("<H", csum))

        def rd_recv() -> tuple[int, bytes]:
            hdr = self._usb_read_exact(4)
            cmd, length = struct.unpack("<HH", hdr)
            rest = self._usb_read_exact(length + 2)
            payload = rest[:length]
            csum_got = struct.unpack("<H", rest[length:])[0]
            csum_exp = (sum(hdr) + sum(payload)) & 0xFFFF
            if csum_got != csum_exp:
                raise DUSBError(f"ROMDUMP checksum mismatch: got 0x{csum_got:04X}, exp 0x{csum_exp:04X}")
            return cmd, payload

        # Handshake
        for attempt in range(5):
            try:
                rd_send(CMD_IS_READY)
                cmd, _ = rd_recv()
                if cmd == CMD_OK:
                    break
            except Exception:
                if attempt == 4:
                    raise
                time.sleep(0.5)

        rd_send(CMD_REQ_SIZE)
        _, sz_data = rd_recv()
        rom_size = struct.unpack("<I", sz_data[:4])[0]
        print(f"ROM size: {rom_size} bytes ({rom_size // 1024} KB). Dumping...", flush=True)

        out_rom.parent.mkdir(parents=True, exist_ok=True)
        addr = 0
        saved_blocks = 0
        std_blocks = 0
        t0 = time.time()
        with out_rom.open("wb") as f:
            while addr < rom_size:
                rd_send(CMD_REQ_BLOCK, struct.pack("<I", addr))
                cmd, data = rd_recv()
                if cmd == CMD_DATA1:
                    f.write(data)
                    addr += len(data)
                    std_blocks += 1
                elif cmd == CMD_DATA2:
                    blk_len, rpt = struct.unpack("<HH", data[:4])
                    f.write(bytes([rpt & 0xFF]) * blk_len)
                    addr += blk_len
                    saved_blocks += 1
                else:
                    raise DUSBError(f"Unexpected ROMDUMP packet cmd=0x{cmd:04X}")
                if (std_blocks + saved_blocks) % 256 == 0 or addr >= rom_size:
                    pct = addr * 100.0 / rom_size
                    print(f"  {addr}/{rom_size} ({pct:5.1f}%) elapsed={time.time()-t0:.1f}s", flush=True)

        time.sleep(0.2)
        rd_send(CMD_EXIT)
        try:
            rd_recv()
        except Exception:
            pass
        time.sleep(1.0)
        print(f"ROM dump complete ({std_blocks} data blocks, {saved_blocks} RLE blocks) -> {out_rom}")
        return rom_size


def write_mono_png(path: Path, width: int, height: int, bitmap: bytes, scale: int = 4) -> None:
    """Write a 1-bit MSB-first TI-84 monochrome screen (96x64) as a scaled grayscale PNG."""
    out_w = width * scale
    out_h = height * scale
    rows = bytearray()
    for y in range(height):
        row_pixels = bytearray()
        for x in range(width):
            byte_val = bitmap[y * (width // 8) + (x // 8)]
            pixel_on = (byte_val >> (7 - (x % 8))) & 1
            # Classic LCD greenish-gray palette as grayscale (dark pixel = 0x20, light bg = 0xE6)
            val = 0x18 if pixel_on else 0xE8
            row_pixels.extend([val] * scale)
        for _ in range(scale):
            rows.append(0)  # PNG filter type 0
            rows.extend(row_pixels)

    def chunk(ctype: bytes, cdata: bytes) -> bytes:
        crc = zlib.crc32(ctype + cdata) & 0xFFFFFFFF
        return struct.pack(">I", len(cdata)) + ctype + cdata + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", out_w, out_h, 8, 0, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(rows), 9))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def render_mono_ascii(width: int, height: int, bitmap: bytes) -> str:
    """Render 96x64 1bpp bitmap using Unicode half-blocks (96x32 chars)."""
    lines = []
    stride = width // 8
    for y in range(0, height, 2):
        chars = []
        for x in range(width):
            top = (bitmap[y * stride + (x // 8)] >> (7 - (x % 8))) & 1
            bot = (bitmap[(y + 1) * stride + (x // 8)] >> (7 - (x % 8))) & 1
            chars.append((" ", "\u2584", "\u2580", "\u2588")[(top << 1) | bot])
        lines.append("".join(chars))
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="TI-84 Plus SE DUSB CLI tool")
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose packet logging")
    parser.add_argument("--timeout", type=int, default=5000, help="USB timeout in ms")
    sub = parser.add_subparsers(dest="cmd")

    sub.add_parser("info", help="Query calculator status and versions")
    sub.add_parser("ls", help="List calculator variables and apps")

    p_send = sub.add_parser("send", help="Send .8xp/.8x* file(s) to calculator")
    p_send.add_argument("files", nargs="+", type=Path)
    loc = p_send.add_mutually_exclusive_group()
    loc.add_argument("--ram", action="store_true", help="Force send to RAM")
    loc.add_argument("--archive", action="store_true", help="Force send to Archive")

    p_run = sub.add_parser("run", help="Remotely execute a program on calculator")
    p_run.add_argument("name", help="Program name (e.g. HELLO)")
    mode = p_run.add_mutually_exclusive_group()
    mode.add_argument("--asm", action="store_true", help="Run as ASM program (default)")
    mode.add_argument("--prgm", action="store_true", help="Run as TI-BASIC program")
    mode.add_argument("--app", action="store_true", help="Run as Flash App")

    p_key = sub.add_parser("key", help="Send a remote TI-83+/84+ keycode")
    p_key.add_argument("code", help="Keycode (decimal or 0xHEX)")

    p_del = sub.add_parser("delete", help="Delete a variable from calculator")
    p_del.add_argument("name", help="Variable name")
    p_del.add_argument("--type", default="0x05", help="Variable type ID (default 0x05=Program)")

    p_ss = sub.add_parser("screenshot", help="Capture calculator screen")
    p_ss.add_argument("out", nargs="?", type=Path, help="Output PNG path")
    p_ss.add_argument("--ascii", action="store_true", help="Print Unicode block preview")

    p_dr = sub.add_parser("dumprom", help="Dump calculator ROM over USB")
    p_dr.add_argument("out", type=Path, help="Output .rom path")
    p_dr.add_argument(
        "--dumper",
        type=Path,
        default=Path(__file__).resolve().parent / "romdump84p.8xp",
        help="Path to romdump84p.8xp",
    )

    p_ka = sub.add_parser("keepalive", help="Keep calculator awake with periodic USB pings")
    p_ka.add_argument("--interval", type=int, default=120, help="Ping interval in seconds (default 120)")
    p_ka.add_argument("--count", type=int, default=0, help="Number of pings (0 = run until Ctrl+C)")

    p_insp = sub.add_parser("inspect", help="Inspect local .8x* file(s)")
    p_insp.add_argument("files", nargs="+", type=Path)

    args = parser.parse_args()
    cmd = args.cmd or "info"

    if cmd == "inspect":
        for f in args.files:
            entries = parse_8x_file(f)
            print(f"{f} ({f.stat().st_size} bytes, {len(entries)} entry/entries):")
            for e in entries:
                tname = VAR_TYPE_NAMES.get(e.var_type, f"0x{e.var_type:02X}")
                loc_str = "Archive" if e.archived else "RAM"
                body_len = struct.unpack_from("<H", e.data, 0)[0] if len(e.data) >= 2 else 0
                is_asm = len(e.data) >= 4 and e.data[2:4] == b"\xBB\x6D"
                print(
                    f"  name={e.name!r} type={tname}(0x{e.var_type:02X}) "
                    f"size={len(e.data)}B (body={body_len}B) loc={loc_str} asm={is_asm}"
                )
        return 0

    try:
        with TI84DUSB(timeout_ms=args.timeout, verbose=args.verbose) as calc:
            calc.set_mode_normal()

            if cmd == "info":
                info = calc.get_info()
                print("TI-84 Plus SE connected!")
                for k, v in info.items():
                    print(f"  {k}: {v}")
            elif cmd == "ls":
                items = calc.dirlist()
                print(f"{'NAME':<12} {'TYPE':<14} {'SIZE':>8}  {'LOC'}")
                print("-" * 46)
                for it in items:
                    loc_s = "Archive" if it["archived"] else "RAM"
                    print(f"{it['name']:<12} {it['type_name']:<14} {it['size']:>8}  {loc_s}")
                print(f"\nTotal: {len(items)} items")
            elif cmd == "send":
                override = True if args.archive else (False if args.ram else None)
                for f in args.files:
                    entries = parse_8x_file(f)
                    for e in entries:
                        tname = VAR_TYPE_NAMES.get(e.var_type, f"0x{e.var_type:02X}")
                        print(f"Sending {e.name} ({tname}, {len(e.data)} bytes)...", end=" ", flush=True)
                        calc.send_entry(e, archived_override=override)
                        print("OK")
            elif cmd == "run":
                action = EID_PRGM if args.prgm else (EID_APP if args.app else EID_ASM)
                print(f"Executing {args.name} (action={action})...", end=" ", flush=True)
                calc.execute(args.name, action=action)
                print("OK")
            elif cmd == "key":
                code = int(args.code, 0)
                calc.send_key(code)
                print(f"Sent key 0x{code:04X}")
            elif cmd == "delete":
                vtype = int(args.type, 0)
                calc.delete_var(args.name, var_type=vtype)
                print(f"Deleted {args.name} (type 0x{vtype:02X})")
            elif cmd == "screenshot":
                raw = calc.screenshot()
                if len(raw) == 96 * 64 // 8:
                    if args.out:
                        write_mono_png(args.out, 96, 64, raw)
                        print(f"Saved 96x64 screenshot to {args.out}")
                    if args.ascii or not args.out:
                        print(render_mono_ascii(96, 64, raw))
                else:
                    raise DUSBError(f"Unexpected screenshot size: {len(raw)} bytes")
            elif cmd == "dumprom":
                calc.dump_rom(args.dumper, args.out)
            elif cmd == "keepalive":
                n = 0
                print(f"Keepalive started (interval={args.interval}s). Press Ctrl+C to stop.")
                try:
                    while args.count == 0 or n < args.count:
                        n += 1
                        info = calc.get_info()
                        ts = time.strftime("%H:%M:%S")
                        print(
                            f"[{ts}] ping #{n}: battery_ok={info.get('battery_ok')} "
                            f"homescreen={info.get('on_homescreen')} free_ram={info.get('free_ram')}",
                            flush=True,
                        )
                        if args.count and n >= args.count:
                            break
                        time.sleep(args.interval)
                except KeyboardInterrupt:
                    print("\nKeepalive stopped.")
    except DUSBError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
