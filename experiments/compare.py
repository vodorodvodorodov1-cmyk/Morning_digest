"""The alternative I compared against: give the LLM the whole spreadsheet and let it do everything.

Runs both versions several times on the same data and writes experiments/results.md.
Usage: python experiments/compare.py --runs 10
"""
import argparse
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from advisor import LLMRequestError, ask_llm, find_problem, get_answers, parse_json  # noqa: E402
from digest import load_env  # noqa: E402
from signals import analyze, load_notes, load_sales  # noqa: E402


def check_llm_only(answer, truth):
    """List the differences from the signals and figures calculated by code."""
    got = {i["sku"]: i for i in answer["items"]}
    problems = [f"missed {s}" for s in truth if s not in got]
    problems += [f"false alarm {s}" for s in got if s not in truth]
    for sku in truth.keys() & got.keys():
        if set(got[sku]["signals"]) != set(truth[sku]["signals"]):
            problems.append(f"wrong signals {sku}: said {'+'.join(sorted(got[sku]['signals'])) or 'none'}, "
                            f"should be {'+'.join(sorted(truth[sku]['signals']))}")
        for field in ("ad_share_pct", "stock_days"):
            a, b = got[sku].get(field), truth[sku]["facts"][field]
            if (a is None) != (b is None) or (a is not None and abs(a - b) > 0.11):
                problems.append(f"wrong {field} {sku}")
    return problems


def table(title, runs):
    found = Counter(p for run in runs for p in run["problems"])
    tokens = [run["tokens"] for run in runs if run["tokens"]]
    average = f"{sum(tokens) / len(tokens):.0f}" if tokens else "n/a"
    lines = [f"## {title}", "", f"- Runs without a problem: {sum(not r['problems'] for r in runs)} of {len(runs)}",
             f"- Average tokens per run: {average}", ""]
    if found:
        lines += ["| Problem | Times |", "|---|---|"] + [f"| {p} | {n} |" for p, n in found.most_common()] + [""]
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=10)
    args = parser.parse_args()
    load_env(ROOT / ".env")
    if not os.environ.get("LLM_API_KEY"):
        sys.exit("Fill in LLM_API_KEY in .env")

    products = load_sales(ROOT / "data/sales.csv")
    _, items, _ = analyze(products, load_notes(ROOT / "data/notes.csv"))
    truth = {i["sku"]: i for i in items}
    prompt = (ROOT / "prompts/llm_only.txt").read_text(encoding="utf-8")
    sheet = (ROOT / "data/sales.csv").read_text(encoding="utf-8")

    llm_only, hybrid, rejected = [], [], []
    for n in range(args.runs):
        print(f"run {n + 1}/{args.runs}")
        usage = {}
        try:
            text, usage = ask_llm(prompt, sheet)
            problems = check_llm_only(parse_json(text), truth)
        except LLMRequestError as e:
            sys.exit(f"Stopped, nothing saved: this is a connection problem, not a wrong answer.\n{e}")
        except Exception as e:
            problems = [f"unusable answer ({type(e).__name__})"]
        llm_only.append({"problems": problems, "tokens": usage.get("total_tokens")})

        usage = {}
        try:
            answers, usage = get_answers(items)
            problems = []
            for item in items:
                answer = answers.get(item["sku"], {})
                if problem := find_problem(item, answer, products):
                    problems.append(f"{item['sku']}: {problem}")
                    rejected.append(f"- {item['sku']}, {problem}: "
                                    f"\"{answer.get('why')} {answer.get('action')}\"")
        except LLMRequestError as e:
            sys.exit(f"Stopped, nothing saved: this is a connection problem, not a wrong answer.\n{e}")
        except Exception as e:
            problems = [f"unusable answer ({type(e).__name__})"]
        hybrid.append({"problems": problems, "tokens": usage.get("total_tokens")})

    report = [f"# Results: {os.environ['LLM_MODEL']}, {args.runs} runs", ""]
    report += table("LLM does everything (compared with the code)", llm_only)
    report += table("Code counts, LLM advises (answers stopped by the checks)", hybrid)
    if rejected:
        report += ["### Rejected answers", "", *rejected, ""]
    (ROOT / "experiments/results.md").write_text("\n".join(report), encoding="utf-8")
    print("\n".join(report))


if __name__ == "__main__":
    main()
