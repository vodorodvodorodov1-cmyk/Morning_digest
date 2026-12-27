"""Reads the spreadsheet and decides which products need attention. No AI here."""
import csv
from collections import defaultdict
from datetime import date

AD_SHARE_LIMIT = 0.15     # ad spend / revenue on the last day
MIN_STOCK_DAYS = 7        # stock / average daily orders
DROP_LIMIT = 0.30         # last day vs average of the previous days
MIN_ORDERS_LOST = 10      # ignores "4 orders became 1"

COLUMNS = ["date", "sku", "orders", "revenue", "ads", "stock"]


class DataError(Exception):
    pass


def load_sales(path):
    """Return {sku: [rows, oldest first]}. A bad row stops the run: a wrong digest is worse than none."""
    products, seen = defaultdict(list), set()
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        missing = set(COLUMNS) - set(reader.fieldnames or [])
        if missing:
            raise DataError(f"{path}: missing columns {sorted(missing)}")
        for row in reader:
            where = f"{path}, line {reader.line_num}"
            try:
                day, sku = date.fromisoformat(row["date"].strip()), row["sku"].strip()
                numbers = {c: int(row[c]) for c in COLUMNS[2:]}
            except (ValueError, TypeError, AttributeError) as e:
                raise DataError(f"{where}: {e}") from None
            if not sku or min(numbers.values()) < 0:
                raise DataError(f"{where}: empty SKU or negative number")
            if (day, sku) in seen:
                raise DataError(f"{where}: {sku} is listed twice for {day}")
            seen.add((day, sku))
            products[sku].append({"date": day, **numbers})
    if not products:
        raise DataError(f"{path}: no rows")
    for rows in products.values():
        rows.sort(key=lambda r: r["date"])
    return dict(products)


def load_notes(path):
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            return {r["sku"].strip(): r["note"].strip() for r in csv.DictReader(f)}
    except FileNotFoundError:
        return {}


def mean(values):
    return sum(values) / len(values)


def analyze(products, notes=None):
    """Return (last day, flagged products sorted by money at stake, SKUs with no row for the last day)."""
    last_day = max(rows[-1]["date"] for rows in products.values())
    missing = [sku for sku, rows in products.items() if rows[-1]["date"] != last_day]
    flagged = []
    for sku, rows in products.items():
        if sku not in missing:
            item = check_product(sku, rows, (notes or {}).get(sku, ""))
            if item["signals"]:
                flagged.append(item)
    flagged.sort(key=lambda i: -i["money_at_stake"])
    return last_day, flagged, missing


def check_product(sku, rows, note=""):
    last, previous = rows[-1], rows[:-1]
    signals, money = [], 0

    usual_orders = mean([r["orders"] for r in previous]) if previous else last["orders"]
    usual_revenue = mean([r["revenue"] for r in previous]) if previous else last["revenue"]
    usual_ads = mean([r["ads"] for r in previous]) if previous else last["ads"]
    lost_orders = usual_orders - last["orders"]
    lost_revenue = 0
    if lost_orders >= MIN_ORDERS_LOST and lost_orders / usual_orders >= DROP_LIMIT:
        signals.append("sales_drop")
        lost_revenue = max(0, usual_revenue - last["revenue"])

    daily_orders = mean([r["orders"] for r in rows])
    daily_revenue = mean([r["revenue"] for r in rows])
    stock_days = last["stock"] / daily_orders if daily_orders else None
    stock_risk = 0
    if stock_days is not None and stock_days < MIN_STOCK_DAYS:
        signals.append("low_stock")
        stock_risk = daily_revenue * (1 - stock_days / MIN_STOCK_DAYS)

    ad_share = last["ads"] / last["revenue"] if last["revenue"] else None
    if last["ads"] and (ad_share is None or ad_share > AD_SHARE_LIMIT):
        signals.append("high_ads")
        money += last["ads"] - AD_SHARE_LIMIT * last["revenue"]

    # Used only for sorting. max(): a sold-out product must not count the same lost sales twice.
    money += max(lost_revenue, stock_risk)
    return {
        "sku": sku,
        "signals": signals,
        "note": note,
        "money_at_stake": round(money),
        "facts": {
            "orders": last["orders"],
            "usual_orders": round(usual_orders),
            "orders_change_pct": round(-100 * lost_orders / usual_orders) if usual_orders else None,
            "avg_price": round(last["revenue"] / last["orders"]) if last["orders"] else None,
            "usual_avg_price": round(usual_revenue / usual_orders) if usual_orders else None,
            "revenue": last["revenue"],
            "usual_revenue": round(usual_revenue),
            "ads": last["ads"],
            "usual_ads": round(usual_ads),
            "ad_share_pct": round(100 * ad_share, 1) if ad_share is not None else None,
            "stock": last["stock"],
            "stock_days": round(stock_days, 1) if stock_days is not None else None,
        },
    }
