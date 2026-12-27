"""Locate original citations for corrections without rewriting or rejudging a draft."""

from .editorial_flow_recheck import source_keys
from .editorial_flow_runtime import owner
from .manuscripts import Manuscripts, Missing


def citations(ctx, history, affected, keys):
    store = Manuscripts(ctx["app"].OUTPUTS_DIR)
    for event in sorted(affected):
        for row in history.get(event, {}).get("versions", []):
            indexes = {i for i, src in enumerate(row["sources"]) if source_keys(src) & keys}
            if not indexes:
                continue
            try:
                item = store.get(row["manuscriptId"])
            except Missing:
                continue
            meta = item.get("metadata", {})
            receipt = item.get("creationReceipt", {})
            if (
                item.get("source") != "Skills Flow"
                or any(receipt.get(k) != v or meta.get(k) != v for k, v in owner(ctx).items())
                or meta.get("reviewDigest") != row["reviewDigest"]
                or meta.get("event") != event
                or meta.get("sources") != row["sources"]
                or not meta.get("reviewHistory")
            ):
                continue
            draft = meta["reviewHistory"][-1]["draft"]
            fields = [("标题", draft["title"], meta["titleRefs"])]
            fields.extend(
                (f"第 {i} 段", text, refs)
                for i, (text, refs) in enumerate(zip(draft["paragraphs"], meta["refs"]), 1)
            )
            for field, text, refs in fields:
                if indexes.intersection(refs):
                    yield dict(
                        event=event,
                        manuscriptId=row["manuscriptId"],
                        variantId=row["variantId"],
                        field=field,
                        quote=text[:240] + ("…" if len(text) > 240 else ""),
                    )
