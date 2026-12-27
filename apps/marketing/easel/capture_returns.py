"""Record reviewed shot returns and deliver complete, still-authorized work to allocation."""

from contextlib import closing
from datetime import datetime, timezone
from io import BytesIO
import json
import os
import sqlite3
import subprocess
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from PIL import Image
from pydantic import BaseModel, Field

from . import sku_library, work_allocation
from .capture_planning import CaptureStore, LinkWork, Text, utc
from .media_capabilities import framehash_supported, media_capabilities
from .runtime_control import RuntimeControlError, media_environment
from .operating_accounts_api import selected_account
from .shared_objects import load_blob


class Review(BaseModel):
    commandId: UUID
    assetId: UUID
    fragment: int = Field(ge=1)
    reviewer: Text
    semanticPass: bool
    findings: Text
    cents: int = Field(ge=0, le=10**9)


def inspect_media(command, content, timeout):
    tool = command[0]
    try:
        return subprocess.run(
            command,
            input=content,
            capture_output=True,
            timeout=timeout,
            env=media_environment(os.environ),
            check=True,
        )
    except subprocess.TimeoutExpired as error:
        raise HTTPException(
            504, f"{tool} 检查超时，原件已保留；请在本机媒体任务空闲后重新验收"
        ) from error
    except (OSError, RuntimeControlError) as error:
        raise HTTPException(
            503,
            f"本机无法启动 {tool}；请在环境设置检查 FFmpeg 安装和 SUPERMARKETING_MEDIA_BIN 后重新验收原件",
        ) from error


def media_info(content, *, display=False):
    try:
        with Image.open(BytesIO(content)) as image:
            image.load()
            return {
                "kind": "image",
                "format": image.format,
                "width": image.width,
                "height": image.height,
            }
    except (OSError, ValueError, Image.DecompressionBombError):
        pass
    try:
        result = inspect_media(
            [
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "pipe",
                "-format_whitelist",
                "mov,matroska,webm",
                "-show_entries",
                "format=duration:stream=codec_type,width,height,duration:stream_side_data=rotation",
                "-of",
                "json",
                "pipe:0",
            ],
            content,
            timeout=15,
        )
        obj = json.loads(result.stdout)
        track = next(s for s in obj["streams"] if s["codec_type"] == "video")
        duration = float(track.get("duration") or obj["format"]["duration"])
        if not (
            result.returncode == 0
            and 0 < duration < float("inf")
            and track["width"] > 0
            and track["height"] > 0
        ):
            raise ValueError
        width, height = track["width"], track["height"]
        if display:
            # FFmpeg auto-rotates phone footage before the user crop filter.
            rotation = next((item["rotation"] for item in track.get("side_data_list", [])
                             if "rotation" in item), 0)
            if rotation % 90:
                raise HTTPException(422, "请先校正原片的非直角旋转，再设置取景范围")
            if rotation % 180:
                width, height = height, width
        return {
            "kind": "video",
            "width": width,
            "height": height,
            "duration": duration,
        }
    except (
        ValueError,
        KeyError,
        StopIteration,
        subprocess.CalledProcessError,
    ) as exc:
        raise HTTPException(
            422, "无法验证原件图像或视频轨道，需补传可解析媒体"
        ) from exc


def frame_digest(content, start, end):
    try:
        result = inspect_media(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-xerror",
                "-protocol_whitelist",
                "pipe",
                "-format_whitelist",
                "mov,matroska,webm",
                "-i",
                "pipe:0",
                "-ss",
                str(start),
                "-t",
                str(end - start),
                "-map",
                "0:v:0",
                "-frames:v",
                "1",
                "-an",
                "-f",
                "framehash",
                "-hash",
                "sha256",
                "pipe:1",
            ],
            content,
            timeout=20,
        )
        line = next(
            row
            for row in result.stdout.decode("ascii").splitlines()
            if row and not row.startswith("#")
        )
        digest = line.rsplit(",", 1)[1].strip()
        if len(bytes.fromhex(digest)) != 32:
            raise ValueError
        return digest
    except (
        ValueError,
        IndexError,
        StopIteration,
        subprocess.CalledProcessError,
    ) as error:
        if isinstance(error, subprocess.CalledProcessError):
            try:
                supported = framehash_supported(media_environment(os.environ))
            except RuntimeControlError:
                supported = None
            if supported is False:
                raise HTTPException(
                    503, "当前 FFmpeg 缺少 framehash 输出能力。原件与片段已保留，请修复媒体环境后重试验收。"
                ) from error
        raise HTTPException(
            422, "片段内未能实际解码视频帧，请检查原件及时码"
        ) from error


