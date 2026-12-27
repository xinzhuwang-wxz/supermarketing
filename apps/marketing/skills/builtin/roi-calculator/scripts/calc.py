# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""Offline campaign ratios, expressed as multiples."""
import argparse
from decimal import Decimal, InvalidOperation
import json


def amount(raw):
    try:
        number = Decimal(raw)
    except InvalidOperation:
        raise argparse.ArgumentTypeError("invalid amount") from None
    if not number.is_finite() or abs(number.adjusted()) > 16 or number.as_tuple().exponent < -8:
        raise argparse.ArgumentTypeError("expected a finite amount with up to eight decimal places")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("revenue", "ads", "other"):
        parser.add_argument("--" + name, type=amount, required=True)
    args = parser.parse_args()
    if args.ads < 0 or args.other < 0:
        parser.error("costs must be nonnegative")
    cost = args.ads + args.other
    profit = args.revenue - cost
    print(json.dumps({"cost": cost, "profit": profit, "ROI": profit / cost if cost else None,
                      "ROAS": args.revenue / args.ads if args.ads else None}, default=str))


if __name__ == "__main__":
    main()
