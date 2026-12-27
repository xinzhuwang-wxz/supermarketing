#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""Easel 素材管理 — outputs/ 产物的确定性索引 / 检索 / 归档 / 标签。

把有副作用、需状态一致的文件操作从 LLM 手动 find/grep/mv/改 JSON 固化为代码。

子命令:
  scan      扫描 outputs/ 生成或更新索引（路径/日期/平台/类型/大小/标签）
  search    按 日期范围 / 平台 / 类型 / 关键词 / 标签 检索
  archive   按 日期/平台/类型 归档产物（默认 dry-run，--apply 才移动；幂等）
  tag       给产物打 / 删标签，维护 tags.json
  list      输出素材清单
  report    输出统计报告（按类型 / 平台 / 日期分布）

状态文件（均在 outputs/ 根，原子写入：临时文件 + os.replace）:
  INDEX.json   文件索引
  tags.json    路径 -> 标签列表

设计约束:
  - 删除 / 移动类操作默认 dry-run，仅打印将影响的文件；加 --apply 才真正执行
  - 移动幂等：目标已存在（且内容一致）则跳过；source==target 跳过
  - 缺目录 / 文件时友好处理不崩
纯 stdlib，python3.11。
"""
import argparse
from collections import Counter
from pathlib import Path
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta

# ---- 平台 / 类型识别规则 ----------------------------------------------------
PLATFORMS = ["xiaohongshu", "weibo", "douyin", "zhihu", "wechat", "x", "toutiao"]
PLATFORM_ALIASES = {
    "小红书": "xiaohongshu", "xhs": "xiaohongshu",
    "微博": "weibo", "wb": "weibo",
    "抖音": "douyin", "dy": "douyin",
    "知乎": "zhihu",
    "公众号": "wechat", "weixin": "wechat", "微信": "wechat",
    "twitter": "x", "推特": "x",
    "今日头条": "toutiao", "头条": "toutiao", "头条号": "toutiao", "tt": "toutiao",
}
EXT_TYPE = {
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image",
    ".gif": "image", ".svg": "image",
    ".mp4": "video", ".mov": "video", ".avi": "video", ".mkv": "video",
    ".mp3": "audio", ".wav": "audio", ".m4a": "audio",
    ".md": "text", ".txt": "text", ".json": "text", ".csv": "text",
    ".html": "text", ".pdf": "text",
}
# 文件名 / 路径关键词细化类型
TYPE_HINTS = [
    ("card", "card"), ("卡片", "card"),
    ("poster", "poster"), ("海报", "poster"),
    ("script", "script"), ("脚本", "script"),
    ("note", "note"), ("笔记", "note"),
]
DATE_RE = re.compile(r"(20\d{2})[-_]?(\d{2})[-_]?(\d{2})")


def eprint(*a):
    print(*a, file=sys.stderr)


def _sync_dir(directory):
    if os.name == "posix":
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def atomic_write_json(path, data):
    """临时文件 + os.replace 原子写入。"""
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".asset-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        _sync_dir(d)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def load_json(path, default):
    path = Path(path)
    if path.is_symlink():
        raise ValueError(f"状态文件不能是符号链接：{path}")
    if not path.exists():
        return default
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"状态文件格式异常：{path}")
    if path.name == "tags.json" and any(
            not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags)
            for tags in data.values()):
        raise ValueError("标签记录格式异常")
    return data


def detect_platform(relpath):
    low = relpath.lower()
    # CJK 别名用子串匹配（无分隔符）
    for alias, canon in PLATFORM_ALIASES.items():
        if not re.search(r"[a-z]", alias) and alias in relpath:
            return canon
    # 拉丁平台名 / 别名按 token 精确匹配（避免 "x" 命中 "xhs" 等子串误判）
    tokens = set(re.split(r"[^a-z0-9]+", low))
    for alias, canon in PLATFORM_ALIASES.items():
        if re.search(r"[a-z]", alias) and alias.lower() in tokens:
            return canon
    for p in PLATFORMS:
        if p in tokens:
            return p
    # 长名（>=4 字符）再退回子串匹配
    for p in PLATFORMS:
        if len(p) >= 4 and p in low:
            return p
    return "unknown"


def detect_type(relpath):
    low = relpath.lower()
    for hint, t in TYPE_HINTS:
        if hint in low:
            return t
    ext = os.path.splitext(relpath)[1].lower()
    return EXT_TYPE.get(ext, "other")


def detect_date(relpath, mtime):
    m = DATE_RE.search(os.path.basename(relpath)) or DATE_RE.search(relpath)
    if m:
        y, mo, d = m.groups()
        try:
            datetime(int(y), int(mo), int(d))
            return f"{y}-{mo}-{d}"
        except ValueError:
            pass
    return datetime.fromtimestamp(mtime).strftime("%Y-%m-%d")


def index_path(root):
    return os.path.join(root, "INDEX.json")


def tags_path(root):
    return os.path.join(root, "tags.json")


# 索引 / 归档时忽略的状态文件与隐藏项
IGNORE_NAMES = {"INDEX.json", "tags.json", ".gitkeep"}


def is_asset(root, full):
    """Never index or move workbench state, hidden items or linked targets."""
    base = Path(os.path.abspath(root))
    item = Path(os.path.abspath(full))
    if not item.is_relative_to(base):
        return False
    rel = item.relative_to(base)
    root = base.resolve()
    return bool(rel.parts) and (
        root / rel == item.resolve()
        and rel.parts[0].lower() not in {"analytics", "wechat", "publish-log.json", "follower-log.json"}
        and not any(part.startswith((".", "_")) for part in rel.parts)
        and rel.name not in IGNORE_NAMES
    )


def iter_files(root, start=None):
    for dirpath, dirnames, filenames in os.walk(start or root):
        dirnames[:] = [d for d in dirnames if is_asset(root, os.path.join(dirpath, d))]
        for fn in filenames:
            full = os.path.join(dirpath, fn)
            if is_asset(root, full) and os.path.isfile(full):
                yield full


def build_entry(root, full, tags_map):
    rel = os.path.relpath(full, root)
    try:
        st = os.stat(full)
    except OSError:
        return None
    return {
        "path": rel,
        "topic": rel.split(os.sep)[0] if os.sep in rel else "",
        "date": detect_date(rel, st.st_mtime),
        "platform": detect_platform(rel),
        "type": detect_type(rel),
        "size": st.st_size,
        "mtime": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
        "tags": sorted(tags_map.get(rel, [])),
    }


# ---- scan -------------------------------------------------------------------
def cmd_scan(args):
    root = args.root
    if not os.path.isdir(root):
        eprint(f"[error] 目录不存在: {root}")
        return 1
    tags_map = load_json(tags_path(root), {})
    entries = []
    for full in iter_files(root):
        e = build_entry(root, full, tags_map)
        if e:
            entries.append(e)
    entries.sort(key=lambda x: (x["date"], x["path"]), reverse=True)
    idx = {
        "version": 1,
        "updated": datetime.now().isoformat(timespec="seconds"),
        "root": root,
        "count": len(entries),
        "files": entries,
    }
    atomic_write_json(index_path(root), idx)
    total = sum(e["size"] for e in entries)
    print(f"已索引 {len(entries)} 个文件，共 {total / 1024 / 1024:.2f} MB -> {index_path(root)}")
    return 0


def load_index(root, auto=True):
    idx = load_json(index_path(root), None)
    if idx is None:
        if auto:
            eprint("[info] 索引不存在，自动执行 scan …")
            tags_map = load_json(tags_path(root), {})
            entries = [e for e in (build_entry(root, f, tags_map)
                                   for f in iter_files(root)) if e]
            return {"files": entries}
        return {"files": []}
    return idx


# ---- search / list ----------------------------------------------------------
def _date_bounds(spec):
    """把 today/this-week/this-month/YYYY-MM/YYYY-MM-DD 转成 (lo, hi) 闭区间字符串。"""
    today = datetime.now().date()
    if spec == "today":
        s = today.isoformat()
        return s, s
    if spec == "this-week":
        lo = today - timedelta(days=today.weekday())
        return lo.isoformat(), today.isoformat()
    if spec == "this-month":
        return today.replace(day=1).isoformat(), today.isoformat()
    if re.fullmatch(r"20\d{2}-\d{2}", spec):
        return spec + "-01", spec + "-31"
    if re.fullmatch(r"20\d{2}-\d{2}-\d{2}", spec):
        return spec, spec
    return None, None


def filter_entries(entries, args):
    out = [e for e in entries if is_asset(args.root, os.path.join(args.root, e["path"]))]
    if getattr(args, "platform", None):
        out = [e for e in out if e["platform"] == args.platform]
    if getattr(args, "type", None):
        out = [e for e in out if e["type"] == args.type]
    if getattr(args, "date", None):
        lo, hi = _date_bounds(args.date)
        if lo:
            out = [e for e in out if lo <= e["date"] <= hi]
    if getattr(args, "since", None):
        out = [e for e in out if e["date"] >= args.since]
    if getattr(args, "until", None):
        out = [e for e in out if e["date"] <= args.until]
    if getattr(args, "tag", None):
        want = [t.strip() for t in args.tag.split(",") if t.strip()]
        out = [e for e in out if all(t in e["tags"] for t in want)]
    if getattr(args, "query", None):
        q = args.query.lower()
        scored = []
        for e in out:
            score = 0
            if q in os.path.basename(e["path"]).lower():
                score += 3
            elif q in e["path"].lower():
                score += 2
            if any(q in t.lower() for t in e["tags"]):
                score += 1
            # 文本文件内容匹配
            if e["type"] in ("text", "script", "note"):
                full = os.path.join(args.root, e["path"])
                try:
                    with open(full, encoding="utf-8", errors="ignore") as f:
                        if q in f.read().lower():
                            score += 2
                except OSError:
                    pass
            if score > 0:
                scored.append((score, e))
        scored.sort(key=lambda x: (-x[0], x[1]["path"]))
        return [e for _, e in scored]
    return out


def _print_table(entries):
    if not entries:
        print("（无匹配项）")
        return
    print(f"{'日期':<11} {'平台':<12} {'类型':<7} {'大小':>8}  路径")
    for e in entries:
        kb = f"{e['size'] / 1024:.0f}K"
        tags = " ".join("#" + t for t in e["tags"])
        line = f"{e['date']:<11} {e['platform']:<12} {e['type']:<7} {kb:>8}  {e['path']}"
        if tags:
            line += f"  {tags}"
        print(line)


def cmd_search(args):
    idx = load_index(args.root)
    res = filter_entries(idx["files"], args)
    print(f"找到 {len(res)} 个匹配项：")
    _print_table(res)
    return 0


def cmd_list(args):
    idx = load_index(args.root)
    res = filter_entries(idx["files"], args)
    total = sum(e["size"] for e in res)
    print(f"素材清单（{args.root}）：{len(res)} 个文件，{total / 1024 / 1024:.2f} MB")
    _print_table(res)
    return 0


# ---- report -----------------------------------------------------------------
def cmd_report(args):
    idx = load_index(args.root)
    entries = idx["files"]
    if not entries:
        print("（无素材）")
        return 0

    def group(key):
        d = {}
        for e in entries:
            d.setdefault(e[key], []).append(e)
        return d

    total = len(entries)
    print(f"# 素材统计（{args.root}）— 共 {total} 个文件\n")
    print("## 按类型")
    for t, es in sorted(group("type").items(), key=lambda x: -len(x[1])):
        print(f"  {t:<8} {len(es):>4}  ({len(es) * 100 // total}%)")
    print("\n## 按平台")
    for p, es in sorted(group("platform").items(), key=lambda x: -len(x[1])):
        latest = max(e["date"] for e in es)
        print(f"  {p:<12} {len(es):>4}  最近 {latest}")
    print("\n## 按日期（近 14 天有产出的）")
    bydate = group("date")
    for d in sorted(bydate, reverse=True)[:14]:
        print(f"  {d}  {len(bydate[d]):>3}")
    return 0


# ---- tag --------------------------------------------------------------------
def cmd_tag(args):
    root = args.root
    tp = tags_path(root)
    tags_map = load_json(tp, {})
    rel = os.path.relpath(args.path, root) if os.path.isabs(args.path) else os.path.normpath(args.path)
    full = os.path.join(root, rel)
    if not is_asset(root, full) or not os.path.isfile(full):
        eprint(f"[error] 请选择内容库中的普通素材文件: {full}")
        return 1
    idx = load_json(index_path(root), None)
    cur = set(tags_map.get(rel, []))
    add = [t.strip() for t in (args.add or "").split(",") if t.strip()]
    rm = [t.strip() for t in (args.remove or "").split(",") if t.strip()]
    cur |= set(add)
    cur -= set(rm)
    if cur:
        tags_map[rel] = sorted(cur)
    else:
        tags_map.pop(rel, None)
    atomic_write_json(tp, tags_map)
    # 同步进索引（若存在）
    if idx:
        for e in idx["files"]:
            if e["path"] == rel:
                e["tags"] = sorted(cur)
        atomic_write_json(index_path(root), idx)
    print(f"{rel} 标签: {' '.join('#' + t for t in sorted(cur)) or '（无）'}")
    return 0


# ---- archive ----------------------------------------------------------------
def _same_file(a, b):
    try:
        if os.path.samefile(a, b):
            return True
    except OSError:
        pass
    try:
        if os.path.getsize(a) != os.path.getsize(b):
            return False
        with open(a, "rb") as fa, open(b, "rb") as fb:
            return fa.read() == fb.read()
    except OSError:
        return False


MOVE_INTENT = ".asset-move.json"


def _identity(path):
    stat = path.stat()
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]


def _complete_move(root, intent, tags, references):
    """Resume only this hard-link move, without adopting a replacement file or a new reference."""
    old, new = (Path(intent[key]) for key in ("source", "target"))
    if (old.is_absolute() or new.is_absolute() or not old.parts or ".." in old.parts
            or DATE_RE.fullmatch(old.parts[0].replace("-", ""))):
        raise ValueError("原始归档路径异常")
    stamp = detect_date(str(old), intent["identity"][3] / 1_000_000_000)
    expected = Path(stamp) / detect_platform(str(old)) / detect_type(str(old)) / old.name
    if new != expected:
        raise ValueError("待恢复归档目标与原件不符")
    src, dst = root / old, root / new
    for path in (src, dst):
        if not is_asset(root, path):
            raise ValueError("待恢复路径越界或已受保护")
        if path.exists() and (not path.is_file() or _identity(path) != intent["identity"]):
            raise ValueError(f"归档文件已变化，请核对两个原件：{src}、{dst}")
    if src.exists():
        if src.resolve() in references or (root / old.parts[0] / ".easel.json").is_file():
            raise ValueError(f"原件现已被引用，请先核对归档：{src}")
        if not dst.exists():
            os.link(src, dst)
        if not os.path.samefile(src, dst) or _identity(dst) != intent["identity"]:
            raise ValueError("归档链接已变化，保留原件")
        _sync_dir(dst.parent)
        os.unlink(src)
        _sync_dir(src.parent)
    elif not dst.exists():
        raise ValueError("归档两端均缺失，请核对原件")
    previous = tags.pop(intent["source"], [])
    if previous:
        tags[intent["target"]] = sorted(set(previous) | set(tags.get(intent["target"], [])))
        atomic_write_json(tags_path(root), tags)


def _finish_archive(args):
    cmd_scan(args)
    root = Path(args.root)
    (root / MOVE_INTENT).unlink(missing_ok=True)
    _sync_dir(root)
    return 0


def cmd_archive(args):
    root = Path(args.root)
    if not root.is_dir():
        raise ValueError(f"目录不存在: {root}")
    from easel.manuscripts import Manuscripts
    calendar = root / "_schedule.json"
    schedule = json.loads(calendar.read_text(encoding="utf-8")) if calendar.exists() else []
    if not isinstance(schedule, list):
        raise ValueError("日历格式异常")
    references = Manuscripts(root).media_references(schedule)
    pending = load_json(root / MOVE_INTENT, None)
    if args.keep_original and not pending:
        raise ValueError("没有待中止的归档")
    if pending is not None:
        if not args.apply:
            raise ValueError("上次归档中断，请按原范围执行 archive --apply 恢复")
        src = root / pending["source"]
        if args.path and not src.resolve().is_relative_to((root / args.path).resolve()):
            raise ValueError("上次归档中断，请先按原范围恢复")
        if args.keep_original:
            if not is_asset(root, src) or not src.is_file() or _identity(src) != pending["identity"]:
                raise ValueError("原件缺失或已改变，请核对两端文件和标签")
            print("已选择保留原件，两端文件均不删除。请核对是否有重复文件")
            return _finish_archive(args)
        _complete_move(root, pending, load_json(tags_path(root), {}), references)
        print(f"已恢复归档：{pending['source']} -> {pending['target']}")
        if args.path and (root / args.path).resolve() == src.resolve():
            return _finish_archive(args)
    return archive_assets(args, references)


def archive_assets(args, references):
    root = args.root
    tags_map = load_json(tags_path(root), {})
    # 收集待归档文件
    if args.path:
        src_full = args.path if os.path.isabs(args.path) else os.path.join(root, args.path)
        if not is_asset(root, src_full) or not os.path.exists(src_full):
            eprint(f"[error] 请选择内容库中的普通素材路径: {src_full}")
            return 1
        if os.path.isdir(src_full):
            candidates = list(iter_files(root, src_full))
        else:
            candidates = [src_full]
    else:
        candidates = list(iter_files(root))

    plans = []  # (src, dst, status)
    for src in candidates:
        rel = os.path.relpath(src, root)
        # 已经在 日期/平台/类型 结构里的跳过（首段是日期）
        first = rel.split(os.sep)[0]
        if DATE_RE.fullmatch(first.replace("-", "")):
            continue
        e = build_entry(root, src, tags_map)
        if not e:
            continue
        dst = os.path.join(root, e["date"], e["platform"], e["type"], os.path.basename(src))
        if (not is_asset(root, dst) or Path(src).resolve() in references
                or (Path(root) / first / ".easel.json").is_file()):
            plans.append((src, dst, "skip-protected"))
        elif os.path.abspath(src) == os.path.abspath(dst):
            plans.append((src, dst, "skip-same-path"))
        elif os.path.exists(dst):
            if _same_file(src, dst):
                plans.append((src, dst, "skip-exists-identical"))
            else:
                plans.append((src, dst, "conflict-exists-differ"))
        else:
            plans.append((src, dst, "move"))

    targets = Counter(os.path.normcase(dst) for _, dst, status in plans if status == "move")
    plans = [(src, dst, "conflict-exists-differ" if status == "move" and
              targets[os.path.normcase(dst)] > 1 else status) for src, dst, status in plans]
    moves = [p for p in plans if p[2] == "move"]
    conflicts = [p for p in plans if p[2] == "conflict-exists-differ"]
    skips = [p for p in plans if p[2].startswith("skip")]

    mode = "APPLY" if args.apply else "DRY-RUN"
    print(f"[{mode}] 归档计划：{len(moves)} 移动，{len(conflicts)} 冲突，{len(skips)} 跳过")
    for src, dst, _ in moves:
        print(f"  MOVE  {os.path.relpath(src, root)}  ->  {os.path.relpath(dst, root)}")
    for src, dst, _ in conflicts:
        print(f"  CONFLICT  {os.path.relpath(src, root)}  目标路径冲突，保留原件")
    for src, _, status in skips:
        if status == "skip-protected":
            print(f"  SKIP  {os.path.relpath(src, root)}  已纳入项目、已被引用或目标受保护，保留原件")

    if not args.apply:
        if moves:
            print("\n以上为预览。确认后加 --apply 执行。")
        return 0

    done = 0
    for src, dst, _ in moves:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        intent = {"source": os.path.relpath(src, root), "target": os.path.relpath(dst, root),
                  "identity": _identity(Path(src))}
        atomic_write_json(Path(root) / MOVE_INTENT, intent)
        _complete_move(Path(root), intent, tags_map, references)
        done += 1
    print(f"已移动 {done} 个文件。重新扫描索引 …")
    return _finish_archive(args)


# ---- CLI --------------------------------------------------------------------
def build_parser():
    p = argparse.ArgumentParser(
        prog="assets.py",
        description="Easel 素材管理：scan/search/archive/tag/list/report。",
    )
    p.add_argument("--root", default=os.environ.get("SUPERMARKETING_OUTPUTS_DIR") or "outputs", help="产物根目录（默认 outputs）")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("scan", help="扫描并生成 / 更新索引")

    def add_filters(sp):
        sp.add_argument("--platform", choices=PLATFORMS, help="按平台筛选")
        sp.add_argument("--type", help="按类型筛选 image/video/text/card/poster/script/note")
        sp.add_argument("--date", help="日期：today/this-week/this-month/YYYY-MM/YYYY-MM-DD")
        sp.add_argument("--since", help="起始日期 YYYY-MM-DD（含）")
        sp.add_argument("--until", help="结束日期 YYYY-MM-DD（含）")
        sp.add_argument("--tag", help="按标签筛选，逗号分隔（需全部命中）")

    sp = sub.add_parser("search", help="按条件检索")
    sp.add_argument("query", nargs="?", help="关键词（文件名 / 内容 / 标签）")
    add_filters(sp)

    sp = sub.add_parser("list", help="输出素材清单")
    add_filters(sp)

    sub.add_parser("report", help="输出统计报告")

    sp = sub.add_parser("tag", help="给产物打 / 删标签")
    sp.add_argument("path", help="目标文件（相对 root 或绝对路径）")
    sp.add_argument("--add", help="要添加的标签，逗号分隔")
    sp.add_argument("--remove", help="要删除的标签，逗号分隔")

    sp = sub.add_parser("archive", help="按 日期/平台/类型 归档（默认 dry-run）")
    sp.add_argument("path", nargs="?", help="指定文件 / 目录，缺省归档整个 root")
    sp.add_argument("--apply", action="store_true", help="真正执行移动（缺省仅预览）")
    sp.add_argument("--keep-original", action="store_true", help="中止未完成的归档并保留两端文件")

    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    dispatch = {
        "scan": cmd_scan, "search": cmd_search, "list": cmd_list,
        "report": cmd_report, "tag": cmd_tag, "archive": cmd_archive,
    }
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
    from easel.manuscripts import Manuscripts, Missing
    try:
        root = Path(args.root)
        if not root.is_dir():
            raise ValueError(f"目录不存在: {root}")
        if args.cmd in ("scan", "tag") or (args.cmd == "archive" and args.apply):
            lock = Manuscripts(root).media_lock()
            if lock.path.is_symlink() or lock.path.parent.is_symlink():
                raise ValueError("稿件锁路径异常")
            with lock:
                if args.cmd != "archive" and (root / MOVE_INTENT).exists():
                    raise ValueError("上次归档中断，请先按原范围执行 archive --apply 恢复")
                return dispatch[args.cmd](args)
        return dispatch[args.cmd](args)
    except (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError, AttributeError, RuntimeError, Missing) as exc:
        eprint(f"[error] 请核对素材、稿件引用及文件状态：{exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
