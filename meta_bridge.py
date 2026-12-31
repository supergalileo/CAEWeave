# -*- coding: utf-8 -*-
"""Transport layer between the CAEWeave META MCP server and a live META GUI.

META's official remote control streams session commands over a localhost TCP
socket (see ``MetaProcessModule.py`` in the ANSA install).  ``script execute``
runs a python file inside META's embedded interpreter and only acknowledges
after the script returns; the acknowledgement carries no payload.  Results
therefore travel through files: each request gets its own directory with
``request.json`` and META's worker writes ``response.json`` atomically
(``.tmp`` + ``os.replace``).  The ack is only a transport signal - the file is
the evidence.

This module contains:
* :class:`MetaRemote` - socket protocol client (read-a-full-byte-loop fixed).
* :class:`MetaBridge` - request/response file exchange against a runtime dir.
* PNG validation + window capture helpers used by ``meta_capture``.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import shutil
import socket
import struct
import threading
import time
import uuid
import zlib
from pathlib import Path

WORKER_SOURCE_NAME = "meta_worker.py"


class BridgeError(RuntimeError):
    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def as_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "details": self.details}


# ------------------------------------------------------------------ socket ---
class MetaRemote:
    """Minimal META remote-control client (official line protocol)."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0):
        self.host = host
        self.port = int(port)
        self.sock: socket.socket | None = None
        self.lock = threading.Lock()

    def connect(self, timeout: float = 5.0) -> None:
        self.close()
        sock = socket.create_connection((self.host, self.port), timeout=timeout)
        sock.settimeout(timeout)
        self.sock = sock

    def close(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def send_command(self, command: str, timeout: float = 30.0) -> bytes:
        """Send one session command (UTF-8, newline terminated) and read the ack.

        The official helper does ``recv(1)`` then ``recv(len)`` which breaks
        when a payload arrives in pieces; this implementation reads exactly the
        announced number of bytes in a loop.
        """
        if self.sock is None:
            raise BridgeError("SESSION_LOST", "not connected to META")
        data = (command + "\n").encode("utf-8")
        with self.lock:
            try:
                self.sock.settimeout(timeout)
                self.sock.sendall(data)
                head = self._recv_exact(1)
                if not head:
                    return b""
                n = head[0]
                if n == 0:
                    return b""
                return self._recv_exact(n)
            except socket.timeout as exc:
                raise BridgeError("OUTCOME_UNKNOWN",
                                  "META did not acknowledge within %.1fs" % timeout) from exc
            except OSError as exc:
                raise BridgeError("SESSION_LOST", "socket error talking to META: %s" % exc) from exc

    def _recv_exact(self, n: int) -> bytes:
        chunks = bytearray()
        while len(chunks) < n:
            piece = self.sock.recv(n - len(chunks))
            if not piece:
                raise BridgeError("SESSION_LOST", "META closed the remote-control connection")
            chunks.extend(piece)
        return bytes(chunks)


# ------------------------------------------------------------------ bridge ---
class MetaBridge:
    """Request/response exchange with the worker running inside META."""

    def __init__(self, runtime_dir: str | os.PathLike, remote: MetaRemote,
                 source_worker: str | os.PathLike | None = None):
        self.runtime_dir = Path(runtime_dir)
        self.remote = remote
        self.source_worker = Path(source_worker) if source_worker else Path(__file__).resolve().parent / WORKER_SOURCE_NAME
        self.worker_path = self.runtime_dir / WORKER_SOURCE_NAME
        self.requests_dir = self.runtime_dir / "requests"
        self.jobs_dir = self.runtime_dir / "jobs"
        self.pointer_file = self.runtime_dir / "worker_current.json"
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.requests_dir.mkdir(parents=True, exist_ok=True)
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self._install_worker()

    def _install_worker(self) -> None:
        if self.source_worker.exists():
            if (not self.worker_path.exists()
                    or self.worker_path.stat().st_size != self.source_worker.stat().st_size
                    or self.worker_path.read_bytes() != self.source_worker.read_bytes()):
                shutil.copyfile(self.source_worker, self.worker_path)
        elif not self.worker_path.exists():
            raise BridgeError("WORKER_MISSING", "meta_worker.py not found: %s" % self.source_worker)
        # fresh worker state per bridge session
        state = self.runtime_dir / "worker_state.json"
        if not state.exists():
            state.write_text("{}", encoding="utf-8")

    def execute_command(self, command: str, timeout: float = 30.0) -> bytes:
        return self.remote.send_command(command, timeout=timeout)

    def request(self, action: str, params: dict | None = None, *,
                timeout: float = 30.0) -> dict:
        """Run one worker action synchronously; returns the worker response dict."""
        request_id = "req_" + uuid.uuid4().hex[:16]
        req_dir = self.requests_dir / request_id
        req_dir.mkdir(parents=True, exist_ok=True)
        payload = {"request_id": request_id, "action": action,
                   "params": params or {}, "sent_at": time.time(),
                   "worker_path": str(self.worker_path)}
        self._atomic_json(req_dir / "request.json", payload)
        pointer = {"request_id": request_id, "request_dir": str(req_dir).replace("\\", "/")}
        self._atomic_json(self.pointer_file, pointer)
        cmd = 'script execute "%s::run()"' % str(self.worker_path).replace("\\", "/")
        t0 = time.time()
        ack_error: BridgeError | None = None
        try:
            self.remote.send_command(cmd, timeout=timeout)
        except BridgeError as exc:
            ack_error = exc
        resp_file = req_dir / "response.json"
        # wait briefly even after an ack timeout: the script may still finish
        deadline = time.time() + (timeout if ack_error is None else min(5.0, timeout))
        resp = None
        while True:
            if resp_file.exists():
                try:
                    resp = json.loads(resp_file.read_text(encoding="utf-8"))
                    break
                except ValueError:
                    pass
            if ack_error is not None and time.time() > deadline:
                break
            if time.time() > deadline and ack_error is None:
                break
            time.sleep(0.03)
        if resp is None:
            if ack_error is not None:
                raise ack_error
            raise BridgeError("OUTCOME_UNKNOWN",
                              "META acknowledged but wrote no response for %s (%s)"
                              % (action, request_id),
                              {"request_id": request_id,
                               "request_dir": str(req_dir)})
        if resp.get("request_id") != request_id:
            raise BridgeError("STATE_CHANGED", "stale response rejected (id mismatch)",
                              {"expected": request_id, "got": resp.get("request_id")})
        resp["_dir"] = str(req_dir)
        resp["_roundtrip_s"] = round(time.time() - t0, 3)
        return resp

    @staticmethod
    def _atomic_json(path: Path, obj: dict) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)

    def shutdown_meta(self, timeout: float = 8.0) -> bool:
        """Ask META to quit via the official command (no force kill here)."""
        try:
            self.remote.send_command("options quit", timeout=timeout)
            return True
        except BridgeError:
            return False


