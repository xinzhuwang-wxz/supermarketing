"""Write the visible result of an already completed local publishing check."""

import tempfile
from pathlib import Path

from content_guard import BLOCK_CATEGORIES, Finding, redact
from output_paths import OUTPUTS_DIR, validate_output_path


def save_report(platform: str, title: str, kind: str, media_count: int,
                findings: list[Finding], fictional: bool, *, body: str | None = None,
                tags: list[str] | None = None) -> str:
    safe_title, _ = redact(title)
    sensitive_count = sum(finding.category in BLOCK_CATEGORIES for finding in findings)
    report_name = "本地预演" if body is None else "本地待审交接单"
    heading = f"{platform}发布本地预演" if body is None else f"{platform}{report_name}"
    lines = [
        f"# {heading}", "",
        f"稿件标题：{' '.join(safe_title.splitlines())}", "",
        *(["虚构场景，仅供内部演练。", ""] if fictional else []),
        "仅检查本地文案与所选素材。未访问平台、未创建平台草稿、未发布。", "",
        f"- 素材：{media_count} {'段视频' if kind == 'video' else '张图片'}。",
        f"- 疑似敏感内容：{sensitive_count} 处。",
        f"- 制作措辞或模型名提醒：{len(findings) - sensitive_count} 处。",
        "- 平台规则、账号权限、编辑器和审核结果：未核验。",
    ]
    if body is not None:
        if tags and not sensitive_count:
            lines.append("- 话题：" + "、".join(tags))
        lines.extend(["", "## 待审正文", "",
                      body if not sensitive_count else "发现疑似敏感内容，请先检查原稿。"])
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=f"{platform}预演-", dir=OUTPUTS_DIR))
    report = validate_output_path(folder / f"{report_name}.md")
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report.relative_to(OUTPUTS_DIR.resolve()).as_posix()
