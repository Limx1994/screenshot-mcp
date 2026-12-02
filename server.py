"""Zero-dependency stdio JSON-RPC MCP server for screen capture."""

from __future__ import annotations

import base64
import json
import math
import os
import sys
import traceback
from typing import Any

sys.dont_write_bytecode = True

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import capture

PROTOCOL_VERSION = "2025-06-18"
SUPPORTED_VERSIONS = ("2025-06-18",)
SERVER_NAME = "catmcp-screen"
SERVER_VERSION = "1.0.0"
SAVE_DEFAULT = object()
SAVE_NONE = object()
_EOF = object()


class ToolError(Exception):
    """Raised for tool-level validation failures."""


def log(message: str) -> None:
    """Write diagnostics to stderr only."""
    print(message, file=sys.stderr, flush=True)


def read_message() -> tuple:
    """Read one message; return (payload, parse_error)."""
    for line in sys.stdin:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            return json.loads(stripped), None
        except json.JSONDecodeError as exc:
            return None, str(exc)
    return _EOF, None


def send_message(obj: dict) -> None:
    """Write one JSON-RPC message to stdout."""
    sys.stdout.write(
        json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n"
    )
    sys.stdout.flush()


def make_error(code: int, message: str, req_id: Any = None) -> dict:
    """Build a JSON-RPC error response."""
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": code, "message": message},
    }


