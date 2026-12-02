"""Pillow screenshot backend for catmcp (Windows)."""

from __future__ import annotations

import ctypes
import io
import math
import os
import sys
from typing import Any

from PIL import Image, ImageGrab

DEFAULT_OUTPUT_NAME = "screen"
MAX_OUTPUT_DIM = 8192
SUPPORTED_FORMATS = ("png", "jpeg")


class CaptureError(Exception):
    """Raised when a screenshot cannot be produced."""


def check_pillow_gate() -> bool:
    """Verify that Pillow can capture the desktop."""
    try:
        from PIL import ImageGrab as grab_module

        probe = grab_module.grab(all_screens=True)
        probe.close()
    except Exception as exc:
        raise CaptureError(f"Pillow 门禁失败: {exc}") from exc
    return True


def get_virtual_desktop() -> dict:
    """Return virtual desktop bounds; origin may be negative."""
    x = y = width = height = 0
    try:
        user32 = ctypes.windll.user32
        x = user32.GetSystemMetrics(76)
        y = user32.GetSystemMetrics(77)
        width = user32.GetSystemMetrics(78)
        height = user32.GetSystemMetrics(79)
    except Exception:
        pass
    if width <= 0 or height <= 0:
        shot = ImageGrab.grab(all_screens=True)
        width, height = shot.size
        shot.close()
        x = y = 0
    return {"x": x, "y": y, "width": width, "height": height}


class _Rect(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


_MONITOR_CALLBACK = ctypes.WINFUNCTYPE(
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.POINTER(_Rect),
    ctypes.c_long,
)


def list_monitors() -> list:
    """Enumerate monitors with virtual-desktop coordinates."""
    monitors: list = []

    def _on_monitor(hmonitor, hdc, lprc, data):
        rect = lprc.contents
        monitors.append(
            {
                "handle": int(hmonitor) if hmonitor else 0,
                "x": rect.left,
                "y": rect.top,
                "width": rect.right - rect.left,
                "height": rect.bottom - rect.top,
            }
        )
        return 1

    callback = _MONITOR_CALLBACK(_on_monitor)
    try:
        ctypes.windll.user32.EnumDisplayMonitors(None, None, callback, 0)
    except Exception as exc:
        raise CaptureError(f"枚举显示器失败: {exc}") from exc
    return monitors


def normalize_region(
    x: int, y: int, width: int | None, height: int | None, vd: dict
) -> tuple:
    """Clip requested region to the virtual desktop."""
    vx = vd["x"]
    vy = vd["y"]
    vr = vx + vd["width"]
    vb = vy + vd["height"]
    if width is None:
        width = vr - x
    if height is None:
        height = vb - y
    if width is None or width <= 0 or height is None or height <= 0:
        raise CaptureError("width/height 必须为正整数")

    left = max(x, vx)
    top = max(y, vy)
    right = min(x + width, vr)
    bottom = min(y + height, vb)
    if right <= left or bottom <= top:
        raise CaptureError("区域完全在虚拟桌面之外")

    bbox = (left, top, right, bottom)
    region = {
        "x": left,
        "y": top,
        "width": right - left,
        "height": bottom - top,
    }
    clipped = bbox != (x, y, x + width, y + height)
    return bbox, region, clipped


def encode_image(img: Image.Image, fmt: str, quality: int) -> bytes:
    """Encode image to PNG or JPEG bytes."""
    if fmt not in SUPPORTED_FORMATS:
        raise CaptureError(f"不支持的格式: {fmt}")
    buffer = io.BytesIO()
    if fmt == "jpeg":
        rgb = img.convert("RGB")
        try:
            rgb.save(buffer, format="JPEG", quality=quality)
        finally:
            rgb.close()
    else:
        img.save(buffer, format="PNG")
    return buffer.getvalue()


def capture(
    region: dict,
    output_size: dict | None = None,
    scale: float | None = None,
    fmt: str = "png",
    quality: int = 85,
) -> tuple:
    """Capture a region, optionally resize, return (image_bytes, meta)."""
    raw = ImageGrab.grab(bbox=region["bbox"], all_screens=True)
    resized = None
    try:
        source_size = {"width": raw.width, "height": raw.height}
        if output_size is not None:
            target = (output_size["width"], output_size["height"])
        elif scale is not None:
            scaled_w = raw.width * scale
            scaled_h = raw.height * scale
            if not math.isfinite(scaled_w) or not math.isfinite(scaled_h):
                raise CaptureError(f"scale={scale} 导致输出尺寸溢出")
            target = (max(1, round(scaled_w)), max(1, round(scaled_h)))
        else:
            target = raw.size

        if target[0] > MAX_OUTPUT_DIM or target[1] > MAX_OUTPUT_DIM:
            raise CaptureError(
                f"输出尺寸超过上限 {MAX_OUTPUT_DIM}: {target[0]}x{target[1]}"
            )

        image = raw
        if target != raw.size:
            resized = raw.resize(target, Image.Resampling.LANCZOS)
            image = resized
        data = encode_image(image, fmt, quality)
        meta = {
            "format": fmt,
            "source_size": source_size,
            "output_size": {"width": target[0], "height": target[1]},
            "region": region["region"],
            "clipped": region["clipped"],
        }
        return data, meta
    finally:
        if resized is not None:
            resized.close()
        raw.close()


def default_output_dir() -> str:
    """Return captures dir beside the running script or executable."""
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "captures")


def resolve_save_path(
    save_path: str | None, fmt: str, overwrite: bool = False
) -> str:
    """Resolve output path; default is a fixed, reused file."""
    if save_path is None:
        output_dir = default_output_dir()
        os.makedirs(output_dir, exist_ok=True)
        return os.path.join(output_dir, f"{DEFAULT_OUTPUT_NAME}.{fmt}")
    path = os.path.abspath(os.path.expanduser(save_path))
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    if os.path.exists(path) and not overwrite:
        raise CaptureError(f"目标文件已存在，如需覆盖请设置 overwrite=true: {path}")
    return path