# ------------------------------------------------------------- PNG helpers ---
def validate_png(path: str | os.PathLike, *, min_width: int = 64,
                 min_height: int = 64) -> dict:
    """Decode-check a PNG written by this capture.

    Returns width/height/bytes/sha256 plus a 0..1 luminance standard deviation
    and ``blank`` flag.  Raises BridgeError(CAPTURE_FAILED) when the file is
    missing, truncated, not a valid PNG, or uniform-colour (black screen).
    """
    p = Path(path)
    if not p.is_file():
        raise BridgeError("CAPTURE_FAILED", "capture file was not created")
    data = p.read_bytes()
    if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise BridgeError("CAPTURE_FAILED", "capture file is not a PNG (bad signature)",
                          {"bytes": len(data)})
    pos = 8
    width = height = bitdepth = colortype = None
    idat = bytearray()
    seen_iend = False
    while pos + 8 <= len(data):
        length, ctype = struct.unpack(">I4s", data[pos:pos + 8])
        pos += 8
        if pos + length + 4 > len(data):
            raise BridgeError("CAPTURE_FAILED", "PNG chunk truncated (%s)" % ctype.decode("latin1", "replace"))
        chunk = data[pos:pos + length]
        crc = data[pos + length:pos + length + 4]
        pos += length + 4
        calc = struct.pack(">I", zlib.crc32(ctype + chunk) & 0xFFFFFFFF)
        if crc != calc:
            raise BridgeError("CAPTURE_FAILED", "PNG chunk CRC mismatch (%s)" % ctype.decode("latin1", "replace"))
        if ctype == b"IHDR":
            width, height, bitdepth, colortype = struct.unpack(">IIBB", chunk[:10])
        elif ctype == b"IDAT":
            idat.extend(chunk)
        elif ctype == b"IEND":
            seen_iend = True
            break
    if not seen_iend or width is None:
        raise BridgeError("CAPTURE_FAILED", "PNG has no IHDR/IEND")
    if width < min_width or height < min_height:
        raise BridgeError("CAPTURE_FAILED", "PNG too small (%dx%d)" % (width, height),
                          {"width": width, "height": height})
    if not idat:
        raise BridgeError("CAPTURE_FAILED", "PNG has no pixel data")
    try:
        raw = zlib.decompress(bytes(idat))
    except zlib.error as exc:
        raise BridgeError("CAPTURE_FAILED", "PNG pixel stream cannot be decompressed: %s" % exc) from exc

    stats = _luma_stats(raw, width, height, bitdepth, colortype)
    if stats["blank"]:
        raise BridgeError("CAPTURE_FAILED",
                          "PNG decodes but is a uniform/blank image (possible black screen)",
                          {"width": width, "height": height, "std": stats["std"]})
    return {
        "width": width, "height": height, "bit_depth": bitdepth,
        "color_type": colortype, "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "luma_std": round(stats["std"], 3), "blank": False,
    }


