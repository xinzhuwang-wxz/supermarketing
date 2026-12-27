#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""persona_gate.py — 发布前人设提醒（确定性判定 + 落账）.

Easel 编排在执行任一发布层 SKILL 前，先由 `skill-persona-check`（LLM）比对
待发内容与画像，得到一致性评分与偏离点；本脚本只做两件确定性的事：
  1) check  —— 按阈值把评分判成 pass/warn；所有分数都允许继续发布；
  2) record —— 把人设校验结论结构化写进 `outputs/<主题>/.easel.json`（层间 manifest）。
LLM 负责「判断像不像」，脚本负责「统一提醒级别 + 留痕」，职责分明。

退出码约定（供编排判断）：
  0 = 允许继续发布（pass / warn）；人设评分永不使用非零退出码拦截

子命令:
  check    --score N [--threshold 80] [--warn 50]
  record   --topic T --profile P --score N --verdict V [--deviations "..."] [--expected-revision REVISION]
  selftest
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
from pathlib import Path

# 同目录复用 manifest 的读写（层间产物契约）
sys.path.insert(0, str(Path(__file__).resolve().parent))
import manifest as mf  # noqa: E402
import output_paths  # noqa: E402

DEFAULT_THRESHOLD = 80   # 达标线：>= pass；低于该线统一 warn
DEFAULT_WARN = 50        # 兼容旧调用保留，不再产生阻断性 fail


def classify(score: float, threshold: float, warn: float) -> str:
    if score >= threshold:
        return "pass"
    return "warn"


def _finite_score(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise argparse.ArgumentTypeError("分数和阈值必须是有限数字")
    if not 0 <= number <= 100:
        raise argparse.ArgumentTypeError("分数和阈值应在 0 到 100 之间")
    return number


# --------------------------------------------------------------------------- #
# check
# --------------------------------------------------------------------------- #
REVIEW_EDITS = {
    "tone": "按已登记语气调整措辞，删除羞辱、施压或制造焦虑的表达。",
    "voice": "如有明确的人称要求，统一叙述视角。",
    "length": "按画像要求调整句长，拆开堆在一句里的多个观点。",
    "promise": "删除缺乏依据的效果、保证和最高级表述。",
    "fact": "核对原句的业务信息，保留经确认的事实，其余留待确认。",
    "materials": "按已确认的材料说明修改，删去未经确认的材料门槛。",
    "topic": "将内容重点收回到已登记的账号主题。",
    "audience": "依据已登记受众调整表达，避免推测读者身份或感受。",
    "format": "核对是否符合已登记的内容形式和渠道要求。",
}


def _save_review(plan, score: float, verdict: str) -> str:
    if not isinstance(plan, dict):
        raise ValueError("请提供调性审阅数据")
    source, confirmed, checks = (plan.get(key) for key in ("source", "confirmed", "checks"))
    show_score = plan.get("show_score", False)
    if (not isinstance(source, str) or not source.strip()
            or not isinstance(show_score, bool)
            or not isinstance(confirmed, list)
            or any(not isinstance(entry, str) or not entry.strip() for entry in confirmed)
            or not isinstance(checks, list) or not checks):
        raise ValueError("请提供原稿、已确认的品牌资料和具体核对项目")

    conclusion = "调性有偏离，请审阅" if verdict == "warn" else "调性一致"
    headline = f"{conclusion}（{score:g}/100）" if show_score else conclusion
    lines = ["# 品牌调性预检", "", f"**{headline}**", "",
             "结论来自本稿与品牌资料的比对。仅供内部审阅，未开展平台审核。", "",
             "## 送审原稿", "", source, "", "## 已确认的品牌资料", "",
             *([f"- {entry}" for entry in confirmed] or ["本轮未提供已确认的品牌资料。"]),
             "", "## 逐项核对", ""]
    for check in checks:
        if not isinstance(check, dict):
            raise ValueError("核对项目须提供原文、依据和建议类别")
        quote, rule, kind = (check.get(key) for key in ("quote", "rule", "kind"))
        if (not isinstance(quote, str) or not quote.strip() or quote not in source
                or not isinstance(rule, str) or not rule.strip()
                or not isinstance(kind, str) or kind not in REVIEW_EDITS
                or not isinstance(check.get("aligned"), bool)):
            raise ValueError("核对项目须有原文引文、品牌规则和处理结论")
        status = "符合" if check["aligned"] else "请调整"
        lines.append(f"- **{status}** 「{quote}」；核对依据：{rule}")
        if not check["aligned"]:
            lines.append(f"  - {REVIEW_EDITS[kind]}")
    lines.extend(["", "其他没有提供资料的受众、渠道和事实项未核验。"])

    output_paths.OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="品牌调性预检-", dir=output_paths.OUTPUTS_DIR))
    report = output_paths.validate_output_path(folder / "调性审阅报告.md")
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report.relative_to(output_paths.OUTPUTS_DIR.resolve()).as_posix()


def cmd_check(args) -> None:
    verdict = classify(args.score, args.threshold, args.warn)
    result = {
        "verdict": verdict,
        "score": args.score,
        "threshold": args.threshold,
        "warn": args.warn,
        "pass": True,
        "publish_allowed": True,
        "warning": verdict == "warn",
    }
    if args.save_review:
        try:
            result["review"] = _save_review(json.load(sys.stdin), args.score, verdict)
        except ValueError as error:
            raise SystemExit(str(error)) from None
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0)


