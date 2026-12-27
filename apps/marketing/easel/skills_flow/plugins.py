"""Installed local operations. Only the explicit registry can add executable kinds."""

from dataclasses import dataclass, field
from importlib import import_module
from typing import Callable

from ..manuscript_channels import CHANNEL_FORMATS


def passthrough(ctx, inputs, config):
    return inputs


@dataclass(frozen=True, kw_only=True)
class Plugin:
    kind: str
    label: str
    run: Callable
    version: int = 1
    inputs: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    defaults: dict = field(default_factory=dict)
    permissions: list[str] = field(default_factory=list)
    effect: str = "read"
    preview: Callable | None = None
    validate: Callable | None = None
    freeze: Callable | None = None
    authorize: Callable | None = None

    def declaration(self):
        return {
            k: getattr(self, k)
            for k in ("kind", "label", "version", "inputs", "outputs", "defaults", "permissions", "effect")
        } | {"cost": 0, "failure": "stop", "retry": "sameActionId"}

    def pinned_declaration(self, config):
        return self.declaration()


def copy_text(ctx, inputs, config):
    content = {k: config.get(k) or inputs.get(k, "") for k in ("title", "body")}
    if not all(isinstance(v, str) for v in content.values()) or not any(v.strip() for v in content.values()):
        raise ValueError("请填写标题或正文，或映射上游字段")
    if ctx.get("policy", {}).get("key"):
        from ..rsi_methods import transform

        content = transform(content, ctx["policy"]["key"], ctx["policy"].get("objectVersion"))
    return dict(inputs, **content, characterCount=len(content["body"]))


class DraftPlugin(Plugin):
    def pinned_declaration(self, config):
        result = self.declaration()
        if "primarySkill" not in config:
            # Preserve the declaration digest of already activated graphs.
            result["defaults"] = {"platform": self.defaults["platform"]}
        return result


def platform(config):
    for key, size in (("primarySkill", 160), ("instruction", 8000)):
        value = config.get(key, "")
        if not isinstance(value, str) or len(value) > size:
            raise ValueError(f"主技能和委托请填写文本，{key} 最多 {size} 字")
    if not isinstance(config.get("platform"), str) or config["platform"] not in CHANNEL_FORMATS:
        raise ValueError("请选择稿库支持的平台")


def draft(ctx, inputs, config):
    return ctx["draft"](inputs, config)


def dataset(ctx, inputs, config):
    return ctx["datasets"][config["datasetId"]]


def builtins():
    for kind, label, defaults in (
        ("trigger", "开始", {}),
        ("merge", "汇合", {}),
        ("condition", "条件分支", {"field": "approved", "equals": True}),
        ("loop", "有界循环", {"limit": 2, "untilField": "done"}),
        ("human", "等待人工确认", {"message": "核对内容"}),
        ("subflow", "调用子流程", {"flowId": "", "version": 0}),
    ):
        yield Plugin(kind=kind, label=label, defaults=defaults, run=passthrough)
    yield Plugin(
        kind="dataset",
        label="已授权数据集",
        defaults={"datasetId": ""},
        run=dataset,
        permissions=["dataset.read"],
    )
    yield Plugin(
        kind="copy.text",
        label="整理文案",
        defaults={"title": "", "body": ""},
        inputs=["title", "body"],
        outputs=["title", "body", "characterCount"],
        run=copy_text,
    )
    yield DraftPlugin(
        kind="manuscript.draft",
        label="保存待审稿",
        defaults={"platform": "wechat-oa", "primarySkill": "", "instruction": ""},
        inputs=["title", "body"],
        outputs=["manuscriptId", "variantId"],
        permissions=["manuscript.create"],
        effect="write",
        run=draft,
        preview=draft,
        validate=platform,
    )


def installed():
    from .clip import plugin

    yield from builtins()
    yield plugin()
    for name in ("easel.editorial_flow", "easel.rsi_flow", "easel.flow_skills"):
        try:
            extensions = list(getattr(import_module(name), "plugins", lambda: [])())
        except ModuleNotFoundError as exc:
            if exc.name != name and not exc.name.startswith(name + "_"):
                raise
            continue
        yield from extensions


def registry(plugins):
    result = {}
    for plugin in plugins:
        if (
            plugin.kind in result
            or plugin.effect not in ("read", "write")
            or (plugin.effect == "write" and (not plugin.preview or not plugin.permissions))
        ):
            raise ValueError("插件编号重复或缺少权限、试运行声明")
        result[plugin.kind] = plugin
    return result
