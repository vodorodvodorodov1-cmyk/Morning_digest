import csv
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import advisor  # noqa: E402
from digest import build_message  # noqa: E402
from signals import DataError, analyze, check_product, load_notes, load_sales  # noqa: E402


def rows(*days):
    return [{"date": date(2026, 10, 6 + n), "orders": o, "revenue": r, "ads": a, "stock": s}
            for n, (o, r, a, s) in enumerate(days)]


def signals(*days):
    return check_product("X", rows(*days))["signals"]


class Signals(unittest.TestCase):
    def test_sample_data_matches_expected_signals(self):
        with open(ROOT / "data/expected_signals.csv", newline="", encoding="utf-8") as f:
            expected = {r["sku"]: set(filter(None, r["signals"].split("+"))) for r in csv.DictReader(f)}
        products = load_sales(ROOT / "data/sales.csv")
        _, items, _ = analyze(products)
        found = {sku: set() for sku in products} | {i["sku"]: set(i["signals"]) for i in items}
        self.assertEqual(found, expected)

    def test_limits_themselves_are_not_signals(self):
        self.assertEqual(signals((10, 1000, 150, 70)), [])           # exactly 15% and 7 days
        self.assertEqual(signals((10, 1000, 151, 69)), ["low_stock", "high_ads"])

    def test_drop_needs_both_percent_and_orders(self):
        self.assertEqual(signals((40, 4000, 0, 999), (28, 2800, 0, 999)), ["sales_drop"])
        self.assertEqual(signals((4, 400, 0, 999), (1, 100, 0, 999)), [])      # -75%, but 3 orders
        self.assertEqual(signals((100, 9000, 0, 999), (80, 7200, 0, 999)), [])  # -20 orders, but 20%

    def test_zero_sales_do_not_crash(self):
        self.assertEqual(signals((0, 0, 0, 5)), [])
        self.assertEqual(signals((0, 0, 100, 5)), ["high_ads"])

    def test_bad_rows_are_reported(self):
        header = "date,sku,orders,revenue,ads,stock\n"
        for body in ("2026-10-06,A,x,1,1,1", "2026-10-06,A,-1,1,1,1", "2026-10-06,A,1",
                     "2026-10-06,A,1,1,1,1\n2026-10-06,A,1,1,1,1", ""):
            with tempfile.TemporaryDirectory() as d:
                path = Path(d) / "s.csv"
                path.write_text(header + body)
                with self.assertRaises(DataError, msg=body):
                    load_sales(path)


class Advice(unittest.TestCase):
    def setUp(self):
        self.products = load_sales(ROOT / "data/sales.csv")
        _, self.items, _ = analyze(self.products, load_notes(ROOT / "data/notes.csv"))
        self.mug = next(i for i in self.items if i["sku"] == "MUG-12")

    def problem(self, why="Реклама ускоряет продажи.", action="Закажите поставку сегодня."):
        return advisor.find_problem(self.mug, {"why": why, "action": action}, self.products)

    def test_good_answers_pass(self):
        self.assertIsNone(self.problem())
        self.assertIsNone(self.problem(why="MUG-12: осталось 40 штук, на 2,2 дня, а поставка идёт 10 дней."))
        self.assertIsNone(self.problem(why="Расход на рекламу 1 450."))

    def test_bad_answers_are_stopped(self):
        self.assertIn("number", self.problem(why="Вы потеряете 48 960 выручки."))
        self.assertIn("another product", self.problem(action="Продвигайте LAMP-01."))
        self.assertIn("empty", self.problem(action=""))
        self.assertIn("long", self.problem(why="а" * 300))
        self.assertIn("Russian", self.problem(action="Reorder today."))

    def test_more_ads_check_reads_the_meaning(self):
        for bad in ("Увеличьте бюджет на рекламу.", "Поднимите ставки.", "Добавьте рекламу.",
                    "Стоит повысить расходы на рекламу.", "Тратьте больше на продвижение."):
            self.assertIn("more ads", self.problem(action=bad) or "", bad)
        for good in ("Не увеличивайте рекламу.", "Пока не стоит повышать ставки.", "Снизьте ставки.",
                     "Поднимите цену и снизьте рекламу.", "Проверьте повышение цены, рекламу не трогайте."):
            self.assertIsNone(self.problem(action=good), good)

    def test_llm_failure_still_gives_advice_for_every_product(self):
        with patch.dict(os.environ, {"LLM_API_KEY": "x"}), \
                patch("advisor.ask_llm", side_effect=advisor.LLMRequestError("slow")):
            info = advisor.add_advice(self.items, self.products)
        self.assertIn("slow", info["error"])
        self.assertTrue(all(i["advice"]["source"] == "template" for i in self.items))

    def test_one_bad_answer_does_not_spoil_the_others(self):
        answers = {i["sku"]: {"sku": i["sku"], "why": "Причина.", "action": "Проверьте карточку."} for i in self.items}
        answers["MUG-12"]["action"] = "Закажите 777 штук."
        with patch.dict(os.environ, {"LLM_API_KEY": "x"}), \
                patch("advisor.get_answers", return_value=(answers, {})):
            advisor.add_advice(self.items, self.products)
        self.assertEqual([i["sku"] for i in self.items if i["advice"]["source"] == "template"], ["MUG-12"])


class Message(unittest.TestCase):
    def test_quiet_day_and_stale_data(self):
        text = build_message(date(2026, 10, 8), [], [], 12, date(2026, 10, 12))
        self.assertIn("Срочного нет", text)
        self.assertIn("им 4 дн.", text)

    def test_stays_within_telegram_limit(self):
        item = check_product("SKU-1", rows((40, 4000, 900, 100), (10, 1000, 900, 9)))
        item["advice"] = {"why": "w" * advisor.MAX_LENGTH, "action": "a" * advisor.MAX_LENGTH}
        self.assertLess(len(build_message(date(2026, 10, 8), [item] * 50, [], 50, date(2026, 10, 9))), 4096)


if __name__ == "__main__":
    unittest.main()
