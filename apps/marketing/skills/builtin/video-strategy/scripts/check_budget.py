"""Check a reviewed video plan against one elapsed production clock."""

import argparse
import json
from pathlib import Path


def minutes(value, field, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{field} must be an integer >= {minimum}")
    return value


def remaining_duration(plan, name):
    return (
        minutes(plan["work_minutes"], f"{name}.work_minutes")
        + minutes(plan["review_minutes"], f"{name}.review_minutes")
        + minutes(plan["export_check_minutes"], f"{name}.export_check_minutes")
    )


def check_budget(plan):
    total = minutes(plan["total_minutes"], "total_minutes", 1)
    elapsed = minutes(plan["elapsed_minutes"], "elapsed_minutes")
    primary_ready = plan["primary_ready"]
    fallback_ready = plan["fallback_ready"]
    may_wait = plan["may_wait"]
    for field, value in (
        ("primary_ready", primary_ready),
        ("fallback_ready", fallback_ready),
        ("may_wait", may_wait),
    ):
        if type(value) is not bool:
            raise ValueError(f"{field} must be a boolean")

    primary = remaining_duration(plan["primary"], "primary")
    fallback = remaining_duration(plan["fallback"], "fallback")
    primary_cutoff = total - primary
    fallback_cutoff = total - fallback
    wait_cutoff = min(primary_cutoff, fallback_cutoff)
    if primary_ready and elapsed <= primary_cutoff:
        choice = "primary"
    elif may_wait and fallback_ready and elapsed < wait_cutoff:
        choice = "wait"
    elif fallback_ready and elapsed <= fallback_cutoff:
        choice = "fallback"
    else:
        choice = "pending"

    return {
        "choice": choice,
        "remaining_minutes": max(total - elapsed, 0),
        "primary_required_minutes": primary,
        "fallback_required_minutes": fallback,
        "latest_safe_changeover_minute": fallback_cutoff if fallback_cutoff >= 0 else None,
        "wait_until_minute": wait_cutoff if choice == "wait" else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Reviewed time budget as a JSON file")
    args = parser.parse_args()
    try:
        result = check_budget(json.loads(args.input.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(f"invalid budget input: {error}")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
