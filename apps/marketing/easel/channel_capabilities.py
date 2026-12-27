"""Read-only projection of channel paths for each operating account binding."""

from datetime import datetime, timezone
from functools import cache
from heapq import nlargest
import re

from fastapi import APIRouter, HTTPException, Request, Response

from . import source_accounts
from .manuscript_channels import CHANNEL_FORMATS
from .dispatch_authority import has_table, readonly
from .effect_recovery import stored_effect, target_write_barrier
from .operating_accounts import adapter_missing, available_actions
from .operating_accounts_api import selected_account
from .operations_inbox import publication_rows
from .scheduled_effects import offline_enabled
from .scoped_analytics import read_snapshot


# The native publisher has only these draft paths. The public submission path
# for the official account creates a draft in the backend instead.
NATIVE_DRAFT_PLATFORMS = {"toutiao", "wechat-oa"}
RECONCILABLE = (
    "dispatching",
    "unknown",
    "record_pending",
    "draft",
    "accepted",
    "published",
)

ACTIONS = (
    (
        "identity",
        "身份读取",
        "当前代次的身份读取授权",
        "本机绑定身份记录及账号页认证状态",
        "授权有效期",
    ),
    (
        "manual_export",
        "导出人工包",
        "已批准的作品版本和素材权利",
        "本地 ZIP、清单与 SHA-256",
        "以包内冻结版本为准",
    ),
    (
        "manual_feedback",
        "人工回填",
        "操作人、原作品版本及真实凭证或演练标记",
        "人工声明、观察时间与原始凭证",
        "原凭证的观察时间或统计窗口",
    ),
    (
        "draft",
        "平台草稿",
        "绑定草稿写权与逐版本批准",
        "草稿 ID 与平台后台读回；模拟使用离线回执",
        "排期到期至最晚执行时间，并受授权有效期限制",
    ),
    (
        "submit",
        "正式提交",
        "绑定写权、逐动作与逐版本批准及预算",
        "原意图、原操作 ID 与渠道回执；模拟使用离线回执",
        "排期到期至最晚执行时间，并受授权有效期限制",
    ),
    (
        "reconcile",
        "原操作查询",
        "当前经营账号持有已存原操作",
        "发布中心或日历的原操作与回执；网络效果由平台证据另行核验",
        "限原操作，授权失效或改绑后仍可核查",
    ),
    (
        "collect",
        "作品与反馈读取",
        "绑定作品与指标读取权及观测窗",
        "作品 ID、实际版本、来源、时间窗和指标状态",
        "以各次反馈观察窗口为准",
    ),
    (
        "reply",
        "评论回复",
        "绑定写权与单次外部回复批准",
        "原评论 ID、回复版本、平台回执与读回",
        "以单次批准有效期为准",
    ),
)


def expiry_label(expires):
    if type(expires) not in (int, float):
        return None
    try:
        return datetime.fromtimestamp(expires, timezone.utc).isoformat()
    except (ValueError, OSError, OverflowError):
        return None


def original_operations(store, account, generation=None):
    if not account:
        return []
    with readonly(store.root / "calendar.sqlite3") as db:
        if not has_table(db, "entry"):
            return []
        effects = has_table(db, "effect")
        states = ", ".join("?" for _ in RECONCILABLE)
        return [
            {
                "scheduleId": row["id"],
                "operationId": row["operation"],
                "platform": row["platform"],
                "bindingGeneration": row["generation"],
                "mode": row["delivery_mode"],
                "title": row["original_title"],
                "state": "record_pending"
                if effects and stored_effect(db, row)[1]
                else row["state"],
                "dueAt": row["due"],
                "expiresAt": row["expires"],
            }
            for row in db.execute(
                f"""SELECT *, json_extract(descriptor, '$.generation') AS generation,
                    CASE json_extract(descriptor, '$.mode')
                      WHEN 'live' THEN 'authentication'
                      WHEN 'simulation' THEN 'simulation'
                      WHEN 'manual' THEN 'manual' END AS delivery_mode,
                    CASE WHEN json_type(descriptor, '$.generation')='integer'
                           AND json_extract(descriptor, '$.generation')=?
                           AND json_type(descriptor, '$.title')='text'
                         THEN json_extract(descriptor, '$.title') END AS original_title
                    FROM entry WHERE account=? AND state IN ({states})
                    ORDER BY rowid DESC""",
                (generation, account, *RECONCILABLE),
            )
        ]


