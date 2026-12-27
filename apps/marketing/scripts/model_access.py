"""在服务所在的本机交互终端管理已授权经营账号的正文替代通道。

list 查看可选的已保存模型和原授权。add 用 --model 指定完整模型名，
用 --until 指定带时区的截止时间、--ceiling 指定可信单次上限（分）。
remove 按 --model 撤回一项，模型下线后也可撤回。默认预览，--apply 需要再次确认。
"""
import argparse
import asyncio
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import time
from uuid import UUID

from fastapi import HTTPException

from easel.file_lock import FileLock
from easel.harnesses import dsh_model_config as models
from easel.harnesses.store import write_json
from easel.operating_accounts import AccountDirectory
from easel.recovery_fence import running_writer
from easel.runtime_control import APP, RuntimeControlError, discover_connection, runtime_directory
from easel.work_composition import options
from scripts.channel_access import Blocked, Parser, check_scope, expiry, require, unique_object

CATALOGUE = "authorized-run-models.json"
LOCK = "authorized-run-models.lock"


def arguments(argv):
    parser = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    parser.add_argument("operation", choices=("list", "add", "remove"))
    parser.add_argument("--scope", required=True, choices=("live", "simulation"))
    parser.add_argument("--operations", required=True, type=Path)
    parser.add_argument("--account", required=True, type=UUID)
    parser.add_argument("--generation", required=True, type=int)
    parser.add_argument("--model")
    parser.add_argument("--ceiling", type=int)
    parser.add_argument("--until")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    require((args.operation == "list") == (args.model is None), "请仅在增撤授权时指定 --model。")
    require(args.operation != "list" or not args.apply, "list 只查看，请移除 --apply。")
    if args.operation == "add":
        require(args.until and args.ceiling and 0 < args.ceiling <= 10**12, "请指定授权截止时间和正整数单次上限（分）。")
        until = datetime.fromisoformat(args.until)
        require(until.tzinfo is not None, "截止时间须注明时区。")
        args.until = int(until.timestamp())
    else:
        require(args.until is None and args.ceiling is None, "只有新增时需要 --until 和 --ceiling。")
    return args


