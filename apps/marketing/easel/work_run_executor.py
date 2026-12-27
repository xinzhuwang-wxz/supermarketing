"""At-most-once effects and reconciliation for account-owned work-run attempts."""
from __future__ import annotations

import asyncio
from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from uuid import UUID

from fastapi import HTTPException

from . import sku_library
from . import work_generation
from .generation_contract import render_contract
from .harnesses.base import HarnessError, RunRequest
from .harnesses.dsh import DSHAdapter, recover_prompt
from .method_canvas import read_compilation
from .node_context import NodeContext
from .operating_accounts import AccountDirectory
from .recovery_fence import before_dispatch, running_writer

_tasks = {}
_children = {}
WORKER=Path(__file__).with_name("work_cover_worker.py")


def encoded(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":"))


def digest(value):
    return sha256(value).hexdigest()


def write_file(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".run-pending-", delete=False) as out:
        pending=Path(out.name)
        out.write(data)
    try:
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def artifact(path, mime):
    data=path.read_bytes()
    return {"path":str(path),"name":path.name,"mime":mime,"sha256":digest(data),"size":len(data)}


def processes(pid=None):
    """Inspect one admission owner, or all process relationships when fencing a running group."""
    if os.name!="posix":
        return None
    try:
        selector=["-ax"] if pid is None else ["-p",str(pid)]
        raw=subprocess.check_output(["ps",*selector,"-ww","-o","pid=,ppid=,pgid=,stat=,lstart=,command="],
                                    text=True,errors="replace",timeout=4,env={**os.environ,"LC_ALL":"C"})
    except (OSError,subprocess.SubprocessError):
        return None
    result={}
    for line in raw.splitlines():
        parts=line.strip().split(None,9)
        if len(parts)!=10:
            continue
        try:
            pid,ppid,pgid=map(int,parts[:3])
        except ValueError:
            continue
        result[pid]=(ppid,pgid,parts[3]," ".join(parts[4:9]),parts[9])
    return result


def owned_group(receipt):
    """An absent POSIX group has no members. Otherwise verify the full ownership graph."""
    pgid=receipt.get("pgid")
    if os.name!="posix" or not isinstance(pgid,int) or pgid<=0 or pgid!=receipt.get("pid") or not receipt.get("born"):
        return None
    try:
        os.killpg(pgid,0)
    except ProcessLookupError:
        return {}
    except OSError:
        return None
    return inspect_group(receipt,processes())


def inspect_group(receipt, table):
    if table is None or not receipt.get("pid") or not receipt.get("born"):
        return None
    pid=receipt["pid"]
    leader=table.get(pid)
    if leader and leader[3]!=receipt["born"]:
        return None
    members={p:v for p,v in table.items() if v[1]==pid and not v[2].startswith("Z")}
    if not members:
        return {}
    # The fixed supervisor and renderer carry both UUIDs; an unrelated group is never signalled.
    if any(receipt["attemptId"] not in v[4] or receipt["requestId"] not in v[4] or WORKER.name not in v[4] for v in members.values()):
        return None
    if any(v[0] in members and v[1]!=pid and not v[2].startswith("Z") for v in table.values()):
        return None
    return members


def model_authorization(root, account):
    """Read only the trusted account configuration. Missing approval never enables dispatch."""
    path = Path(root) / "authorized-run-models.json"
    try:
        if path.is_symlink():
            return {}
        conf = json.loads(path.read_text(encoding="utf-8")).get(account)
        if (isinstance(conf, dict) and isinstance(conf.get("model"), str)
                and type(conf.get("expires")) in (int, float) and math.isfinite(conf["expires"])
                and conf["expires"] > time.time()):
            return conf
    except (ValueError, OSError, AttributeError, OverflowError):
        return {}
    return {}