def recent_publications(store, directory, binding):
    count = 0

    def records():
        nonlocal count
        for item in publication_rows(store, directory, binding["accountId"], binding=binding):
            count += 1
            record = {
                "operationId": item["operationId"],
                "bindingGeneration": item["generation"],
                "title": item["title"],
                "at": item["at"],
                "status": item["status"],
                "result": item["result"],
            }
            if "historyEvidence" in item:
                record["historyEvidence"] = item["historyEvidence"]
            number = item.get("draftReceipt", {}).get("number")
            if number:
                record["draftNumber"] = number
            yield record

    def priority(record):
        return (record["status"] in {"unknown", "waiting", "queued"}, record["at"], record["operationId"])

    latest = nlargest(30, records(), key=priority)
    return count, latest


def browser_read_status(row, active, permissions, check_browser_read):
    """Only check local prerequisites. Never reuse the writing or dispatch checks here."""
    if not {"browser_draft_read", "browser_draft"}.intersection(permissions):
        return "unavailable", "缺少公众号原草稿读取授权"
    if row["id"] != active:
        return "unavailable", "请先选中此公众号经营账号"
    if not check_browser_read:
        return "unavailable", "尚未配置公众号原草稿读取核验"
    try:
        check_browser_read(active, row["generation"])
    except HTTPException as exc:
        if exc.detail in ("当前绑定代次缺少有效的公众号登录资料", "当前公众号后台登录与绑定主体不符"):
            return "unavailable", exc.detail
        if exc.status_code == 503:
            return "unavailable", "请先恢复本机产物目录，再核实原草稿"
        return "unavailable", "请核对当前绑定和公众号原草稿读取授权"
    return "authentication", "可按原操作只读核实同一公众号的草稿去向"


def browser_draft_status(store, row, active, permissions, recovery, check_browser, require_settled):
    if "browser_draft" not in permissions:
        return "unavailable", "缺少当前公众号浏览器草稿授权"
    if row["id"] != active:
        return "unavailable", "请先选中此公众号经营账号"
    if recovery:
        return "unavailable", "当前实例的发布写权限受限，请核对恢复状态"
    if not check_browser:
        return "unavailable", "尚未配置公众号后台登录核验"
    try:
        check_browser(active, row["generation"])
        store.authority.require_legacy("wechat-oa")
        require_settled(active, "wechat-oa")
    except HTTPException as exc:
        return "unavailable", exc.detail
    return "authentication", "后台登录与绑定相符，可在稿件中逐篇确认存入草稿箱"


def action_status(
    action, platform, binding, grant_state, mode, grants, fixture, operations
):
    if action in {"manual_export", "manual_feedback"}:
        return (
            ("local", "可按作品使用人工路径")
            if binding
            else ("unbound", "先建立经营账号，再选择作品")
        )
    if action == "reconcile":
        return (
            ("local", "可在内容日历核查原操作")
            if operations
            else ("operation_required", "选择持有原操作的经营账号")
        )
    if action == "draft" and platform not in NATIVE_DRAFT_PLATFORMS:
        return "unsupported", "此渠道入口不支持平台草稿，可导出人工包"
    if action == "submit" and platform == "wechat-oa":
        return "unsupported", "公众号后台提交生成草稿，可另行人工发布"
    if action in {"identity", "submit"} and mode == "authentication" and adapter_missing(platform):
        return "unsupported", "未安装该平台登录与发布适配器，可使用人工交接"
    if grant_state != "valid":
        return {
            "unbound": ("unbound", "尚未绑定外部身份"),
            "expired": ("expired", "本机授权已过期"),
            "unavailable": ("unavailable", "本机授权不可用或身份已变更"),
        }[grant_state]
    if action == "identity" and "identity" in grants:
        if mode == "authentication":
            return "authentication", "本机绑定具备身份读取授权"
        return "simulation", "仅核对模拟绑定身份"
    if (
        action in {"draft", "submit"}
        and mode == "simulation"
        and "publish" in grants
        and fixture
    ):
        return "simulation", "内容日历仅可离线演练，仍须通过作品与审批检查"
    return "unavailable", "当前绑定缺少可执行的渠道动作授权"