def saved_models(scope):
    runtime = runtime_directory()
    if scope == "simulation":
        require(os.environ.get("SUPERMARKETING_RUNTIME_DIR") and runtime != APP.parents[1] / ".supermarketing",
                "演练须指定隔离运行目录。")
    for path in (runtime, runtime / "connection.json"):
        info = path.lstat()
        require((stat.S_ISDIR(info.st_mode) if path == runtime else stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
                and (os.name == "nt" or (info.st_uid == os.geteuid() and not info.st_mode & 0o022)),
                "请核对运行目录及本机连接的归属和文件链接。")
    record = discover_connection(runtime)
    env = {"SUPERMARKETING_DSH_URL": record["dsh_url"], "SUPERMARKETING_DSH_TOKEN": record["dsh_token"]}
    config = asyncio.run(models.read_chat_config(env))
    routes = {}
    for row in config["rows"]:
        if row["result"] != "已配置" or not row["model"] or row["protocol"] not in models.PROTOCOLS:
            continue
        name = models.PREFIX + row["name"] + "/" + row["model"]
        endpoint = models.receipt_route({"endpoint": models._base(row["baseUrl"])})
        routes[name] = {"protocol": row["protocol"], "endpointId": endpoint["endpointId"]}
    return record["run_id"], config["revision"], routes


def plan(directory, db, args):
    key = str(args.account)
    account = directory._row(db, key)
    require(account["generation"] == args.generation, "绑定代次已变更，请回账号中心核对。")
    path = directory.root / CATALOGUE
    require(path.is_file(), "请先取得本号默认正文模型授权及费用上限。")
    raw = path.read_bytes()
    grants = json.loads(raw, object_pairs_hook=unique_object)
    json.dumps(grants, allow_nan=False)
    conf = grants.get(key) if isinstance(grants, dict) else None
    require(isinstance(conf, dict) and isinstance(conf.get("model"), str) and conf["model"],
            "没有本号默认正文模型授权，请先由管理员核准。")
    items = conf.get("alternatives", [])
    require(isinstance(items, list) and all(isinstance(row, dict) for row in items), "请核对原替代授权清单。")
    found = [row for row in items if row.get("model") == args.model]
    saved = None
    if args.operation == "remove":
        require(len(found) == 1, "找不到唯一的原替代项，请核对完整模型名。")
        target = found[0]
        conf["alternatives"] = [row for row in items if row is not target]
    else:
        saved = saved_models(args.scope)
        routes = saved[2]
        target = None
        if args.operation == "add":
            require(not found, "已登记同名替代项，请先核对原项，换址或改价须先撤回。")
            require(args.model in routes and args.model != conf["model"], "请从 list 中选择已保存且不同于默认模型的通道。")
            require(type(conf.get("expires")) in (int, float) and time.time() < args.until <= conf["expires"],
                    "须在本号有效授权期内选择未来的截止时间。")
            require(type(conf.get("maxUnreportedRequests")) is int and conf["maxUnreportedRequests"] > 0
                    and type(conf.get("maxRequestFeeCents")) is int
                    and args.ceiling <= conf["maxRequestFeeCents"] <= 10**12,
                    "请核对原未报账上限及单次费用上限，替代项不得扩大额度。")
            target = dict(routes[args.model], model=args.model, capability="marketing-work-copy",
                          expires=args.until, bindingGeneration=args.generation, maxRequestFeeCents=args.ceiling)
            conf["alternatives"] = [*items, target]
            require(any(row["model"] == args.model for row in options(conf, args.generation)),
                    "替代项超出数量限制或与正文服务不兼容。")
    return dict(account=dict(account), raw=raw, saved=saved, grants=grants, target=target)


def preview(args, snapshot):
    account = snapshot["account"]
    conf = snapshot["grants"][str(args.account)]
    print(args.scope, args.operations, account["platform"], repr(account["name"]), args.account, "第", args.generation, "代")
    print("默认模型", repr(conf["model"]), "授权截止", expiry(conf.get("expires")),
          "单次上限（分）", conf.get("maxRequestFeeCents"), "未报账上限", conf.get("maxUnreportedRequests"))
    if args.operation == "list":
        for name, route in snapshot["saved"][2].items():
            print("已保存", repr(name), route["protocol"], "端点", route["endpointId"])
    for row in (conf.get("alternatives", []) if args.operation == "list" else [snapshot["target"]]):
        print(args.operation, repr(row["model"]), "绑定代次", row["bindingGeneration"],
              "能力", repr(row["capability"]), "协议", repr(row["protocol"]), "端点", repr(row["endpointId"]),
              "单次上限（分）", row["maxRequestFeeCents"], "截止", expiry(row["expires"]))
    print("仅调整正文候选。工作总预算、默认通道、原请求、预留和待核费用保持不变。")


def maintain(args):
    directory = AccountDirectory(APP)

    def check():
        check_scope(directory, args, catalogue_name=CATALOGUE, lock_name=LOCK)

    check()
    uri = (directory.root / "accounts.sqlite3").as_uri()
    with closing(sqlite3.connect(uri + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        original = plan(directory, db, args)
    preview(args, original)
    if not args.apply:
        if args.operation != "list":
            print("仅预览。确认后以相同参数加 --apply 逐项复核。")
        return
    phrase = f"{args.scope} {args.operation} {original['target']['endpointId']} {str(args.account)[-6:]}"
    require(input(f"输入 {phrase} 确认，其他输入取消：") == phrase, "已取消。")
    check()
    with running_writer(directory.root), FileLock(directory.root / LOCK), closing(
            sqlite3.connect(uri + "?mode=rw", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        check()
        current = plan(directory, db, args)
        require(current == original, "账号、授权或已保存模型有变化，请重新预览。")
        check()
        path = directory.root / CATALOGUE
        require(path.read_bytes() == original["raw"], "授权目录已变更，请重新预览。")
        write_json(path, current["grants"])
    print("本机授权已更新。请刷新执行记录，核对正文通道。")


def main(argv=None):
    try:
        args = arguments(argv)
        require(sys.stdin.isatty() and sys.stdout.isatty(), "请由本机管理员在交互终端执行。")
        maintain(args)
        return 0
    except Blocked as exc:
        print(exc, file=sys.stderr)
    except (models.DSHModelConfigError, RuntimeControlError):
        print("请确认当前实例已启动，核对模型设置后重新预览。", file=sys.stderr)
    except (OSError, ValueError, RuntimeError, OverflowError, sqlite3.Error, HTTPException,
            EOFError, KeyboardInterrupt, TypeError, KeyError):
        print("操作中止。请核对参数、实例、账号、授权目录和文件权限。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