def init(db):
    # The caller already owns the capture transaction.
    db.execute("""CREATE TABLE IF NOT EXISTS capture_receipt(id TEXT PRIMARY KEY, shot TEXT, asset TEXT,
        fragment INTEGER, body TEXT NOT NULL, accepted INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS capture_delivery(receipt TEXT,work TEXT,account TEXT,state TEXT,detail TEXT,
        PRIMARY KEY(receipt,work))""")
    db.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS capture_adopted_shot ON capture_receipt(shot) WHERE accepted=1"""
    )


    db.execute("""CREATE TABLE IF NOT EXISTS capture_handoff(
        receipt TEXT NOT NULL REFERENCES capture_receipt,work TEXT NOT NULL,account TEXT NOT NULL,
        queued TEXT NOT NULL,delivered TEXT,PRIMARY KEY(receipt,work))""")
    # Both acceptance and linking to an already accepted shot create an intent
    # inside their original transaction, before the cross-ledger dispatch.
    db.execute("""CREATE TRIGGER IF NOT EXISTS capture_enqueue_review
        AFTER INSERT ON capture_receipt WHEN NEW.accepted=1 BEGIN
        INSERT OR IGNORE INTO capture_handoff(receipt,work,account,queued)
        SELECT NEW.id,json_extract(b.value,'$.workId'),json_extract(b.value,'$.accountId'),
               json_extract(NEW.body,'$.received')
        FROM shot s,json_each(s.body,'$.beneficiaries') b
        WHERE s.id=NEW.shot AND json_extract(b.value,'$.workId')<>'';
        END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS capture_enqueue_link
        AFTER UPDATE OF body ON shot BEGIN
        INSERT OR IGNORE INTO capture_handoff(receipt,work,account,queued)
        SELECT r.id,json_extract(b.value,'$.workId'),json_extract(b.value,'$.accountId'),
               strftime('%Y-%m-%dT%H:%M:%fZ','now')
        FROM capture_receipt r,json_each(NEW.body,'$.beneficiaries') b
        WHERE r.shot=NEW.id AND r.accepted=1 AND json_extract(b.value,'$.workId')<>'';
        END""")


def recover_missing_intents(db, viewer):
    """Restore the gap left by older stores between receipt commit and dispatch."""
    db.execute("""INSERT OR IGNORE INTO capture_handoff(receipt,work,account,queued)
        SELECT r.id,json_extract(b.value,'$.workId'),?,json_extract(r.body,'$.received')
        FROM capture_receipt r JOIN shot s ON r.shot=s.id JOIN json_each(s.body,'$.beneficiaries') b
        LEFT JOIN capture_delivery d ON d.receipt=r.id AND d.work=json_extract(b.value,'$.workId')
        WHERE r.accepted=1 AND d.receipt IS NULL AND json_extract(b.value,'$.accountId')=?
           AND json_extract(b.value,'$.workId')<>''""",(viewer,viewer))


def usable(root, asset, fragment, account):
    with sku_library.connect(root) as db:
        row = sku_library.allow(db, asset, "production", account=account, whole=False)
        fragments = sku_library.fragments(db, asset, "production", account=account)
        proof = next((f for f in fragments if f["version"] == fragment), None)
        if proof is None:
            raise HTTPException(403, "片段已撤回、未授权或素材版本已变化")
        return dict(row), proof


def allocation(root, work):
    path = root / "signals.sqlite3"
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='allocation_work'"
        ).fetchone():
            return None
        row = db.execute(
            """SELECT w.*,r.campaign,g.id gap FROM allocation_work w JOIN work_ref r ON r.id=w.id
            LEFT JOIN allocation_gap g ON g.work=w.id WHERE w.id=?""",
            (work,),
        ).fetchone()
        return dict(row) if row else None


def routes(directory):
    store = CaptureStore(directory)
    router = APIRouter(prefix="/api/capture")

    @router.get("/media-capabilities")
    def check_media_capabilities():
        return media_capabilities(os.environ)

    def trace(db, sid, viewer):
        init(db)
        states = {}

        def visible(row):
            receipt = json.loads(row["body"])
            try:
                usable(directory.root, row["asset"], row["fragment"], viewer)
                return {**receipt, "usable": True}
            except HTTPException as error:
                return {
                    "receiptId": row["id"],
                    "shotId": sid,
                    "usable": False,
                    "reason": str(error.detail),
                    "semanticPass": receipt["semanticPass"],
                    "simulation":receipt.get("simulation",False),
                    "cents": receipt["cents"],
                    "settledCents": receipt.get("settledCents", 0),
                }

        result = []
        for row in db.execute("SELECT * FROM capture_receipt WHERE shot=? ORDER BY rowid", (sid,)):
            receipt = visible(row)
            deliveries = []
            for recorded in db.execute(
                "SELECT detail,work FROM capture_delivery WHERE receipt=? ORDER BY rowid", (row["id"],)
            ):
                detail = json.loads(recorded["detail"])
                if not receipt["usable"]:
                    detail.pop("asset", None)
                    detail.pop("fragment_version", None)
                work = recorded["work"]
                if work not in states:
                    current = allocation(directory.root, work)
                    states[work] = current["state"] if current else None
                deliveries.append({**detail, "currentState": states[work]})
            queued=db.execute("""SELECT 1 FROM capture_handoff WHERE receipt=? AND account=?
                                        AND delivered IS NULL""",(row["id"],viewer)).fetchone()
            result.append({**receipt,"handoffPending":bool(queued),"deliveries": deliveries})
        return result

    def dispatch(db, sid, only_account=None):
        shot = store.shot(db, sid)
        needed = {}
        # A gap may span several briefs. Partition by the exact beneficiary,
        # never by SKU or by the account alone.
        briefs = {}
        origins = {}
        deadlines = {}
        for row in db.execute(
            """SELECT s.body,s.brief,f.generation,f.source,f.simulation FROM shot s
               LEFT JOIN capture_followup f ON f.brief=s.brief
               WHERE json_extract(s.body,'$.campaignId')=?""", (shot["campaignId"],)
        ):
            item = json.loads(row[0])
            briefs[item["shotId"]] = row[1]
            deadlines[item["shotId"]] = item["deadline"]
            if row[2] is not None:
                origins[item["shotId"]] = (row[2],row[3],row[4])
            for u in item["beneficiaries"]:
                if not u["workId"]:
                    continue
                needed.setdefault((u["workId"], u["accountId"]), set()).add(
                    item["shotId"]
                )
        for key, required in needed.items():
            if sid not in required:
                continue
            wid, account = key
            if only_account and account!=only_account:
                continue
            accepted = []
            blocked = ""
            status = "waiting"
            for required_id in sorted(required):
                r = db.execute(
                    "SELECT * FROM capture_receipt WHERE shot=? AND accepted=1",
                    (required_id,),
                ).fetchone()
                if r is None:
                    blocked = "待补镜头 " + required_id
                else:
                    accepted.append(r)
                    generations=json.loads(r["body"]).get("approvedGenerations",{})
                    if account in generations and generations[account]!=directory.get(account)["bindingGeneration"]:
                        blocked="验收后受益账号已换绑，请复核原回执"
                        status="rights_denied"
                        continue
                    try:
                        usable(directory.root, r["asset"], r["fragment"], account)
                    except HTTPException as e:
                        blocked = str(e.detail)
                        status = "rights_denied"
            if not accepted:
                continue
            linked = [origins[key] for key in required if key in origins]
            if linked and not blocked:
                from .capture_followups import options
                generation = directory.get(account)["bindingGeneration"]
                available, sources, _ = options(directory.root,account,generation)
                if wid not in available or any(gen!=generation or ref not in sources for gen,ref,_ in linked):
                    blocked="补拍来源或账号绑定已变化，请核查原工作与素材"
                    status="rights_denied"
            work = allocation(directory.root, wid)
            if (
                not work
                or work["account"] != account
                or work["campaign"] != shot["campaignId"]
            ):
                blocked = "未关联该账号及活动的原分配工作"
            elif datetime.fromisoformat(work["deadline"]) <= datetime.now(
                timezone.utc
            ) or any(datetime.fromisoformat(json.loads(r["body"])["received"]) > datetime.fromisoformat(deadlines[r["shot"]]) for r in accepted):
                blocked = "已过工作或镜头截止；保留素材供后续新机会核验"
                status = "expired"
            if blocked:
                detail = {
                    "work": wid,
                    "account": account,
                    "status": status,
                    "woken": False,
                    "reason": blocked,
                }
            elif work["gap"]:
                last = max(
                    accepted, key=lambda row: (json.loads(row["body"])["received"],row["id"])
                )
                wake_id = f"{briefs[last['shot']]}:{wid}:{last['id']}"
                detail = work_allocation.wake_gap(
                    directory,
                    work_id=wid,
                    gap_id=work["gap"],
                    asset_id=last["asset"],
                    accepted_id=wake_id,
                    fragment_version=last["fragment"],
                )
            else:
                detail = {
                    "work": wid,
                    "account": account,
                    "status": work["state"],
                    "woken": False,
                    "reason": "原工作没有待唤醒缺口",
                }
            if any(simulated for _,_,simulated in linked):
                detail = {**detail,"simulation":True,"reason":"演练来源 · "+detail["reason"]}
            for r in accepted:
                prior = db.execute(
                    "SELECT detail FROM capture_delivery WHERE receipt=? AND work=?",
                    (r["id"], wid),
                ).fetchone()
                db.execute("""UPDATE capture_handoff SET delivered=?
                      WHERE receipt=? AND work=? AND account=? AND delivered IS NULL""",
                      (utc(datetime.now(timezone.utc)),r["id"],wid,account))
                if prior and json.loads(prior[0]).get("woken"):
                    continue  # Preserve the historical wake; current rights are checked at the next read.
                db.execute(
                    "INSERT OR REPLACE INTO capture_delivery VALUES(?,?,?,?,?)",
                    (r["id"], wid, account, detail["status"], json.dumps(detail)),
                )

    @router.post("/handoffs/recover")
    def recover(request: Request, accountId:UUID, bindingGeneration:int):
        viewer=selected_account(directory,request)
        if viewer!=str(accountId) or directory.get(viewer)["bindingGeneration"]!=bindingGeneration:
            raise HTTPException(409,"请回到原账号并核对绑定代次")
        with store.db() as db:
            init(db)
            recover_missing_intents(db,viewer)
            jobs=list(db.execute("""SELECT DISTINCT r.shot FROM capture_handoff h JOIN capture_receipt r
                ON h.receipt=r.id WHERE h.account=? AND h.delivered IS NULL ORDER BY h.queued LIMIT 50""",(viewer,)))
        completed=[]
        for job in jobs:
            with store.db() as db:
                if selected_account(directory,request)!=viewer or directory.get(viewer)["bindingGeneration"]!=bindingGeneration:
                    raise HTTPException(409,"账号已切换，已完成的交接可按原回执查回")
                dispatch(db,job["shot"],viewer)
                completed.append(job["shot"])
        with store.db() as db:
            remaining=db.execute("SELECT COUNT(*) FROM capture_handoff WHERE account=? AND delivered IS NULL",(viewer,)).fetchone()[0]
        return {"processedShots":completed,"pending":remaining}

    @router.get("/shots/{sid}/returns")
    def history(sid: UUID, request: Request):
        with store.db() as db:
            store.shot(db, str(sid))
            return trace(db, str(sid), selected_account(directory, request))

    @router.get("/works/{wid}/capture")
    def by_work(wid: str, request: Request):
        with store.db() as db:
            result = []
            for row in db.execute("SELECT id,body FROM shot"):
                shot = json.loads(row["body"])
                if any(use["workId"] == wid for use in shot["beneficiaries"]):
                    result.append(
                        {
                            "shot": shot,
                            "receipts": trace(
                                db, row["id"], selected_account(directory, request)
                            ),
                        }
                    )
            return result

    @router.post("/briefs/{bid}/needs/{nid}/link")
    def link_work(bid: UUID, nid: UUID, req: LinkWork):
        result = store.link_work(str(bid), str(nid), req)
        with store.db() as db:
            init(db)
            # A reviewed shot can precede allocation. Replaying this command also
            # repairs an interrupted handoff using the original receipt identity.
            for sid in result["shotIds"]:
                if db.execute("SELECT 1 FROM capture_receipt WHERE shot=? AND accepted=1", (sid,)).fetchone():
                    dispatch(db, sid)
        return result

    @router.post("/shots/{sid}/dispatch")
    def retry_delivery(sid: UUID, request: Request):
        viewer = selected_account(directory, request)
        with store.db() as db:
            init(db)
            accepted = db.execute(
                "SELECT asset,fragment FROM capture_receipt WHERE shot=? AND accepted=1",
                (str(sid),),
            ).fetchone()
            if not accepted:
                raise HTTPException(409, "该镜头尚无合格回传")
            usable(directory.root, accepted["asset"], accepted["fragment"], viewer)
            dispatch(db, str(sid))
            return trace(db, str(sid), viewer)

    @router.post("/shots/{sid}/returns")
    def review(sid: UUID, req: Review, request: Request):
        sid = str(sid)
        asset = str(req.assetId)
        viewer = selected_account(directory, request)
        usable(directory.root, asset, req.fragment, viewer)

        def change(db):
            init(db)
            shot = store.shot(db, sid)
            if req.reviewer != shot["reviewer"]:
                raise HTTPException(422, "请由拍摄单指定验收人复核")
            rights = []
            for use in shot["beneficiaries"]:
                try:
                    record, proof = usable(
                        directory.root, asset, req.fragment, use["accountId"]
                    )
                    rights.append(use["accountId"])
                except HTTPException as e:
                    if e.status_code not in (403, 404):
                        raise
            if not rights:
                raise HTTPException(403, "片段缺少受益账号当前制作许可或已撤回")
            if (record["sku"], record["variant"]) != (shot["sku"], shot["variant"]):
                raise HTTPException(422, "回传素材的 SKU 或变体不匹配")
            with sku_library.connect(directory.root) as db_assets:
                record = sku_library.allow(
                    db_assets, asset, "production", account=rights[0], whole=False
                )
                content = load_blob(db_assets, "blob", record["digest"])
            tech = media_info(content)
            if tech["kind"] == "video":
                sec = proof.get("seconds")
                if not sec or not 0 <= sec[0] < sec[1] <= tech["duration"] + 0.001:
                    raise HTTPException(422, "片段时码超出实际视频或未提供时码")
                tech["firstFrameSha256"] = frame_digest(content, *sec)
            elif not proof.get("region"):
                raise HTTPException(422, "静态原件需要有效画面区域")
            if tech["width"] < shot.get("minWidth", 1) or tech["height"] < shot.get(
                "minHeight", 1
            ):
                raise HTTPException(422, "回传尺寸低于镜头最低规格")
            if shot.get("minSeconds", 0) > 0 and (
                tech["kind"] != "video" or sec[1] - sec[0] + 0.001 < shot["minSeconds"]
            ):
                raise HTTPException(422, "回传片段时长不满足镜头规格")
            prior = db.execute(
                "SELECT * FROM capture_receipt WHERE shot=? AND accepted=1", (sid,)
            ).fetchone()
            if prior:
                if (
                    prior["asset"] == asset
                    and prior["fragment"] == req.fragment
                    and req.semanticPass
                ):
                    frozen = json.loads(prior["body"])
                    if (req.cents, req.findings, req.reviewer) != (
                        frozen["cents"],
                        frozen["findings"],
                        frozen["reviewer"],
                    ):
                        raise HTTPException(409, "已采用回执的验收结论或费用不同")
                    return {"receiptId": prior["id"]}
                raise HTTPException(409, "镜头已采用其他回传")
            rid = str(uuid4())
            item = {
                "receiptId": rid,
                "simulation": bool(shot.get("simulation")),
                "shotId": sid,
                "assetId": asset,
                "assetVersion": record["version"],
                "digest": record["digest"],
                "actualBytes": len(content),
                "fragment": req.fragment,
                "proof": proof,
                "technical": tech,
                "variant": record["variant"],
                "semanticPass": req.semanticPass,
                "findings": req.findings,
                "reviewer": req.reviewer,
                "cents": req.cents,
                "settledCents": req.cents if req.semanticPass and not shot.get("simulation") else 0,
                "settlementId": rid if req.semanticPass and not shot.get("simulation") else None,
                "costSource": "验收人登记",
                "received": utc(datetime.now(timezone.utc)),
                "approvedAccounts": rights,
                "approvedGenerations": {a:directory.get(a)["bindingGeneration"] for a in set(rights)},
            }
            db.execute(
                "INSERT INTO capture_receipt VALUES(?,?,?,?,?,?)",
                (
                    rid,
                    sid,
                    asset,
                    req.fragment,
                    json.dumps(item),
                    int(req.semanticPass),
                ),
            )
            if req.semanticPass and shot["booking"] and shot["booking"]["status"] == "reserved":
                booking = shot["booking"]
                revision = booking["revision"]+1
                db.execute("UPDATE booking SET status='completed',revision=? WHERE shot=?",(revision,sid))
                db.execute("DELETE FROM resource_use WHERE shot=?",(sid,))
                db.execute("INSERT INTO history VALUES(?,?,?)",(sid,revision,json.dumps({
                    **booking,"revision":revision,"status":"completed","instances":shot["resources"],
                    "receiptId":rid,"reason":"镜头验收通过，释放预约资源"})))
            return {"receiptId": rid}

        result = store.execute("return:" + sid, req, change)
        # Replay retries the independent allocation delivery after the receipt commits.
        with store.db() as db:
            init(db)
            dispatch(db, sid)
            return next(
                r
                for r in trace(db, sid, viewer)
                if r["receiptId"] == result["receiptId"]
            )

    return router