def work_paths(directory, platform, binding, choice, actions, check_live):
    """Describe preparation and handoff separately from the eight executable actions."""
    states = {item["id"]: item["status"] for item in actions}
    names = {"article": "文章", "image": "图文", "video": "视频", "text": "文本"}
    formats = "、".join(names[key] for key in CHANNEL_FORMATS.get(platform, ()))
    role = choice.get("role", "off")
    research = ("本地选题", "可整理已有素材。到账号页的采集来源配置独立采集账号。")
    if binding and role != "off":
        source = source_accounts._account(directory, binding, choice, check_live)
        if source["eligible"] and check_live and states["collect"] == states["identity"] == "authentication":
            research = ("仅采集" if role == "collect" else "共享采集",
                        "已加入采集池。采集前核对来源配置、实际选用账号和登录主体。")
        else:
            research = ("采集待核对", (source["reason"] if not source["eligible"] else "采集入口未核实")
                        + "。到采集来源核对本代授权。")
    create = ("本地制稿", f"工作室支持{formats}。按账号保存版本，生成素材另查配置与费用。")
    if not binding:
        create = ("待添加账号", f"工作室支持{formats}。请先建立账号，再保存本号版本。")
    if not formats:
        create = ("格式待核对", "请先核对稿件工作室支持的格式。")
    publish = ("人工交付", "审核本版后导出人工包，提交后凭原回执核对结果。")
    feedback = ("人工记录", "按实际作品和观察窗口回填凭证。实发声明另核绑定身份，演练数据单列。")
    if not binding:
        publish = ("缺经营账号", "添加经营账号后，核对交付版本和发布主体。")
        feedback = ("缺经营账号", "添加经营账号后，按原作品核对数据来源。")
    else:
        if role == "collect":
            publish = ("仅采集，禁止发布", "切换到独立发布账号，重新核对版本与授权。")
        elif adapter_missing(platform):
            publish = ("仅人工交付", "本版未接入平台提交。审核后导出人工包，到官方页面手动提交。")
        elif states["submit"] == "authentication":
            publish = ("具名提交待确认", "核对登录主体、素材和本次审批，提交结果以回执为准。")
        elif states["draft"] == "authentication":
            publish = ("可申请存草稿", "逐版审批并核对草稿回执，公开发表另行确认。")
        elif "simulation" in (states["submit"], states["draft"]):
            publish = ("仅离线演练", "在内容日历检查模拟排期。真实交付请另走人工审核。")
        elif states["manual_export"] != "local":
            publish = ("交付受限", "请核对本号用途与导出权限。")
        if states["collect"] == states["identity"] == "authentication":
            feedback = ("账号统计已授权", "先核对登录主体。单篇反馈另查作品编号、来源和观察窗口。")
        elif states["collect"] == "simulation":
            feedback = ("本地模拟快照", "仅核对本代模拟统计，实绩另行取证。")
        elif role == "collect":
            feedback = ("读取待核对", "核对采集授权。实发回填请切回作品所属账号。")
    return {key: {"status": status, "next": step} for key, (status, step) in (
        ("research", research), ("create", create), ("publish", publish), ("feedback", feedback)
    )}


