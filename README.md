# catmcp-screen

Windows 屏幕截图 MCP server。零新增依赖（仅用已安装的 Pillow + Python 标准库），`stdio` JSON-RPC 协议，支持任意区域与任意输出尺寸。

> 本目录未注册到 `C:\Users\90776\.workbuddy-ai\mcp.json`。需要接入时按下方示例手动添加。

## 文件

| 文件 | 职责 |
|---|---|
| `capture.py` | 截图后端：虚拟桌面边界、显示器枚举、区域裁剪、缩放、编码、落盘。唯一 import PIL 的模块 |
| `server.py` | MCP 协议层：`stdio` JSON-RPC 2.0、工具注册、参数校验。不 import PIL |
| `smoke_test.py` | 端到端自检（22 项） |
| `captures/` | 默认截图输出目录（运行时自动创建） |

## 环境

- Python 3.14.6：`C:\Users\90776\AppData\Local\Programs\Python\Python314\python.exe`
- Pillow（已安装）
- Windows 10

### 发布版（独立 exe，无需 Python）

```bash
D:/catmcp/reles/catmcp-screen.exe
```

`reles/` 内容：`catmcp-screen.exe` + `_internal/`（依赖）+ `captures/`（固定输出）。采用 onedir 模式：启动时**不解压到系统临时目录**，异常退出也不会残留 `_MEIxxxxx` 目录。stdout/stderr 固定 UTF-8。

### 源码版

```bash
"C:/Users/90776/AppData/Local/Programs/Python/Python314/python.exe" D:/catmcp/server.py
```

两种方式启动时都会做 Pillow 门禁检查；失败则向 stderr 输出 `环境门禁失败` 并以退出码 2 停止，不静默降级到 ffmpeg。源码版通过 `sys.dont_write_bytecode` 禁止生成 `__pycache__`。

## 工具

### `get_screen_info`

无参数。返回 `virtual_desktop`（含负原点）与 `monitors` 列表（含每屏 `handle`、`x`、`y`、`width`、`height`）。

### `capture_screen`

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `x` | integer | `0` | 区域左上角 X，可为负数 |
| `y` | integer | `0` | 区域左上角 Y，可为负数 |
| `width` | integer | 到桌面右边界 | 区域宽度，必须 > 0 |
| `height` | integer | 到桌面下边界 | 区域高度，必须 > 0 |
| `output_size` | object | — | 目标像素尺寸 `{width, height}`；与 `scale` 互斥 |
| `scale` | number | — | 缩放倍率，必须 > 0；与 `output_size` 互斥 |
| `format` | string | `"png"` | `png` 或 `jpeg` |
| `quality` | integer | `85` | 仅 `jpeg` 生效，1–100 |
| `save_path` | string | 固定文件 | 省略=覆盖 exe/脚本旁的 `captures\screen.<fmt>`；`null`=不落盘 |
| `return_base64` | boolean | `false` | 是否返回 MCP `image` 内容 |
| `overwrite` | boolean | `false` | `save_path` 指向已存在文件时是否允许覆盖 |

规则：

- 使用虚拟桌面坐标：主屏左上为 `(0,0)`，左/上方显示器为负坐标；负值直接传入，不钳到 0。
- 区域与虚拟桌面求交裁剪；完全在界外返回 `isError: true`。
- `output_size` 与 `scale` 同时给出 → 参数错误。
- `scale` 必须有限且大于 0；`output_size` 与 `scale` 结果各维度上限 8192。
- `save_path: null` 且 `return_base64: false` → 错误「无任何输出」。
- `save_path` 显式给出时后缀须匹配 `format`：`png`→`.png`，`jpeg`→`.jpg`/`.jpeg`。
- 目标文件已存在且 `overwrite=false` → 拒绝写入并报错；省略 `save_path` 时始终覆盖固定文件 `captures\screen.<fmt>`，不产生时间戳新文件、不生成 `__pycache__`。

调用示例（写入 server 的 stdin，每行一条 JSON）：

```json
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"demo","version":"1"}}}
{"jsonrpc":"2.0","method":"notifications/initialized"}
{"jsonrpc":"2.0","id":2,"method":"tools/list"}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"capture_screen","arguments":{"x":0,"y":0,"width":800,"height":600,"output_size":{"width":400,"height":300},"save_path":null,"return_base64":true}}}
```

成功返回：

```json
{"jsonrpc":"2.0","id":3,"result":{"content":[{"type":"image","data":"...","mimeType":"image/png"},{"type":"text","text":"{\"format\":\"png\",...}"}],"isError":false}}
```

JSON-RPC 错误码实际发出四种：`-32700` 解析失败 / `-32600` 请求非法或 `jsonrpc` 非 2.0 / `-32601` 方法不存在 / `-32603` 内部错误。**`-32602` 不会发出**：所有参数错误按 MCP 约定以工具结果 `isError: true` + text content 返回。

`initialize` 做版本协商：仅当客户端请求版本在支持列表（`2025-06-18`）时回显，否则回退到服务端默认版本。不支持 JSON-RPC batch（数组请求返回 `-32600`），按行单条处理。

## 手动注册示例（仅示例，未执行）

在 `C:\Users\90776\.workbuddy-ai\mcp.json` 的 `mcpServers` 中加入：

```json
"catmcp-screen": {
  "command": "C:/Users/90776/AppData/Local/Programs/Python/Python314/python.exe",
  "args": ["D:/catmcp/server.py"]
}
```

## 备选后端

若 Pillow 门禁失败，可改用 ffmpeg gdigrab（已安装 8.1.1，不新增依赖）。替换点为 `capture.py` 中的 `capture()`：

```bash
ffmpeg -f gdigrab -i desktop -vf "crop=W:H:X:Y,scale=OW:OH" -frames:v 1 -f image2pipe -vcodec png -
```

注意：ffmpeg 的 crop 坐标相对虚拟桌面原点，DPI 缩放可能导致偏移；需自行处理坐标换算与子进程 stderr 隔离。本实现默认不启用该路径。

## 已知限制

- Windows 下 `ImageGrab.grab` 默认不包含鼠标光标。
- 多屏 DPI 缩放不一致时，传入的物理像素坐标可能与逻辑坐标有偏差。
- base64 大图可能撑爆客户端消息上限；默认策略是落盘并返回路径，按需开启 `return_base64`。
- `save_path` 为显式路径时不会自动建后缀，也不会在 `overwrite=false` 时覆盖已有文件。
- 默认输出目录随运行形态定位：exe 版为 `reles\captures\`，源码版为 `D:\catmcp\captures\`。均为固定文件覆盖，每次运行不新增文件。

## 自检

```bash
"C:/Users/90776/AppData/Local/Programs/Python/Python314/python.exe" D:/catmcp/smoke_test.py
```

预期输出 `22/22 passed`（自检针对源码版运行）。