def is_int(value: Any) -> bool:
    """Return True for int but not bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def build_capture_schema() -> dict:
    """Return inputSchema for capture_screen."""
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "x": {
                "type": "integer",
                "default": 0,
                "description": "区域左上角 X；可为负数；默认 0",
            },
            "y": {
                "type": "integer",
                "default": 0,
                "description": "区域左上角 Y；可为负数；默认 0",
            },
            "width": {
                "type": "integer",
                "minimum": 1,
                "description": "区域宽度；省略则取到虚拟桌面右边界",
            },
            "height": {
                "type": "integer",
                "minimum": 1,
                "description": "区域高度；省略则取到虚拟桌面下边界",
            },
            "output_size": {
                "type": "object",
                "additionalProperties": False,
                "required": ["width", "height"],
                "properties": {
                    "width": {"type": "integer", "minimum": 1},
                    "height": {"type": "integer", "minimum": 1},
                },
                "description": "目标像素尺寸；与 scale 互斥",
            },
            "scale": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": "缩放倍率；与 output_size 互斥",
            },
            "format": {
                "type": "string",
                "enum": ["png", "jpeg"],
                "default": "png",
            },
            "quality": {
                "type": "integer",
                "minimum": 1,
                "maximum": 100,
                "default": 85,
                "description": "仅 jpeg 生效",
            },
            "save_path": {
                "type": "string",
                "description": "省略=默认时间戳文件；null=不落盘",
            },
            "return_base64": {
                "type": "boolean",
                "default": False,
                "description": "是否返回 MCP image 内容；默认 false",
            },
            "overwrite": {
                "type": "boolean",
                "default": False,
                "description": "save_path 指向已存在文件时是否覆盖；默认 false",
            },
        },
    }


def handle_initialize(params: Any) -> dict:
    """Handle initialize request with version negotiation."""
    requested = None
    if isinstance(params, dict):
        requested = params.get("protocolVersion")
    if requested in SUPPORTED_VERSIONS:
        negotiated = requested
    else:
        negotiated = PROTOCOL_VERSION
    return {
        "protocolVersion": negotiated,
        "capabilities": {"tools": {}},
        "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
    }


def handle_tools_list() -> dict:
    """Handle tools/list request."""
    return {
        "tools": [
            {
                "name": "capture_screen",
                "description": "截取屏幕任意区域，可缩放为任意输出尺寸，支持保存文件与 base64 返回",
                "inputSchema": build_capture_schema(),
            },
            {
                "name": "get_screen_info",
                "description": "获取虚拟桌面边界、显示器列表与主屏分辨率",
                "inputSchema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {},
                },
            },
        ]
    }


def validate_args(args: Any) -> dict:
    """Validate and normalize capture_screen arguments."""
    if not isinstance(args, dict):
        raise ToolError("arguments 必须是对象")
    allowed = {
        "x",
        "y",
        "width",
        "height",
        "output_size",
        "scale",
        "format",
        "quality",
        "save_path",
        "return_base64",
        "overwrite",
    }
    unknown = sorted(set(args) - allowed)
    if unknown:
        raise ToolError(f"未知参数: {', '.join(unknown)}")

    x = args.get("x", 0)
    y = args.get("y", 0)
    if not is_int(x) or not is_int(y):
        raise ToolError("x/y 必须是整数")

    width = args.get("width")
    height = args.get("height")
    if width is not None and (not is_int(width) or width <= 0):
        raise ToolError("width 必须是正整数")
    if height is not None and (not is_int(height) or height <= 0):
        raise ToolError("height 必须是正整数")

    output_size = args.get("output_size")
    scale = args.get("scale")
    if output_size is not None and scale is not None:
        raise ToolError("output_size 与 scale 互斥")
    if output_size is not None:
        if not isinstance(output_size, dict):
            raise ToolError("output_size 必须是对象")
        if set(output_size) != {"width", "height"}:
            raise ToolError("output_size 必须且仅含 width/height")
        out_w = output_size["width"]
        out_h = output_size["height"]
        if not is_int(out_w) or not is_int(out_h) or out_w <= 0 or out_h <= 0:
            raise ToolError("output_size 的 width/height 必须是正整数")
        if out_w > capture.MAX_OUTPUT_DIM or out_h > capture.MAX_OUTPUT_DIM:
            raise ToolError(f"输出尺寸超过上限 {capture.MAX_OUTPUT_DIM}")
        output_size = {"width": out_w, "height": out_h}
    if scale is not None:
        if (
            not isinstance(scale, (int, float))
            or isinstance(scale, bool)
            or scale <= 0
            or not math.isfinite(scale)
        ):
            raise ToolError("scale 必须是有限且大于 0 的数字")

    fmt = args.get("format", "png")
    if fmt not in capture.SUPPORTED_FORMATS:
        raise ToolError("format 只支持 png/jpeg")
    quality = args.get("quality", 85)
    if not is_int(quality) or not 1 <= quality <= 100:
        raise ToolError("quality 必须是 1-100 的整数")
    return_base64 = args.get("return_base64", False)
    if not isinstance(return_base64, bool):
        raise ToolError("return_base64 必须是布尔值")
    overwrite = args.get("overwrite", False)
    if not isinstance(overwrite, bool):
        raise ToolError("overwrite 必须是布尔值")

    save_path = args.get("save_path", SAVE_DEFAULT)
    if save_path is None:
        save_path = SAVE_NONE
    elif save_path is not SAVE_DEFAULT:
        if not isinstance(save_path, str):
            raise ToolError("save_path 必须是字符串或 null")
        if not save_path.strip():
            raise ToolError("save_path 不能为空字符串")
        extension = os.path.splitext(save_path)[1].lower()
        expected = (".jpg", ".jpeg") if fmt == "jpeg" else (".png",)
        if extension and extension not in expected:
            raise ToolError(
                f"save_path 后缀 {extension} 与 format={fmt} 不符；"
                f"应为 {', '.join(expected)}"
            )

    if save_path is SAVE_NONE and not return_base64:
        raise ToolError("无任何输出: save_path=null 且 return_base64=false")

    return {
        "x": x,
        "y": y,
        "width": width,
        "height": height,
        "output_size": output_size,
        "scale": scale,
        "format": fmt,
        "quality": quality,
        "save_path": save_path,
        "return_base64": return_base64,
        "overwrite": overwrite,
    }


def handle_screen_info() -> dict:
    """Handle get_screen_info tool."""
    info = {
        "virtual_desktop": capture.get_virtual_desktop(),
        "monitors": capture.list_monitors(),
    }
    return {
        "content": [
            {"type": "text", "text": json.dumps(info, ensure_ascii=False)}
        ],
        "isError": False,
    }


def handle_capture(args: Any) -> dict:
    """Handle capture_screen tool."""
    opts = validate_args(args)
    vd = capture.get_virtual_desktop()
    bbox, region, clipped = capture.normalize_region(
        opts["x"], opts["y"], opts["width"], opts["height"], vd
    )
    image_bytes, meta = capture.capture(
        {"bbox": bbox, "region": region, "clipped": clipped},
        output_size=opts["output_size"],
        scale=opts["scale"],
        fmt=opts["format"],
        quality=opts["quality"],
    )

    content: list = []
    if opts["return_base64"]:
        mime = "image/png" if opts["format"] == "png" else "image/jpeg"
        content.append(
            {
                "type": "image",
                "data": base64.b64encode(image_bytes).decode("ascii"),
                "mimeType": mime,
            }
        )
    if opts["save_path"] is not SAVE_NONE:
        requested = (
            None if opts["save_path"] is SAVE_DEFAULT else opts["save_path"]
        )
        path = capture.resolve_save_path(
            requested, opts["format"], opts["overwrite"]
        )
        with open(path, "wb") as handle:
            handle.write(image_bytes)
        meta["saved_path"] = path
    content.append(
        {"type": "text", "text": json.dumps(meta, ensure_ascii=False)}
    )
    return {"content": content, "isError": False}


def handle_tools_call(params: Any) -> dict:
    """Handle tools/call request."""
    if not isinstance(params, dict):
        raise ToolError("params 必须是对象")
    name = params.get("name")
    args = params.get("arguments", {})
    try:
        if name == "get_screen_info":
            return handle_screen_info()
        if name == "capture_screen":
            return handle_capture(args)
        raise ToolError(f"未知工具: {name}")
    except ToolError as exc:
        return {
            "content": [{"type": "text", "text": str(exc)}],
            "isError": True,
        }
    except Exception as exc:
        log(traceback.format_exc())
        return {
            "content": [{"type": "text", "text": f"截图失败: {exc}"}],
            "isError": True,
        }


def run() -> None:
    """Run the stdio JSON-RPC loop."""
    try:
        capture.check_pillow_gate()
    except Exception as exc:
        log(f"[catmcp] 环境门禁失败: {exc}")
        sys.exit(2)
    log("[catmcp] ready")

    while True:
        message, parse_error = read_message()
        if message is _EOF:
            break
        if parse_error is not None:
            send_message(make_error(-32700, f"JSON 解析失败: {parse_error}"))
            continue
        if not isinstance(message, dict):
            send_message(make_error(-32600, "请求必须是 JSON 对象"))
            continue
        if message.get("jsonrpc") != "2.0":
            req_id = message.get("id")
            if req_id is not None:
                send_message(make_error(-32600, "jsonrpc 必须为 2.0", req_id))
            continue

        method = message.get("method")
        req_id = message.get("id")
        params = message.get("params") or {}
        if method is None:
            continue
        if method == "notifications/initialized":
            continue

        try:
            if method == "initialize":
                result = handle_initialize(params)
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = handle_tools_list()
            elif method == "tools/call":
                result = handle_tools_call(params)
            else:
                if req_id is not None:
                    send_message(make_error(-32601, f"未知方法: {method}", req_id))
                continue
        except Exception as exc:
            log(traceback.format_exc())
            if req_id is not None:
                send_message(make_error(-32603, f"内部错误: {exc}", req_id))
            continue

        if req_id is not None:
            send_message({"jsonrpc": "2.0", "id": req_id, "result": result})


if __name__ == "__main__":
    run()
