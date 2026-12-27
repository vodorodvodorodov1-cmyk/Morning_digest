"""Morning digest: spreadsheet -> signals -> advice -> saved file -> Telegram."""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import date
from html import escape, unescape
from pathlib import Path

from advisor import add_advice
from signals import DataError, analyze, load_notes, load_sales

ROOT = Path(__file__).parent
FULL_CARDS = 3    # the manager reads this on a phone: details only for the most expensive problems
SHORT_LINES = 4
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля",
          "августа", "сентября", "октября", "ноября", "декабря"]


def load_env(path):
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and not key.strip().startswith("#"):
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def number(n):
    return f"{n:,}".replace(",", " ")


def decimal(n):
    return str(n).replace(".", ",")


def describe(item):
    """Every figure in the message comes from here, not from the LLM."""
    f, parts = item["facts"], []
    if "sales_drop" in item["signals"]:
        parts.append(f"заказы {f['usual_orders']} → {f['orders']} ({f['orders_change_pct']}%)")
    if "low_stock" in item["signals"]:
        parts.append("товар закончился" if f["stock"] == 0
                     else f"остаток на {decimal(f['stock_days'])} дня")
    if "high_ads" in item["signals"]:
        parts.append(f"реклама {number(f['ads'])} без продаж" if f["ad_share_pct"] is None
                     else f"реклама {decimal(f['ad_share_pct'])}% выручки")
    return ", ".join(parts)


def build_message(day, items, missing, total, today):
    lines = [f"<b>Утренний дайджест, {day.day} {MONTHS[day.month - 1]}</b>"]
    age = (today - day).days
    if age > 1:
        lines.append(f"⚠️ Данные устарели: им {age} дн. Проверьте выгрузку таблицы.")
    if missing:
        lines.append(f"⚠️ Нет данных за этот день: {escape(', '.join(missing))}")
    if not items:
        return "\n".join(lines + ["", f"✅ Срочного нет. Проверено товаров: {total - len(missing)}."])
    lines.append(f"Требуют внимания: {len(items)} из {total}. Сначала те, где теряем больше денег")
    for item in items[:FULL_CARDS]:
        lines += ["", f"🔴 <b>{escape(item['sku'])}</b>: {describe(item)}",
                  escape(item["advice"]["why"]), f"👉 {escape(item['advice']['action'])}"]
    rest = items[FULL_CARDS:]
    if rest:
        lines += ["", "<b>Также сегодня</b>"]
        lines += [f"• <b>{escape(i['sku'])}</b>: {describe(i)}. "
                  f"{escape(i['advice']['why'])} {escape(i['advice']['action'])}"
                  for i in rest[:SHORT_LINES]]
    if len(rest) > SHORT_LINES:
        lines.append(f"…и ещё {len(rest) - SHORT_LINES} в сохранённом файле")
    return "\n".join(lines)


def telegram(method, **params):
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/{method}"
    request = urllib.request.Request(url, json.dumps(params).encode(),
                                     {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)["result"]
    except urllib.error.HTTPError as e:
        sys.exit(f"Telegram refused the request: {e.read().decode()}")
    except urllib.error.URLError as e:
        sys.exit(f"Telegram is unreachable: {e.reason}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sales", default=ROOT / "data/sales.csv")
    parser.add_argument("--notes", default=ROOT / "data/notes.csv")
    parser.add_argument("--today", type=date.fromisoformat, default=date.today(),
                        help="pretend it is this date (the sample data is from October 2026)")
    parser.add_argument("--dry-run", action="store_true", help="print the digest, do not send it")
    parser.add_argument("--chat-id", action="store_true", help="show chats that wrote to the bot")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")  # Windows may fail on emoji when output is redirected
    load_env(ROOT / ".env")

    needed = [] if args.dry_run else ["TELEGRAM_BOT_TOKEN"]
    if not args.dry_run and not args.chat_id:
        needed.append("TELEGRAM_CHAT_ID")
    empty = [name for name in needed if not os.environ.get(name)]
    if empty:
        sys.exit(f"Fill in {', '.join(empty)} in .env, or use --dry-run")
    if args.chat_id:
        chats = {u["message"]["chat"]["id"] for u in telegram("getUpdates") if "message" in u}
        print(*chats or ["No messages yet: write anything to your bot first"], sep="\n")
        return

    try:
        products = load_sales(args.sales)
    except (DataError, OSError) as e:
        sys.exit(f"Cannot read the sales data. {e}")
    day, items, missing = analyze(products, load_notes(args.notes))
    info = add_advice(items, list(products))
    message = build_message(day, items, missing, len(products), args.today)

    # Saved before sending, so a Telegram failure does not lose the result.
    output = ROOT / "output" / f"{day}.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps({"date": str(day), "llm": info, "items": items, "message": message},
                                 ensure_ascii=False, indent=2), encoding="utf-8")

    if args.dry_run:
        print(unescape(re.sub(r"</?b>", "", message)))
    else:
        telegram("sendMessage", chat_id=os.environ["TELEGRAM_CHAT_ID"], text=message, parse_mode="HTML")
        print("Sent to Telegram")
    from_llm = sum(i["advice"]["source"] == "llm" for i in items)
    print(f"\nAdvice: {from_llm} from the LLM, {len(items) - from_llm} from the template. "
          f"Details: {output.relative_to(ROOT)}", file=sys.stderr)
    if info["error"]:
        print(f"LLM error: {info['error']}", file=sys.stderr)


if __name__ == "__main__":
    main()
