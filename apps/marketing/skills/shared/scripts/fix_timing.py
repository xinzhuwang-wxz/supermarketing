#!/usr/bin/env python3
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""
fix_timing.py - 基于 SRT 时间戳和 shots.json 的 lines 字段，
重建 storyboard.json 中每个镜头的 duration，
使视频镜头时长与配音/字幕完全对齐。

用法：
  python skills/shared/scripts/fix_timing.py \
    --shots   episodes/ep01/shots.json \
    --srt     episodes/ep01/voice.srt \
    --lines   episodes/ep01/lines.json \
    --storyboard episodes/ep01/storyboard.json   # 原版
    -o        episodes/ep01/storyboard_fixed.json # 输出新版
"""
import argparse
import json
import math
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from artifact_checkpoints import CheckpointError, atomic_output  # noqa: E402


def parse_srt(srt_path: Path) -> list[tuple[float, float, str]]:
    from subtitle_ops import parse_file

    return [(c["start"], c["end"], c["text"]) for c in parse_file(srt_path)]


def _shot_id(shot):
    values = [shot[key] for key in ("id", "shotId", "shot_id", "shotNo", "shot_no") if key in shot]
    if not values:
        return None
    if any(type(value) not in (str, int) or not str(value).strip() for value in values):
        raise ValueError("镜头编号不能为空")
    if len({str(value).strip() for value in values}) > 1:
        raise ValueError("同一镜头的编号不一致")
    return str(values[0]).strip()


def verify_storyboard(shots, storyboard):
    if not isinstance(shots, list) or not isinstance(storyboard, list) or len(shots) != len(storyboard):
        raise ValueError("分镜与镜头清单数量不一致，未写入输出")
    if not all(isinstance(item, dict) for item in shots + storyboard):
        raise ValueError("请逐镜提供镜头和分镜内容")
    ids = [_shot_id(shot) for shot in shots]
    board_ids = [_shot_id(shot) for shot in storyboard]
    if any(ids + board_ids):
        if None in ids or None in board_ids or len(set(ids)) != len(ids):
            raise ValueError("两份清单须提供完整且不重复的镜头编号")
        for idx, (left, right) in enumerate(zip(ids, board_ids), 1):
            if left != right:
                raise ValueError(f"第 {idx} 镜编号不一致，请核对分镜顺序")
    else:
        print("旧清单未提供镜头编号，沿用原顺序，请另行复核镜头对应关系。", file=sys.stderr)
    for idx, (shot, board) in enumerate(zip(shots, storyboard), 1):
        if "lines" in board and board["lines"] != shot.get("lines", []):
            raise ValueError(f"第 {idx} 镜台词编号与分镜不一致")


def aligned_durations(shots, lines, cues, audio_duration=None):
    """Make a contiguous timeline whose dialogue shots start at subtitle cues."""
    if not shots or not cues or len(lines) != len(cues):
        raise ValueError("镜头、台词与字幕须齐全，台词和字幕行数须一致")
    cue_by_id = {}
    previous = 0
    for idx, (line, cue) in enumerate(zip(lines, cues, strict=True), 1):
        if not isinstance(line, dict) or not isinstance(line.get("text"), str):
            raise ValueError(f"第 {idx} 行缺少台词正文")
        if " ".join(line["text"].split()) != " ".join(cue[2].split()):
            raise ValueError(f"第 {idx} 行台词与字幕不一致，请核对原文和顺序")
        if cue[0] < previous:
            raise ValueError(f"第 {idx} 行字幕与前一行重叠或顺序有误")
        previous = cue[1]
        identifier = line.get("id", f"L{idx:02d}")
        if type(identifier) not in (str, int) or not str(identifier).strip():
            raise ValueError(f"第 {idx} 行台词编号无效")
        cue_by_id[identifier] = cue
    if len(cue_by_id) != len(cues):
        raise ValueError("台词编号重复")
    if any(not (0 <= start < end and math.isfinite(end)) for start, end, _ in cues):
        raise ValueError("字幕含无效时间段")
    last_cue_end = max(end for _, end, _ in cues)
    duration = last_cue_end if audio_duration is None else audio_duration
    if not math.isfinite(duration) or duration < last_cue_end:
        raise ValueError("音频总时长不能短于最后一条字幕结束时间")

    boundaries = {0: 0.0, len(shots): duration}
    used = set()
    ordered_ids = list(cue_by_id)
    previous_end = 0.0
    for index, shot in enumerate(shots):
        ids = shot.get("lines", [])
        if not isinstance(ids, list) or any(type(item) not in (str, int) for item in ids):
            raise ValueError(f"第 {index+1} 镜台词编号格式无效")
        if not ids:
            if index > 0 and shots[index - 1].get("lines"):
                boundaries[index] = previous_end
            continue
        if any(line not in cue_by_id or line in used for line in ids) or len(set(ids)) != len(ids):
            raise ValueError(f"第 {index+1} 镜存在未匹配或重复的台词编号")
        if ids != ordered_ids[len(used):len(used) + len(ids)]:
            raise ValueError(f"第 {index+1} 镜台词编号与字幕顺序不一致")
        used.update(ids)
        start = min(cue_by_id[line][0] for line in ids)
        if start < previous_end:
            raise ValueError(f"第 {index+1} 镜的台词与前镜重叠或顺序有误")
        if index:
            boundaries[index] = start
        previous_end = max(cue_by_id[line][1] for line in ids)
    if len(used) != len(cues):
        raise ValueError("部分字幕台词未分配到镜头")

    times = [0] * (len(shots) + 1)
    ordered = sorted(boundaries.items())
    for (first, start), (last, end) in zip(ordered, ordered[1:]):
        for index in range(first, last):
            times[index] = round(1000 * (start + (end - start) * (index - first) / (last - first)))
    times[-1] = round(1000 * duration)
    elapsed = [end - start for start, end in zip(times, times[1:])]
    if any(value <= 0 for value in elapsed):
        raise ValueError("字幕之间没有足够时间容纳无台词镜头，请补充分镜或音频总时长")
    return [value / 1000 for value in elapsed]


def write_storyboard(path, storyboard, durations):
    for shot, duration in zip(storyboard["shots"], durations, strict=True):
        shot["duration"] = duration
    with atomic_output(Path(path), overwrite=False) as staged:
        staged.write_text(json.dumps(storyboard, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已保存：{path}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots",       required=True)
    ap.add_argument("--srt",         required=True)
    ap.add_argument("--lines",       required=True)
    ap.add_argument("--storyboard",  required=True)
    output = ap.add_mutually_exclusive_group(required=True)
    output.add_argument("-o", "--output")
    output.add_argument("--save-revision", action="store_true", help="保存独立的修订稿供预览和下载")
    ap.add_argument("--min-shot-dur", type=float, default=2.5,
                    help="无台词镜头的最小时长（秒），默认2.5")
    ap.add_argument("--gap", type=float, default=0.25,
                    help="行间间隙额外时长（秒），默认0.25")
    ap.add_argument("--align-boundaries", action="store_true", help="按字幕切点生成连续时间线")
    ap.add_argument("--audio-duration", type=float, help="已知的音频总时长（秒），用于保留片尾留白")
    args = ap.parse_args()
    if args.save_revision and not args.align_boundaries:
        ap.error("保存独立修订稿时须按字幕切点对齐")

    shots_data  = json.loads(Path(args.shots).read_text(encoding="utf-8"))
    lines_data  = json.loads(Path(args.lines).read_text(encoding="utf-8"))
    sb_data     = json.loads(Path(args.storyboard).read_text(encoding="utf-8"))
    srt_blocks  = parse_srt(Path(args.srt))

    shots = shots_data.get("shots", [])
    sb_shots = sb_data.get("shots", [])
    verify_storyboard(shots, sb_shots)
    lines_list = lines_data if isinstance(lines_data, list) else lines_data.get("lines", [])
    if args.output and (Path(args.output).exists() or Path(args.output).is_symlink()):
        ap.error("修订稿请保存到新文件，保留原件及手改内容")
    durations = aligned_durations(shots, lines_list, srt_blocks, args.audio_duration)
    if args.align_boundaries or args.audio_duration is not None:
        if args.save_revision:
            import output_paths

            output_paths.OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
            folder = Path(tempfile.mkdtemp(prefix="分镜字幕校时-", dir=output_paths.OUTPUTS_DIR))
            saved = output_paths.validate_output_path(folder / "分镜修订.json")
            write_storyboard(saved, sb_data, durations)
            print(f"修订稿：{saved.relative_to(output_paths.OUTPUTS_DIR.resolve()).as_posix()}")
        else:
            write_storyboard(args.output, sb_data, durations)
        print(f"连续时间线：{len(shots)} 镜，{sum(durations):.3f} 秒")
        return

    print("当前按最小时长和间隔估算，精确校时请使用 --align-boundaries。", file=sys.stderr)
    if not all(math.isfinite(value) and value >= 0 for value in (args.gap, args.min_shot_dur)):
        ap.error("镜头时长和间隔须为有限非负数")
    # 建立 line_id → SRT index 的映射（lines.json 与 SRT 按顺序对应）
    line_id_to_srt: dict[str, int] = {}
    for i, line in enumerate(lines_list):
        lid = line.get("id", f"L{i+1:02d}")
        if i < len(srt_blocks):
            line_id_to_srt[lid] = i

    # 计算每个镜头的 [start, end] 时间
    shot_times: list[tuple[float, float]] = []
    total_audio = srt_blocks[-1][1]

    for shot in shots:
        line_ids = shot.get("lines", [])
        if not line_ids:
            shot_times.append((None, None))   # 无台词，稍后填充
            continue
        valid_srt_idxs = [line_id_to_srt[lid] for lid in line_ids if lid in line_id_to_srt]
        if not valid_srt_idxs:
            shot_times.append((None, None))
            continue
        first_idx = min(valid_srt_idxs)
        last_idx  = max(valid_srt_idxs)
        start = srt_blocks[first_idx][0]
        end   = srt_blocks[last_idx][1] + args.gap
        shot_times.append((start, end))

    # 建立每个镜头的 [start, duration] 时间线
    # 核心思路：有台词的镜头以 SRT 为准；无台词的镜头从上一镜结束播到下一镜开始

    # 第一步：计算每个镜头的 「期望开始时间」（基于最早台词）
    anchor_starts: list[float | None] = [None] * len(shots)
    anchor_ends:   list[float | None] = [None] * len(shots)  # 该镜头最后一句台词结束

    for i, (s, e) in enumerate(shot_times):
        if s is not None:
            anchor_starts[i] = s
            anchor_ends[i]   = e

    # 第二步：用「前一镜结束时间」填充无台词镜头的 anchor_start
    # 同时用「后一镜开始时间」确定结束时间
    for i in range(len(shots)):
        if anchor_starts[i] is None:
            # 找前一个已知结束时间
            prev_end = next((anchor_ends[j] for j in range(i-1, -1, -1) if anchor_ends[j] is not None), None)
            # 找后一个已知开始时间
            nxt_start = next((anchor_starts[j] for j in range(i+1, len(shots)) if anchor_starts[j] is not None), None)

            if prev_end is None:
                anchor_starts[i] = 0.0
            else:
                anchor_starts[i] = prev_end  # 紧接上一镜台词结束

            if nxt_start is None:
                anchor_ends[i] = min(anchor_starts[i] + args.min_shot_dur, total_audio)
            else:
                anchor_ends[i] = nxt_start   # 下一镜台词开始时结束

    # 第三步：计算每个镜头 duration
    durations: list[float] = []
    for i, shot in enumerate(shots):
        line_ids = shot.get("lines", [])
        s_start = anchor_starts[i] or 0.0
        s_end   = anchor_ends[i]

        if line_ids and s_end is not None:
            dur = max(args.min_shot_dur, s_end - s_start)
        elif s_end is not None:
            dur = max(args.min_shot_dur, s_end - s_start)
        else:
            dur = args.min_shot_dur
        durations.append(round(dur, 3))

    # 输出统计
    total_video = sum(durations)
    print(f"重算时长：{len(shots)} 镜，总视频={total_video:.1f}s，音频={total_audio:.1f}s")
    for i, (d, s) in enumerate(zip(durations, shots)):
        lines_str = ",".join(map(str, s.get("lines", []))) or "(无台词)"
        print(f"  shot{i+1:02d} {d:.2f}s  [{lines_str}]")

    write_storyboard(args.output, sb_data, durations)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, CheckpointError) as exc:
        sys.exit(f"分镜修订未保存：{exc}")
