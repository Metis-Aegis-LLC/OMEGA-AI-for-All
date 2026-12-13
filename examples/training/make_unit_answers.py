"""Makes unit-answers.jsonl: a small example dataset for the Training tab.

It teaches one clear, checkable habit: answer unit conversions in a fixed format,
    ANSWER: <number> <unit> | WHY: <the rule, in one short sentence>
with the numbers computed here (so every answer is right). A base model doesn't answer this way, so the
held-out comparison after training shows plainly whether the habit was learned on rows it never saw.

    python examples/training/make_unit_answers.py  ->  examples/training/unit-answers.jsonl (160 rows)
"""
import json
import random
from pathlib import Path

R = random.Random(7)
SYSTEM = "You convert units. Reply on one line: ANSWER: <number> <unit> | WHY: <the rule in one short sentence>."


def fmt(x: float) -> str:
    s = f"{x:.2f}".rstrip("0").rstrip(".")
    return s if s != "-0" else "0"


KINDS = [
    ("Convert {v} °C to Fahrenheit.", lambda v: v * 9 / 5 + 32, "°F", "Multiply by 9/5, then add 32.", (-30, 120)),
    ("What is {v} °F in Celsius?", lambda v: (v - 32) * 5 / 9, "°C", "Subtract 32, then multiply by 5/9.", (-20, 220)),
    ("How many miles is {v} km?", lambda v: v * 0.621371, "mi", "One kilometre is 0.621371 miles.", (1, 500)),
    ("Convert {v} miles to kilometres.", lambda v: v * 1.609344, "km", "One mile is 1.609344 kilometres.", (1, 300)),
    ("{v} kg in pounds?", lambda v: v * 2.20462, "lb", "One kilogram is 2.20462 pounds.", (1, 200)),
    ("How many kilograms is {v} lb?", lambda v: v * 0.453592, "kg", "One pound is 0.453592 kilograms.", (1, 400)),
    ("Convert {v} minutes to hours.", lambda v: v / 60, "h", "Divide minutes by 60.", (5, 900)),
    ("How many seconds are in {v} hours?", lambda v: v * 3600, "s", "One hour is 3600 seconds.", (1, 48)),
    ("{v} litres in US gallons?", lambda v: v * 0.264172, "gal", "One litre is 0.264172 US gallons.", (1, 120)),
    ("Convert {v} inches to centimetres.", lambda v: v * 2.54, "cm", "One inch is exactly 2.54 centimetres.", (1, 100)),
    ("What is {v} m/s in km/h?", lambda v: v * 3.6, "km/h", "Multiply metres per second by 3.6.", (1, 90)),
    ("Convert {v} GB to MB (decimal units).", lambda v: v * 1000, "MB", "One gigabyte is 1000 megabytes in decimal units.", (1, 64)),
]


def main() -> None:
    rows = []
    for i in range(160):
        q, f, unit, why, (lo, hi) = KINDS[i % len(KINDS)]
        v = R.randint(lo, hi)
        rows.append({"messages": [{"role": "system", "content": SYSTEM},
                                  {"role": "user", "content": q.format(v=v)},
                                  {"role": "assistant", "content": f"ANSWER: {fmt(f(v))} {unit} | WHY: {why}"}]})
    R.shuffle(rows)
    out = Path(__file__).with_name("unit-answers.jsonl")
    out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    print(f"{len(rows)} rows -> {out}")


if __name__ == "__main__":
    main()
