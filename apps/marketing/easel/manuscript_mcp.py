"""Local stdio bridge to the SuperMarketing manuscript API. No publishing authority."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import sys
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from easel.editorial_commands import AGENT_TOOLS, grant_for, read_grants
from easel.manual_publish import MEDIA_EXTENSIONS
from easel.manuscript_channels import CHANNEL_FORMATS, Channel as Platform

ID = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
Format = Literal["article", "image", "text", "script", "video"]
Mode = Literal["original", "style", "rewrite", "skill"]
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Browse(Arguments):
    query: str = ""
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=30, ge=1, le=100)


class Read(Arguments):
    manuscriptId: ID


class Import(Arguments):
    title: str
    body: str
    media: list[str] = Field(default_factory=list, max_length=32)
    source: str = "agent"
    sourceId: str = ""
    sourceVersion: str = ""
    metadata: dict = Field(default_factory=dict)


class Draft(Read):
    platform: Platform
    format: Format
    accountId: str = ""
    mode: Mode = "style"
    skill: str = ""


class Save(Draft):
    visualReview: dict[str, str] | None = None
    summary: str | None = Field(default=None, max_length=2000)
    imageEvidence: dict[str, dict[str, str]] | None = Field(default=None, max_length=32)
    placements: dict[str, int] | None = Field(default=None, max_length=32)
    captions: dict[str, str] | None = Field(default=None, max_length=32)
    title: str
    body: str
    tags: str = ""
    media: list[str] = Field(default_factory=list, max_length=32)
    id: ID | None = None
    revision: int | None = Field(default=None, ge=1)


class Adapt(Draft):
    operationId: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,128}$")
    lookupOnly: bool = False
    bindingGeneration: int | None = Field(default=None, ge=0)
    persona: str = ""
    style: str = ""
    useAccountVoice: bool = Field(
        default=False, description="明确采用该账号的写作资料，须同时指定 accountId"
    )


class Target(Read):
    variantId: ID


class Handoff(Target):
    revision: int = Field(ge=1)


class Schedule(Handoff):
    calendarStamp: str | None = None
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    time: str = Field(pattern=r"^\d{2}:\d{2}$")


class CoverIdeas(Arguments):
    platform: Platform
    title: str = Field(default="", max_length=1000)
    body: str = Field(min_length=1, max_length=100_000)


class Render(Arguments):
    kind: Literal["image", "video"]
    platform: Platform | None = None
    coverTitle: str | None = Field(default=None, max_length=42)
    accent: str | None = Field(default=None, max_length=16)
    coverStyle: Literal["editorial", "focus", "poster", "plain"] | None = None
    coverOnly: bool = False
    title: str = Field(default="", max_length=120)
    body: str = Field(min_length=1, max_length=1200)
    media: list[str] = Field(default_factory=list, max_length=32)


class Media(Arguments):
    files: list[str] = Field(min_length=1, max_length=32)


TOOLS = {
    "marketing_capabilities": (
        Arguments,
        "查询可用平台、账号、技能、媒体导入和人工审核边界。",
    ),
    "manuscript_list": (Browse, "按标题或来源编号检索稿件和各版本状态，分页返回摘要。"),
    "manuscript_get": (Read, "读取原稿、版本、审核、排期和人工回填结果。"),
    "manuscript_import": (
        Import,
        "存入原稿。来源、编号和版本标识同一份不可变来稿。media 为已导入的内容库路径。",
    ),
    "manuscript_save": (
        Save,
        "存平台待审稿。修改须同时传版本 id、revision 和完整文稿及素材。提交后请人进入稿件库审核。",
    ),
    "manuscript_adapt": (
        Adapt,
        "按原稿生成并保存待审稿。小红书和抖音使用 image 图文或 text 文字。默认保留作者风格。"
        "重复调用沿用 operationId，lookupOnly 只查回原预览。accountId 可随稿保存。"
        "使用账号写作资料须在工作台选中相同账号并提供绑定代次，独立 stdio 不读取账号资料。",
    ),
    "manuscript_cover_ideas": (
        CoverIdeas,
        "用当前模型根据 platform、title、body 构思三套封面。ideas 中每条含 coverTitle、accent、visual、coverStyle。不会保存或发布。",
    ),
    "manuscript_render": (
        Render,
        "本机制作图文卡片。可指定 platform、coverTitle、accent（标题中的连续文字）、coverStyle。coverOnly 仅生成封面，plain 仅裁切原图。仅在明确需要时使用 video。用 manuscript_save 采纳素材。",
    ),
    "manuscript_compare": (Target, "对照原稿与一个平台版本的标题、正文、话题和配图。"),
    "manuscript_schedule": (Schedule, "将已人工审核的版本加入本地日历，仅排期。"),
    "manuscript_handoff": (
        Handoff,
        "把已人工审核的版本标记为交接，最终发布与回填由人完成。",
    ),
}


def client(port: int) -> httpx.Client:
    """Use a fixed loopback host and never forward local materials to an HTTP proxy."""
    if not 1 <= port <= 65535:
        raise ValueError("端口无效")
    return httpx.Client(
        base_url=f"http://127.0.0.1:{port}",
        trust_env=False,
        timeout=httpx.Timeout(600, connect=5),
    )


def request(http, method, path, **kwargs):
    response = http.request(method, "/api/" + path, **kwargs)
    if not response.is_success:
        try:
            detail = response.json().get("detail")
        except (ValueError, AttributeError):
            detail = None
        raise ValueError(
            f"HTTP {response.status_code} "
            + (detail if isinstance(detail, str) else "请检查工作台和请求参数")
        )
    return response.json()


def upload(http, paths: list[Path]) -> list[str]:
    """Preserve media ordering and let the existing importer deduplicate the batch."""
    if not paths:
        return []
    with ExitStack() as stack:
        files = [
            ("files", (path.name, stack.enter_context(path.open("rb"))))
            for path in paths
        ]
        return [
            f["path"]
            for f in request(http, "POST", "publish/media-import", files=files)["files"]
        ]


def generate(http, manuscript, options):
    """Adapt a source without substituting an existing edited draft."""
    data = {key: manuscript[key] for key in ("title", "body", "media")}
    args = Adapt(manuscriptId=manuscript["id"], **options)
    writing_options = args.model_dump(exclude_none=True, exclude={"operationId", "lookupOnly"})
    writing_options["sourceVersion"] = manuscript["sourceVersion"]
    key = args.operationId or "mcp-" + hashlib.sha256(
        json.dumps(writing_options, sort_keys=True).encode()
    ).hexdigest()
    writing_options.update(operationId=key, lookupOnly=args.lookupOnly, targetAccountId=args.accountId)
    use_account_voice = writing_options.pop("useAccountVoice", False)
    if use_account_voice:
        if not writing_options.get("accountId"):
            raise ValueError("使用账号写作资料时请选择 accountId")
    else:
        writing_options.pop("accountId", None)
    adapted = request(http, "POST", "manuscript-adapt", json={**data, **writing_options})
    if adapted.get("operationId") != key:
        raise ValueError("改写请求编号不匹配，未保存平台稿")
    if args.lookupOnly:
        return adapted
    variant = {
        key: options[key]
        for key in ("platform", "accountId", "mode", "skill", "format")
        if key in options
    }
    variant["adaptOperationId"] = key
    variant.update({key: adapted[key] for key in ("title", "body", "tags", "media")})
    return request(
        http, "PUT", f"manuscripts/{manuscript['id']}/variants", json=variant
    )


def call(http, name: str, args: dict, media_root: Path | None = None, *, editorial_grant: str | None = None):
    if editorial_grant is not None:
        if name not in AGENT_TOOLS or media_root:
            raise ValueError("该授权仅允许查看和编辑指定稿件")
        values = AGENT_TOOLS[name][0].model_validate(args).model_dump(exclude_none=True)
        grant = grant_for(read_grants(), editorial_grant)
        return request(
            http, "POST", "editorial/agent",
            headers={"X-Editorial-Grant": editorial_grant + "." + grant["token"]},
            json={"tool": name, "arguments": values},
        )
    if name == "manuscript_media" and media_root:
        paths = []
        for filename in Media.model_validate(args).files:
            if Path(filename).is_absolute():
                raise ValueError("请使用媒体目录内的相对路径")
            path = (media_root / filename).resolve(strict=True)
            if (
                not path.is_relative_to(media_root)
                or not path.is_file()
                or path.suffix.lower() not in MEDIA_EXTENSIONS
            ):
                raise ValueError("只能导入授权媒体文件夹中的图片和视频")
            paths.append(path)
        return {"media": upload(http, paths)}
    if name not in TOOLS:
        raise ValueError("未知工具或未配置媒体目录")
    model = TOOLS[name][0].model_validate(args)
    values = model.model_dump(exclude_none=True, exclude_unset=True)
    if name == "marketing_capabilities":
        accounts = request(http, "GET", "operating-accounts")["accounts"]
        return {
            "platforms": list(CHANNEL_FORMATS),
            "recommendedFormats": {channel: list(formats) for channel, formats in CHANNEL_FORMATS.items()},
            "humanReviewRequired": True,
            "canPublish": False,
            "mediaImport": bool(media_root),
            "accounts": [
                {k: row[k] for k in ("accountId", "platform", "displayName")}
                for row in accounts
            ],
            "skills": [item["name"] for item in request(http, "GET", "skills")],
        }
    if name == "manuscript_list":
        rows = request(http, "GET", "manuscripts")["items"]
        rows = [
            r
            for r in rows
            if model.query.casefold()
            in (r["title"] + " " + r.get("sourceId", "")).casefold()
        ]
        return {
            "total": len(rows),
            "items": [
                {
                    **{
                        k: r.get(k)
                        for k in (
                            "id",
                            "title",
                            "source",
                            "sourceId",
                            "sourceVersion",
                            "updatedAt",
                        )
                    },
                    "variants": [
                        {
                            k: v.get(k)
                            for k in (
                                "id",
                                "platform",
                                "accountId",
                                "format",
                                "revision",
                                "status",
                            )
                        }
                        for v in r["variants"]
                    ],
                }
                for r in rows[model.offset : model.offset + model.limit]
            ],
        }
    if name == "manuscript_cover_ideas":
        return request(http, "POST", "manuscripts/cover-ideas", json=values)
    if name == "manuscript_render":
        kind = values.pop("kind")
        if kind == "video":
            for field in (
                "platform",
                "coverTitle",
                "accent",
                "coverStyle",
                "coverOnly",
            ):
                values.pop(field, None)
        elif (
            model.coverStyle != "plain"
            and model.accent
            and model.accent not in (model.coverTitle or model.title)
        ):
            raise ValueError("强调词必须是封面标题中的连续文字")
        return request(http, "POST", f"manuscripts/{kind}/render", json=values)
    if name == "manuscript_import":
        return request(http, "POST", "manuscripts", json={"source": "agent", **values})
    path = "manuscripts/" + values.pop("manuscriptId")
    if name == "manuscript_save":
        if ("id" in values) != ("revision" in values):
            raise ValueError("更新版本须同时传 id 和 revision")
        return request(http, "PUT", path + "/variants", json=values)
    if name in ("manuscript_schedule", "manuscript_handoff"):
        action = name.removeprefix("manuscript_")
        return request(
            http,
            "POST",
            f"{path}/variants/{values.pop('variantId')}/{action}",
            json=values,
        )
    source = request(http, "GET", path)
    if name == "manuscript_adapt":
        return generate(http, source, {"mode": "style", **values})
    if name == "manuscript_compare":
        for variant in source["variants"]:
            if variant["id"] == values["variantId"]:
                return {
                    "original": {k: source[k] for k in ("title", "body", "media")},
                    "variant": variant,
                }
        raise ValueError("该稿件没有指定版本")
    return source


def serve(http, incoming, outgoing, media_root: Path | None = None, *, editorial_grant: str | None = None):
    """Read newline-delimited MCP requests. stdout only carries JSON-RPC frames."""
    tools = dict(AGENT_TOOLS if editorial_grant is not None else TOOLS)
    if media_root and editorial_grant is None:
        tools["manuscript_media"] = (
            Media,
            "导入授权目录下的相对媒体路径，返回有序内容库路径。",
        )
    initialized = False
    for line in incoming:
        frame = {"jsonrpc": "2.0", "id": None}
        try:
            message = json.loads(line)
            if (
                not isinstance(message, dict)
                or message.get("jsonrpc") != "2.0"
                or not isinstance(message.get("method"), str)
            ):
                raise ValueError
            if "id" not in message:
                continue
            frame["id"] = message["id"]
            method, params = message["method"], message.get("params", {})
            if not isinstance(params, dict):
                raise ValueError
            if method == "initialize":
                version = params.get("protocolVersion")
                frame["result"] = {
                    "protocolVersion": version
                    if version in PROTOCOLS
                    else PROTOCOLS[0],
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {
                        "name": "supermarketing-manuscripts",
                        "version": "1.0.0",
                    },
                    "instructions": (
                        "先用 editorial_read 查版本，变更后请人核对和审核，操作中断按 requestId 查回。"
                        if editorial_grant is not None else "先查询能力，再保存原稿与版本。只有人能审核和最终发布。"
                    ),
                }
                initialized = True
            elif method == "ping":
                frame["result"] = {}
            elif not initialized:
                frame["error"] = {"code": -32002, "message": "Initialize first"}
            elif method == "tools/list":
                frame["result"] = {
                    "tools": [
                        {
                            "name": name,
                            "description": desc,
                            "inputSchema": schema.model_json_schema(),
                        }
                        for name, (schema, desc) in tools.items()
                    ]
                }
            elif method == "tools/call":
                name = params.get("name")
                if not isinstance(name, str) or name not in tools:
                    frame["error"] = {"code": -32602, "message": "Unknown tool"}
                else:
                    try:
                        result = call(
                            http, name, params.get("arguments", {}), media_root, editorial_grant=editorial_grant
                        )
                        frame["result"] = {
                            "content": [
                                {
                                    "type": "text",
                                    "text": json.dumps(result, ensure_ascii=False),
                                }
                            ]
                        }
                    except (
                        ValueError,
                        httpx.HTTPError,
                        OSError,
                        KeyError,
                        TypeError,
                    ) as exc:
                        if isinstance(exc, ValidationError):
                            detail = "参数不符合工具定义，请检查字段和类型"
                        elif isinstance(exc, ValueError) and not isinstance(
                            exc, json.JSONDecodeError
                        ):
                            detail = str(exc)
                        else:
                            detail = "请检查本地工作台连接、媒体文件和服务版本"
                        frame["result"] = {
                            "isError": True,
                            "content": [{"type": "text", "text": detail}],
                        }
            else:
                frame["error"] = {"code": -32601, "message": "Method not found"}
        except json.JSONDecodeError:
            frame["error"] = {"code": -32700, "message": "Parse error"}
        except ValueError:
            frame["error"] = {"code": -32600, "message": "Invalid request"}
        print(json.dumps(frame, ensure_ascii=False), file=outgoing, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=7860)
    parser.add_argument("--media-root", type=Path, help="允许 Agent 导入媒体的专用目录")
    parser.add_argument("--editorial-grant", help="仅开放人工授权的单个稿件版本")
    parser.add_argument("--tool", choices=AGENT_TOOLS, help="运行一次授权命令并返回 JSON")
    parser.add_argument("--arguments", help="单次命令的 JSON 参数，省略时从 stdin 读取")
    args = parser.parse_args()
    if args.editorial_grant is not None and args.media_root is not None:
        parser.error("协作授权不能同时导入媒体")
    if args.tool and not args.editorial_grant or args.arguments is not None and not args.tool:
        parser.error("单次协作命令需要 --editorial-grant 和 --tool")
    root = args.media_root.resolve(strict=True) if args.media_root else None
    if root and not root.is_dir():
        parser.error("--media-root 必须是目录")
    with client(args.port) as http:
        if args.tool:
            try:
                data = json.loads(args.arguments if args.arguments is not None else sys.stdin.read())
                result = call(http, args.tool, data, editorial_grant=args.editorial_grant)
            except (ValidationError, json.JSONDecodeError):
                parser.error("请检查 JSON 参数类型和字段")
            except ValueError as error:
                parser.error(str(error))
            except (OSError, httpx.HTTPError, KeyError, TypeError):
                parser.error("请检查工作台连接和协作授权")
            print(json.dumps(result, ensure_ascii=False))
        else:
            serve(http, sys.stdin, sys.stdout, root, editorial_grant=args.editorial_grant)


if __name__ == "__main__":
    main()
