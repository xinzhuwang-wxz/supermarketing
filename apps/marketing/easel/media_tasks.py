"""Local receipts for recovering media from a provider's original task."""
from __future__ import annotations

from contextlib import nullcontext
import hashlib
import hmac
import json
import mimetypes
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from . import media_ownership as ownership
from .file_lock import FileLock
from .harnesses.store import write_json
from .operating_accounts import AccountDirectory
from .recovery import RestoredOutputsUnavailable, require_restored_outputs
from .recovery_fence import require_dispatch, running_writer

RESUME_ID = "SUPERMARKETING_MEDIA_TASK_ID"
TASK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
RECORD_ID = re.compile(r"[0-9a-f]{32}")
DIGEST = re.compile(r"[0-9a-f]{64}")
IDENTITY_FIELDS = ("kind", "provider", "task", "output", "profile", "options")
VIDEO_PROVIDERS = frozenset(("dashscope", "ark", "kling", "openai-compatible", "xhs-maas", "agnes"))
MUSIC_PROVIDERS = frozenset(("dashscope", "suno-compatible"))
IMAGE_FORMATS = frozenset(("png", "jpeg", "webp"))
IMAGE_SUFFIXES = frozenset((".png", ".jpg", ".jpeg", ".webp"))
RETRY = "原任务暂未取回。请检查原供应方配置或稍后继续取回。"
# Stable exit codes from ai_video resume. Never relay provider stderr or credential material.
VIDEO_FAILURES = {
    71: "视频回执缺少原作业编号或编号不符，未下载。请向原服务核对后再检查。",
    72: "原视频作业的服务配置、访问权限或文件位置已变化。请核对原配置，未向新服务提交。",
}
CHANGED = "原产物位置已有不同文件。请先保留或移开该文件，再取回原任务。"
UNAVAILABLE = "原媒体任务记录不可用。"
PENDING = "供应方是否受理、是否计费待核实，已暂停重复提交。"
SUBMISSION_PROVIDERS = VIDEO_PROVIDERS | MUSIC_PROVIDERS | {"apimart", "openai"}


class UnavailableRecord(ValueError):
    pass