def model_fee_limit(root, account, choice=None, generation=None):
    conf = model_authorization(root, account)
    if choice:
        from .work_composition import options
        selected = next((row for row in options(conf, generation) if row["choice"] == choice), None)
        if not selected:
            raise HTTPException(409, "正文替代通道权限、能力或报价已变化，未提交")
        count = conf.get("maxUnreportedRequests")
        if type(count) is not int or count < 1:
            raise HTTPException(409, "替代通道须有明确的未报账上限")
        return {**selected, "pendingLimit": count}
    count = conf.get("maxUnreportedRequests")
    maximum = conf.get("maxRequestFeeCents")
    if "maxUnreportedRequests" not in conf and "maxRequestFeeCents" not in conf:
        return None
    if not (type(count) is int and count > 0 and type(maximum) is int and 0 < maximum <= 10**12):
        raise HTTPException(409, "请核对模型的未报账次数及每次费用上限")
    return {"model": conf["model"], "pendingLimit": count, "ceiling": maximum}


class WorkRunExecutor:
    def __init__(self,root):
        self.root=Path(root).resolve()
        self.base=self.root/"work-run-effects"
        self.base.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.directory=AccountDirectory(Path(__file__).resolve().parents[1])
        self.directory.root=self.root

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.base/"execution.sqlite3",timeout=15)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS attempt(id TEXT PRIMARY KEY, request TEXT UNIQUE NOT NULL,
                       signature TEXT NOT NULL, body TEXT NOT NULL)""")
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db

    def patch(self,attempt,**values):
        with self.db() as db:
            row=db.execute("SELECT body FROM attempt WHERE id=?",(attempt,)).fetchone()
            if not row:
                raise HTTPException(404,"原执行请求不存在")
            receipt=json.loads(row[0])
            if receipt["state"] in {"completed","failed","stopped"} and values.get("state",receipt["state"]) != receipt["state"]:
                return receipt
            receipt.update(values)
            db.execute("UPDATE attempt SET body=? WHERE id=?",(encoded(receipt),attempt))
            return receipt

    def identity(self,c):
        return {key:str(c[key]) for key in ("attemptId","requestId","runId","workId","accountId","node","generation","manifestId","compileId")}

    def claim(self,c,start,*,seal_missing=False):
        ident=self.identity(c)
        attempt,request=str(UUID(ident["attemptId"])),str(UUID(ident["requestId"]))
        sign=digest(encoded(ident).encode())
        with self.db() as db:
            row=db.execute("SELECT signature,body FROM attempt WHERE id=? OR request=?",(attempt,request)).fetchone()
            if row:
                if row[0]!=sign:
                    raise HTTPException(409,"原请求与执行代次不一致")
                return json.loads(row[1]),False
            if not start and not seal_missing:
                raise HTTPException(404,"此尝试尚未提交")
            node=c.get("nodeKind") or {"body":"copy","cover":"cover"}.get(ident["node"])
            rec={**ident,"nodeKind":node,"mode":c.get("mode") or ("local" if node=="cover" else "dsh"),
                 "fault":c.get("fault") or "","state":"running","feeStatus":"not_submitted",
                 "created":time.time(),"processTreeEnded":False}
            if start and "planRevision" in c:
                rec.update(planRevision=c["planRevision"], controlEpoch=c["controlEpoch"],
                           stageManifestId=c.get("stageManifestId"), cover=c.get("cover"))
            owner=(processes(os.getpid()) or {}).get(os.getpid())
            rec.update(executorPid=os.getpid(),executorBorn=owner[3] if owner else None)
            if seal_missing and c.get("effectPossible"):
                rec.update(state="unknown",feeStatus="unknown",journalRegistered=True,
                           reason="原请求已放行但收件证据缺失，请核对原账本与执行器")
            elif seal_missing:
                rec.update(state="failed",feeStatus="not_submitted",processTreeEnded=True,
                           reason="核查时执行器没有收件记录，原尝试已封存")
            db.execute("INSERT INTO attempt VALUES(?,?,?,?)",(attempt,request,sign,encoded(rec)))
        return rec,True

    def preflight(self, receipt, *, dispatch=False):
        if "planRevision" in receipt:
            from .work_runs import WorkRuns
            WorkRuns(self.directory).preflight(receipt, dispatch=dispatch)

    def context(self,r,outbound=False):
        m=NodeContext(self.directory).recover(r["accountId"],r.get("stageManifestId") or r["manifestId"],outbound=outbound)
        if m["workId"]!=r["workId"]:
            raise HTTPException(409,"节点上下文不属于该工作")
        if not m["ready"] or not m["document"]:
            raise HTTPException(409,"固定节点上下文不可用，请复核使用权与缺口")
        return m

    def writing_prompt(self,r,document):
        uri=(self.root/"signals.sqlite3").as_uri()+"?mode=ro"
        with closing(sqlite3.connect(uri,uri=True)) as db:
            db.row_factory=sqlite3.Row
            run = db.execute("SELECT * FROM work_run WHERE id=? AND work=? AND account=? AND manifest=? AND compile=?",
                             (r["runId"],r["workId"],r["accountId"],r["manifestId"],r["compileId"])).fetchone()
            if not run:
                raise HTTPException(409, "找不到本次执行的原工作和上下文")
            contract = work_generation.snapshot(db, run)
            if contract:
                work_generation.require_binding(self.directory, contract)
                return (render_contract(contract) + "\n获准材料：\n" + document +
                        "\n本节点只交付分段正文，不补写配图、来源或自评。只使用获准事实。"
                        "标题和实物在组版时单独提交。不调用工具、不检索、不外发。")
            row=db.execute("""SELECT c.goal,w.title,c.success FROM work_ref w JOIN campaign c ON c.id=w.campaign
                           JOIN allocation_work a ON a.id=w.id WHERE w.id=? AND a.account=?""",
                           (r["workId"],r["accountId"])).fetchone()
        if not row:
            raise HTTPException(409,"原工作缺少本账号的活动写作任务")
        return ("你负责当前经营工作的正文写作。根据活动目标及下列获准材料，交付可以进入人工审稿的独立成稿。"
                "只输出一行标题和分段正文，使用 Markdown，不输出分析、核查清单或运行指令。"
                "活动目标是写作方向，不是可发布的事实；不要虚构效果、价格、身份或授权。"
                "不调用工具、不检索、不外发。\n"
                f"活动目标：{row[0]}\n作品任务：{row[1]}\n验收要求：{row[2]}\n"
                f"账号平台：{self.directory.get(r['accountId'])['platform']}\n"
                f"获准材料：\n{document}")

    def current_limit(self, r):
        choice = (r.get("modelFeeLimit") or {}).get("choice")
        generation = self.directory.get(r["accountId"])["bindingGeneration"] if choice else None
        return model_fee_limit(self.root, r["accountId"], choice, generation)

    def approved(self,r):
        if (r.get("modelFeeLimit") or {}).get("choice"):
            return self.current_limit(r)["model"]
        return model_authorization(self.root, r["accountId"]).get("model")

    def folder(self,r):
        path=self.base/str(UUID(r["attemptId"]))
        path.mkdir(exist_ok=True,mode=0o700)
        return path

    def provider(self,r,text=None):
        """Isolated QA boundary; a lost client acknowledgement does not lose its receipt."""
        with closing(sqlite3.connect(self.base/"simulated-provider.sqlite3",timeout=10)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS received(request TEXT PRIMARY KEY, result TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS submission(seq INTEGER PRIMARY KEY, request TEXT NOT NULL, stamp REAL NOT NULL)")
            if text is not None:
                with db:
                    db.execute("INSERT INTO submission(request,stamp) VALUES(?,?)",(r["requestId"],time.time()))
                    db.execute("INSERT OR IGNORE INTO received VALUES(?,?)",(r["requestId"],text))
            row=db.execute("SELECT result FROM received WHERE request=?",(r["requestId"],)).fetchone()
            return row[0] if row else None

    def finish_text(self,r,text,fee):
        if not text.strip():
            return self.patch(r["attemptId"],state="failed",reason="未取得非空正文",feeStatus=fee)
        try:
            current=self.context(r,outbound=r["mode"]=="dsh")
        except HTTPException as error:
            return self.patch(r["attemptId"],state="failed",reason=str(error.detail),feeStatus=fee)
        if digest(current["document"].encode())!=r["inputSha256"]:
            return self.patch(r["attemptId"],state="failed",reason="固定输入已变化，结果不可采用",feeStatus=fee)
        path=self.folder(r)/"copy.md"
        write_file(path,text.encode())
        return self.patch(r["attemptId"],state="completed",reason="正文已写入并复核摘要",
                          feeStatus=fee,artifact=artifact(path,"text/markdown"),**({"feeCents":0} if fee=="simulated" else {}))

    async def execute(self,c):
        r,fresh=self.claim(c,True)
        if not fresh:
            return r
        attempt=r["attemptId"]
        writer = ExitStack()
        try:
            fixture=os.environ.get("SUPERMARKETING_RUN_FIXTURES")=="1"
            if (r["mode"]=="simulation" or r["fault"] not in ("","none")) and not fixture:
                raise HTTPException(403,"受控适配器须在隔离实例显式启用")
            if r["nodeKind"] not in ("copy","cover"):
                raise HTTPException(422,"未知节点类型，转人工处理")
            self.preflight(r)
            if r["nodeKind"]=="cover":
                lease = writer.enter_context(running_writer(self.root, retain_while_inherited=True))
                return self.start_cover(r, lease.stream.fileno())
            if r["mode"] not in ("dsh","simulation"):
                raise HTTPException(422,"文案节点未指定受支持执行器")
            context=self.context(r,outbound=r["mode"]=="dsh")
            document=context["document"]
            r=self.patch(attempt,inputSha256=digest(document.encode()))
            if r["mode"]=="simulation":
                self.preflight(r, dispatch=True)
                values=[x["value"] for x in context["inputs"] if x["kind"]=="fact"]
                text="\n\n".join(values) if values else document
                self.provider(r,text)
                if r["fault"]=="unknown-after-send":
                    return self.patch(attempt,state="unknown",feeStatus="unknown",reason="受理回执中断，须核对原请求")
                return self.finish_text(r,text,"simulated")
            if c.get("modelFeeLimit"):
                r = self.patch(attempt, modelFeeLimit=c["modelFeeLimit"])
            model=self.approved(r)
            if not model or not os.environ.get("SUPERMARKETING_DSH_TOKEN") or not os.environ.get("SUPERMARKETING_DSH_URL"):
                raise HTTPException(403,"本账号缺少有效的模型授权或本机 DSH 连接，未提交")
            if c.get("modelFeeLimit") is not None:
                if (c["modelFeeLimit"] != self.current_limit(r)
                        or c["modelFeeLimit"]["model"] != model):
                    raise HTTPException(409, "模型费用策略已变化，请核对后再执行")
            workdir=self.folder(r)/"session"
            workdir.mkdir(mode=0o700,exist_ok=True)
            prompt=self.writing_prompt(r,document)
            r=self.patch(attempt,promptVersion="marketing-copy-v2",promptSha256=digest(prompt.encode()),model=model)
            self.preflight(r)
            writer.enter_context(running_writer(self.root))
            try:
                before_dispatch(self.root, "work_model", r["requestId"],
                                {**r, "generation": int(r["generation"])})
            except HTTPException as error:
                if error.status_code != 409:
                    raise
                return self.patch(attempt, state="unknown", feeStatus="unknown",
                                  journalRegistered=True, reason=error.detail)
            submission = self.send_dsh(r, model, prompt, workdir)
            try:
                task = asyncio.create_task(submission)
            except RuntimeError:
                submission.close()
                raise HTTPException(503, "无法调度本机 DSH 提交，未发出请求") from None
            key = (str(self.root), attempt)
            _tasks[key] = task
            active_writer = writer.pop_all()

            def finish_submission(done):
                try:
                    if done.cancelled():
                        # Active submissions handle cancellation inside send_dsh.
                        self.patch(attempt, state="stopped", feeStatus="not_submitted",
                                   processTreeEnded=True, reason="原提交任务已终止且未送出请求")
                finally:
                    _tasks.pop(key, None)
                    active_writer.close()

            task.add_done_callback(finish_submission)
            return r
        except (HTTPException,OSError,ValueError,KeyError) as e:
            return self.patch(attempt,state="failed",reason=e.detail if isinstance(e,HTTPException) else "固定节点输入或运行环境无效")
        finally:
            writer.close()

    async def send_dsh(self,r,model,document,workdir):
        attempt=r["attemptId"]
        text=[]
        native_ids=set()
        stop=[]
        limit = r.get("modelFeeLimit") or {}
        expected = (limit["protocol"], limit["endpointId"]) if limit.get("choice") else None
        request=RunRequest(prompt=document,cwd=workdir,env=dict(os.environ),model=model,sandbox="read-only",
                           session_key=attempt,node_request_id=r["requestId"],expected_route=expected)
        def emit(kind,value):
            if kind=="token":
                text.append(value)
            elif kind=="replace":
                text[:]=[value]
            elif kind=="prompt_identity":
                event=json.loads(value)
                if event["request_id"]!=r["requestId"]:
                    raise HarnessError("原生请求标识不匹配")
                if "planRevision" in r:
                    try:
                        if model != self.approved(r) or r.get("modelFeeLimit") != self.current_limit(r):
                            raise HarnessError("模型授权或费用上限已变化")
                        self.preflight(r, dispatch=True)
                    except HTTPException as exc:
                        raise HarnessError(str(exc.detail)) from exc
                elif r.get("modelFeeLimit") and r["modelFeeLimit"] != self.current_limit(r):
                    raise HarnessError("模型授权或费用上限已变化")
                self.patch(attempt,sessionId=event["native_id"],afterSeq=event["after_seq"],submitted=True,feeStatus="unknown")
            elif kind=="node_native_identity":
                event=json.loads(value)
                if event.get("callId"):
                    native_ids.add(event["callId"])
                usage = event.get("usage")
                if isinstance(usage, dict) and all(type(usage.get(k)) is int and usage[k] >= 0
                                                    for k in ("inputTokens", "outputTokens")):
                    self.patch(attempt, usage={k: usage[k] for k in ("inputTokens", "outputTokens")})
                self.patch(attempt,turnId=event["turn"],callIds=sorted(native_ids),
                           **({"modelAttemptId":event["modelAttemptId"]} if event.get("modelAttemptId") else {}))
            elif kind=="stop_receipt":
                stop.append(value)
        async def ask(*args,**kwargs):
            return {"permission":["拒绝"]}
        try:
            if model.startswith("supermarketing-"):
                from .harnesses.dsh_model_config import admission_route
                route = await admission_route(request.env, model)
                if expected and (route.get("protocol"), route.get("endpointId")) != expected:
                    self.patch(attempt, state="failed", reason="正文替代通道的地址或协议与授权不符，未提交")
                    return
                self.patch(attempt, route=route)
            await DSHAdapter().run(request,emit,ask,lambda native:self.patch(attempt,sessionId=native))
            if r["fault"] in ("disconnect-after-model","unknown-after-send") and os.environ.get("SUPERMARKETING_RUN_FIXTURES")=="1":
                self.patch(attempt,state="unknown",feeStatus="unknown",reason="隔离演练在原生完成后中断交接，核查原请求")
            else:
                self.finish_text(r,"".join(text),"unreported")
        except asyncio.CancelledError:
            ended="not-started" in stop or "process-tree-ended" in stop
            self.patch(attempt,state="stopped" if ended else "unknown",processTreeEnded=ended,
                       reason="原生取消收到进程范围回执" if ended else "原生取消的进程范围待核查")
        except Exception:
            with self.db() as db:
                saved=json.loads(db.execute("SELECT body FROM attempt WHERE id=?",(attempt,)).fetchone()[0])
            self.patch(attempt,state="unknown" if saved.get("submitted") else "failed",reason="核对原 DSH 请求" if saved.get("submitted") else "DSH 未接收请求")

    def start_cover(self,r,lease_fd):
        context = self.context(r)
        cover_style = next((ref for ref in context.get("styleReferences", []) if ref["step"] == "cover"), None)
        compiled=read_compilation(self.directory,r["accountId"],r["compileId"])
        selected=r.get("cover") or compiled["selectionManifest"]
        recipe=compiled["mediaRecipe"]
        if r.get("cover") and not any(ref["kind"] == "asset" and ref["key"] == selected["assetId"]
                                      and ref["version"] == selected["assetVersion"] for ref in context["references"]):
            raise HTTPException(409, "指定封面不属于本次步骤清单")
        with sku_library.connect(self.root) as db:
            src=sku_library.allow(db,selected["assetId"],"production",account=r["accountId"])
            if src["version"]!=selected["assetVersion"] or src["digest"]!=selected["sourceSha256"]:
                raise HTTPException(409,"原图版本或摘要已变化")
        if recipe["height"]!=recipe["width"] or recipe["width"]**2>recipe["pixelBudget"]:
            raise HTTPException(409,"首图配方规格超出预算")
        folder=self.folder(r)
        write_file(folder/"recipe.json",encoded({"requestId":r["requestId"],"size":recipe["width"],"sourceSha256":src["digest"],"assetId":src["id"],
                                               "assetVersion":src["version"],"accountId":r["accountId"],"frame":selected.get("frame","fit"),
                                               **({"coverStyle": cover_style} if cover_style else {})}).encode())
        if os.name!="posix":
            raise HTTPException(409,"当前平台缺少可验证的进程组追踪")
        flag="hold-fixture" if r["fault"]=="hold-after-spawn" else "render-now"
        # The durable recipe, output and receipt outlive the execution directory.
        scratch = folder / "scratch"
        env = {"HOME": str(scratch), "TMPDIR": str(scratch), "PATH": os.defpath,
               "PYTHONPATH": str(WORKER.parents[1])}
        if "SUPERMARKETING_SHARED_OBJECT_DIR" in os.environ:
            env["SUPERMARKETING_SHARED_OBJECT_DIR"] = os.environ["SUPERMARKETING_SHARED_OBJECT_DIR"]
        self.preflight(r, dispatch=True)
        scratch.mkdir(mode=0o700)
        try:
            proc = subprocess.Popen(
                [sys.executable, str(WORKER), "supervise", str(folder), r["requestId"], flag, str(lease_fd)],
                cwd=scratch, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True, env=env, pass_fds=(lease_fd,),
            )
        except OSError:
            scratch.rmdir()
            raise
        admitted = False
        try:
            owner=(processes(proc.pid) or {}).get(proc.pid)
            if not owner or owner[1]!=proc.pid:
                raise HTTPException(503,"无法确认新封面执行者的进程身份，未放行渲染")
            result=self.patch(r["attemptId"],pid=proc.pid,pgid=proc.pid,born=owner[3],sourceSha256=src["digest"],
                              inputSha256=digest((folder/"recipe.json").read_bytes()),feeStatus="local",feeCents=0,
                              reason="本机首图处理中")
            _children[(str(self.root),r["attemptId"])]=proc
            admitted = True
            proc.stdin.write(b"begin\n")
            proc.stdin.flush()
            return result
        finally:
            proc.stdin.close()
            if not admitted:
                # No begin signal: EOF ends the supervisor without spawning a renderer.
                proc.wait()
                scratch.rmdir()

    def observe_cover_group(self, receipt):
        key=(str(self.root), receipt["attemptId"])
        child=_children.get(key)
        # Reap an exited supervisor that this process owns. The group check below is
        # still required: a known child exit alone cannot establish descendant exit.
        if child is not None and child.poll() is not None:
            _children.pop(key,None)
        members = owned_group(receipt)
        if members is None and child is not None and child.poll() is not None:
            # ps may have raced the supervisor's exit. Recheck the entire group
            # after reaping it. A surviving renderer must still pass identity checks.
            _children.pop(key, None)
            return owned_group(receipt)
        return members

    def cover_result(self,r):
        folder=self.folder(r)
        attempt=r["attemptId"]
        members=self.observe_cover_group(r)
        if members is None:
            return self.patch(attempt,state="unknown",reason="无法核实所属进程组")
        if members:
            return self.patch(attempt,state="running",processIds=sorted(members),reason="原进程组仍在运行")
        try:
            (folder / "scratch").rmdir()
        except FileNotFoundError:
            pass  # Already reconciled, or dispatched by an earlier worker.
        except OSError:
            return self.patch(attempt, state="unknown", processTreeEnded=True,
                              reason="进程组已退出，临时目录仍有占用或未归档文件，请核对后查回原请求")
        if (folder/"completion.json").is_file():
            try:
                raw=json.loads((folder/"completion.json").read_text())
                file=artifact(folder/"cover.png","image/png")
                if raw["requestId"]!=r["requestId"] or raw["sha256"]!=file["sha256"] or raw["size"]!=file["size"]:
                    raise ValueError
                self.context(r)
                read_compilation(self.directory,r["accountId"],r["compileId"])
            except (ValueError,OSError,KeyError,HTTPException):
                return self.patch(attempt,state="failed",processTreeEnded=True,reason="原首图回执、字节或使用资格不符")
            return self.patch(attempt,state="completed",processTreeEnded=True,artifact=file,reason="首图字节与原请求已核对，临时工作目录已释放")
        if r.get("stopRequested"):
            return self.patch(attempt, state="stopped", processTreeEnded=True,
                              reason="已确认本次进程组退出，临时工作目录已释放，原请求和已保存文件保留")
        return self.patch(attempt,state="failed",processTreeEnded=True,reason="所属进程已退出，缺少有效首图产物")

    async def reconcile(self,c):
        r,_=self.claim(c,False,seal_missing=True)
        attempt=r["attemptId"]
        if r["state"] in ("completed","stopped","failed"):
            return r
        if r.get("journalRegistered") and not r.get("submitted"):
            return r
        if r["nodeKind"]=="cover":
            return self.cover_result(r)
        if r["mode"]=="simulation":
            text=self.provider(r)
            if text:
                return self.finish_text(r,text,"simulated")
            return self.patch(attempt,state="unknown",reason="原服务尚无可核对回执")
        if (str(self.root),attempt) in _tasks:
            return r
        if not r.get("submitted"):
            if r.get("journalRegistered"):
                return r
            table=processes()
            if table is None or not r.get("executorBorn"):
                return self.patch(attempt,state="unknown",reason="无法验证原执行者是否仍会提交")
            old=table.get(r["executorPid"])
            if old and old[3]==r["executorBorn"] and not old[2].startswith("Z"):
                return r
            return self.patch(attempt,state="failed",reason="原执行者已退出，未提交模型请求",feeStatus="not_submitted")
        try:
            reason,text=await asyncio.wait_for(recover_prompt(dict(os.environ),r["sessionId"],r["requestId"],r["afterSeq"],
                              cwd=self.folder(r)/"session"),10)
            if reason=="completed":
                return self.finish_text(r,text,"unreported")
            if reason=="running":
                return self.patch(attempt,state="running",reason="原生会话仍在运行")
        except (OSError,HarnessError,KeyError,ValueError,TimeoutError):
            pass
        return self.patch(attempt,state="unknown",reason="原生请求或费用尚无可读回执")

    async def stop(self,c):
        r,_=self.claim(c,False,seal_missing=True)
        attempt=r["attemptId"]
        if r["state"] in ("completed","failed","stopped"):
            return r
        if r["nodeKind"]!="cover":
            if r.get("journalRegistered") and not r.get("submitted"):
                return r
            task=_tasks.get((str(self.root),attempt))
            if task:
                with running_writer(self.root):
                    task.cancel()
                    await asyncio.gather(task,return_exceptions=True)
                    latest=self.claim(c,False)[0]
                    if not latest.get("submitted") and task.done():
                        return self.patch(attempt,state="stopped",feeStatus="not_submitted",processTreeEnded=True,reason="原提交任务已终止且未送出请求")
                    return latest
            return self.patch(attempt,state="unknown",reason="不能用关闭页面或本地标记代替原请求的停止回执")
        before=self.observe_cover_group(r)
        if before is None:
            return self.patch(attempt,state="unknown",reason="所属进程身份未确认，不实施终止")
        if not before:
            return self.cover_result(r)
        self.patch(attempt,stopRequested=True,observedProcessIds=sorted(before))
        for sig in (signal.SIGTERM,signal.SIGKILL):
            members=self.observe_cover_group(r)
            if members is None:
                break
            if not members:
                return self.cover_result(self.claim(c,False)[0])
            try:
                os.killpg(r["pgid"],sig)
            except ProcessLookupError:
                pass
            for _ in range(15):
                await asyncio.sleep(.1)
                if self.observe_cover_group(r)=={}:
                    return self.cover_result(self.claim(c,False)[0])
        return self.patch(attempt,state="unknown",reason="终止请求已提交，进程范围未确认退出")
