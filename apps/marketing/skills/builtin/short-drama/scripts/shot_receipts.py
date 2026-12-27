"""Bind a short-drama shot to one media submission and its verified original file."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import ai_video
from artifact_checkpoints import file_digest, fingerprint
from easel import media_tasks
from easel.harnesses.store import write_json
from easel.operating_accounts import AccountDirectory
from output_paths import PROJECT_ROOT, OUTPUTS_DIR, validate_output_path


def resolve_media(name, ep):
    if name:
        for path in (Path(name), ep / name, ep.parent.parent / name):
            if path.is_file():
                return path.resolve()


def audio_inputs(shot, lines, clip):
    return fingerprint(
        {
            "idx": shot["idx"],
            "audio_request": shot.get("audio_request"),
            "lines": [line for line in lines if line.get("shot") == shot["idx"]],
        },
        [clip],
    )


def verify_audit(ep, shots, lines, audit):
    """Unaudited local clips can be dubbed, but never inherit a native decision."""
    rows = audit.get("shots", [])
    decisions = {row.get("shot"): row for row in rows}
    if len(decisions) != len(rows) or (audit and audit.get("episode") != shots["episode"]):
        raise ValueError("审计镜号重复或集数不符，请重新运行 dubbing.py audit")
    errors = []
    for shot in shots["shots"]:
        idx = shot["idx"]
        if not shot.get("clip"):
            continue
        row = decisions.get(idx)
        if (
            not row
            and not audit
            and not shot.get("audio_request")
            and not any(line.get("shot") == idx and line.get("speaker") != "旁白" for line in lines)
        ):
            continue
        clip = resolve_media(shot.get("clip"), ep)
        if not row or not clip or row.get("inputs") != audio_inputs(shot, lines, clip):
            errors.append(f"镜{idx} 旧审计缺少依据或片段、台词已变")
        elif row.get("decision") not in ("native", "dub"):
            errors.append(f"镜{idx} 需重生成或复核")
    if errors:
        raise ValueError("；".join(errors) + "。请重新运行 dubbing.py audit")


def _submissions(store, relative):
    for path in (store.directory / "submissions").glob("*.json"):
        try:
            record = media_tasks._submission_record(path)
        except (ValueError, FileNotFoundError):
            continue
        if record["kind"] == "video" and record["output"] == relative:
            yield path.stem, record


def _environment(store):
    return {
        **os.environ,
        "EASEL_ROOT": str(store.project),
        "SUPERMARKETING_OUTPUTS_DIR": str(store.outputs),
        "SUPERMARKETING_OPERATIONS_DIR": str(store.directory.parent),
    }


def _submit(store, command):
    subprocess.run(command, env=_environment(store))


def _resume(store, record):
    key = record["id"]
    lock = store.worker(key)
    if not lock.acquire(blocking=False):
        raise ValueError(f"原任务 {key} 正在处理，请稍后查回")
    try:
        record = store.read(key)
        if record["status"] != "completed" and not store.resume_destination_conflicts(record):
            subprocess.run(store.command(record), env={**_environment(store), media_tasks.RESUME_ID: key})
    finally:
        lock.close()


def _verified_output(store, row, resume, save):
    relative = row["output"]
    target = store.outputs / relative
    if target.is_symlink() or store.relative(target).as_posix() != relative:
        raise ValueError("原镜头输出位置已变化")
    if row.get("submission"):
        key = row["submission"]
        if not media_tasks.RECORD_ID.fullmatch(key):
            raise ValueError("原请求编号无效")
        record = media_tasks._submission_record(store.directory / "submissions" / (key + ".json"))
        if record["kind"] != "video" or record["output"] != relative:
            raise ValueError("原请求的交付位置不符")
        submissions = [(key, record)]
    else:
        submissions = list(_submissions(store, relative))
    if len(submissions) != 1:
        raise ValueError("无法唯一核对原提交，请核实受理和计费，已暂停重复生成")
    key, submission = submissions[0]
    if row.get("submission", key) != key or submission["provider"] != row["provider"]:
        raise ValueError("原镜头提交记录不匹配")
    row["submission"] = key
    save()
    record_id = submission.get("recordId")
    if submission["state"] == "outcome_unknown":
        # A crash can separate MediaTasks.accept() from MediaSubmission.accepted().
        matches = []
        for path in store.directory.glob("*.json"):
            try:
                record = store.read(path.stem)
            except (ValueError, FileNotFoundError):
                continue
            if all(record[k] == submission[k] for k in ("kind", "provider", "profile", "output")):
                matches.append(record["id"])
        if len(matches) == 1:
            record_id = matches[0]
    if submission["state"] == "accepted" or record_id:
        if not record_id or record_id != row.get("recordId", record_id):
            raise ValueError("原镜头受理记录不匹配")
        task = store.read(record_id)
        if any(task[k] != submission[k] for k in ("kind", "provider", "profile", "output")) or (
            task["options"] != {"kind": "image2video", "model": row["model"]}
        ):
            raise ValueError("原任务与生成配置不匹配")
        row["recordId"] = record_id
        save()
        if resume and task["status"] != "completed":
            _resume(store, task)
            task = store.read(record_id)
        if store.public(task)["status"] != "completed":
            raise ValueError(f"请接续原媒体任务 {record_id}，已暂停重新提交")
        signatures = {a["path"]: a["digest"] for a in task.get("artifacts", [])}
    elif submission["state"] == "completed":
        signatures = submission.get("files", {})
    else:
        raise ValueError(f"原请求 {key} 受理结果未知，请核实原任务和计费")
    signature = file_digest(target)
    if signatures != {relative: signature} or signature != row.get("signature", signature):
        raise ValueError("原片摘要已变化或缺失，已保留现有文件")
    ai_video.verify_downloaded_video(ai_video.require_video_decoder(), target)
    row["signature"] = signature
    save()
    return target


def journal(ep, idx):
    store = media_tasks.MediaTasks(PROJECT_ROOT, OUTPUTS_DIR, AccountDirectory(PROJECT_ROOT).root)
    relative = store.relative(ep).as_posix()
    return store, store.directory.parent / "short-drama" / fingerprint({"episode": relative}) / f"{idx}.json"


def bind_selection(ep, operation, plan):
    """A confirmed regeneration ID cannot expand to more billable shots on replay."""
    _, state = journal(ep, plan[0][0])
    path = state.parent / ("selection-" + fingerprint({"id": operation}) + ".json")
    selected = {"operation": operation, "shots": [idx for idx, *_ in plan]}
    if path.is_symlink() or (path.exists() and json.loads(path.read_bytes()) != selected):
        raise ValueError("原重生编号的镜号范围不一致，请按原镜号查回")
    if not path.exists():
        write_json(path, selected)


def process_shot(ep, shots, lines, shot, frame, prompt, provider, model, ratio, operation, old_status):
    """Called under the episode writer lock. A second call can only read/GET an existing intent."""
    idx = shot["idx"]
    store, state = journal(ep, idx)
    store.require_outputs()
    folder = ep / "shots"
    relative = store.relative(ep).as_posix()
    if state.is_symlink() or folder.is_symlink():
        raise ValueError("镜头目录或回执位置异常")
    history = json.loads(state.read_text(encoding="utf-8")) if state.exists() else {}
    if state.exists() and (
        not isinstance(history, dict)
        or not isinstance(history.get("active"), str)
        or not isinstance(history.get(history["active"]), dict)
    ):
        raise ValueError("原镜头回执不完整，须先核对任务和计费")
    active = history.get("active")
    if active and operation and active != operation and not history[active].get("adopted"):
        raise ValueError(f"原操作 {active} 尚待核对，请先用原编号接续")
    previous = resolve_media(shot.get("clip"), ep)
    if not operation and active:
        operation = active
    operation = operation or "initial"
    if active and operation in history and active != operation:
        raise ValueError("已有更新的镜头，保留当前版本，请从原操作记录核对旧片")
    if not history and not previous:
        legacy = folder / f"clip_{idx:02d}.mp4"
        if (
            shot.get("clip")
            or old_status in {"done", "failed", "running"}
            or legacy.exists()
            or any(folder.glob(f"clip_{idx:02d}_*.mp4"))
            or any(_submissions(store, store.relative(legacy).as_posix()))
        ):
            raise ValueError("存在旧镜头记录。请先查回原任务并核对后填写 clip，勿重复付费")
    duration = shot.get("gen_duration") or shot.get("target_duration")
    duration = int(float(duration)) if duration else None

    def inputs():
        return fingerprint(
            {
                "episode": relative,
                "shot": idx,
                "prompt": prompt,
                "provider": provider,
                "model": model,
                "ratio": ratio,
                "duration": duration,
                "audio": "auto",
                "lines": [line for line in lines if line.get("shot") == idx],
            },
            [frame],
        )

    def save():
        write_json(state, history)

    def unchanged():
        current = json.loads((ep / "shots.json").read_text(encoding="utf-8"))
        source = ep / "lines.json"
        actual = json.loads(source.read_text(encoding="utf-8")).get("lines", []) if source.exists() else []
        if current != shots or lines != actual:
            raise ValueError("分镜或台词已变化，保留手改与原操作记录")
        if inputs() != row["inputs"]:
            raise ValueError("输入与原操作不一致。请用原输入查回，已完成的镜头如需重生请确认新编号")

    first = operation not in history
    if first:
        target = validate_output_path(folder / f"clip_{idx:02d}_{uuid4().hex}.mp4")
        row = dict(
            inputs=inputs(),
            provider=provider,
            model=model,
            output=store.relative(target).as_posix(),
            previous=shot.get("clip"),
            previousDigest=file_digest(previous) if previous else None,
        )
        history["active"] = operation
        history[operation] = row
        unchanged()
        folder.mkdir(parents=True, exist_ok=True)
        command = [
            sys.executable,
            str(Path(ai_video.__file__).resolve()),
            "image2video",
            "--image",
            str(frame),
            "--prompt",
            prompt,
            "--provider",
            provider,
            "--audio",
            "auto",
            "--ratio",
            ratio,
            "-o",
            str(target),
        ]
        if duration is not None:
            command += ["--duration", str(duration)]
        if model:
            command += ["--model", model]
        save()
        _submit(store, command)
    else:
        row = history[operation]
        unchanged()
    if (store.outputs / row["output"]).parent != folder:
        raise ValueError("回执中的视频位置与剧集不一致")
    target = _verified_output(store, row, resume=not first, save=save)
    unchanged()
    if shot.get("clip") != str(target):
        if (
            row.get("adopted")
            or row["previous"] != shot.get("clip")
            or row["previousDigest"] != (file_digest(previous) if previous else None)
        ):
            raise ValueError("当前镜头已手动修改，请核对现有版本和原操作")
        shot["clip"] = str(target)
        write_json(ep / "shots.json", shots)
    row["adopted"] = True
    save()
    print(f"镜{idx} 操作 {operation}，原任务 {row.get('recordId', row['submission'])} → {target}")
