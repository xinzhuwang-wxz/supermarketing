"""Non-destructive workspace initialization for the two legacy installers."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile

from easel import skills_sync
from easel.file_lock import FileLock


def _junction(path: Path) -> bool:
    if not skills_sync.WINDOWS or not os.path.lexists(path):
        return False
    return getattr(path.lstat(), "st_reparse_tag", None) == stat.IO_REPARSE_TAG_MOUNT_POINT


def _check_file(root: Path, path: Path) -> None:
    if path.is_symlink() or path.resolve() != root / path.relative_to(root):
        raise ValueError(f"目标文件经过链接，已保留原路径：{path}")
    if path.exists() and not path.is_file():
        raise ValueError(f"目标不是普通文件，已保留：{path}")


def _install(path: Path, content: Path | bytes) -> None:
    """Replace one file without writing through existing hard links."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=".workspace-")
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            if isinstance(content, Path):
                with content.open("rb") as source:
                    shutil.copyfileobj(source, stream)
            else:
                stream.write(content)
        if isinstance(content, Path):
            shutil.copymode(content, temporary)
        os.replace(temporary, path)
        if path.stat().st_nlink != 1:
            raise ValueError(f"目标仍有硬链接，请核对：{path}")
    finally:
        temporary.unlink(missing_ok=True)


def _check_links(ws: Path, project: Path):
    for name, relative in skills_sync.WORKSPACE_LINKS.items():
        link, target = ws / name, project / relative
        if target.is_symlink() or target.resolve() != target or (target.exists() and not target.is_dir()):
            raise ValueError(f"项目目录异常，请核对：{target}")
        if os.path.lexists(link):
            if link.resolve() != target or not target.is_dir():
                raise ValueError(f"已有目录或链接指向不同的项目，已保留：{link}")
            if skills_sync.WINDOWS and not _junction(link):
                raise ValueError(f"需要指向本项目的 Junction，已保留：{link}")


def _links(ws: Path, project: Path):
    for relative in skills_sync.WORKSPACE_LINKS.values():
        (project / relative).mkdir(exist_ok=True)
    if skills_sync.WINDOWS:
        problems = skills_sync.ensure_workspace_links(ws)
        if problems:
            raise ValueError("；".join(problems))
    else:
        for name, relative in skills_sync.WORKSPACE_LINKS.items():
            link = ws / name
            if not os.path.lexists(link):
                link.symlink_to(project / relative, target_is_directory=True)
    _check_links(ws, project)


def _documents(project: Path):
    python = project / ".venv" / ("Scripts/python.exe" if skills_sync.WINDOWS else "bin/python")
    quoted = str(project).replace("'", "''")
    change_dir = f"Set-Location -LiteralPath '{quoted}'" if skills_sync.WINDOWS else f'cd "{project}"'
    context = f"""# Easel 项目路径

当前执行引擎：OpenClaw。请在当前引擎授权范围内执行操作。
运行项目脚本前先切换到项目目录。
{change_dir}

Python 绝对路径：{python}
内置技能源：{project / 'skills/builtin'}
共享资源：{project / 'skills/shared'}
产物目录：{project / 'outputs'}
用户素材：{project / 'assets'}
用户画像：{project / 'profiles'}
模型配置由项目设置管理，工作区只保存技能阅读副本。
"""
    yield "CONTEXT.md", context.encode()
    for name in ("AGENTS.md", "SOUL.md"):
        source = project / "agents/workspace" / name
        _check_file(project, source)
        body = source.read_bytes()
        if name == "AGENTS.md":
            body += b"\n\n" + context.encode()
        yield name, body


def sync(workspace: Path, *, docs_only=False):
    project = skills_sync.PROJECT_ROOT.resolve()
    if workspace.is_symlink() or (skills_sync.WINDOWS and _junction(workspace)):
        raise ValueError("工作区根目录是链接，请指定实际目录")
    ws = workspace.resolve()
    protected = (project / "agents/workspace", project / "profiles", project / "outputs")
    if ws == project or ws in project.parents or any(ws == p or p in ws.parents for p in protected):
        raise ValueError("工作区与项目或用户资产目录重叠")
    if not docs_only:
        _check_links(ws, project)
    files = [(dst, src) for src, dst in skills_sync._managed_files(ws)
             if not docs_only or src.suffix == ".md"]
    files.extend((ws / name, content) for name, content in _documents(project))
    manifest = ws / ".easel-managed-files.json"
    lock = ws / ".easel-workspace.lock"
    for path in (manifest, lock, *(dst for dst, _ in files)):
        _check_file(ws, path)
    if lock.exists() and lock.stat().st_nlink != 1:
        raise ValueError("同步锁不能是硬链接")
    with FileLock(lock):
        previous = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else {}
        if not isinstance(previous, dict):
            raise ValueError("同步清单格式错误，已停止")
        if not docs_only:
            _links(ws, project)
        updated = dict(previous)
        changed = kept = 0
        for dst, content in files:
            _check_file(ws, dst)
            relative = dst.relative_to(ws).as_posix()
            desired = (skills_sync._digest(content).hex() if isinstance(content, Path)
                       else hashlib.sha256(content).hexdigest())
            if dst.exists():
                current = skills_sync._digest(dst).hex()
                linked = dst.stat().st_nlink > 1
                if current == desired and not linked:
                    updated[relative] = desired
                    continue
                if current != desired and previous.get(relative) != current:
                    if linked and relative in ("AGENTS.md", "SOUL.md"):
                        # OpenClaw cannot load hardlinked bootstrap files. Keep
                        # their prior bytes in a private, non-executable backup.
                        backup = ws / f".{relative}.{current}.bak"
                        _check_file(ws, backup)
                        if not backup.exists():
                            _install(backup, dst.read_bytes())
                        if skills_sync._digest(backup).hex() != current:
                            raise ValueError(f"引导文件备份不匹配：{backup}")
                    else:
                        kept += 1
                        print(f"保留本地编辑，未覆盖：{relative}", file=sys.stderr)
                        continue
            _install(dst, content)
            updated[relative] = desired
            changed += 1
        if updated != previous:
            _install(manifest, json.dumps(updated, sort_keys=True).encode())
    print(f"✓ 同步 {changed} 个文件，保留 {kept} 个同名本地文件 → {ws}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--docs-only", action="store_true")
    args = parser.parse_args()
    try:
        sync(args.workspace, docs_only=args.docs_only)
    except (ValueError, RuntimeError, OSError) as exc:
        parser.error(str(exc))
