"""Turns signals into advice: asks the LLM, checks every answer, falls back to a template."""
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

PROMPT = Path(__file__).parent / "prompts" / "advice.txt"
MAX_LENGTH = 220

NUMBER = re.compile(r"\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d+)?")
# "Увеличьте бюджет на рекламу" is caught; "не увеличивайте рекламу" and
# "поднимите цену и снизьте рекламу" are not.
MORE_ADS = re.compile(
    r"(?<!не )(?<!не стоит )(?<!не нужно )(?<!не надо )"
    r"\b(?:увелич(?:ить|ьте|ивать|ивайте|ение)|повы(?:сить|сьте|шать|шайте|шение)"
    r"|подн(?:ять|имите|имать|имайте)|нара(?:стить|стите|щивать|щивайте)|усил(?:ить|ьте|ивать)"
    r"|расшир(?:ить|ьте|ять)|удво(?:ить|йте)|добав(?:ить|ьте)|больше)\s+"
    r"(?:(?:расход\w*|затрат\w*|трат\w*|вложени\w*|денег|дневн\w+|е[её]|его|на|в)\s+){0,4}"
    r"(?:реклам\w*|ставк\w*|бюджет\w*|продвижени\w*)", re.I)


class LLMRequestError(Exception):
    """The request failed, so the model never answered. Not the same as a wrong answer."""


def template_advice(item):
    """Used when the LLM is unavailable or its answer is rejected. Never reads the note."""
    s = set(item["signals"])
    if item["facts"]["stock"] == 0:
        return {"why": "Товар закончился.",
                "action": "Остановите рекламу, если она идёт, и уточните дату поставки."}
    if {"low_stock", "high_ads"} <= s:
        return {"why": "Реклама ускоряет продажи товара, которого почти не осталось.",
                "action": "Снизьте рекламу и сегодня закажите поставку."}
    if {"sales_drop", "high_ads"} <= s:
        return {"why": "Заказов стало меньше, поэтому реклама забирает большую долю выручки.",
                "action": "Сначала проверьте цену, карточку и позиции в поиске, потом меняйте рекламу."}
    if "low_stock" in s:
        return {"why": "При таком спросе запаса не хватит на неделю.",
                "action": "Закажите поставку сегодня."}
    if "sales_drop" in s:
        return {"why": "Заказов стало меньше, причины в таблице не видно.",
                "action": "Проверьте цену, отзывы, карточку и позиции в поиске."}
    return {"why": "Реклама забирает слишком большую долю выручки.",
            "action": "Снизьте ставки или отключите самые слабые кампании."}


def ask_llm(system, user):
    """One chat request. Returns (text, token usage)."""
    request = urllib.request.Request(
        os.environ["LLM_BASE_URL"].rstrip("/") + "/chat/completions",
        data=json.dumps({"model": os.environ["LLM_MODEL"], "messages": [
            {"role": "system", "content": system}, {"role": "user", "content": user}]}).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + os.environ["LLM_API_KEY"]})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = json.load(response)
    except urllib.error.HTTPError as e:
        details = e.read().decode(errors="replace")[:500].replace(os.environ["LLM_API_KEY"], "***")
        raise LLMRequestError(f"HTTP {e.code} from {request.full_url}: {details}") from None
    except OSError as e:
        raise LLMRequestError(f"{request.full_url} did not answer: {e}") from None
    return body["choices"][0]["message"]["content"], body.get("usage", {})


def parse_json(text):
    return json.loads(text[text.index("{"):text.rindex("}") + 1])


def numbers_in(text):
    return {float(re.sub(r"\s", "", n).replace(",", ".")) for n in NUMBER.findall(text)}


def find_problem(item, answer, all_skus):
    """Return why this answer cannot be sent, or None if it is fine."""
    why, action = answer.get("why"), answer.get("action")
    if not all(isinstance(t, str) and t.strip() for t in (why, action)):
        return "empty why or action"
    if max(len(why), len(action)) > MAX_LENGTH:
        return "too long"
    text = f"{why} {action}"
    if not all(re.search("[а-яё]", t, re.I) for t in (why, action)):
        return "not in Russian"
    if any(sku != item["sku"] and sku.lower() in text.lower() for sku in all_skus):
        return "mentions another product"
    text = re.sub(re.escape(item["sku"]), "", text, flags=re.I)
    allowed = numbers_in(item["note"]) | {
        abs(float(v)) for v in item["facts"].values() if v is not None}
    invented = numbers_in(text) - allowed
    if invented:
        return f"number not in the data: {sorted(invented)}"
    if MORE_ADS.search(text):
        return "suggests more ads for a flagged product"
    return None


def get_answers(items):
    """Ask the LLM about all flagged products at once. Returns ({sku: answer}, usage)."""
    payload = [{k: i[k] for k in ("sku", "signals", "facts", "note")} for i in items]
    text, usage = ask_llm(PROMPT.read_text(encoding="utf-8"), json.dumps(payload))
    return {a["sku"]: a for a in parse_json(text)["items"]}, usage


def add_advice(items, all_skus):
    """Fill in item["advice"]. Returns run info for the saved file."""
    info = {"model": None, "usage": {}, "error": None}
    answers = {}
    if items and os.environ.get("LLM_API_KEY"):
        info["model"] = os.environ.get("LLM_MODEL")
        try:
            answers, info["usage"] = get_answers(items)
        except Exception as e:  # the morning digest must go out whatever the LLM does
            info["error"] = f"{type(e).__name__}: {e}"
    for item in items:
        answer = answers.get(item["sku"])
        problem = find_problem(item, answer, all_skus) if answer else "no answer from the LLM"
        if problem:
            item["advice"] = {**template_advice(item), "source": "template", "reason": problem}
            if answer:
                item["advice"]["rejected_answer"] = answer
        else:
            item["advice"] = {"why": answer["why"].strip(), "action": answer["action"].strip(),
                              "source": "llm"}
    return info
