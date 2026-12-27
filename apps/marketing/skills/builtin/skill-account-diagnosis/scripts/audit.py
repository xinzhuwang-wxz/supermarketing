#!/usr/bin/env python3
"""Calculate account diagnosis metrics from a local observation export."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared" / "scripts"))
from output_paths import source_path  # noqa: E402
from social_stats import engagement_rate  # noqa: E402


def require_text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be non-empty text")
    return value


def require_object(value, field):
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    return value


def parse_day(value, field):
    value = require_text(value, field)
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError(f"{field} must use YYYY-MM-DD")
    return parsed


def metric_for(definitions, platform):
    spec = require_object(definitions.get(platform), f"metrics[{platform}]")
    numerator = spec.get("numerator")
    if not isinstance(numerator, list) or not numerator:
        raise ValueError(f"metrics[{platform}].numerator must be a non-empty list of fields")
    numerator = [require_text(field, "numerator field") for field in numerator]
    denominator = require_text(spec.get("denominator"), "denominator field")
    if len(set(numerator)) != len(numerator) or denominator in numerator:
        raise ValueError(f"metrics[{platform}] must use distinct count fields")
    return {
        "numerator": numerator,
        "denominator": denominator,
        "count_type": require_text(spec.get("count_type"), "count_type"),
    }


def ratio_pct(numerator, denominator):
    rate = engagement_rate(numerator, denominator, as_percent=True)
    return None if rate is None else round(rate, 2)


def is_count(value):
    return type(value) is int and value >= 0


def summarize(rows, metric):
    totals = {field: 0 for field in [*metric["numerator"], metric["denominator"]]}
    valid = 0
    for row in rows:
        if row["status"] == "unknown_fields":
            continue
        valid += 1
        for field in totals:
            totals[field] += row["counts"][field]
    numerator = sum(totals[field] for field in metric["numerator"]) if valid else None
    denominator = totals[metric["denominator"]] if valid else None
    sample_ratio = ratio_pct(numerator, denominator)
    if valid != len(rows):
        status = "unknown_fields"
    elif not valid:
        status = "no_observations"
    elif denominator == 0:
        status = "zero_denominator"
    else:
        status = "calculated"
    return {
        "observations": rows,
        "in_scope_count": len(rows),
        "complete_count": valid,
        "numerator": numerator,
        "denominator": denominator,
        "complete_sample_ratio_pct": sample_ratio,
        "all_observations_ratio_pct": sample_ratio if status == "calculated" else None,
        "all_observations_status": status,
    }


def audit(data, definitions):
    source = require_text(data.get("source"), "source")
    timezone = require_text(data.get("timezone"), "timezone")
    window = data.get("window")
    if not isinstance(window, list) or len(window) != 2:
        raise ValueError("window must contain two inclusive YYYY-MM-DD dates")
    start, end = (parse_day(value, "window date") for value in window)
    if start > end:
        raise ValueError("window start must be on or before window end")

    accounts = require_object(data.get("accounts"), "accounts")
    if not accounts:
        raise ValueError("accounts must name at least one target account")
    results = {}
    for account_id, account in accounts.items():
        require_text(account_id, "account ID")
        platform = require_text(require_object(account, account_id).get("platform"), "platform")
        results[account_id] = {"platform": platform, "metric": metric_for(definitions, platform)}

    observations = data.get("observations")
    if not isinstance(observations, list):
        raise ValueError("observations must be an array")
    selected = {account_id: [] for account_id in accounts}
    seen = set()
    excluded = []
    for observation in observations:
        row = require_object(observation, "observation")
        row_id = require_text(row.get("id"), "observation.id")
        account_id = require_text(row.get("account"), f"{row_id}.account")
        observed_on = parse_day(row.get("date"), f"{row_id}.date")
        exclusion = None
        target = results.get(account_id)
        if target is None:
            exclusion = "out_of_scope_account"
        elif not start <= observed_on <= end:
            exclusion = "out_of_scope_window"
        elif row.get("platform", target["platform"]) != target["platform"]:
            exclusion = "platform_mismatch"
        elif row.get("count_type") != target["metric"]["count_type"]:
            exclusion = "count_type_mismatch"
        if exclusion:
            excluded.append({"id": row_id, "account": account_id, "date": row["date"], "reason": exclusion})
            continue

        key = (account_id, row_id)
        if key in seen:
            raise ValueError(f"Duplicate in-scope observation ID {row_id} for {account_id}")
        seen.add(key)
        metric = target["metric"]
        counts = {field: row.get(field) for field in [*metric["numerator"], metric["denominator"]]}
        missing = [field for field, value in counts.items() if value is None]
        invalid = [field for field, value in counts.items() if value is not None and not is_count(value)]
        denominator = counts[metric["denominator"]]
        zero_denominator = is_count(denominator) and denominator == 0
        value = None
        if missing or invalid:
            status = "unknown_fields"
        elif zero_denominator:
            status = "zero_denominator"
        else:
            status = "calculated"
            value = ratio_pct(sum(counts[field] for field in metric["numerator"]), denominator)
        selected[account_id].append({
            "id": row_id,
            "date": row["date"],
            "counts": counts,
            "missing_fields": missing,
            "invalid_fields": invalid,
            "zero_denominator": zero_denominator,
            "status": status,
            "ratio_pct": value,
        })

    for account_id, target in results.items():
        target.update(summarize(selected[account_id], target["metric"]))
        target["trend"] = {"status": "unknown", "reason": "comparable_history_not_evaluated"}
        target["distribution_restriction"] = {"status": "unknown", "reason": "official_status_not_verified"}

    return {
        "source": source,
        "window": window,
        "timezone": timezone,
        "accounts": results,
        "excluded": excluded,
    }


def read_object(path):
    def reject_constant(value):
        raise ValueError(f"Invalid JSON constant {value}")

    data = json.loads(path.read_text(encoding="utf-8"), parse_constant=reject_constant)
    return require_object(data, str(path))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("observations", type=Path, help="JSON observation export and account scope")
    parser.add_argument("--metrics", required=True, type=Path, help="JSON metric definitions keyed by platform")
    args = parser.parse_args()
    try:
        args.observations = source_path(args.observations)
        args.metrics = source_path(args.metrics)
        result = audit(read_object(args.observations), read_object(args.metrics))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