# --------------------------------------------------------------------------- #
# record —— 写进 manifest 的 publish 层步骤
# --------------------------------------------------------------------------- #
def cmd_record(args) -> None:
    with mf.edit(args) as (path, data, now):
        if args.profile and args.profile != data.get("profile"):
            sys.exit("错误：画像与原清单不一致，请核对 --profile 和 --topic。")
        expected = getattr(args, "expected_revision", None)
        if expected is not None and expected != mf.review_revision(path, data):
            sys.exit("错误：送审产物或版本已变化，请重新核对成品并使用最新 revision。")
        summary = f"人设一致性 {args.verdict}（{args.score} 分）"
        if args.deviations:
            summary += f"；偏离：{args.deviations}"
        step = {
            "layer": "publish",
            "skill": "persona-check",
            "at": now,
            "status": "done",  # 与 manifest.py schema 对齐（供按 status 过滤/断点续跑）
            "outputs": [],
            "upstream": [],
            "summary": summary,
            "persona_check": {
                "score": args.score,
                "verdict": args.verdict,
                "deviations": args.deviations or "",
            },
        }
        if expected:
            step["persona_check"]["revision"] = expected
        data["steps"].append(step)
    print(json.dumps({"ok": True, "topic": data.get("topic"), "step": step,
                      "path": str(path)}, ensure_ascii=False, indent=2))


# --------------------------------------------------------------------------- #
# selftest
# --------------------------------------------------------------------------- #
def _selftest() -> int:
    import io
    import tempfile
    from contextlib import redirect_stdout

    # 人设检查只有通过/警告两档，任何低分都不阻断发布。
    assert classify(85, 80, 50) == "pass"
    assert classify(60, 80, 50) == "warn"
    assert classify(0, 80, 50) == "warn"
    assert classify(80, 80, 50) == "pass", "达标线含等号"

    def run(argv):
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                main(argv)
            code = 0
        except SystemExit as e:
            code = e.code or 0
        return code, buf.getvalue()

    # check 退出码
    c, out = run(["check", "--score", "85"])
    result = json.loads(out)
    assert c == 0 and result["verdict"] == "pass" and result["publish_allowed"]
    c, out = run(["check", "--score", "60"])
    assert c == 0 and json.loads(out)["verdict"] == "warn", "warn 放行"
    c, out = run(["check", "--score", "40"])
    result = json.loads(out)
    assert c == 0 and result["verdict"] == "warn" and result["publish_allowed"], "低分只警告"
    c, _ = run(["check", "--score", "40", "--threshold", "30", "--warn", "10"])
    assert c == 0, "自定义阈值下 40 应放行"

    # record 落进 manifest
    with tempfile.TemporaryDirectory() as td:
        mp = str(Path(td) / ".easel.json")
        c, _ = run(["record", "--data", mp, "--topic", "测试",
                    "--profile", "达人", "--score", "82",
                    "--verdict", "pass", "--deviations", "无"])
        assert c == 0
        data = json.loads(Path(mp).read_text(encoding="utf-8"))
        step = data["steps"][-1]
        assert step["layer"] == "publish" and step["skill"] == "persona-check"
        assert step["status"] == "done", "persona step 必须带 status（与 manifest schema 对齐）"
        assert step["persona_check"]["score"] == 82
        assert step["persona_check"]["verdict"] == "pass"
        assert data["profile"] == "达人"

    print("persona_gate.py selftest: OK")
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="发布前人设提醒（阈值判定 + 落账，不阻断发布）")
    sub = p.add_subparsers(dest="cmd", required=True)

    ck = sub.add_parser("check", help="按阈值判定通过/警告（始终退出码 0，允许发布）")
    ck.add_argument("--score", type=_finite_score, required=True, help="skill-persona-check 的一致性评分")
    ck.add_argument("--threshold", type=_finite_score, default=DEFAULT_THRESHOLD, help=f"达标线（默认 {DEFAULT_THRESHOLD}）")
    ck.add_argument("--warn", type=_finite_score, default=DEFAULT_WARN, help=f"警戒线（默认 {DEFAULT_WARN}）")
    ck.add_argument("--save-review", action="store_true", help="从 stdin 读取审核数据并保存内部报告")
    ck.set_defaults(func=cmd_check)

    rc = sub.add_parser("record", help="把人设校验结论写进 manifest")
    rc.add_argument("--topic", help="主题名")
    rc.add_argument("--data", help="直接指定 manifest 路径（覆盖 --topic）")
    rc.add_argument("--profile", help="画像名")
    rc.add_argument("--score", type=_finite_score, required=True)
    rc.add_argument("--verdict", required=True, choices=["pass", "warn"])
    rc.add_argument("--deviations", help="偏离点描述")
    rc.add_argument("--expected-revision", help="送审前由 manifest.py revision 读取的成品摘要")
    rc.set_defaults(func=cmd_record)

    sub.add_parser("selftest", help="运行自测")
    return p


def main(argv=None) -> None:
    args = build_parser().parse_args(argv)
    if args.cmd == "selftest":
        sys.exit(_selftest())
    args.func(args)


if __name__ == "__main__":
    main()
