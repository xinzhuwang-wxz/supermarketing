"""本机管理员逐号维护身份和只读授权。在 apps/marketing 下使用实例的运行环境。

.venv/bin/python -m scripts.channel_access prepare --scope live --operations /实例/operations --platform douyin --account 经营账号UUID --generation 0 --until 2027-06-01T00:00:00+08:00
.venv/bin/python -m scripts.channel_access add --scope live --operations /实例/operations --platform douyin --account 经营账号UUID --generation 1 --action collect --until 2027-05-01T00:00:00+08:00

以账号中心的编号、平台和当前代次为准。仅在本机终端按提示输入公开本人标识。
默认预览。加 --apply 再逐项核对、输入确认词。登录和校验仍在账号中心完成。
prepare 为未绑定账号准备可选身份，refresh 将过期授权转为只读，pause 停用只读授权。
add 和 remove 仅增撤当前有效绑定的一项读取许可，截止不得晚于主授权。
refresh 默认只保留原身份及登录条件，需保留一项原读取许可时加 --action，原写权仅留审计。
模拟需设置 SUPERMARKETING_RUN_FIXTURES=1，SUPERMARKETING_OPERATIONS_DIR 指向独立演练目录并使用 --scope simulation。
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
from getpass import GetPassWarning, getpass
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import time
from uuid import UUID, uuid4
import warnings

from fastapi import HTTPException

from easel.file_lock import FileLock
from easel.harnesses.store import write_json
from easel.operating_accounts import AccountDirectory, TIMED_READ_ACTIONS, adapter_missing, subject_key, verified_subject
from easel.recovery_fence import require_dispatch, running_writer
from easel.runtime_control import APP

PLATFORMS = ("douyin", "xiaohongshu", "bilibili", "juejin", "kuaishou", "wechat-oa",
             "weixin-channels", "twitter-x", "zhihu", "toutiao")
READS = TIMED_READ_ACTIONS
CATALOGUE = "authorized-bindings.json"
LOCK = "authorized-bindings.lock"


class Blocked(Exception):
    """Only these fixed messages may be displayed to the operator."""


def require(ok, message):
    if not ok:
        raise Blocked(message)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Blocked("参数不符合要求，请用 --help 查看。不要在命令行填写主体或凭据。")


def arguments(argv):
    parser = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    parser.add_argument("operation", choices=("prepare", "refresh", "pause", "add", "remove"))
    parser.add_argument("--scope", required=True, choices=("live", "simulation"))
    parser.add_argument("--operations", required=True, type=Path)
    parser.add_argument("--account", required=True, type=UUID)
    parser.add_argument("--generation", required=True, type=int)
    parser.add_argument("--platform", required=True, choices=PLATFORMS)
    parser.add_argument("--until", help="明确时区的到期时间，用于准备、续期或增加读取")
    parser.add_argument("--action", choices=sorted(READS))
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    require((args.operation in ("prepare", "refresh", "add")) == (args.until is not None),
            "仅准备、续期和增加读取时须指定 --until。")
    require(args.operation == "refresh" or (args.operation in ("add", "remove")) == (args.action is not None),
            "增撤读取许可时须用 --action 指定单项，其他操作请移除该参数。")
    if args.until is not None:
        until = datetime.fromisoformat(args.until)
        require(until.tzinfo is not None, "请在到期时间注明时区。")
        args.until = int(until.timestamp())
    return args


def check_scope(directory, args, *, catalogue_name=CATALOGUE, lock_name=LOCK):
    root = directory.root
    require(root.is_absolute() and root.resolve(strict=True) == root == args.operations,
            "经营目录不一致。请沿用服务的环境设置并核对实际绝对路径。")
    rehearsal = args.scope == "simulation"
    require(os.environ.get("SUPERMARKETING_RUN_FIXTURES", "0") == ("1" if rehearsal else "0"),
            "实例演练设置与本次范围不一致。")
    if rehearsal:
        require(os.environ.get("SUPERMARKETING_OPERATIONS_DIR") and
                root != APP.parents[1] / ".supermarketing" / "operations", "演练须明确指定隔离经营目录。")
    for path in (root, root / "accounts.sqlite3", root / catalogue_name, root / lock_name):
        if path.name in (catalogue_name, lock_name) and not os.path.lexists(path):
            continue
        info = path.lstat()
        require((stat.S_ISDIR(info.st_mode) if path == root else stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
                and (os.name == "nt" or (info.st_uid == os.geteuid() and not info.st_mode & 0o022)),
                "须由经营目录所有者在本机维护，请核对权限及文件链接。")
    require_dispatch(root)


def unique_object(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "授权目录含重复键，请先核对原始记录。")
    return obj


def catalogue(directory):
    grants = directory._grants()
    path = directory.root / CATALOGUE
    if path.exists():
        # A normal JSON load silently drops duplicate IDs and accepts non-finite numbers.
        checked = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
        json.dumps(checked, allow_nan=False)
        require(checked == grants, "授权目录已变更，请重新预览。")
    return grants


def check_previous_bindings(directory, db, row, grants, previous, mode, now):
    # A bind event and its account view identify the owner and subject. Only
    # that generation's local reference identifies which grant was bound.
    history = db.execute("""
        SELECT DISTINCT e.generation FROM event e JOIN command c
          ON json_extract(c.response, '$.accountId') = e.id
         AND json_extract(c.response, '$.revision') = e.revision
         AND json_extract(c.response, '$.bindingGeneration') = e.generation
        WHERE e.id = ? AND e.action = 'bind' AND e.generation BETWEEN 1 AND ?
          AND e.revision < ? AND json_extract(c.response, '$.workspaceId') = 'local'
          AND json_extract(c.response, '$.platform') = ?
          AND json_extract(c.response, '$.subject') = ?
          AND json_type(c.response, '$.bound') = 'true'
          AND json_type(c.response, '$.verificationMode') IS NULL
    """, (row["id"], row["generation"] - 1, row["revision"], row["platform"], row["subject"])).fetchall()
    for key in previous:
        grant = grants[key]
        require(key.strip() and len(key) <= 180 and grant["subject"] == row["subject"]
                and grant.get("mode") == mode and grant.get("preparedForAccount", row["id"]) == row["id"]
                and directory._grant_status(grant, row["platform"], now)[0] != "unavailable"
                and not db.execute("SELECT 1 FROM account WHERE grant_id=?", (key,)).fetchone(),
                "同一平台身份的历史授权范围或归属不符。")
        for event in history:
            prior = {**row, "grant_id": key, "generation": event["generation"]}
            try:
                directory._verified_binding(prior, mode)
            except (OSError, ValueError):
                continue
            break
        else:
            raise Blocked("存在重复平台身份，无法确认同号历史绑定，请先核对原授权。")


def plan(directory, db, args, subject):
    platform = args.platform
    mode = "simulation" if args.scope == "simulation" else "authentication"
    op = args.operation
    now = time.time()
    row = directory._row(db, str(args.account))
    require(row["platform"] == platform and row["generation"] == args.generation,
            "平台或绑定代次不符。请刷新账号中心，按原账号的当前代次操作。")
    require(args.until is None or args.until > now, "请选择未来的到期时间。")
    if platform == "toutiao":
        require(mode == "simulation", "今日头条尚无可核验的本人编号，请导出人工包并回填作品链接。")
        identity = subject if subject.isascii() and subject.isalnum() and len(subject) <= 64 else None
    else:
        identity = verified_subject(platform, subject)
    require(identity, "本人标识格式不符。请按账号中心提示核对，勿输入昵称或凭据。")
    require(identity not in directory._occupied(db, row), "该身份已归属其他账号，请先核对原绑定。")
    grants = catalogue(directory)
    matches = [key for key, item in grants.items() if isinstance(item, dict)
               and item.get("platform") == platform and isinstance(item.get("subject"), str)
               and subject_key(platform, item["subject"]) == identity]
    if not row["grant_id"]:
        require(len(matches) <= 1, "存在重复平台身份，请先核对原授权。")
    base = ["identity"] if mode == "simulation" or adapter_missing(platform) else ["identity", "login"]
    pending = False
    if op == "prepare":
        require(not row["grant_id"] and not matches, "账号已有绑定或身份已登记，请查找已有授权或使用续期。")
        key = f"local-{args.account}-{args.generation}"
        require(key not in grants and not db.execute("SELECT 1 FROM account WHERE grant_id=?", (key,)).fetchone(),
                "本代已有授权记录，请核对原身份。")
        grant = {"platform": platform, "subject": subject, "mode": mode, "actions": base, "expires": args.until}
        grant["preparedForAccount"] = row["id"]
    else:
        require(row["grant_id"] in matches or (not row["grant_id"] and matches and op in ("refresh", "pause")),
                "未找到匹配的授权。请核对本人标识、账号和原绑定。")
        key = row["grant_id"] or matches[0]
        before = grants[key]
        require(before.get("preparedForAccount", row["id"]) == row["id"], "该身份已为其他经营账号准备。")
        require(key.strip() and len(key) <= 180 and before.get("mode") == mode
                and not db.execute("SELECT 1 FROM account WHERE grant_id=? AND id<>?", (key, row["id"])).fetchone(),
                "授权范围或归属不符。")
        state, allowed = directory._grant_status(before, platform, now)
        require(state != "unavailable" and verified_or_mock(before["subject"], platform, mode), "原始授权格式无效。")
        if row["grant_id"]:
            require(before["subject"] == row["subject"], "授权主体与原绑定不符，请核对原记录。")
            context = directory._verified_binding(row, mode)
            pending = os.path.lexists(context.identity_hold)
            if len(matches) > 1:
                check_previous_bindings(directory, db, row, grants, set(matches) - {key}, mode, now)
        else:
            require(before.get("preparedForAccount") == row["id"], "未绑定授权与本次准备记录不符。")
        actions = before["actions"]
        grant = dict(before)
        deadlines = before.get("actionExpires", {})
        require(isinstance(deadlines, dict) and set(deadlines) <= READS
                and all(k in actions and directory.valid_deadline(v, before["expires"], 0)
                        for k, v in deadlines.items()), "原读取截止时间无效，请核对授权记录。")
        if op == "refresh":
            require(state == "expired" and "identity" in actions, "只可恢复含本人核验的过期授权。")
            retained = [item for item in base if item in actions]
            if args.action:
                require(args.action in actions, "续期只能保留已登记的读取项。其他许可请核验后单独增加。")
                retained.append(args.action)
            grant.update(actions=retained, expires=args.until)
            grant.pop("actionExpires", None)
            history = before.get("expiredAccessHistory", [])
            require(isinstance(history, list), "原授权审计记录无效。")
            grant["expiredAccessHistory"] = [*history, {
                "accountId": row["id"], "generation": row["generation"],
                "actions": actions, "expires": before["expires"], "actionExpires": deadlines,
            }]
            require(set(directory._grant_status(grant, platform, now)[1]) == set(retained),
                    "保留的读取项与本平台不符。")
        elif op == "pause":
            require(state == mode and "identity" in actions and set(actions) <= set(base) | READS,
                    "仅可暂停有效纯只读授权。混合权限请单独撤销读取项。")
            grant["expires"] = 0
            grant.pop("actionExpires", None)
        else:
            require(state == mode and "identity" in allowed, "须有有效身份授权。请先核对到期时间和绑定。")
            require(not pending or op == "remove", "本人核验暂停中，请先在账号中心校验本号。")
            deadlines = deadlines.copy()
            if op == "add":
                require(args.action not in allowed, "该项已生效。若需变更截止时间，请单独撤销后再增加。")
                require(args.until <= before["expires"], "读取截止时间不得晚于主授权。")
                grant["actions"] = [a for a in actions if a != args.action] + [args.action]
                deadlines[args.action] = args.until
            else:
                require(args.action in actions, "该项不存在，请刷新账号中心。")
                grant["actions"] = [a for a in actions if a != args.action]
                deadlines.pop(args.action, None)
            if deadlines:
                grant["actionExpires"] = deadlines
            else:
                grant.pop("actionExpires", None)
            desired = set(allowed) | {args.action} if op == "add" else set(allowed) - {args.action}
            require(set(directory._grant_status(grant, platform, now)[1]) == desired,
                    "此平台或模式不支持该项读取。公众号后台读回仅用于真实公众号绑定。")
    return dict(row), grants, key, grant, pending


def verified_or_mock(subject, platform, mode):
    return (platform == "toutiao" and mode == "simulation") or verified_subject(platform, subject)


def expiry(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat() if value else "停用"


def labels(actions):
    known = READS | {"identity", "login", "logout", "publish", "draft_create", "draft_read",
                     "browser_draft", "credentials", "comment_read", "reply", "cancel"}
    return ", ".join(sorted(actions & known) + (["其他未识别项"] if actions - known else [])) or "无"


def preview(args, snapshot):
    row, grants, key, grant, pending = snapshot
    old = grants.get(key)
    print(f"{args.scope} · {args.operations} · {args.platform} · {args.account} · 第 {args.generation} 代")
    print("已核对绑定引用" if row["grant_id"] else "未绑定，准备的身份仅可由此经营账号选择。")
    print("原有效期", expiry(old["expires"]) if old else "无", "→", expiry(grant["expires"]))
    previous = set(old["actions"]) if old else set()
    current = set(grant["actions"]) if grant["expires"] else set()
    print("本次操作", args.operation, args.action or "")
    if args.scope == "live" and adapter_missing(args.platform):
        print("本次仅维护本机身份归属。当前安装未提供该平台的在线登录和递交。")
    print("原登记项", labels(previous), "→", labels(current), "· 不再保留", labels(previous - current))
    for action in sorted(READS):
        if old and action in old.get("actionExpires", {}):
            print(action, "原单项截止", expiry(old["actionExpires"][action]))
        if action in grant.get("actionExpires", {}):
            print(action, "新单项截止", expiry(grant["actionExpires"][action]))
    if args.operation == "refresh" and args.scope == "live":
        print("过期权限仅留本机审计。原会话须重新核验本人，校验前暂停平台读取。")
    if args.platform == "wechat-oa" and "browser_draft" in grant["actions"]:
        print("原公众号草稿写权已含自身草稿读回，移除独立读取项仍可读回。")
    if args.operation in ("prepare", "refresh"):
        print("撤回可使用 pause。未绑定时请刷新账号中心并核对身份后绑定。")
    elif args.operation == "pause":
        print("恢复可使用 refresh 并重新指定到期时间。")
    else:
        opposite = "remove" if args.operation == "add" else "add"
        print("其他已登记权限不变。反向维护使用", opposite, "--action", args.action,
              "--until 带时区截止时间" if opposite == "add" else "")
    if pending:
        print("本人核验暂停中，恢复授权后仍须重新校验。")
    print("演练仅可读取本代本地统计快照。" if args.scope == "simulation" else
          "真实读取还须平台本人校验及对应读取权。缺少条件时可导出人工包并回填。")


def maintain(args, subject):
    directory = AccountDirectory(APP)
    check_scope(directory, args)
    uri = (directory.root / "accounts.sqlite3").as_uri()
    with closing(sqlite3.connect(uri + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        snapshot = plan(directory, db, args, subject)
    preview(args, snapshot)
    if not args.apply:
        print("仅预览。确认后以相同参数加 --apply 逐项复核。")
        return
    phrase = f"{args.scope} {args.operation} {args.action or args.platform} {str(args.account)[-6:]}"
    require(input(f"输入 {phrase} 确认，其他输入取消：") == phrase, "已取消。")
    check_scope(directory, args)
    with running_writer(directory.root), FileLock(directory.root / LOCK), closing(
            sqlite3.connect(uri + "?mode=rw", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        check_scope(directory, args)
        current = plan(directory, db, args, subject)
        require(current == snapshot, "账号或授权已变更，请重新预览。")
        row, grants, key, grant, _ = current
        if args.operation == "refresh" and row["grant_id"] and args.scope == "live":
            # Install a fresh attempt before renewing. An older in-flight response
            # cannot remove the hold, even if writing the catalogue later fails.
            context = directory._verified_binding(row, grant["mode"])
            lock = context.directory / "identity-state.lock"
            require(not lock.is_symlink() and not context.identity_hold.is_symlink(), "核验目录异常。")
            with FileLock(lock):
                write_json(context.identity_hold, {"attempt": uuid4().hex})
        write_json(directory.root / CATALOGUE, {**grants, key: grant})
    print("本机授权已更新。请刷新账号中心，按本号核对授权和本人身份。")


def main(argv=None):
    try:
        args = arguments(argv)
        require(sys.stdin.isatty() and sys.stdout.isatty(), "请由本机管理员在交互终端执行。")
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            subject = getpass("平台本人标识（隐藏输入，勿输入凭据）：")
            if args.operation == "prepare":
                require(subject == getpass("再次输入本人标识："), "两次输入不一致。")
        maintain(args, subject)
        return 0
    except Blocked as exc:
        print(exc, file=sys.stderr)
    except (ValueError, OSError, RuntimeError, OverflowError, sqlite3.Error, HTTPException, GetPassWarning,
            EOFError, KeyboardInterrupt, TypeError):
        print("操作中止。请核对参数、账号、目录权限、恢复状态和本代授权引用，刷新后再预览。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