def matrix(store, platforms, active, *, check_live=None, check_submit=None, check_browser=None,
           check_browser_read=None, publication_store=None):
    recovery_read_only_reason = store.recovery_read_only()
    directory = store.directory
    choices = source_accounts._settings(directory)
    grants = directory._grants()
    wall_time = datetime.now(timezone.utc).timestamp()
    fixture = offline_enabled()
    clock = store.clock().timestamp() if fixture else wall_time
    with directory.db() as db:
        rows = db.execute(
            """SELECT a.*, c.checked FROM account a LEFT JOIN identity_cache c
                 ON c.id=a.id AND c.generation=a.generation AND c.subject=a.subject ORDER BY a.rowid"""
        ).fetchall()
    selected = next((row for row in rows if row["id"] == active), None)
    operations = original_operations(store, active, selected["generation"]) if selected else []

    # Multiple paths can share one write barrier. Never reuse it across requests.
    @cache
    def require_settled(account, platform):
        store.authority.require_settled_legacy(account, platform)

    def binding_matrix(platform, row):
        binding = directory._view(row) if row else None
        grant = grants.get(row["grant_id"], {}) if row and row["grant_id"] else {}
        if not isinstance(grant, dict):
            grant = {}
        expires = grant.get("expires")
        mode = grant.get("mode")
        valid_target = (
            row
            and grant.get("platform") == platform
            and grant.get("subject") == row["subject"]
            and mode in {"simulation", "authentication"}
            and expiry_label(expires) is not None
        )
        state = "unbound"
        if binding and binding["bound"]:
            state = (
                ("expired" if expires <= wall_time else "valid")
                if valid_target
                else "unavailable"
            )
        permissions = []
        if state == "valid":
            try:
                access = directory.binding_status(row["id"], row["generation"])
            except HTTPException:
                state = "unavailable"
            else:
                if access["state"] == mode:
                    permissions = available_actions(platform, mode, access["actions"])
                else:
                    state = "unavailable"
        # Only disclose names of permissions this product uses for the displayed paths.
        granted = (
            {"identity", "collect"}
            if mode == "authentication" and platform != "douyin"
            else {"identity", "publish", "collect"}
        )
        if mode == "authentication" and platform == "wechat-oa":
            granted.update({"browser_draft", "browser_draft_read"})
        permissions = sorted(
            action
            for action in granted
            if isinstance(permissions, list) and action in permissions
        )
        readback = {}
        draft_authorized = False
        draft_reason = None
        if mode == "authentication" and platform == "wechat-oa" and state == "valid":
            raw_actions = grant.get("actions")
            # A collection-only account drops the original write grant, but retains its own receipt reader.
            if (isinstance(raw_actions, list) and "browser_draft" in raw_actions
                    and not {"browser_draft", "browser_draft_read"}.intersection(permissions)):
                try:
                    directory.require_live_binding(platform, row["id"], row["generation"], "browser_draft_read")
                except HTTPException:
                    pass
                else:
                    permissions.append("browser_draft_read")
                    permissions.sort()
            availability, message = browser_read_status(row, active, permissions, check_browser_read)
            readback = {"browserReadStatus": availability, "browserReadReason": message}
            if isinstance(raw_actions, list) and "draft_read" in raw_actions:
                draft_action = "draft_create" if "draft_create" in raw_actions else "draft_read"
                try:
                    context, _ = directory.wechat_draft_preparation_scope(
                        row["id"], row["generation"], action=draft_action,
                    )
                    if context.subject != row["subject"]:
                        raise HTTPException(409, "当前公众号绑定已变更，请刷新经营账号")
                except HTTPException as exc:
                    draft_reason = exc.detail
                else:
                    permissions.append("draft_read")
                    if draft_action == "draft_create":
                        permissions.append("draft_create")
                        draft_authorized = True
                    permissions.sort()
        snapshot_at = None
        snapshot_status = None
        if state == "valid" and mode == "simulation" and "collect" in permissions:
            try:
                context = directory.resolve(row["id"], row["generation"], "collect")
                snapshot_at = read_snapshot(context).observedAt.isoformat()
            except HTTPException as exc:
                snapshot_status = exc.detail
        owned = [
            item
            for item in operations
            if row and row["id"] == active and item["platform"] == platform
        ]
        count, publications = 0, []
        if publication_store and row is selected and binding and binding["bound"]:
            count, publications = recent_publications(publication_store(), directory, binding)
        actions = []
        for key, label, required, evidence, window in ACTIONS:
            action_state = state
            if (
                key in {"draft", "submit"}
                and state == "valid"
                and mode == "simulation"
                and expires <= clock
            ):
                action_state = "expired"
            status, reason = action_status(
                key, platform, binding, action_state, mode, permissions, fixture, owned
            )
            if key == "reconcile" and publications:
                source = "发布中心和内容日历" if owned else "发布中心"
                status, reason = "local", f"可在{source}核查原操作"
            if key == "manual_export" and binding:
                try:
                    with directory.db() as db:
                        directory.require_publish_allowed(db, row["id"])
                except HTTPException as exc:
                    status, reason = "unavailable", exc.detail
            if key == "draft" and draft_reason:
                reason = draft_reason
            if key == "draft" and draft_authorized:
                if store.draft_write_configured():
                    status = "authentication"
                    reason = (
                        "本机已核对公众号草稿创建和读取授权。执行仍须通过作品与审批检查，"
                        "平台结果以回执和读回为准"
                    )
                else:
                    reason = "本机已核对公众号草稿创建和读取授权，服务尚未启用公众号草稿执行"
            if key in {"draft", "submit"} and status in {"simulation", "authentication"}:
                if recovery_read_only_reason:
                    status = "unavailable"
                    reason = (
                        "暂时无法核对发布写权限，请稍后重试。"
                        if recovery_read_only_reason == "unavailable"
                        else "此实例的发布写权限已封存或转移。请在当前经营实例操作。"
                    )
                else:
                    try:
                        store.authority.require_new(binding["accountId"])
                        require_settled(binding["accountId"], platform)
                    except HTTPException as exc:
                        status, reason = "unavailable", exc.detail
                    else:
                        with readonly(store.root / "calendar.sqlite3") as db:
                            if db is not None and target_write_barrier(
                                db, platform, row["id"], row["subject"]
                            ):
                                status = "unavailable"
                                reason = "当前写入目标有待核查操作"
            if (key == "submit" and platform == "douyin" and mode == "authentication"
                    and state == "valid" and not adapter_missing(platform)):
                required = "自动发布模式、当前抖音账号的身份和发布授权、原绑定登录及本次人工确认"
                evidence = "发布中心原操作、平台作品编号和公开状态回读"
                window = "仅发布中心本次具名提交，内容日历不执行此真实动作"
                try:
                    if not check_submit:
                        raise HTTPException(409, "发布中心未配置自动提交检查")
                    if row["id"] != active:
                        raise HTTPException(403, "请先选中此抖音经营账号")
                    if recovery_read_only_reason:
                        raise HTTPException(409, "当前实例的发布写权限受限，请核对恢复状态")
                    check_submit()
                    target = directory.require_live_binding(platform, active, row["generation"], "publish")
                    if target.subject != row["subject"] or not re.fullmatch(r"[1-9][0-9]{0,39}", target.subject):
                        raise HTTPException(409, "请核对当前绑定的抖音用户编号")
                    store.authority.require_legacy(platform)
                    require_settled(active, platform)
                except HTTPException as exc:
                    status, reason = "unavailable", exc.detail
                else:
                    status, reason = "authentication", "发布中心支持具名提交，提交前仍需核对登录主体、素材和本次确认"
            if (
                key == "collect"
                and state == "valid"
                and mode == "authentication"
                and "collect" in permissions
            ):
                try:
                    binding_context = directory.resolve(row["id"], row["generation"], "collect")
                    if binding_context.mode != mode or binding_context.subject != row["subject"]:
                        raise HTTPException(409, "当前绑定已变更，请刷新经营账号")
                    if check_live is None:
                        raise HTTPException(409, "该绑定尚无已配置的平台采集入口")
                    check_live(binding_context)
                except HTTPException as exc:
                    reason = exc.detail
                else:
                    status = "authentication"
                    reason = "本机绑定具备账号统计读取授权，读取时会核验平台登录和主体"
                    evidence = "账号统计的来源、观察时间及指标状态"
            elif key == "collect" and snapshot_at:
                status = "simulation"
                reason = "账号页可读取该代本地模拟统计快照；作品及平台反馈读回待核验"
                evidence = "本机快照的账号、代次、外部身份及观察时间"
                window = f"本地快照观察时间 {snapshot_at}"
            elif key == "collect" and snapshot_status:
                reason = snapshot_status
            paths = {}
            if key == "draft" and platform == "wechat-oa" and mode == "authentication" and state == "valid":
                browser, browser_reason = browser_draft_status(
                    store, row, active, permissions, recovery_read_only_reason, check_browser, require_settled
                )
                paths = {
                    "browserStatus": browser, "browserReason": browser_reason,
                    "calendarStatus": status, "calendarReason": reason,
                }
                if browser == "authentication":
                    status = browser
                reason = f"稿件浏览器存稿：{browser_reason}。日历开发者接口：{reason}"
                required = "稿件需浏览器草稿授权、同主体登录及逐篇确认；日历需开发者读写授权和已批准的排期"
                evidence = "浏览器存稿查发布中心原操作与草稿编号；日历存稿查排期回执及读回"
                window = "稿件仅本次确认有效；日历按排期时窗执行，两者均受授权有效期限制"
            actions.append(
                {
                    **paths,
                    "id": key,
                    "label": label,
                    "status": status,
                    "reason": reason,
                    "requires": required,
                    "evidence": evidence,
                    "window": window,
                }
            )
        if binding and binding["bound"] and (owned or publications):
            # A receipt keeps its operation identity after expiry. Recheck the
            # generation after scanning the ledgers before showing content.
            current = directory.binding_status(binding["accountId"], binding["bindingGeneration"], explain=True)
            if (
                state != "valid" or current["state"] != mode or "identity" not in current["actions"]
                or current.get("identityPending")
            ):
                owned = [{**item, "title": None} for item in owned]
                for item in publications:
                    item["title"] = ""
                    item.pop("draftNumber", None)
        return {
            **readback,
            "binding": binding,
            "active": bool(row and row["id"] == active),
            "grantStatus": state,
            "mode": mode if valid_target else None,
            "grantedActions": permissions,
            "grantExpiresAt": expiry_label(expires) if valid_target else None,
            "identityCheckedAt": expiry_label(row["checked"]) if row else None,
            "workPaths": work_paths(directory, platform, binding, choices.get(row["id"], {}) if row else {},
                                    actions, check_live),
            "actions": actions,
            "originalOperations": owned,
            "publicationCount": count,
            "publications": publications,
        }

    result = {
        "platforms": [
            {
                "platform": key,
                "name": value["name"],
                "bindings": [
                    binding_matrix(key, row) for row in rows if row["platform"] == key
                ]
                or [binding_matrix(key, None)],
            }
            for key, value in platforms.items()
        ],
    }

    if choices != source_accounts._settings(directory):
        raise HTTPException(409, "采集用途已变化，请刷新渠道条件")
    if recovery_read_only_reason:
        result["recoveryReadOnlyReason"] = recovery_read_only_reason
    return result


def routes(store, platforms, *, check_live=None, check_submit=None, check_browser=None,
           check_browser_read=None, publication_store=None):
    router = APIRouter()

    @router.get("/api/channel-capabilities")
    def channel_capabilities(request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        account = selected_account(store.directory, request)
        result = matrix(
            store, platforms(), account, check_live=check_live,
            check_submit=check_submit, check_browser=check_browser, check_browser_read=check_browser_read,
            publication_store=publication_store,
        )
        if selected_account(store.directory, request) != account:
            raise HTTPException(409, "经营账号已切换，请重新核对渠道条件")
        return result

    return router
