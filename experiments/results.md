# Results: gpt-6-luna, 10 runs

## LLM does everything (compared with the code)

- Runs without a problem: 5 of 10
- Average tokens per run: 1871

| Problem | Times |
|---|---|
| wrong signals VASE-07: said high_ads+low_stock, should be high_ads+low_stock+sales_drop | 2 |
| wrong signals MUG-12: said high_ads, should be high_ads+low_stock | 1 |
| wrong stock_days MUG-12 | 1 |
| missed NAPKIN-08 | 1 |
| wrong signals LAMP-01: said high_ads, should be high_ads+sales_drop | 1 |
| false alarm CLOCK-10 | 1 |

## Code counts, LLM advises (answers stopped by the checks)

- Runs without a problem: 10 of 10
- Average tokens per run: 2653
