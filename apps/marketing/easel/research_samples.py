"""Research is a view over immutable import revisions, including human exclusions."""

import json
from typing import Literal
from uuid import UUID, uuid5, NAMESPACE_URL

from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from .signal_events import digest


class Sample(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    question: str = Field(min_length=1, max_length=300)
    event: str = Field(min_length=1, max_length=200)
    window: str = Field(min_length=1, max_length=120)
    kind: Literal["竞品广告", "竞品自然内容", "报道", "访谈", "读者提问"]
    access: Literal["原文", "摘录", "仅线索", "详情受限", "空结果"]
    fetched: AwareDatetime
    reason: str = Field(min_length=1, max_length=500)
    discovery: str = Field(default="", max_length=400)
    skip: bool = False
    opening: str = Field(default="", max_length=500)
    shots: str = Field(default="", max_length=1000)
    action: str = Field(default="", max_length=500)
    metrics: str = Field(default="", max_length=300)

    def prepare(self, signal, owner, body):
        if (
            signal.source != "import"
            or signal.purpose != "research"
            or signal.key
            or signal.causation
            or signal.campaign
            or signal.work
        ):
            raise HTTPException(422, "请独立登记研究样本，再从信号关联活动")
        if (signal.accountId or None, signal.bindingGeneration or 0) != owner:
            raise HTTPException(409, "账号或绑定已变化，请重新读取研究")
        if self.access != "原文" and not signal.gap.strip():
            raise HTTPException(422, "请记录尚未取得的内容或限制原因")
        if (
            self.kind.startswith("竞品")
            and self.usable
            and not all((self.opening, self.shots, self.action, self.metrics))
        ):
            raise HTTPException(422, "请补齐竞品拆解，无法观察的维度请注明原因")
        identity = [
            owner,
            self.question,
            self.event,
            self.window,
            signal.sourceDescription.strip(),
        ]
        if self.access in ("原文", "摘录"):
            # Keep evidence verbatim. Paragraph offsets refer to the submitted text, not the remote page.
            body["paragraphs"] = [
                i
                for i, line in enumerate(signal.evidence.strip().split("\n"), 1)
                if line.strip()
            ]
        signal.key = "sample:" + digest(json.dumps(identity, ensure_ascii=False))
        body.update(
            key=signal.key,
            sourceDescription=identity[-1],
            evidence=signal.evidence.strip(),
            identityMethod="research-source/v1",
        )

    @property
    def usable(self):
        return not self.skip and self.access in ("原文", "摘录")


class Selection(BaseModel):
    accountId: str
    bindingGeneration: int = Field(ge=0, strict=True)
    versions: dict[UUID, int] = Field(min_length=1, max_length=30)
    angle: str = Field(min_length=1, max_length=200)


def prepare_topic(selection, signals, owner):
    if (selection.accountId or None, selection.bindingGeneration) != owner:
        raise HTTPException(409, "账号已变化，请重新核对研究")
    title = selection.angle.strip()
    if not title:
        raise HTTPException(422, "请写下选题角度")
    by_id = {row["id"]: row for row in signals}
    group = None
    included = 0
    lines = []
    for sid, version in sorted(selection.versions.items()):
        row = by_id.get(str(sid))
        if (
            not row
            or not row["key"].startswith("sample:")
            or not row["revisions"][-1].get("research")
        ):
            raise HTTPException(404, "当前范围找不到样本")
        head = row["revisions"][-1]
        if head["revision"] != version:
            raise HTTPException(409, "样本已有更正，请刷新后重新比较")
        sample = Sample.model_validate(head["research"])
        key = (sample.question, sample.event, sample.window)
        if group is None:
            group = key
            lines.extend(
                [
                    f"研究问题：{sample.question}",
                    f"事件：{sample.event}",
                    f"窗口：{sample.window}",
                ]
            )
        if key != group:
            raise HTTPException(409, "请合并同一问题、事件和窗口内的样本")
        state = "跳过" if sample.skip else "采用" if sample.usable else "待补"
        included += int(sample.usable)
        lines.extend(
            [
                "",
                f"{state} · {sample.kind} · {sample.access} · {sample.reason}",
                head["sourceDescription"],
                f"发生 {head['observed']} · 取数 {head['research']['fetched']}",
                f"[查看原信号 · 取用 v{version}](#/ideas/signal/{sid})",
            ]
        )
        if sample.discovery:
            lines.append("发现于：" + sample.discovery)
        if sample.usable:
            lines.append(head["evidence"])
            for label, value in (
                ("开头", sample.opening),
                ("镜头", sample.shots),
                ("行动号召", sample.action),
                ("可见数据", sample.metrics),
            ):
                if value:
                    lines.append(f"{label}：{value}")
        if head["gap"]:
            lines.append("缺口：" + head["gap"])
    if not included:
        raise HTTPException(422, "至少采用一份原文或摘录")
    token = json.dumps(
        selection.model_dump(mode="json") | {"angle": title}, sort_keys=True
    )
    return dict(
        title=title,
        note="\n".join(lines),
        source="研究样本",
        status="pending",
        requestId=str(uuid5(NAMESPACE_URL, "supermarketing/research/" + token)),
    )
