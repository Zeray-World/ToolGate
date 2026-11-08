# -*- coding: utf-8 -*-
"""
agent_doc.py —— 生成给 AI Agent 的调用说明

设计原则（很重要）：
    1. 只写"怎么查"，不写"查到了什么"。工具清单、参数、状态码这些
       全部让 agent 自己从 /api/tools 和返回体里读，不在这里硬编码。
    2. 越短越好。agent 的上下文很贵，一段能一次读完的说明比十页手册管用。
    3. 行为准则放最前面：没给信息就问，不要猜、不要试。
    4. 工具自己的特殊规则写在工具的「说明」字段里，教程只负责告诉 agent
       去看那个字段，不替它复述。
"""

from __future__ import annotations


def build_guide(base_url: str, api_key: str, include_key: bool = True) -> str:
    """生成给 agent 的说明。base_url / api_key 是运行时值，不是写死的。"""
    key_line = (f"`{api_key}`" if (include_key and api_key)
                else "（未包含，请向用户索要）")
    key_sample = api_key if (include_key and api_key) else "<向用户索要的 KEY>"

    return f"""\
# 接口使用说明（给 AI Agent）

## 连接信息

- 服务地址：`{base_url}`
- API Key：{key_line}
- 鉴权：请求头 `X-API-Key: {key_sample}`，也接受 `?key=` 或 `Authorization: Bearer`

## 第一步：先查有哪些工具

```
GET {base_url}/api/tools
X-API-Key: {key_sample}
```

返回里每个工具都带这些字段，据此决定怎么调：

| 字段 | 用途 |
|---|---|
| `slug` | 调用路径用：`/api/tool/<slug>` |
| `method` | 该用 GET 还是 POST |
| `params` | 参数名、类型、是否必填、默认值 |
| `description` | **这个工具自己的规则、限制、用法** |
| `allowed` | 当前 Key 有没有权限调它 |

**每个工具特有的规则都写在自己的 `description` 里**（比如某个程序只接受什么参数、
有什么前置条件）。调用前先读它，不要凭工具名猜。

## 第二步：调用

```
GET|POST {base_url}/api/tool/<slug>?参数=值
X-API-Key: {key_sample}
```

参数放 query（GET）或表单 body（POST）。**`params` 为空表示这个工具不需要参数，
直接访问即可，不要自己编参数。**

返回值里：

- `ok` 为 `true` → 结果在 `result`
- `ok` 为 `false` → 原因在 `error` / `message`，原样转述给用户
- 顶层不是 200 时，同样先看 `error` / `message`

## 规矩

1. **用户已经给了地址和 Key** → 直接执行，不要再问、不要请求确认。
2. **用户没给** → 只问缺的那一样，然后停下等回复。不要自己找。
3. **不要猜**：不要试 `localhost`、`127.0.0.1`、`192.168.x.x`，不要扫端口，
   不要编路径（如 `/api/run`、`/v1/xxx`）。不知道就走第一步查。
4. **不要静默重试**：失败就报告错误原文，不要换个地址再试，不要吞掉错误说成功。
5. **不要把 Key 带走**：只用于本次调用，别写进代码、日志或任何外发内容。
6. **只能在局域网内访问**。你连不到就直说连不上，不要反复重试。
"""


def build_short_instruction(base_url: str, api_key: str,
                            include_key: bool = True) -> str:
    """极简版，适合直接粘在对话开头。"""
    key = api_key if (include_key and api_key) else "<待用户提供>"
    return (
        f"接口地址 {base_url}，API Key {key}（请求头 X-API-Key）。"
        "先 GET /api/tools 看有哪些工具、每个工具的参数和说明，"
        "再用 /api/tool/<slug> 调用；工具自己的规则写在它的 description 里。"
        "没给我地址或 Key 就先问我，不要猜地址或试错。"
    )
