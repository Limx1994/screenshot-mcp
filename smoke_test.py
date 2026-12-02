"""End-to-end smoke test for the catmcp screen capture MCP server."""

from __future__ import annotations

import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(HERE, "server.py")
PY = sys.executable
RESULTS: list = []


class Client:
    """Minimal line-delimited JSON-RPC stdio client."""

    def __init__(self) -> None:
        self.proc = subprocess.Popen(
            [PY, SERVER],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self.next_id = 1

    def send(
        self, method: str, params: dict | None = None, notify: bool = False
    ) -> dict | None:
        request: dict = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            request["params"] = params
        if not notify:
            request["id"] = self.next_id
            self.next_id += 1
        self.proc.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        if notify:
            return None
        line = self.proc.stdout.readline()
        if not line:
            stderr = self.proc.stderr.read()
            raise RuntimeError(f"server 提前退出: {stderr}")
        return json.loads(line)

    def call_tool(self, name: str, arguments: dict) -> dict:
        response = self.send(
            "tools/call", {"name": name, "arguments": arguments}
        )
        return response["result"]

    def send_raw(self, text: str) -> dict:
        self.proc.stdin.write(text + "\n")
        self.proc.stdin.flush()
        return json.loads(self.proc.stdout.readline())

    def close(self) -> None:
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()
            self.proc.wait(timeout=5)


def check(name: str, condition: bool) -> None:
    RESULTS.append((name, bool(condition)))


def meta_of(result: dict) -> dict:
    for item in result["content"]:
        if item.get("type") == "text":
            return json.loads(item["text"])
    return {}


def main() -> None:
    client = Client()
    try:
        init = client.send(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "smoke", "version": "1"},
            },
        )
        check(
            "initialize",
            init["result"]["protocolVersion"] == "2025-06-18",
        )
        client.send("notifications/initialized", notify=True)

        check("ping", client.send("ping")["result"] == {})

        tools = client.send("tools/list")
        names = {item["name"] for item in tools["result"]["tools"]}
        check(
            "tools/list",
            {"capture_screen", "get_screen_info"}.issubset(names),
        )

        info = client.call_tool("get_screen_info", {})
        check(
            "get_screen_info",
            not info["isError"] and "virtual_desktop" in meta_of(info),
        )

        base = {
            "width": 120,
            "height": 90,
            "save_path": None,
            "return_base64": True,
        }

        result = client.call_tool("capture_screen", base)
        has_image = any(
            item.get("type") == "image" for item in result["content"]
        )
        check("capture base64", not result["isError"] and has_image)
        check(
            "source size",
            meta_of(result)["output_size"]
            == {"width": 120, "height": 90},
        )

        result = client.call_tool(
            "capture_screen",
            {
                **base,
                "format": "jpeg",
                "quality": 70,
                "output_size": {"width": 60, "height": 45},
            },
        )
        has_jpeg = any(
            item.get("mimeType") == "image/jpeg"
            for item in result["content"]
        )
        check("jpeg + output_size", not result["isError"] and has_jpeg)
        check(
            "output size",
            meta_of(result)["output_size"]
            == {"width": 60, "height": 45},
        )

        result = client.call_tool(
            "capture_screen", {**base, "scale": 0.5}
        )
        meta = meta_of(result)
        expected = {
            "width": max(1, round(meta["source_size"]["width"] * 0.5)),
            "height": max(1, round(meta["source_size"]["height"] * 0.5)),
        }
        check("scale", meta["output_size"] == expected)

        result = client.call_tool(
            "capture_screen",
            {
                "x": 999999,
                "y": 999999,
                "width": 10,
                "height": 10,
                "save_path": None,
                "return_base64": True,
            },
        )
        check("out of bounds", result["isError"])

        result = client.call_tool(
            "capture_screen",
            {"width": 0, "save_path": None, "return_base64": True},
        )
        check("invalid size", result["isError"])

        result = client.call_tool(
            "capture_screen",
            {
                "output_size": {"width": 10, "height": 10},
                "scale": 0.5,
                "save_path": None,
                "return_base64": True,
            },
        )
        check("exclusive params", result["isError"])

        result = client.call_tool(
            "capture_screen",
            {
                "x": -50,
                "y": -50,
                "width": 100,
                "height": 100,
                "save_path": None,
                "return_base64": True,
            },
        )
        check(
            "negative coord",
            not result["isError"] and meta_of(result)["clipped"] is True,
        )

        result = client.call_tool(
            "capture_screen", {"width": 64, "height": 64}
        )
        saved = meta_of(result).get("saved_path", "")
        expected_path = os.path.join(
            os.path.dirname(SERVER), "captures", "screen.png"
        )
        check(
            "default save",
            not result["isError"]
            and os.path.normcase(saved) == os.path.normcase(expected_path)
            and os.path.isfile(saved),
        )

        first_path = meta_of(
            client.call_tool("capture_screen", {"width": 8, "height": 8})
        ).get("saved_path", "")
        second_path = meta_of(
            client.call_tool("capture_screen", {"width": 8, "height": 8})
        ).get("saved_path", "")
        check(
            "fixed output reused",
            os.path.normcase(first_path) == os.path.normcase(second_path),
        )

        result = client.call_tool(
            "capture_screen",
            {
                "width": 64,
                "height": 64,
                "save_path": None,
                "return_base64": False,
            },
        )
        check("no output rejected", result["isError"])

        response = client.send("unknown/method")
        check(
            "unknown method",
            "error" in response and response["error"]["code"] == -32601,
        )

        response = client.send(
            "initialize", {"protocolVersion": "1999-01-01"}
        )
        check(
            "version negotiation",
            response["result"]["protocolVersion"] == "2025-06-18",
        )

        response = client.send_raw("{bad json")
        check(
            "parse error",
            "error" in response and response["error"]["code"] == -32700,
        )

        result = client.call_tool(
            "capture_screen",
            {
                **base,
                "format": "jpeg",
                "save_path": "D:/catmcp/captures/smoke_mismatch.png",
            },
        )
        check("suffix mismatch", result["isError"])

        result = client.call_tool(
            "capture_screen",
            {
                **base,
                "scale": 1e308,
            },
        )
        check("scale overflow", result["isError"])

        test_path = "D:/catmcp/captures/smoke_overwrite.png"
        first = client.call_tool(
            "capture_screen",
            {"width": 32, "height": 32, "save_path": test_path},
        )
        second = client.call_tool(
            "capture_screen",
            {"width": 32, "height": 32, "save_path": test_path},
        )
        forced = client.call_tool(
            "capture_screen",
            {
                "width": 32,
                "height": 32,
                "save_path": test_path,
                "overwrite": True,
            },
        )
        check(
            "overwrite guard",
            not first["isError"] and second["isError"] and not forced["isError"],
        )
        if os.path.isfile(test_path):
            os.remove(test_path)
    finally:
        client.close()

    failed = [name for name, ok in RESULTS if not ok]
    for name, ok in RESULTS:
        print(f"{'PASS' if ok else 'FAIL'} {name}")
    print(f"{len(RESULTS) - len(failed)}/{len(RESULTS)} passed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