def task_record_id(record):
    fields = {field: record[field] for field in IDENTITY_FIELDS}
    identity = json.dumps(fields, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(identity.encode()).hexdigest()[:32]


def is_relative_output(value):
    if not isinstance(value, str) or "\x00" in value:
        return False
    path = Path(value)
    return (bool(path.parts) and not path.anchor and path.as_posix() == value
            and all(not part.startswith((".", "_")) for part in path.parts))


def valid_artifact(artifact):
    if not isinstance(artifact, dict):
        return False
    size, version, digest = (artifact.get(key) for key in ("size", "version", "digest"))
    return (is_relative_output(artifact.get("path")) and type(size) is int and size >= 0
            and isinstance(version, list) and len(version) == 2
            and all(type(timestamp) is int for timestamp in version)
            and isinstance(digest, str) and DIGEST.fullmatch(digest) is not None)


def content_signature(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class MediaTasks:
    def __init__(self, project: Path, outputs: Path, operations: Path):
        self.project = project
        self.outputs = outputs.resolve()
        self.directory = operations / "media-tasks"
        self.accounts = ownership.accounts_for(project, operations)

    def require_outputs(self):
        require_restored_outputs(self.directory.parent, self.outputs)

    def prepare_directory(self):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)

    def path(self, record_id):
        if not RECORD_ID.fullmatch(record_id):
            raise ValueError("找不到原媒体任务。")
        return self.directory / (record_id + ".json")

    def relative(self, target):
        try:
            path = Path(target).resolve().relative_to(self.outputs)
        except (ValueError, RuntimeError):
            raise ValueError("媒体位置必须在原内容项目中。") from None
        if not path.parts or any(part.startswith((".", "_")) for part in path.parts):
            raise ValueError("媒体位置必须在原内容项目中。")
        return path

    def target(self, record):
        relative = Path(record["output"])
        path = self.outputs / relative
        if self.relative(path) != relative:
            raise ValueError("原媒体位置已改变。")
        return path

    def profile(self, configuration):
        self.prepare_directory()
        key = self.directory / "profile.key"
        with FileLock(self.directory / "profile.lock"):
            if not key.exists():
                fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as stream:
                    stream.write(os.urandom(32))
                    stream.flush()
                    os.fsync(stream.fileno())
            private = key.read_bytes()
        if len(private) != 32:
            raise ValueError("原媒体任务的配置校验不可用。")
        return hmac.new(private, json.dumps(configuration).encode(), hashlib.sha256).hexdigest()

    def accept(self, kind, task_id, output, provider, configuration, options, *, generating=None):
        if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
            raise ValueError("缺少有效的原媒体任务 ID。")
        self.check_options(kind, provider, options)
        try:
            relative = self.relative(output)
        except ValueError:
            return None  # Legacy standalone destinations remain outside the content library.
        if kind in ("video", "music") and len(relative.parts) < 2:
            return None
        record = {"kind": kind, "provider": provider, "task": task_id, "output": relative.as_posix(),
                  "profile": self.profile(configuration), "options": options,
                  "owner": ownership.issuer(self.accounts, check=False)}
        record_id = task_record_id(record)
        if generating is not None:
            generating.enter_context(self.worker(record_id))
        with FileLock(self.directory / (record_id + ".state.lock")):
            path = self.path(record_id)
            if path.exists():
                ownership.require_issuer(self.accounts, self.read(record_id))
            else:
                write_json(path, {**record, "id": record_id, "status": "available", "files": []})
        return record_id

    @staticmethod
    def check_options(kind, provider, options):
        if not isinstance(provider, str) or not isinstance(options, dict):
            raise ValueError("原媒体任务的供应方或选项无效。")
        image_format = options.get("format")
        image_format_valid = isinstance(image_format, str) and image_format in IMAGE_FORMATS
        if kind == "detail-image" and provider == "apimart" and image_format_valid:
            return
        if (kind == "image" and provider == "apimart" and image_format_valid
                and isinstance(options.get("model"), str)):
            return
        if (kind == "video" and provider in VIDEO_PROVIDERS
                and options.get("kind") in ("text2video", "image2video")
                and isinstance(options.get("model"), str)):
            return
        if (kind == "music" and provider in MUSIC_PROVIDERS
                and isinstance(options.get("model"), str)):
            return
        raise ValueError("原媒体任务的供应方或选项无效。")

    def read(self, record_id):
        path = self.path(record_id)
        try:
            if path.is_symlink():
                raise ValueError(UNAVAILABLE)
            record = json.loads(path.read_text(encoding="utf-8"))
            if not self.valid_record(record, record_id):
                raise ValueError(UNAVAILABLE)
            return record
        except FileNotFoundError:
            raise
        except (OSError, ValueError, RecursionError):
            raise UnavailableRecord(UNAVAILABLE) from None

    def valid_record(self, record, record_id):
        if not isinstance(record, dict) or record.get("id") != record_id:
            return False
        if not all(isinstance(record.get(key), str) for key in IDENTITY_FIELDS if key != "options"):
            return False
        if not (TASK_ID.fullmatch(record["task"]) and DIGEST.fullmatch(record["profile"])
                and is_relative_output(record["output"])):
            return False
        self.check_options(record["kind"], record["provider"], record.get("options"))
        if task_record_id(record) != record_id:
            return False
        status, files = record.get("status"), record.get("files")
        if status not in ("available", "retryable", "completed") or not isinstance(files, list):
            return False
        if (status == "completed") != bool(files) or not all(is_relative_output(path) for path in files):
            return False
        if "artifacts" not in record:  # Receipts written before per-file digests remain readable.
            return True
        artifacts = record["artifacts"]
        if not isinstance(artifacts, list) or not all(valid_artifact(item) for item in artifacts):
            return False
        return status != "completed" or files == [item["path"] for item in artifacts]

    def verify(self, record_id, kind, task_id, output, provider, configuration, options):
        self.require_outputs()
        try:
            record = self.read(record_id)
            ownership.require_issuer(self.accounts, record, resume_key=record_id)
            valid = (
                kind == record["kind"] and task_id == record["task"] and provider == record["provider"]
                and options == record["options"] and self.outputs / self.relative(output) == self.target(record)
                and hmac.compare_digest(self.profile(configuration), record["profile"])
            )
        except (OSError, ValueError, KeyError):
            valid = False
        if not valid:
            raise ValueError("当前配置或产物位置与原媒体任务不一致。")
        if kind in ("music", "video") and self.resume_destination_conflicts(record):
            raise ValueError(CHANGED)

    def files(self, record, paths):
        target = self.target(record)
        files = []
        for index, path in enumerate(paths, 1):
            relative = self.relative(path)
            current = self.outputs / relative
            if record["kind"] == "detail-image":
                matches = current.parent == target
            elif record["kind"] == "image":
                parent = target.parent if target.suffix else target
                stem = target.stem if target.suffix else "image"
                if not target.suffix or len(paths) > 1:
                    stem = f"{stem}-{record['id'][:12]}-{index:02d}"
                matches = current.parent == parent and current.stem == stem and current.suffix.lower() in IMAGE_SUFFIXES
            else:
                matches = current == target or (not target.suffix and current.with_suffix("") == target)
            if not current.is_file() or not matches:
                raise ValueError("无法确认原任务交付的文件位置。")
            files.append(relative.as_posix())
        if not files:
            raise ValueError("原任务没有可用文件。")
        return files

    def finish(self, record_id, files):
        with FileLock(self.directory / (record_id + ".state.lock")):
            self.require_outputs()
            record = self.read(record_id)
            names = self.files(record, files)
            artifacts = []
            for name in names:
                path = self.outputs / name
                stat = path.stat()
                artifacts.append({"path": name, "size": stat.st_size,
                                  "version": [stat.st_mtime_ns, stat.st_ctime_ns],
                                  "digest": content_signature(path)})
            self.require_outputs()
            write_json(self.path(record_id), {**record, "files": names, "artifacts": artifacts,
                                             "status": "completed"})

    def worker(self, record_id):
        return FileLock(self.directory / (record_id + ".worker.lock"))

    def artifact_replaced(self, record):
        for expected in record.get("artifacts", []):
            path = self.outputs / expected["path"]
            if self.relative(path).as_posix() != expected["path"]:
                return True
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            if not path.is_file() or stat.st_size != expected["size"]:
                return True
            if ([stat.st_mtime_ns, stat.st_ctime_ns] != expected["version"]
                    and content_signature(path) != expected["digest"]):
                return True
        return False

    def public(self, record, *, checking=False):
        status = record["status"]
        files = record["files"]
        message = RETRY if status == "retryable" else ""
        if status == "retryable" and record["kind"] == "video":
            code = record.get("resumeExit")
            if type(code) is int:
                message = VIDEO_FAILURES.get(code, RETRY)
        try:
            if self.resume_destination_conflicts(record):
                status, files, message = "retryable", [], CHANGED
            elif status == "completed":
                self.files(record, [self.outputs / name for name in files])
        except (OSError, ValueError):
            status, files, message = "retryable", [], RETRY
        if checking:
            status = "checking"
        target = Path(record["output"])
        return {"id": record["id"], "kind": record["kind"], "provider": record["provider"],
                "project": target.parts[0], "targetName": target.name if len(target.parts) > 1 else "",
                "status": status, "files": files,
                "message": message if status == "retryable" else ""}

    def resume_destination_conflicts(self, record):
        if self.artifact_replaced(record):
            return True
        if record["kind"] not in ("music", "video") or record["status"] == "completed":
            return False
        target = self.target(record)
        try:
            if target.suffix:
                target.lstat()
                return True
            return any(path == target or path.with_suffix("") == target for path in target.parent.iterdir())
        except FileNotFoundError:
            return False

    def listing(self):
        return self.inventory()["items"]

    def inventory(self, *, readonly=False, account=None, named_only=False):
        self.require_outputs()
        if readonly and (self.directory.is_symlink() or (self.directory / "submissions").is_symlink()):
            raise ValueError(UNAVAILABLE)
        rows = []
        unavailable = 0
        unassigned = 0

        def visible(record):
            nonlocal unassigned
            if named_only and not record.get("owner"):
                return False
            try:
                ownership.record_owner(self.accounts, record, account)
                return True
            except HTTPException:
                if not account and "owner" not in record:
                    unassigned += 1
                return False

        for path in sorted(self.directory.glob("*.json")):
            try:
                if not RECORD_ID.fullmatch(path.stem):
                    raise UnavailableRecord(UNAVAILABLE)
                modified = path.lstat().st_mtime_ns
                record = self.read(path.stem)
                if not visible(record):
                    continue
                lock = self.worker(path.stem)
                if readonly and lock.path.is_symlink():
                    raise UnavailableRecord(UNAVAILABLE)
                if readonly and not lock.path.exists():
                    idle = True
                else:
                    try:
                        idle = lock.acquire(blocking=False)
                    finally:
                        lock.close()
                rows.append((modified, self.public(record, checking=not idle)))
            except FileNotFoundError:
                continue
            except (UnavailableRecord, OSError):
                unavailable += 1
        for path in (self.directory / "submissions").glob("*.json"):
            try:
                pending = _submission_record(path)
                if pending["state"] == "outcome_unknown" and visible(pending):
                    target = Path(pending["output"])
                    if target.parts[0] == "_probe":
                        continue
                    partial = list(pending.get("partialFiles", {}))
                    message = f"已保留 {len(partial)} 张可核验的图片，整批未交付。" if partial else ""
                    rows.append((path.stat().st_mtime_ns, {
                        "id": path.stem, "kind": pending["kind"], "provider": pending["provider"],
                        "project": target.parts[0], "targetName": target.name if len(target.parts) > 1 else "",
                        "files": partial, "status": "outcome_unknown", "message": message + PENDING,
                    }))
            except (OSError, ValueError):
                unavailable += 1
        rows.sort(key=lambda item: item[0], reverse=True)
        self.require_outputs()
        return {"items": [row for _, row in rows], "unavailableCount": unavailable,
                **({"unassignedCount": unassigned} if unassigned else {})}

    def open_partial_image(self, key, index):
        """Open one verified, paid image without promoting an incomplete batch to completed."""
        receipt = self.directory / "submissions" / (key + ".json")
        record = _submission_record(receipt)
        images = record.get("partialFiles", {})
        if record["state"] != "outcome_unknown" or not 0 <= index < len(images):
            raise FileNotFoundError
        name = list(images)[index]
        path = receipt.with_suffix("") / name
        if any(p.is_symlink() for p in (self.directory, receipt.parent, path.parent, path)):
            raise ValueError(CHANGED)
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError(CHANGED)
        source = path.open("rb")
        try:
            info = os.fstat(source.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or hashlib.file_digest(source, "sha256").hexdigest() != images[name]):
                raise ValueError(CHANGED)
            self.require_outputs()
            return source, info.st_size, path
        except BaseException:
            source.close()
            raise

    def open_artifact(self, record, index):
        """Pin an opened file so switching the path cannot change the response."""
        if record["status"] != "completed" or not 0 <= index < len(record["files"]):
            raise FileNotFoundError("原任务没有该产物。")
        name = record["files"][index]
        names = self.files(record, [self.outputs / item for item in record["files"]])
        if names != record["files"]:
            raise ValueError(CHANGED)
        path = self.outputs / name
        source = path.open("rb")
        try:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(CHANGED)
            if "artifacts" in record:
                expected = record["artifacts"][index]
                version = [info.st_mtime_ns, info.st_ctime_ns]
                if info.st_size != expected["size"]:
                    raise ValueError(CHANGED)
                if version != expected["version"]:
                    if hashlib.file_digest(source, "sha256").hexdigest() != expected["digest"]:
                        raise ValueError(CHANGED)
                    current = os.fstat(source.fileno())
                    if (current.st_size, current.st_mtime_ns, current.st_ctime_ns) != (
                        info.st_size, info.st_mtime_ns, info.st_ctime_ns,
                    ):
                        raise ValueError(CHANGED)
            self.require_outputs()
            return source, info.st_size, path
        except BaseException:
            source.close()
            raise

    def command(self, record):
        kind, provider, options = record["kind"], record["provider"], record["options"]
        self.check_options(kind, provider, options)
        if not TASK_ID.fullmatch(record["task"]):
            raise ValueError("原媒体任务 ID 无效。")
        source = self.project / "skills"
        target = str(self.target(record))
        if kind == "video":
            script = source / "shared/scripts/ai_video.py"
            args = ["resume", "--provider", provider, "--task-id", record["task"],
                    "--kind", options["kind"], "--model", options["model"], "--output", target]
        elif kind == "music":
            script = source / "shared/scripts/ai_music.py"
            args = ["resume", "--provider", provider, "--task-id", record["task"],
                    "--model", options["model"], "--output", target]
        elif kind == "image":
            script = source / "shared/scripts/ai_image.py"
            args = ["resume", "--task-id", record["task"], "--output", target,
                    "--format", options["format"], "--model", options["model"]]
        else:
            script = source / "builtin/ecom-details-image/scripts/generate_image.py"
            args = ["--resume-task", record["task"], "--mode", "async", "--format", options["format"],
                    "--output-dir", target]
        # The child checks that the effective provider identity matches the stored receipt before calling GET.
        env_file = self.project / ".env"
        env_args = ["--env-file", str(env_file)] if env_file.is_file() else []
        return [sys.executable, str(script), *args, *env_args, "--poll-interval", "3", "--timeout", "35"]

    def run(self, record_id, lock, command, env, request=None):
        auth = None
        try:
            with running_writer(self.directory.parent):
                if request is not None:
                    try:
                        ownership.record_owner(self.accounts, self.read(record_id), ownership.viewer(self.accounts, request))
                    except HTTPException:
                        return
                    ticket = os.urandom(32).hex()
                    signature = hashlib.sha256(ticket.encode()).hexdigest()
                    path = self.directory / (record_id + "-" + signature + ".resume")
                    with path.open("x", encoding="utf-8") as stream:
                        stream.write(record_id)
                    auth = path
                    env = {**env, "SUPERMARKETING_RESUME_AUTH": ticket}
                self._run(record_id, command, env)
        finally:
            try:
                if auth is not None:
                    auth.unlink(missing_ok=True)
            finally:
                lock.close()

    def _run(self, record_id, command, env):
        try:
            self.require_outputs()
        except RestoredOutputsUnavailable:
            return
        result = None
        try:
            result = subprocess.run(command, cwd=self.project, env=env, timeout=180,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            pass
        finally:
            try:
                with FileLock(self.directory / (record_id + ".state.lock")):
                    self.require_outputs()
                    record = self.read(record_id)
                    if self.public(record)["status"] != "completed":
                        if record["kind"] == "video":
                            record["resumeExit"] = getattr(result, "returncode", None)
                        write_json(self.path(record_id), {**record, "status": "retryable", "files": []})
            except (FileNotFoundError, UnavailableRecord, RestoredOutputsUnavailable):
                pass


def _managed_store():
    project = os.environ.get("EASEL_ROOT")
    if not project:
        return None
    root = Path(project).resolve()
    outputs = Path(os.environ.get("SUPERMARKETING_OUTPUTS_DIR") or root / "outputs")
    return MediaTasks(root, outputs, AccountDirectory(root).root)


def generation_writer():
    store = _managed_store()
    return running_writer(store.directory.parent) if store else nullcontext()


def _submission_id(kind, output, payload_hash):
    key = json.dumps([kind, output, payload_hash]).encode()
    return hashlib.sha256(key).hexdigest()[:32]


def _submission_output(store, path):
    # The existing dialogue probe deliberately writes a private video outside the library.
    resolved = Path(path).resolve()
    if resolved.parent == store.outputs / "_probe" and resolved.name.startswith("probe_") and resolved.suffix == ".mp4":
        return resolved.relative_to(store.outputs).as_posix()
    return store.relative(path).as_posix()


def _submission_record(path):
    if path.is_symlink() or not RECORD_ID.fullmatch(path.stem):
        raise ValueError(UNAVAILABLE)
    data = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or data.get("kind") not in ("image", "video", "music")
            or not isinstance(data.get("provider"), str) or data["provider"] not in SUBMISSION_PROVIDERS
            or not isinstance(data.get("output"), str)
            or not (is_relative_output(data["output"]) or re.fullmatch(r"_probe/probe_[^/\\]+[.]mp4", data["output"]))
            or not isinstance(data.get("payloadHash"), str) or not DIGEST.fullmatch(data["payloadHash"])
            or _submission_id(data["kind"], data["output"], data["payloadHash"]) != path.stem
            or data.get("state") not in ("outcome_unknown", "accepted", "completed")):
        raise ValueError(UNAVAILABLE)
    if "partialFiles" in data:
        images = data["partialFiles"]
        if (data["kind"] != "image" or data["state"] != "outcome_unknown" or not isinstance(images, dict)
                or not all(re.fullmatch(r"image-[0-9]+[.](?:jpg|jpeg|png|webp)", name)
                           and isinstance(digest, str) and DIGEST.fullmatch(digest)
                           for name, digest in images.items())):
            raise ValueError(UNAVAILABLE)
    return data


class MediaSubmission:
    """Link a pre-POST intent to the original GET-only task or a synchronous file receipt."""

    def __init__(self, store, kind, output, provider, configuration, payload):
        store.require_outputs()
        target = _submission_output(store, output)
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        payload_hash = hashlib.sha256(encoded.encode()).hexdigest()
        key = _submission_id(kind, target, payload_hash)
        self.store = store
        self.path = store.directory / "submissions" / (key + ".json")
        self.recovered = None
        self.partial = {}
        self.identity = {"kind": kind, "output": target, "provider": provider,
                         "profile": store.profile(configuration), "payloadHash": payload_hash,
                         "owner": ownership.issuer(store.accounts), "billing": "unconfirmed"}
        target_id = hashlib.sha256(ownership.path_key(target).encode()).hexdigest()
        with FileLock(self.path.parent / ("target-" + target_id + ".lock")):
            if self.path.exists() or self.path.is_symlink():
                record = _submission_record(self.path)
                ownership.require_issuer(store.accounts, record)
                if any(record.get(k) != v for k, v in self.identity.items() if k != "owner"):
                    raise ValueError("供应方配置与原媒体请求不一致，请先核对原任务。")
                self.recovered = self._recover(record)
            else:
                ownership.guard_destination(store.accounts, target, self.identity["owner"])
                if kind == "music" and store.resume_destination_conflicts(
                        {"kind": kind, "status": "available", "output": target}):
                    raise ValueError(CHANGED)
                try:
                    require_dispatch(store.directory.parent)
                except HTTPException as error:
                    raise ValueError(error.detail) from None
                write_json(self.path, {**self.identity, "state": "outcome_unknown"})

    def _recover(self, record):
        if record["state"] == "outcome_unknown":
            count = len(record.get("partialFiles", {}))
            saved = f"已保存 {count} 张图片，可从内容库媒体任务核对。" if count else ""
            raise ValueError(f"{saved}{PENDING} 原请求编号 {self.path.stem}")
        if record["state"] == "accepted":
            key = record.get("recordId")
            if not isinstance(key, str) or not RECORD_ID.fullmatch(key):
                raise ValueError(UNAVAILABLE)
            task = self.store.read(key)
            ownership.require_issuer(self.store.accounts, task)
            if any(task[k] != record[k] for k in ("kind", "provider", "profile", "output")):
                raise ValueError(UNAVAILABLE)
            public = self.store.public(task)
            if public["status"] != "completed":
                raise ValueError(f"原任务已受理，请从内容库的媒体任务接续，未重复提交。编号 {key}")
            return [self.store.outputs / name for name in public["files"]]
        files = record.get("files")
        if not isinstance(files, dict) or not files:
            raise ValueError(UNAVAILABLE)
        paths = []
        for name, signature in files.items():
            path = self.store.outputs / name
            if (_submission_output(self.store, path) != name
                    or not path.is_file() or content_signature(path) != signature):
                raise ValueError(CHANGED)
            paths.append(path)
        return paths

    def accepted(self, record_id):
        if self.identity["output"].startswith("_probe/"):
            return
        if not record_id:
            raise ValueError(UNAVAILABLE)
        if self.store.read(record_id).get("owner", {}) != self.identity["owner"]:
            raise ValueError(UNAVAILABLE)
        write_json(self.path, {**self.identity, "state": "accepted", "recordId": record_id})

    def image_staging(self):
        self.store.require_outputs()
        directory = self.path.with_suffix("")
        if self.identity["kind"] != "image" or any(
                path.is_symlink() for path in (self.store.directory, self.path.parent, directory)):
            raise ValueError(UNAVAILABLE)
        directory.mkdir(mode=0o700, exist_ok=False)
        return directory

    def checkpoint_image(self, path):
        """Pin each decoded synchronous response before processing another paid image."""
        self.store.require_outputs()
        if (path.parent != self.path.with_suffix("") or path.is_symlink() or path.parent.is_symlink()
                or not re.fullmatch(r"image-[0-9]+[.](?:jpg|jpeg|png|webp)", path.name)):
            raise ValueError(UNAVAILABLE)
        self.partial[path.name] = content_signature(path)
        write_json(self.path, {**self.identity, "state": "outcome_unknown", "partialFiles": self.partial})

    def complete_sync(self, paths):
        self.store.require_outputs()
        files = {_submission_output(self.store, path): content_signature(path) for path in paths}
        if not files:
            raise ValueError(UNAVAILABLE)
        if self.partial and list(files.values()) != list(self.partial.values()):
            raise ValueError(CHANGED)
        write_json(self.path, {**self.identity, "state": "completed", "files": files})
        if self.partial:
            directory = self.path.with_suffix("")
            try:
                for name, signature in self.partial.items():
                    path = directory / name
                    if not directory.is_symlink() and not path.is_symlink() and content_signature(path) == signature:
                        path.unlink()
                directory.rmdir()
            except OSError:
                pass  # A complete receipt remains usable if private staging cleanup is interrupted.


def begin_submission(kind, output, provider, configuration, payload):
    store = _managed_store()
    if store is None:
        return None
    try:
        return MediaSubmission(store, kind, output, provider, configuration, payload)
    except OSError:
        raise ValueError("媒体请求或原产物无法核验，已暂停提交。") from None


def require_configured_outputs():
    store = _managed_store()
    if store is not None:
        store.require_outputs()


def record_accepted(kind, task_id, output, provider, configuration, options, *, generating=None):
    store = _managed_store()
    if store is not None:
        return store.accept(kind, task_id, output, provider, configuration, options, generating=generating)


def verify_profile(record_id, kind, task_id, output, provider, configuration, options):
    store = _managed_store()
    if store is None:
        raise ValueError("当前运行环境找不到原媒体任务。")
    store.verify(record_id, kind, task_id, output, provider, configuration, options)


def finish_generation(record_id, files):
    store = _managed_store()
    if record_id and store is not None:
        store.finish(record_id, files)


def artifact_response(source, size, path, range_value):
    mime = mimetypes.guess_type(path)[0] or ""
    if not (mime.startswith(("audio/", "video/")) or mime in ("image/png", "image/jpeg", "image/webp")):
        mime = "application/octet-stream"
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Accept-Ranges": "bytes"}
    start, stop, status = 0, size, 200
    requested = re.fullmatch(r"bytes=(\d{0,20})-(\d{0,20})", range_value.strip())
    if requested and any(requested.groups()):
        low, high = requested.groups()
        if low:
            start = int(low)
            stop = min(size, int(high) + 1) if high else size
        else:
            start = max(0, size - int(high))
        if start >= stop:
            source.close()
            raise HTTPException(416, "原任务文件的读取范围无效。", headers={"Content-Range": f"bytes */{size}"})
        headers["Content-Range"] = f"bytes {start}-{stop - 1}/{size}"
        status = 206
    headers["Content-Length"] = str(stop - start)

    def chunks():
        try:
            source.seek(start)
            remaining = stop - start
            while remaining > 0:
                data = source.read(min(remaining, 65536))
                if not data:
                    break
                remaining -= len(data)
                yield data
        finally:
            source.close()

    return StreamingResponse(chunks(), status_code=status, headers=headers,
                             media_type=mime, background=BackgroundTask(source.close))


def routes(store, environment):
    from . import media_production
    router = APIRouter(prefix="/api/media-tasks")
    router.include_router(media_production.routes(store))

    def require_outputs():
        try:
            store.require_outputs()
        except RestoredOutputsUnavailable as error:
            raise HTTPException(503, str(error)) from None

    @router.get("")
    def listing(request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        try:
            account = ownership.viewer(store.accounts, request)
            result = store.inventory(account=account)
            if ownership.viewer(store.accounts, request) != account:
                raise HTTPException(409, "经营账号已切换，请刷新媒体任务")
            return result
        except RestoredOutputsUnavailable as error:
            raise HTTPException(503, str(error)) from None

    def check_scope(record, request):
        ownership.record_owner(store.accounts, record, ownership.viewer(store.accounts, request))

    def read_for_resume(key, request):
        try:
            record = store.read(key)
            check_scope(record, request)
            return record
        except FileNotFoundError:
            path = store.directory / "submissions" / (key + ".json")
            if path.exists():
                try:
                    check_scope(_submission_record(path), request)
                except (OSError, ValueError):
                    raise HTTPException(409, UNAVAILABLE) from None
                raise HTTPException(409, PENDING) from None
            raise HTTPException(404, "找不到原媒体任务。") from None
        except UnavailableRecord:
            raise HTTPException(409, UNAVAILABLE) from None

    @router.get("/{record_id}/files/{index}")
    def original_file(record_id: UUID, index: int, request: Request):
        require_outputs()
        key = record_id.hex
        try:
            if not store.path(key).exists() and (store.directory / "submissions" / (key + ".json")).exists():
                check_scope(_submission_record(store.directory / "submissions" / (key + ".json")), request)
                source, size, path = store.open_partial_image(key, index)
            else:
                source, size, path = store.open_artifact(read_for_resume(key, request), index)
        except RestoredOutputsUnavailable as error:
            raise HTTPException(503, str(error)) from None
        except FileNotFoundError:
            raise HTTPException(404, "找不到原媒体任务文件。") from None
        except (OSError, ValueError):
            raise HTTPException(409, CHANGED) from None
        return artifact_response(source, size, path, request.headers.get("range", ""))

    @router.post("/{record_id}/resume")
    def resume(record_id: UUID, background: BackgroundTasks, request: Request):
        require_outputs()
        key = record_id.hex
        record = read_for_resume(key, request)
        lock = store.worker(key)
        if not lock.acquire(blocking=False):
            return store.public(record, checking=True)
        keep_lock = False
        try:
            require_outputs()
            record = read_for_resume(key, request)
            item = store.public(record)
            if item["status"] == "completed":
                return item
            try:
                if store.resume_destination_conflicts(record):
                    raise HTTPException(409, CHANGED)
                command = store.command(record)
            except (OSError, ValueError, KeyError):
                raise HTTPException(409, "原媒体任务或产物位置不可恢复。") from None
            env = {**environment(), "EASEL_ROOT": str(store.project),
                   "SUPERMARKETING_OPERATIONS_DIR": str(store.directory.parent),
                   "SUPERMARKETING_OUTPUTS_DIR": str(store.outputs), RESUME_ID: key}
            background.add_task(store.run, key, lock, command, env, request)
            keep_lock = True
            return store.public(record, checking=True)
        finally:
            if not keep_lock:
                lock.close()

    return router
