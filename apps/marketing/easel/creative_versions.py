"""Per-work immutable creative revisions, component hashes and exact-version content review."""

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
import re
from typing import Literal
from uuid import UUID, uuid4
import wave

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import creative_approval, creative_catalog, shared_objects, sku_library, work_generation
from .account_packages import AccountPackages
from .creative_render import photographs, render, validate_cover
from .creative_media import video_excerpt
from .marketing_signals import QUESTION_PREFIX
from .method_canvas import read_compilation
from .operating_accounts_api import selected_account
from .work_runs import WorkRuns


class PublicationNotes(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    summary: str = Field(default="", max_length=1000)
    photoCaption: str = Field(default="", max_length=500)
    photoLicense: str = Field(default="", max_length=1000)
    detailCaption: str = Field(default="", max_length=500)
    detailLicense: str = Field(default="", max_length=1000)


class Generate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    commandId: UUID
    runId: UUID
    format: Literal["cards", "article", "photo_cards"]
    title: str = Field(min_length=1, max_length=160)
    interviewAssetId: UUID | None = None
    detailAssetId: UUID | None = None
    fragments: list[int] = Field(default_factory=list, max_length=40)
    sharePreview: bool = False
    expectedVersionId: UUID | None = None
    notes: PublicationNotes | None = None
    catalogPackageVersion: int | None = Field(default=None, ge=0)
    catalogObservationIds: list[UUID] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def check_interview(self):
        if self.format == "photo_cards":
            if self.interviewAssetId is not None or self.fragments:
                raise ValueError("纯图文请移除访谈，或选择带音轨的作品形式")
        elif self.interviewAssetId is None or not self.fragments:
            raise ValueError("访谈作品须选择音轨和已标注的片段")
        return self


class TimeRange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    start: float = Field(ge=0)
    end: float = Field(gt=0)


class Review(BaseModel):
    region: Literal["左上", "上中", "右上", "左中", "中心", "右中", "左下", "下中", "右下"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    timeRange: TimeRange | None = Field(default=None, exclude_if=lambda value: value is None)
    commandId: UUID
    stage: Literal["design", "preview", "technical", "delivery", "component"] | None = Field(default=None, exclude_if=lambda value: value is None)
    expectedReviewRevision: int | None = Field(default=None, ge=0, strict=True, exclude_if=lambda value: value is None)
    versionId: UUID
    decision: Literal["approve", "changes"]
    part: str = Field(min_length=1, max_length=80)
    actor: str = Field(min_length=1, max_length=160)
    note: str = Field(min_length=1, max_length=2000)


class CheckVersion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    review: dict | None = None


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class CreativeStore:
    def __init__(self, directory):
        self.directory = directory
        self.runs = WorkRuns(directory)

    @contextmanager
    def db(self):
        with self.runs.db() as db:
            for ddl in (
                "CREATE TABLE IF NOT EXISTS creative_generation_review(version TEXT PRIMARY KEY REFERENCES creative_version(id), body TEXT NOT NULL, created TEXT NOT NULL)",
                "CREATE TABLE IF NOT EXISTS creative_generation_review_legacy(version TEXT PRIMARY KEY REFERENCES creative_version(id), body TEXT NOT NULL, created TEXT NOT NULL)",
                "CREATE TABLE IF NOT EXISTS creative_version(id TEXT PRIMARY KEY,work TEXT REFERENCES allocation_work,account TEXT,run TEXT REFERENCES work_run,number INTEGER,parent TEXT,body TEXT NOT NULL,created TEXT,UNIQUE(work,number))",
                "CREATE TABLE IF NOT EXISTS creative_blob(digest TEXT PRIMARY KEY,content BLOB NOT NULL)",
                "CREATE TABLE IF NOT EXISTS creative_file(version TEXT REFERENCES creative_version,key TEXT,name TEXT,mime TEXT,digest TEXT REFERENCES creative_blob,PRIMARY KEY(version,key))",
                "CREATE TABLE IF NOT EXISTS creative_review(id TEXT PRIMARY KEY,version TEXT REFERENCES creative_version,body TEXT NOT NULL)",
                "CREATE TABLE IF NOT EXISTS creative_command(id TEXT PRIMARY KEY,signature TEXT NOT NULL,result TEXT NOT NULL)",
            ):
                db.execute(ddl)
            shared_objects.create_references(db)
            yield db

    @staticmethod
    def row(db, vid):
        row = db.execute(
            "SELECT * FROM creative_version WHERE id=?", (str(vid),)
        ).fetchone()
        if row is None:
            raise HTTPException(404, "作品版本不存在")
        return row

    @staticmethod
    def head(db, work):
        row = db.execute(
            "SELECT id FROM creative_version WHERE work=? ORDER BY number DESC LIMIT 1",
            (work,),
        ).fetchone()
        return row[0] if row else None

    @staticmethod
    def approval(db, vid):
        reviews = [
            json.loads(r[0])
            for r in db.execute(
                "SELECT body FROM creative_review WHERE version=? ORDER BY rowid",
                (vid,),
            )
        ]
        relevant = [
            r for r in reviews if creative_approval.is_delivery(r) or r["decision"] == "changes"
        ]
        last = relevant[-1] if relevant else None
        return reviews, last if last and creative_approval.is_delivery(last) else None

    def interview(self, account, source, fragment_ids):
        with sku_library.connect(self.directory.root) as db:
            asset = sku_library.allow(
                db, source, "production", account=account, whole=False
            )
            blob = shared_objects.load_blob(db, "blob", asset["digest"])
            try:
                with wave.open(BytesIO(blob), "rb") as audio:
                    count = audio.getnframes()
                    if (
                        not count
                        or len(audio.readframes(count))
                        != count * audio.getsampwidth() * audio.getnchannels()
                    ):
                        raise wave.Error("incomplete audio track")
                    duration = count / audio.getframerate()
            except (wave.Error, EOFError, ZeroDivisionError) as error:
                raise HTTPException(422, "请采用有可解析时长的 WAV 访谈") from error
            fragments = {
                r["version"]: r
                for r in sku_library.fragments(db, source, "production", account)
            }
            chosen = []
            for f in dict.fromkeys(fragment_ids):
                item = fragments.get(f)
                if not item:
                    raise HTTPException(403, "访谈片段已撤回或版本不再有效")
                if (
                    item["kind"] != "转录"
                    or not item.get("seconds")
                    or item["seconds"][1] > duration + 0.001
                ):
                    raise HTTPException(422, "访谈片段须为原音轨时长内的转录")
                chosen.append(item)
            return {
                "assetId": source,
                "assetVersion": asset["version"],
                "sha256": asset["digest"],
                "duration": duration,
                "fragments": chosen,
            }

    def valid(self, account, body):
        run = body["sourceRun"]
        read_compilation(self.directory, account, run["compileId"])
        ctx = self.runs.manifests.recover(account, run["manifestId"])
        if not ctx["ready"]:
            raise HTTPException(403, "制作上下文或原料授权已失效")
        for ref in ctx["inputs"]:
            if (
                ref.get("digest")
                and sha256(ref["value"].encode()).hexdigest() != ref["digest"]
            ):
                raise HTTPException(409, "制作依据已修订，请重新审阅")
        detail_photo = body["materials"].get("detailPhoto")
        if detail_photo:
            with sku_library.connect(self.directory.root) as db:
                actual = sku_library.allow(
                    db, detail_photo["assetId"], "production", account
                )
                if (actual["version"], actual["digest"]) != (
                    detail_photo["assetVersion"],
                    detail_photo["sha256"],
                ):
                    raise HTTPException(409, "补充摄影素材版本已变化")
        replacement = body["materials"].get("replacementCover")
        if replacement:
            with sku_library.connect(self.directory.root) as db:
                current = sku_library.allow(
                    db, replacement["assetId"], "production", account
                )
                if (
                    current["digest"] != replacement["sha256"]
                    or current["version"] != replacement["assetVersion"]
                ):
                    raise HTTPException(409, "替换封面素材版本已变更")
        old = body["materials"]["interview"]
        if body["format"] == "photo_cards" and old is None:
            return ctx
        current = self.interview(
            account, old["assetId"], [x["version"] for x in old["fragments"]]
        )
        if old != current:
            raise HTTPException(409, "访谈版本已变化")
        return ctx

    def shared(self, db, row, body):
        if not body.get("sharePreview"):
            return False
        try:
            ctx = self.valid(row["account"], body)
            creative_catalog.require_current(self.directory, body)
            work_generation.require_passed(work_generation.review_creative(self, db, row, body))
            outward = self.runs.manifests.recover(
                row["account"], body["sourceRun"]["manifestId"], outbound=True
            )
            if not outward["ready"]:
                return False
            if any(ref["kind"] in ("brand", "memory") for ref in ctx["references"]):
                return False
            sources = {body["materials"]["assetId"]}
            if body["materials"]["interview"]:
                sources.add(body["materials"]["interview"]["assetId"])
            replacement = body["materials"].get("replacementCover")
            if replacement:
                sources.add(replacement["assetId"])
            detail = body["materials"].get("detailPhoto")
            if detail:
                sources.add(detail["assetId"])
            sources.update(
                ref["key"]
                for ref in ctx["references"]
                if ref["kind"] in ("asset", "fragment", "style")
            )
            with sku_library.connect(self.directory.root) as db:
                return all(
                    sku_library.access_snapshot(db, a)["visibility"] == "workspace"
                    for a in sources
                )
        except HTTPException:
            return False

    def delivery_status(self, db, row, *, approval=None, archived=False):
        """Project live eligibility from the same checks used at the delivery boundary."""
        if approval is None:
            approval = self.approval(db, row["id"])[1]
        try:
            if not archived and self.head(db, row["work"]) != row["id"]:
                raise HTTPException(409, "旧审批不适用于当前作品")
            if not approval or not creative_approval.is_delivery(approval):
                raise HTTPException(409, "需要当前版本的有效整体审批")
            if approval.get("stage") == "delivery" and (
                not approval.get("approvalScope") or not approval.get("approvalScopeId")
            ):
                raise HTTPException(409, "原审阅缺少完整批准范围，请重新审阅")
            body = json.loads(row["body"])
            context = self.valid(row["account"], body)
            if not archived:
                creative_catalog.require_current(self.directory, body)
            generation = work_generation.review_creative(self, db, row, body)
            work_generation.require_passed(generation)
            if not generation.get("generationReport"):
                self.check_version_files(db, row["id"])
            current = creative_approval.snapshot(self, db, row, body, context)
            creative_approval.validate_scope(approval.get("approvalScope"), current, archived)
            manifest = body.get("sourceRun", {}).get("manifestId")
            if not manifest or not self.runs.manifests.recover(row["account"], manifest, outbound=True)["ready"]:
                raise HTTPException(403, "制作上下文缺少对外交付权利，请重审当前作品")
        except HTTPException as exc:
            return {"eligible": False, "reason": exc.detail, "statusCode": exc.status_code}
        return {"eligible": True, "reviewId": approval["reviewId"],
                "approvalScopeId": approval.get("approvalScopeId"), "approvalScope": approval.get("approvalScope")}

    def version(self, db, row, details=False, public=False, viewer=None, *, delivery=None):
        vid = row["id"]
        body = json.loads(row["body"])
        reviews, approval = self.approval(db, vid)
        files = [
            {
                "key": r["key"],
                "name": r["name"],
                "mime": r["mime"],
                "sha256": r["digest"],
                "url": f"/api/creatives/versions/{vid}/files/{r['key']}",
            }
            for r in db.execute(
                "SELECT * FROM creative_file WHERE version=? ORDER BY rowid", (vid,)
            )
        ]
        current = self.head(db, row["work"]) == vid
        if delivery is None:
            delivery = self.delivery_status(db, row, approval=approval) if approval else {
                "eligible": False, "reason": "尚无有效的整体审批"
            }
        eligible = current and delivery["eligible"]
        result = {
            "versionId": vid,
            "number": row["number"],
            "parent": row["parent"],
            "title": body["title"],
            "format": body["format"],
            "workId": row["work"],
            "accountId": row["account"],
            "runId": row["run"],
            "head": current,
            "approved": eligible,
            "reviewId": approval["reviewId"] if approval else None,
            "files": files,
            "created": row["created"],
        }
        if details:
            self.valid(row["account"], body)
            result.update(body)
            if body.get("catalogClaims"):
                result["catalogCheck"] = creative_catalog.check(self.directory, body)
            result.update(work_generation.review_creative(self, db, row, body))
            # Keep pre-verdict comments visible only in the owner's version details.
            legacy = db.execute("""SELECT body,created FROM creative_generation_review_legacy WHERE version=?
                                  UNION ALL SELECT body,created FROM creative_generation_review WHERE version=?""",
                                (vid, vid)).fetchall()
            result["generationReviewHistory"] = [
                {**review, "created": item["created"]} for item in legacy
                if not (review := json.loads(item["body"])).get("verdicts")
            ]
            result["reviews"] = reviews
            result["reviewRevision"] = len(reviews)
            result["deliveryStatus"] = delivery
        if public:
            allowed = self.shared(db, row, body)
            if not allowed and viewer != row["account"]:
                result.update(title="此版本尚未共享", files=[], reviewId=None)
            elif not allowed and body.get("sharePreview"):
                result["sharingBlocked"] = True
            result.update(
                sharedPreview=f"/api/creatives/versions/{vid}/shared/preview"
                if allowed
                else None,
                publicCoverUrl=f"/api/creatives/versions/{vid}/shared/cover"
                if allowed
                else None,
                publicExcerpt=" ".join(body["paragraphs"][:2])[:200]
                if allowed
                else None,
            )
        return result

    def write(self, db, command, key, change):
        sign = sha256(encoded(key).encode()).hexdigest()
        seen = db.execute(
            "SELECT * FROM creative_command WHERE id=?", (str(command),)
        ).fetchone()
        if seen:
            if seen["signature"] != sign:
                raise HTTPException(409, "同一命令的归属或内容不同")
            return seen["result"]
        result = change()
        db.execute(
            "INSERT INTO creative_command VALUES(?,?,?)", (str(command), sign, result)
        )
        return result

    def persist(self, db, work, account, run, parent, body, files):
        if body.get("notes"):
            files["notes"] = ("publication-notes.json", "application/json", encoded(body["notes"]).encode())
        number = db.execute(
            "SELECT COALESCE(max(number),0)+1 FROM creative_version WHERE work=?",
            (work,),
        ).fetchone()[0]
        vid = str(uuid4())
        db.execute(
            "INSERT INTO creative_version VALUES(?,?,?,?,?,?,?,?)",
            (vid, work, account, run, number, parent, encoded(body), timestamp()),
        )
        for key, (name, mime, content) in files.items():
            digest = sha256(content).hexdigest()
            shared_objects.store_blob(db, "creative_blob", digest, content)
            db.execute(
                "INSERT INTO creative_file VALUES(?,?,?,?,?)",
                (vid, key, name, mime, digest),
            )
        return vid

    def generate(self, account, work, req):
        with self.db() as db:
            self.runs.owner(db, account, work)

            def create():
                if not req.title.strip():
                    raise HTTPException(422, "请填写非空标题")
                parent = self.head(db, work)
                if parent != (
                    str(req.expectedVersionId) if req.expectedVersionId else None
                ):
                    raise HTTPException(409, "作品当前版本已变化，请刷新")
                r = self.runs.run(db, account, work, str(req.runId))
                rv = self.runs.view(db, r)
                if rv["state"] != "completed":
                    raise HTTPException(409, "请先完成原工作 Run 并采用节点产物")
                parts = {}
                for n in rv["nodes"]:
                    if n["state"] == "adopted" and n["artifact"]:
                        item = db.execute(
                            "SELECT content,digest FROM work_run_artifact WHERE run=? AND id=?",
                            (r["id"], n["artifact"]["id"]),
                        ).fetchone()
                        if (
                            not item
                            or sha256(item["content"]).hexdigest() != item["digest"]
                        ):
                            raise HTTPException(409, "已采用节点文件摘要不匹配")
                        parts[n["key"]] = item["content"]
                if "body" not in parts or "cover" not in parts:
                    raise HTTPException(409, "Run 缺少已采用正文或封面")
                compiled = read_compilation(self.directory, account, rv["compileId"])
                ctx = self.runs.manifests.recover(account, rv["manifestId"])
                if not ctx["ready"]:
                    raise HTTPException(403, "制作上下文不可用")
                interview = self.interview(
                    account, str(req.interviewAssetId), req.fragments
                ) if req.interviewAssetId else None
                used = {
                    (ref["key"], ref["version"])
                    for ref in ctx["references"]
                    if ref["kind"] == "fragment"
                }
                if any(
                    (str(req.interviewAssetId), number) not in used
                    for number in req.fragments
                ):
                    raise HTTPException(409, "所选访谈片段未进入本 Run 的制作上下文")
                fragments = interview["fragments"] if interview else []
                quotes = [f"“{f['text']}”" for f in fragments]
                adopted = parts["body"].decode("utf-8").strip()
                if not adopted:
                    raise HTTPException(422, "已采用正文为空")
                paragraphs = [
                    s.strip() for s in re.split(r"\n\s*\n", adopted) if s.strip()
                ]
                facts = [v["value"] for v in ctx["inputs"] if v["kind"] == "fact"]
                if req.format == "cards":
                    sections = ["音轨转录\n" + quotes[0], *paragraphs]
                    if len(quotes) > 1:
                        sections.append(
                            "补充音轨转录\n" + "\n".join(quotes[1:])
                        )
                else:
                    sections = paragraphs
                pack = AccountPackages(self.directory).pin(
                    account, rv["packageVersion"]
                )
                source = {
                    k: rv[k]
                    for k in (
                        "id",
                        "compileId",
                        "manifestId",
                        "packageVersion",
                        "methodVersion",
                        "branch",
                    )
                }
                with sku_library.connect(self.directory.root) as materials_db:
                    selected = sku_library.allow(
                        materials_db, rv["assetId"], "production", account
                    )
                    variant = selected["variant"]
                    sku = selected["sku"]
                    source_bytes = shared_objects.load_blob(
                        materials_db, "blob", selected["digest"]
                    )
                    marks = {
                        m["version"]: m
                        for m in sku_library.fragments(
                            materials_db, rv["assetId"], "production", account
                        )
                    }
                    crop_fragment = next(
                        (
                            ref["version"]
                            for ref in ctx["references"]
                            if ref["kind"] == "fragment"
                            and ref["key"] == rv["assetId"]
                            and ref["version"] in marks
                            and marks[ref["version"]].get("region")
                        ),
                        None,
                    )
                    region = marks[crop_fragment]["region"] if crop_fragment is not None else None
                    media = photographs(source_bytes, region)
                    credit = "图像来源：" + selected["source"]
                    media_proof = {
                        "source": selected["source"],
                        "originalName": selected["name"],
                        "sourceSha256": selected["digest"],
                        "crop": region,
                    }
                    detail_photo = None
                    if req.detailAssetId:
                        detail = sku_library.allow(
                            materials_db, str(req.detailAssetId), "production", account
                        )
                        if (detail["sku"], detail["variant"]) != (
                            sku,
                            variant,
                        ) or detail["digest"] == selected["digest"]:
                            raise HTTPException(
                                409, "补充摄影素材须为同一变体的不同取景"
                            )

                        def original(asset):
                            while asset["parent"]:
                                asset = sku_library.current(
                                    materials_db, asset["parent"]
                                )
                            return asset["id"]

                        if original(detail) != original(selected):
                            raise HTTPException(
                                409, "当前局部配图与主图缺少同一原片的派生依据"
                            )
                        raw = shared_objects.load_blob(
                            materials_db, "blob", detail["digest"]
                        )
                        _, mime, pixels = photographs(raw)["photo"]
                        media["detail"] = ("detail.jpg", mime, pixels)
                        detail_photo = {
                            "assetId": detail["id"],
                            "assetVersion": detail["version"],
                            "sha256": detail["digest"],
                            "source": detail["source"],
                            "transform": detail["transform"],
                            "sourceRoot": original(detail),
                        }
                        if detail["source"] != selected["source"]:
                            credit += "；局部图来源：" + detail["source"]
                    elif "detail" in media and crop_fragment is not None:
                        media_proof["cropFragment"] = crop_fragment
                    if interview is None:
                        for ref in ctx["references"]:
                            if ref["kind"] == "asset":
                                asset = sku_library.current(materials_db, ref["key"])
                                if not asset["mime"].startswith("image/"):
                                    raise HTTPException(422, "纯图文仅支持图片素材，请改用带音轨的形式或单独准备图文上下文")
                    else:
                        audio_bytes = shared_objects.load_blob(
                            materials_db, "blob", interview["sha256"]
                        )
                        with wave.open(BytesIO(audio_bytes), "rb") as original:
                            rate = original.getframerate()
                            for i, fragment in enumerate(interview["fragments"], 1):
                                start, end = fragment["seconds"]
                                begin = round(start * rate)
                                stop = min(round(end * rate), original.getnframes())
                                original.setpos(begin)
                                samples = original.readframes(stop - begin)
                                out = BytesIO()
                                with wave.open(out, "wb") as clipped:
                                    clipped.setparams(original.getparams())
                                    clipped.writeframes(samples)
                                media[f"audio-{i}"] = (
                                    f"interview-{i}.wav",
                                    "audio/wav",
                                    out.getvalue(),
                                )

                    footage = []
                    opening = next(
                        (ref for ref in ctx.get("styleReferences", []) if ref["step"] == "opening"),
                        None,
                    )
                    for ref in ctx["references"]:
                        if ref["kind"] != "fragment":
                            continue
                        aid = ref["key"]
                        item = sku_library.allow(
                            materials_db, aid, "production", account, whole=False
                        )
                        if not item["mime"].startswith("video/"):
                            continue
                        mark = next(
                            (
                                m
                                for m in sku_library.fragments(
                                    materials_db, aid, "production", account
                                )
                                if m["version"] == ref["version"]
                            ),
                            None,
                        )
                        if not mark or not mark.get("seconds"):
                            raise HTTPException(422, "视频需要具名可用的时间段")
                        raw = shared_objects.load_blob(
                            materials_db, "blob", item["digest"]
                        )
                        n = len(footage) + 1
                        seconds = mark["seconds"]
                        if opening and n == 1:
                            start, end = seconds
                            reference_duration = opening["end"] - opening["start"]
                            seconds = [start, min(end, start + reference_duration)]
                        cut, probe = video_excerpt(raw, seconds)
                        media[f"video-{n}"] = (f"footage-{n}.mp4", "video/mp4", cut)
                        footage.append(
                            {
                                "assetId": aid,
                                "assetVersion": item["version"],
                                "source": item["source"],
                                "sourceSha256": item["digest"],
                                "fragment": mark["version"],
                                "seconds": seconds,
                                **({"openingStyleReference": opening} if opening and n == 1 else {}),
                                "description": mark["text"],
                                "purpose": mark["coverage"],
                                "derivedSha256": sha256(cut).hexdigest(),
                                "actual": probe,
                            }
                        )
                    if footage:
                        credit += "；视频来源：" + "；".join(
                            dict.fromkeys(f["source"] for f in footage)
                        )
                coverage = [
                    {
                        k: n[k]
                        for k in (
                            "key",
                            "kind",
                            "state",
                            "artifact",
                            "attemptId",
                            "actor",
                            "minutes",
                            "changes",
                        )
                    }
                    for n in rv["nodes"]
                ]
                for entry in coverage:
                    entry["node"] = entry["key"]
                    entry["attempts"] = [
                        dict(row)
                        for row in db.execute(
                            "SELECT id,mode,state,generation,actor FROM work_run_attempt WHERE run=? AND node=? ORDER BY rowid",
                            (r["id"], entry["key"]),
                        )
                    ]
                    entry["fees"] = [
                        {
                            "requestId": reqrow["requestId"],
                            "feeStatus": reqrow["feeStatus"],
                            "feeCents": reqrow["feeCents"],
                        }
                        for reqrow in rv["requests"]
                        if reqrow["node"] == entry["key"]
                    ]
                body = {
                    "title": req.title.strip(),
                    "notes": req.notes.model_dump(exclude_defaults=True) if req.notes else {},
                    "format": req.format,
                    "sharePreview": req.sharePreview,
                    "paragraphs": sections,
                    "sourceRun": source,
                    "method": {
                        "skill": compiled["skill"],
                        "version": compiled["definitionVersion"],
                        "compileId": rv["compileId"],
                    },
                    "materials": {
                        **compiled["selectionManifest"],
                        "sku": sku,
                        "variant": variant,
                        "interview": interview,
                        "verifiedFacts": facts,
                        "photograph": media_proof,
                        "detailPhoto": detail_photo,
                        "footage": footage,
                        "nodeReferences": ctx["references"],
                    },
                    "credit": credit,
                    "expression": compiled["expressionBrief"],
                    "mediaRecipe": {**compiled["mediaRecipe"], "format": req.format},
                    "acceptancePlan": compiled["acceptancePlan"],
                    "coverage": coverage,
                    "providerCosts": rv["requests"],
                    "contributions": [],
                    "policy": pack["fields"].get("delivery", ""),
                }
                if req.catalogObservationIds:
                    creative_catalog.replace(self.directory, account, body, req.catalogPackageVersion,
                                             req.catalogObservationIds)
                self.valid(account, body)
                return self.persist(
                    db,
                    work,
                    account,
                    r["id"],
                    parent,
                    body,
                    render(
                        req.title.strip(),
                        "cards" if req.format == "photo_cards" else req.format,
                        sections,
                        parts["cover"],
                        media=media,
                        credit=credit,
                        positions=body.setdefault("cardPositions", {}),
                        transcripts=[f["text"] for f in fragments],
                    ),
                )

            vid = self.write(
                db,
                req.commandId,
                ["generate", work, account, req.model_dump(mode="json", exclude=(
                    ({"notes"} if not req.notes else set()) |
                    ({"catalogPackageVersion", "catalogObservationIds"} if not req.catalogObservationIds else set())
                ))],
                create,
            )
            return self.version(db, self.row(db, vid), details=True)

    @staticmethod
    def blob(db, vid, key):
        row = db.execute(
            """SELECT f.*,b.content FROM creative_file f JOIN creative_blob b ON b.digest=f.digest
                          WHERE f.version=? AND f.key=?""",
            (vid, key),
        ).fetchone()
        if not row:
            raise HTTPException(404, "本版没有该文件")
        return {
            **row,
            "content": shared_objects.load_blob(
                db, "creative_blob", row["digest"], row["content"]
            ),
        }

    def check_version_files(self, db, vid):
        keys = db.execute(
            "SELECT key FROM creative_file WHERE version=? ORDER BY rowid", (vid,)
        ).fetchall()
        if not keys:
            raise HTTPException(404, "本版没有文件")
        for row in keys:
            self.blob(db, vid, row["key"])
        return len(keys)

    def revise(
        self,
        account,
        work,
        command,
        expected,
        part,
        index,
        text,
        cover,
        actor,
        minutes,
        cents,
        reason,
        share,
        cover_asset=None,
        catalog_package=None,
        catalog_ids=None,
        remove_catalog=False,
        movie_edit=None,
        source_review=None,
    ):
        if not actor.strip() or not reason.strip():
            raise HTTPException(422, "请填写修改人及具体原因")
        with self.db() as db:
            self.runs.owner(db, account, work)

            def change():
                if self.head(db, work) != expected:
                    raise HTTPException(409, "仅可从当前版本修订")
                old = self.row(db, expected)
                body = json.loads(old["body"])
                self.valid(account, body)
                if source_review:
                    source = next((r for r in self.approval(db, expected)[0]
                                   if r["reviewId"] == str(source_review)), None)
                    target = f"paragraph:{index}" if part == "paragraph" else part
                    if part == "video" and index is not None:
                        target = f"video-{index + 1}"
                    if not source or source["decision"] != "changes" or source["part"] != target:
                        raise HTTPException(409, "请核对原版返工意见及修订部件")
                if part == "catalog":
                    if bool(catalog_ids) == remove_catalog:
                        raise HTTPException(422, "请明确选择新引用或移除原目录段落")
                    if len(catalog_ids or []) > 20:
                        raise HTTPException(422, "每次最多引用 20 条观察")
                    prior = body.get("catalogClaims")
                    creative_catalog.replace(self.directory, account, body, catalog_package, catalog_ids)
                    if prior == body.get("catalogClaims"):
                        raise HTTPException(409, "目录引用没有变化")
                    cover_data = self.blob(db, expected, "cover")["content"]
                elif part == "video":
                    clips = body["materials"].get("footage", [])
                    if index is None or not 0 <= index < len(clips) or not movie_edit:
                        raise HTTPException(422, "请选择待修改的镜头和取景区域")
                    clip = clips[index]
                    with sku_library.connect(self.directory.root) as library:
                        asset = sku_library.allow(library, clip["assetId"], "production", account, whole=False)
                        if (asset["version"], asset["digest"]) != (clip["assetVersion"], clip["sourceSha256"]):
                            raise HTTPException(409, "视频原件已变更，请重新选入")
                        raw = shared_objects.load_blob(library, "blob", asset["digest"])
                    # Always render from the frozen source span. Neither an edit
                    # nor a retry can expand the authorized interval.
                    cut, probe = video_excerpt(raw, clip["seconds"], speed=movie_edit[0], region=movie_edit[1])
                    clip.update(actual=probe, derivedSha256=sha256(cut).hexdigest())
                    cover_data = self.blob(db, expected, "cover")["content"]
                    self.valid(account, body)
                elif part == "cover":
                    validate_cover(cover)
                    if not cover_asset:
                        raise HTTPException(422, "请指定已登记的替换封面来源")
                    with sku_library.connect(self.directory.root) as materials_db:
                        record = sku_library.allow(
                            materials_db, str(cover_asset), "production", account
                        )
                        if (record["sku"], record["variant"]) != (
                            body["materials"].get("sku"),
                            body["materials"].get("variant"),
                        ) or sha256(cover).hexdigest() != record["digest"]:
                            raise HTTPException(
                                409, "替换封面的原件摘要或商品变体不匹配"
                            )
                        body["materials"]["replacementCover"] = {
                            "assetId": str(cover_asset),
                            "assetVersion": record["version"],
                            "sha256": record["digest"],
                        }
                elif (
                    part == "paragraph"
                    and index is not None
                    and 0 <= index < len(body["paragraphs"])
                    and text.strip()
                ):
                    if body.get("catalogClaims", {}).get("index") == index:
                        raise HTTPException(409, "此段由目录观察生成，请改用目录引用修订")
                    body["paragraphs"][index] = text.strip()
                    cover_data = self.blob(db, expected, "cover")["content"]
                else:
                    raise HTTPException(422, "请提供有效段落序号及改稿")
                body["sharePreview"] = share
                body["contributions"].append(
                    {
                        "part": f"{part}:{index}" if part in ("paragraph", "video") else part,
                        "actor": actor,
                        "minutes": minutes,
                        "cents": cents,
                        "reason": reason,
                        "parent": expected,
                        **({"sourceReviewId": str(source_review)} if source_review else {}),
                    }
                )
                retained = None
                if part in ("cover", "video"):
                    retained = {
                        item["key"]: (
                            item["name"],
                            item["mime"],
                            shared_objects.load_blob(
                                db, "creative_blob", item["digest"], item["content"]
                            ),
                        )
                        for item in db.execute(
                            "SELECT f.*,b.content FROM creative_file f JOIN creative_blob b ON b.digest=f.digest WHERE f.version=? AND f.key NOT IN ('cover','preview') ORDER BY f.rowid",
                            (expected,),
                        )
                    }
                media = {
                    item["key"]: (
                        item["name"],
                        item["mime"],
                        shared_objects.load_blob(
                            db, "creative_blob", item["digest"], item["content"]
                        ),
                    )
                    for item in db.execute(
                        "SELECT f.*,b.content FROM creative_file f JOIN creative_blob b ON b.digest=f.digest WHERE version=? AND (key IN ('photo','detail') OR key LIKE 'audio-%' OR key LIKE 'video-%') ORDER BY f.rowid",
                        (expected,),
                    )
                }
                if part == "video":
                    key = f"video-{index + 1}"
                    media[key] = (*media[key][:2], cut)
                elif part != "cover":
                    body["cardPositions"] = {}
                files = render(
                    body["title"],
                    "cards" if body["format"] == "photo_cards" else body["format"],
                    body["paragraphs"],
                    cover if part == "cover" else cover_data,
                    retained=retained,
                    media=media,
                    credit=body.get("credit", ""),
                    positions=body.setdefault("cardPositions", {}),
                    transcripts=[
                        f["text"] for f in (body["materials"]["interview"] or {}).get("fragments", [])
                    ],
                )
                previous = {
                    r["key"]: r["digest"]
                    for r in db.execute(
                        "SELECT key,digest FROM creative_file WHERE version=?",
                        (expected,),
                    )
                }
                body["changedFiles"] = [
                    key
                    for key, (_, _, content) in files.items()
                    if previous.get(key) != sha256(content).hexdigest()
                ]
                if not body["changedFiles"] and part != "catalog":
                    raise HTTPException(409, "修订没有改变任何作品内容")
                body["invalidatedReviews"] = ["whole", *body["changedFiles"]]
                unchanged = []
                for review in self.approval(db, expected)[0]:
                    target = review["part"]
                    if (
                        target.startswith("paragraph:")
                        and part != "catalog"
                        and (part != "paragraph" or target != f"paragraph:{index}")
                    ):
                        unchanged.append(review["reviewId"])
                    elif (
                        target.startswith("frame:")
                        and "card-" + str(int(target.split(":")[1]) + 1)
                        not in body["changedFiles"]
                    ):
                        unchanged.append(review["reviewId"])
                    elif (target == "cover" or re.fullmatch(r"(audio|video)-[0-9]+", target)) and (
                        target in files and target not in body["changedFiles"]
                    ):
                        unchanged.append(review["reviewId"])
                body["unchangedComponentReviews"] = unchanged
                return self.persist(
                    db, work, account, old["run"], expected, body, files
                )

            vid = self.write(
                db,
                command,
                [
                    "revise",
                    work,
                    account,
                    expected,
                    part,
                    index,
                    text,
                    sha256(cover).hexdigest(),
                    str(cover_asset),
                    actor,
                    minutes,
                    cents,
                    reason,
                    share,
                    *([str(source_review)] if source_review else []),
                    *([movie_edit] if part == "video" else []),
                    *([catalog_package, list(map(str, catalog_ids or [])), remove_catalog] if part == "catalog" else []),
                ],
                change,
            )
            return self.version(db, self.row(db, vid), details=True)

    def check(self, account, vid, review):
        with self.db() as db:
            row = self.row(db, vid)
            if account != row["account"]:
                raise HTTPException(403, "此版本属于另一经营账号")
            body = json.loads(row["body"])
            self.valid(account, body)
            if review is not None:
                if self.head(db, row["work"]) != vid:
                    raise HTTPException(409, "只能对当前版本提交审校依据")
                creative_catalog.require_current(self.directory, body)
                result = work_generation.review_creative(self, db, row, body, review)
                report = result.get("generationReport")
                if not report or review.get("digest") != report["digest"]:
                    raise HTTPException(409, "审校对象不一致，请重新检查当前版本")
                if report["status"] == "blocked":
                    work_generation.require_passed(result)
                if not report["review"] or not report["review"].get("verdicts"):
                    raise HTTPException(422, "请逐项选择审校结论并提供不同的具体依据")
                if report.get("reviewState") != "rework":
                    work_generation.require_passed(result)
                record = encoded(report["review"])
                old = db.execute("SELECT body,created FROM creative_generation_review WHERE version=?", (vid,)).fetchone()
                if old and old["body"] != record:
                    if json.loads(old["body"]).get("verdicts"):
                        raise HTTPException(409, "此版本已有审校结论，请核对原记录或修订成新版")
                    db.execute("INSERT INTO creative_generation_review_legacy VALUES(?,?,?)",
                               (vid, old["body"], old["created"]))
                    db.execute("DELETE FROM creative_generation_review WHERE version=?", (vid,))
                db.execute("INSERT OR IGNORE INTO creative_generation_review VALUES(?,?,?)", (vid, record, timestamp()))
            return self.version(db, row, details=True)

    def review(self, account, work, req):
        with self.db() as db:
            result = self.review_in(db, account, work, req)
            return self.version(db, self.row(db, result), details=True)

    def review_in(self, db, account, work, req, *, scope_id=None):
        """One review command, sharing the caller's transaction with its receipt."""
        if not req.actor.strip() or not req.note.strip():
            raise HTTPException(422, "请填写审阅人及具体意见")
        self.runs.owner(db, account, work)
        vid = str(req.versionId)

        def change():
            if self.head(db, work) != vid:
                raise HTTPException(409, "此版本已被替换，请审阅新版")
            row = self.row(db, vid)
            body = json.loads(row["body"])
            if row["account"] != account or row["work"] != work:
                raise HTTPException(403, "审阅目标与当前工作不一致")
            reviews, _ = self.approval(db, vid)
            if req.expectedReviewRevision is not None and req.expectedReviewRevision != len(reviews):
                raise HTTPException(409, "本版审稿记录已更新，请先核对最新决定")
            stage = req.stage or ("preview" if req.part == "preview" else
                                  "delivery" if req.part == "whole" else "component")
            if ((stage == "preview" and req.part not in ("whole", "preview")) or
                    (stage == "component" and req.part in ("whole", "preview")) or
                    (stage in ("design", "technical", "delivery") and req.part != "whole")):
                raise HTTPException(422, "审阅阶段与部件不匹配")
            context = self.valid(account, body)
            frozen = None
            if stage in ("design", "technical"):
                frozen = {"stage": stage, "accountId": account, "workId": work, "versionId": vid}
                if stage == "design":
                    frozen["contentDigest"] = creative_approval.digest(
                        [body["title"], body.get("paragraphs", []), body.get("materials", {}).get("footage", [])]
                    )
                else:
                    if req.decision == "approve":
                        self.check_version_files(db, vid)
                    manifest = creative_approval.files(db, vid)
                    frozen.update(filesDigest=creative_approval.digest(manifest), fileCount=len(manifest))
            elif stage == "preview":
                preview = self.blob(db, vid, "preview")
                frozen = {"stage": "preview", "accountId": account, "workId": work, "versionId": vid,
                          "previewSha256": preview["digest"]}
            elif req.decision == "approve":
                if stage == "delivery":
                    creative_catalog.require_current(self.directory, body)
                work_generation.require_passed(work_generation.review_creative(self, db, row, body))
            timed = re.fullmatch(r"(audio|video)-[0-9]+", req.part)
            if req.region and not (req.part == "cover" or req.part.startswith("frame:")):
                raise HTTPException(422, "请在封面或图卡上指定区域")
            if bool(timed) != bool(req.timeRange):
                raise HTTPException(422, "音视频片段需指定起止秒数")
            if timed and req.timeRange:
                if req.decision != "changes":
                    raise HTTPException(422, "时段意见只能用于返工")
                clip = self.blob(db, vid, req.part)
                if timed[1] == "audio":
                    try:
                        with wave.open(BytesIO(clip["content"]), "rb") as reader:
                            duration = reader.getnframes() / reader.getframerate()
                    except (EOFError, wave.Error, ZeroDivisionError) as exc:
                        raise HTTPException(422, "无法确认音频时长") from exc
                else:
                    from .capture_returns import media_info

                    media = media_info(clip["content"])
                    if media["kind"] != "video":
                        raise HTTPException(422, "无法确认视频时长")
                    duration = media["duration"]
                if not req.timeRange.start < req.timeRange.end <= duration:
                    raise HTTPException(422, "请按本版片段实际时长填写起止秒数")
                frozen = {"fileSha256": clip["digest"], "duration": duration}
                if timed[1] == "video":
                    ordinal = int(req.part.split("-")[1])
                    footage = body["materials"].get("footage", [])
                    if 1 <= ordinal <= len(footage):
                        adopted = footage[ordinal - 1]
                        if adopted["derivedSha256"] != clip["digest"]:
                            raise HTTPException(409, "导出镜头与原版记录不一致，请复核原片")
                        start, end = adopted["seconds"]
                        speed = adopted["actual"].get("speed", 1)
                        frozen["sourceSeconds"] = [
                            round(min(end, start + offset * speed), 6)
                            for offset in (req.timeRange.start, req.timeRange.end)
                        ]
            elif req.region:
                if req.decision != "changes":
                    raise HTTPException(422, "区域意见只能用于返工")
                if req.part != "cover" and not re.fullmatch(r"frame:[0-9]+", req.part):
                    raise HTTPException(422, "请指定有效图卡")
                key = "cover" if req.part == "cover" else f"card-{int(req.part.split(':')[1]) + 1}"
                frozen = {"fileSha256": self.blob(db, vid, key)["digest"]}
            elif stage == "component" and req.part != "cover":
                match = re.fullmatch(r"(paragraph|frame):(\d+)", req.part)
                if not match:
                    raise HTTPException(422, "需指定正文段落或图卡")
                i = int(match[2])
                if match[1] == "paragraph" and i >= len(body["paragraphs"]):
                    raise HTTPException(422, "段落不存在")
                if match[1] == "frame":
                    key = f"card-{i + 1}"
                    if req.decision == "approve":
                        self.blob(db, vid, key)
                    elif not db.execute(
                        "SELECT 1 FROM creative_file WHERE version=? AND key=?",
                        (vid, key),
                    ).fetchone():
                        raise HTTPException(404, "本版没有该文件")
            elif req.decision == "approve" and stage in ("delivery", "component"):
                if stage == "delivery":
                    self.check_version_files(db, vid)
                    frozen = creative_approval.snapshot(self, db, row, body, context)
                else:
                    self.blob(db, vid, "cover")
            rid = str(uuid4())
            note = {
                **req.model_dump(mode="json", exclude={"commandId"}),
                "reviewId": rid,
                "stage": stage,
                "part": "preview" if stage == "preview" else req.part,
                "revision": len(reviews) + 1,
                "approvalScopeId": scope_id or str(uuid4()),
                **({"approvalScope": frozen} if frozen else {}),
                "created": timestamp(),
            }
            db.execute(
                "INSERT INTO creative_review VALUES(?,?,?)",
                (rid, vid, encoded(note)),
            )
            return vid

        result = self.write(
            db,
            f"scope:{scope_id}" if scope_id else req.commandId,
            ["review", work, account, req.model_dump(mode="json")],
            change,
        )
        return result

    def approved_package(self, account_id, work_id, version_id, review_id=None):
        with self.db() as db:
            return self.approved_package_in(db, account_id, work_id, version_id, review_id)

    def approved_package_in(self, db, account_id, work_id, version_id, review_id=None, *, archived=False):
        """Read the approved bytes using the caller's transaction when recording a delivery."""
        account, work, vid = map(str, (account_id, work_id, version_id))
        self.runs.owner(db, account, work)
        if not archived and self.head(db, work) != vid:
            raise HTTPException(409, "旧审批不适用于当前作品")
        row = self.row(db, vid)
        if row["account"] != account or row["work"] != work:
            raise HTTPException(403, "作品版本不属于此账号与工作")
        body = json.loads(row["body"])
        reviews, approval = self.approval(db, vid)
        if archived:
            approval = next((r for r in reviews if r["reviewId"] == str(review_id)
                             and creative_approval.is_delivery(r)), None)
        if not approval or (review_id and approval["reviewId"] != str(review_id)):
            raise HTTPException(409, "需要当前版本的有效整体审批")
        status = self.delivery_status(db, row, approval=approval, archived=archived)
        if not status["eligible"]:
            raise HTTPException(status["statusCode"], status["reason"])
        result = self.version(db, row, delivery=status if not archived else {"eligible": False})
        files = [
            {**f, "content": self.blob(db, vid, f["key"])["content"]}
            for f in result["files"]
        ]
        return {
            **result,
            "policy": body["policy"],
            **({"approvalScope": approval["approvalScope"], "approvalScopeId": approval["approvalScopeId"]}
               if approval.get("approvalScope") else {}),
            "reviewId": approval["reviewId"],
            "files": files,
        }


def routes(directory):
    store = CreativeStore(directory)
    router = APIRouter(prefix="/api/creatives")

    def viewer(request):
        account = selected_account(directory, request)
        if not account:
            raise HTTPException(403, "请先选择经营账号")
        return account

    from .creative_review_batches import batch_routes
    router.include_router(batch_routes(store, viewer))

    @router.get("/campaigns/{cid}")
    def campaign(cid: UUID, request: Request):
        active = selected_account(directory, request)
        with store.db() as db:
            works = []
            for row in db.execute(
                """SELECT aw.id,aw.account,aw.state,aw.opportunity,o.signal,s.key
                   FROM allocation_work aw JOIN work_ref w ON w.id=aw.id
                   LEFT JOIN opportunity o ON o.id=aw.opportunity
                   LEFT JOIN signal s ON s.id=o.signal AND s.campaign=w.campaign
                   WHERE w.campaign=? ORDER BY aw.rowid""",
                (str(cid),),
            ):
                owned = active == row["account"]
                private = (row["key"] or "").startswith(QUESTION_PREFIX)
                items = [
                    store.version(db, v, public=True, viewer=active)
                    for v in db.execute(
                        "SELECT * FROM creative_version WHERE work=? AND account=? ORDER BY number DESC",
                        (row["id"], row["account"]),
                    )
                ]
                if not owned:
                    if private:
                        items = [item for item in items if item.get("sharedPreview")]
                        if not items:
                            continue
                    for item in items:
                        item.pop("runId", None)
                        item.pop("reviewId", None)
                origin = {}
                if owned and row["signal"]:
                    if private:
                        # A reader question belongs to one account and one original creative.
                        source = db.execute(
                            """SELECT q.body,json_extract(p.body,'$.source') FROM feedback_question q
                               JOIN feedback_publication p ON p.id=q.publication AND p.account=q.account
                               JOIN creative_version v ON v.id=json_extract(q.body,'$.versionId')
                                 AND v.work=json_extract(q.body,'$.workId') AND v.account=q.account
                               JOIN work_ref w ON w.id=v.work AND w.campaign=?
                               WHERE q.id=? AND q.account=? AND json_extract(q.disposition,'$.opportunityId')=?""",
                            (str(cid), row["key"][len(QUESTION_PREFIX):], active, row["opportunity"]),
                        ).fetchone()
                        if source:
                            from .feedback_observations import rehearsal_deliveries

                            question = json.loads(source[0])
                            if source[1] == "simulation" or question.get("deliveryId") in rehearsal_deliveries(db, active):
                                question["source"] = "simulation"
                            origin["feedback"] = {key: question.get(key) for key in (
                                "publicationId", "workId", "versionId", "text", "source",
                            )}
                    if not private or "feedback" in origin:
                        origin["signalId"] = row["signal"]
                        origin["opportunityId"] = row["opportunity"]
                runs = [
                    {"runId": r["id"], "state": r["state"], "branch": r["branch"], "packageVersion": r["package"]}
                    for r in db.execute(
                        "SELECT id,state,branch,package FROM work_run WHERE work=? AND account=? ORDER BY rowid DESC",
                        (row["id"], active),
                    )
                ] if owned else []
                works.append(
                    {
                        **origin,
                        "workId": row["id"],
                        "accountId": row["account"],
                        "accountName": directory.get(row["account"])["displayName"],
                        "state": row["state"],
                        "runs": runs,
                        "versions": items,
                    }
                )
            return {"campaignId": str(cid), "activeAccountId": active, "works": works}

    @router.get("/works/{wid}/runs/{rid}/catalog")
    def catalog(wid: UUID, rid: UUID, request: Request):
        account = viewer(request)
        with store.db() as db:
            choices = creative_catalog.options(store, db, account, str(wid), str(rid))
            return {"accountId": account, "runId": str(rid), "choices": choices}

    @router.post("/works/{wid}/versions")
    def generate(wid: UUID, req: Generate, request: Request):
        return store.generate(viewer(request), str(wid), req)

    @router.get("/versions/{vid}/review-state")
    def review_state(vid: UUID, request: Request):
        # Receipt identity is still readable when original material is no longer readable.
        account = viewer(request)
        with store.db() as db:
            row = store.row(db, vid)
            if row["account"] != account:
                raise HTTPException(403, "此作品属于另一经营账号")
            reviews, approval = store.approval(db, str(vid))
            status = store.delivery_status(db, row, approval=approval)
            keys = ("reviewId", "part", "stage", "decision", "created", "approvalScopeId", "approvalScope")
            receipts = [{k: r[k] for k in keys if k in r} for r in reviews]
            result = {"accountId": account, "workId": row["work"], "versionId": str(vid),
                      "head": store.head(db, row["work"]) == str(vid),
                      "reviewRevision": len(receipts), "reviews": receipts, "deliveryStatus": status}
        if viewer(request) != account:
            raise HTTPException(403, "账号已切换，请重新核对原作品")
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @router.get("/versions/{vid}/lineage")
    def lineage(vid: UUID, request: Request):
        from .creative_lineage import inspect

        account = viewer(request)
        data = inspect(store, account, str(vid))
        if viewer(request) != account:
            raise HTTPException(403, "当前账号已切换，请重新打开原作品")
        return JSONResponse(data, headers={"Cache-Control": "no-store"})

    @router.get("/versions/{vid}")
    def detail(vid: UUID, request: Request):
        with store.db() as db:
            row = store.row(db, vid)
            if viewer(request) != row["account"]:
                raise HTTPException(403, "此作品属于另一经营账号")
            store.valid(row["account"], json.loads(row["body"]))
            return store.version(db, row, details=True)

    @router.post("/works/{wid}/revise")
    def revise(
        wid: UUID,
        request: Request,
        commandId: UUID = Form(),
        expectedVersionId: UUID = Form(),
        part: Literal["cover", "paragraph", "catalog", "video"] = Form(),
        speed: float = Form(1, ge=0.5, le=2),
        left: float = Form(0, ge=0, le=100),
        top: float = Form(0, ge=0, le=100),
        right: float = Form(100, ge=0, le=100),
        bottom: float = Form(100, ge=0, le=100),
        actor: str = Form(min_length=1, max_length=160),
        minutes: int = Form(ge=0, le=100000),
        cents: int = Form(ge=0, le=10**10),
        reason: str = Form(min_length=1, max_length=2000),
        index: int | None = Form(None),
        text: str = Form("", max_length=16000),
        file: UploadFile | None = File(None),
        coverAssetId: UUID | None = Form(None),
        sharePreview: bool = Form(False),
        catalogPackageVersion: int | None = Form(None, ge=0),
        catalogObservationIds: list[UUID] | None = Form(None),
        removeCatalog: bool = Form(False),
        sourceReviewId: UUID | None = Form(None),
    ):
        account = viewer(request)
        cover = file.file.read(16 * 1024 * 1024 + 1) if file else b""
        return store.revise(
            account,
            str(wid),
            commandId,
            str(expectedVersionId),
            part,
            index,
            text,
            cover,
            actor,
            minutes,
            cents,
            reason,
            sharePreview,
            coverAssetId,
            catalogPackageVersion,
            catalogObservationIds,
            removeCatalog,
            (speed, (left, top, right, bottom)) if part == "video" else None,
            sourceReviewId,
        )

    @router.post("/versions/{vid}/requirements")
    def check(vid: UUID, req: CheckVersion, request: Request):
        return store.check(viewer(request), str(vid), req.review)

    @router.post("/works/{wid}/reviews")
    def review(wid: UUID, req: Review, request: Request):
        return store.review(viewer(request), str(wid), req)

    def file_response(db, row, key, range_value=""):
        f = store.blob(db, row["id"], key)
        if range_value and f["mime"] == "video/mp4":
            from .media_tasks import artifact_response

            return artifact_response(BytesIO(f["content"]), len(f["content"]), f["name"], range_value)
        return Response(
            f["content"],
            media_type=f["mime"],
            headers={
                "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'none'; img-src data:; media-src data:; style-src 'unsafe-inline'; sandbox",
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": f'inline; filename="{f["name"]}"',
            },
        )

    @router.get("/versions/{vid}/files/{key}")
    def file(vid: UUID, key: str, request: Request):
        with store.db() as db:
            row = store.row(db, vid)
            if viewer(request) != row["account"]:
                raise HTTPException(403, "此文件不属于当前账号")
            store.valid(row["account"], json.loads(row["body"]))
            return file_response(db, row, key, request.headers.get("range", ""))

    @router.get("/versions/{vid}/file-integrity")
    def file_integrity(vid: UUID, request: Request):
        headers = {"Cache-Control": "no-store"}
        try:
            with store.db() as db:
                row = store.row(db, vid)
                if viewer(request) != row["account"]:
                    raise HTTPException(403, "此文件不属于当前账号")
                store.valid(row["account"], json.loads(row["body"]))
                count = store.check_version_files(db, row["id"])
        except HTTPException as exc:
            raise HTTPException(
                exc.status_code, exc.detail, {**(exc.headers or {}), **headers}
            ) from exc
        return JSONResponse({"versionId": str(vid), "fileCount": count}, headers=headers)

    @router.get("/versions/{vid}/shared/{key}")
    def shared(vid: UUID, key: Literal["preview", "cover"]):
        with store.db() as db:
            row = store.row(db, vid)
            if not store.shared(db, row, json.loads(row["body"])):
                raise HTTPException(403, "当前版本未获活动共享许可")
            return file_response(db, row, key)

    return router
