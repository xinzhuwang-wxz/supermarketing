#!/usr/bin/env python3
"""Process entry for the installed biliup distribution's stream_gears SDK.

The SDK uploads once; the caller remains responsible for reading back the result.
Keeping it in a subprocess preserves upload cancellation and interpreter ownership.
"""
from __future__ import annotations

import argparse
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import sys


def biliup_command() -> list[str]:
    """Return the current Python's owned upload entry, independent of shell PATH."""
    return [sys.executable, str(Path(__file__).resolve())]


def biliup_available() -> bool:
    try:
        import stream_gears
    except ImportError:
        return False
    return callable(getattr(stream_gears, 'upload', None))


def upload_once(args) -> None:
    """Submit local files through the maintained SDK without automatic retries."""
    for value, label in ((args.video, '视频'), (args.cookie, 'cookie')):
        if not Path(value).is_file():
            raise ValueError(f'{label} 文件不存在')
    if args.cover and not Path(args.cover).is_file():
        raise ValueError('封面文件不存在')
    import stream_gears
    stream_gears.upload(
        video_path=[args.video], cookie_file=args.cookie, title=args.title,
        tid=args.tid, tag=args.tag, copyright=args.copyright, source=args.source,
        desc=args.desc, cover=args.cover, dtime=args.dtime, proxy=args.proxy,
    )


def main(argv: list[str] | None = None) -> int:
    try:
        sdk_version = version('biliup')
    except PackageNotFoundError:
        sdk_version = 'not installed'
    sdk_banner = f'biliup SDK {sdk_version} (stream_gears)'
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', action='version', version=sdk_banner)
    parser.add_argument('--check', action='store_true', help='检查当前解释器的上传 SDK 是否可用')
    parser.add_argument('-u', '--cookie', default='cookies.json')
    parser.add_argument('-p', '--proxy')
    sub = parser.add_subparsers(dest='command')
    upload = sub.add_parser('upload')
    upload.add_argument('video')
    upload.add_argument('--title', required=True)
    upload.add_argument('--tid', type=int, default=36)
    upload.add_argument('--tag', default='')
    upload.add_argument('--desc', default='')
    upload.add_argument('--cover', default='')
    upload.add_argument('--copyright', type=int, choices=(1, 2), default=1)
    upload.add_argument('--source', default='')
    upload.add_argument('--dtime', type=int)
    args = parser.parse_args(argv)
    if args.check and args.command:
        parser.error('--check 不能与上传命令同时使用')
    if not args.check and args.command is None:
        parser.error('请指定上传命令')
    if not biliup_available():
        print('ERROR: 当前 Python 缺少 stream_gears；请按项目锁文件安装 biliup', file=sys.stderr)
        return 3
    if args.check:
        print(sdk_banner)
        return 0
    try:
        upload_once(args)
    except ValueError as error:
        print(f'ERROR: B站参数无效：{error}', file=sys.stderr)
        return 2
    except Exception as error:
        print(f'ERROR: B站提交结果未知（{type(error).__name__}）；请先到创作中心核对，不要自动重试', file=sys.stderr)
        return 4
    print('B站上传请求已完成；发布状态由调用方读回核验')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