def _luma_stats(raw: bytes, width: int, height: int, bitdepth: int, colortype: int) -> dict:
    """Cheap uniformity check without external dependencies."""
    if bitdepth != 8 or colortype not in (0, 2, 4, 6):
        return {"std": 1.0, "blank": False}
    bpp = {0: 1, 2: 3, 4: 2, 6: 4}[colortype]
    stride = width * bpp
    if not raw or len(raw) < height * (stride + 1):
        return {"std": 1.0, "blank": False}
    # sample a sparse grid of pixels across unfiltered rows (approximate, robust
    # enough to tell a rendered viewport from a black/uniform window)
    vals = []
    step_rows = max(1, height // 64)
    step_cols = max(1, width // 64)
    for y in range(0, height, step_rows):
        row = raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)]
        for x in range(0, width, step_cols):
            off = x * bpp
            if off + bpp <= len(row):
                if colortype in (2, 6):
                    r, g, b = row[off], row[off + 1], row[off + 2]
                    luma = 0.299 * r + 0.587 * g + 0.114 * b
                elif colortype == 0:
                    luma = row[off]
                else:
                    luma = row[off]
                vals.append(luma)
    if len(vals) < 4:
        return {"std": 1.0, "blank": False}
    mean = sum(vals) / len(vals)
    var = sum((v - mean) ** 2 for v in vals) / len(vals)
    std = var ** 0.5
    return {"std": std, "blank": std < 1.0, "mean": mean, "samples": len(vals)}


def decode_png_with_pillow(path: str | os.PathLike) -> dict | None:
    """Optional Pillow decode (if installed) - strengthens the fallback check."""
    try:
        from PIL import Image, ImageStat  # type: ignore
    except Exception:
        return None
    with Image.open(path) as im:
        im.load()
        rgb = im.convert("RGB")
        stat = ImageStat.Stat(rgb)
        var = sum(s * s for s in stat.stddev) / 3.0
        return {"width": rgb.width, "height": rgb.height,
                "channel_std": [round(x, 3) for x in stat.stddev],
                "std": round(var ** 0.5, 3), "blank": (var ** 0.5) < 1.0}


# ----------------------------------------------------------- window capture ---
def find_windows(pid: int | None = None, title_hint: str = "META") -> list[dict]:
    """Enumerate top-level windows belonging to pid (or matching title)."""
    if os.name != "nt":
        return []
    user32 = ctypes.windll.user32
    result: list[dict] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _cb(hwnd, _lparam):
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value
        if title_hint and title_hint.lower() not in title.lower():
            return True
        wpid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if pid is not None and int(wpid.value) != int(pid):
            return True
        result.append({"hwnd": int(hwnd), "title": title, "pid": int(wpid.value),
                       "visible": bool(user32.IsWindowVisible(hwnd)),
                       "zoomed": bool(user32.IsZoomed(hwnd))})
        return True

    user32.EnumWindows(_cb, 0)
    return result


def capture_window_png(hwnd: int, path: str | os.PathLike) -> dict:
    """Fallback capture of one bound META window (never the desktop)."""
    if os.name != "nt":
        raise BridgeError("CAPTURE_FAILED", "window capture requires Windows")
    from ctypes import wintypes as wt
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    rect = wt.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise BridgeError("CAPTURE_FAILED", "invalid window handle %r" % hwnd)
    w = rect.right - rect.left
    h = rect.bottom - rect.top
    if w <= 0 or h <= 0:
        raise BridgeError("CAPTURE_FAILED", "window has zero size")
    hdc = user32.GetWindowDC(hwnd)
    mdc = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    old = gdi32.SelectObject(mdc, bmp)
    ok = user32.PrintWindow(hwnd, mdc, 2)  # PW_RENDERFULLCONTENT
    if not ok:
        user32.PrintWindow(hwnd, mdc, 0)

    class BMI(ctypes.Structure):
        _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                    ("biPlanes", wt.WORD), ("biBitCount", wt.WORD),
                    ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                    ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                    ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]

    bi = BMI()
    bi.biSize = ctypes.sizeof(BMI)
    bi.biWidth = w
    bi.biHeight = -h
    bi.biPlanes = 1
    bi.biBitCount = 32
    bi.biCompression = 0
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    gdi32.SelectObject(mdc, old)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mdc)
    user32.ReleaseDC(hwnd, hdc)
    raw = buf.raw
    # write PNG manually (BGRA -> RGB) to avoid a Pillow dependency
    rows = []
    stride = w * 4
    for y in range(h):
        line = bytearray([0])
        off = y * stride
        chunk = raw[off:off + stride]
        for x in range(0, stride, 4):
            line.extend((chunk[x + 2], chunk[x + 1], chunk[x]))
        rows.append(bytes(line))
    _write_png_rgb(path, w, h, b"".join(rows))
    return {"width": w, "height": h, "bytes": os.path.getsize(path)}


def _write_png_rgb(path: str | os.PathLike, w: int, h: int, raw_rows: bytes) -> None:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    body = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw_rows, 6)) + chunk(b"IEND", b""))
    Path(path).write_bytes(body)
