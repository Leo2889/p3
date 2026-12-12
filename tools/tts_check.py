# ═══ tools/tts_check.py ═══════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : проверяет арифметику голосового банка без GUI
# ЗАВИСИТ ОТ : tts_budget
# ИСПОЛЬЗУЮТ  : человек и CI: python tools/tts_check.py
# ──────────────────────────────────────────────────────────────────────
"""Проверки расчёта: формула, порядок вариантов, реакция на поля.

Проверяется именно то, что легко сломать незаметно: соотношение кодеков,
монотонность по числу фраз и то, что рекомендация действительно выбирает
слова, а не дифоны.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tts_budget  # noqa: E402

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSED.append(name)
        print(f"[OK  ] {name:<34} {detail}")
    else:
        FAILED.append(name)
        print(f"[FAIL] {name:<34} {detail}")


def main() -> int:
    # 1. Формула: 310 фраз × 2 с × 16 кбит/с ÷ 8 = 1240 КБ.
    kb = tts_budget.size_kb(310 * 2.0, 16.0)
    check("формула размера", abs(kb - 1240.0) < 0.5, f"{kb:.0f} КБ")

    # 2. ADPCM вчетверо тяжелее Opus 16 кбит/с (64 против 16 кбит/с).
    ratio = tts_budget.size_kb(600.0, 64.0) / tts_budget.size_kb(600.0, 16.0)
    check("ADPCM / Opus 16k = 4", abs(ratio - 4.0) < 1e-9, f"{ratio:.2f}")

    # 3. Таблица: четыре варианта и все размеры положительные.
    rows = tts_budget.table("Opus 16 кбит/с")
    check("строк в таблице", len(rows) == 4, f"{len(rows)}")
    check("размеры > 0", all(row["size_kb"] > 0 for row in rows),
          ", ".join(row["size"] for row in rows))

    # 4. Слова дешевле фраз, морфемы дешевле слов, дифоны дороже слов.
    sizes = {row["key"]: row["size_kb"] for row in rows}
    check("слова < фразы", sizes["words"] < sizes["phrases"],
          f"{sizes['words']:.0f} < {sizes['phrases']:.0f} КБ")
    check("морфемы < слова", sizes["morph"] < sizes["words"],
          f"{sizes['morph']:.0f} < {sizes['words']:.0f} КБ")
    check("дифоны > слова", sizes["diphones"] > sizes["words"],
          f"{sizes['diphones']:.0f} > {sizes['words']:.0f} КБ")

    # 5. Больше фраз — больше банк (поле «Фраз» действительно работает).
    small = {row["key"]: row["size_kb"] for row in tts_budget.table("Opus 16 кбит/с", 100, 2.0)}
    big = {row["key"]: row["size_kb"] for row in tts_budget.table("Opus 16 кбит/с", 500, 2.0)}
    check("фразы растут с числом", big["phrases"] > small["phrases"],
          f"100 → {small['phrases']:.0f} КБ, 500 → {big['phrases']:.0f} КБ")
    check("слова от числа фраз не зависят", abs(big["words"] - small["words"]) < 1e-9,
          f"{small['words']:.0f} КБ в обоих случаях")

    # 6. Длительность фразы влияет только на «фразы».
    short = {row["key"]: row["size_kb"] for row in tts_budget.table("Opus 16 кбит/с", 310, 1.0)}
    long = {row["key"]: row["size_kb"] for row in tts_budget.table("Opus 16 кбит/с", 310, 3.0)}
    check("длительность влияет на фразы", long["phrases"] > short["phrases"],
          f"{short['phrases']:.0f} → {long['phrases']:.0f} КБ")

    # 7. Гибрид меньше, чем все фразы целиком, но больше словаря.
    hybrid = tts_budget.hybrid_kb()
    check("гибрид между словами и фразами",
          sizes["words"] < hybrid < sizes["phrases"],
          f"{hybrid:.0f} КБ")

    # 8. Кодеки: Opus 12 кбит/с легче Opus 16 кбит/с, Codec2 — самый лёгкий.
    opus16 = tts_budget.table("Opus 16 кбит/с")[0]["size_kb"]
    opus12 = tts_budget.table("Opus 12 кбит/с")[0]["size_kb"]
    codec2 = tts_budget.table("Codec2 3200")[0]["size_kb"]
    check("Opus 12k < Opus 16k", opus12 < opus16, f"{opus12:.0f} < {opus16:.0f} КБ")
    check("Codec2 легче всех", codec2 < opus12, f"{codec2:.0f} КБ")

    # 9. Рекомендация действительно про слова, а не про дифоны.
    text = tts_budget.recommendation()
    check("рекомендация про слова", "слова" in text.lower(), text.splitlines()[1][:58] + "…")

    # 10. Форматирование: КБ до мегабайта, дальше МБ; запятая как разделитель.
    check("формат КБ/МБ",
          tts_budget.fmt_kb(310.0) == "310 КБ" and tts_budget.fmt_kb(1240.0) == "1,21 МБ",
          f"{tts_budget.fmt_kb(310.0)} · {tts_budget.fmt_kb(1240.0)}")

    print()
    print(f"Итог: {len(PASSED)}/{len(PASSED) + len(FAILED)} проверок пройдено")
    return 0 if not FAILED else 1


if __name__ == "__main__":
    raise SystemExit(main())
