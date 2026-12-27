"""Страница: у каждого показателя в карточке есть пояснение, у каждой профессии приметы для аватарки."""

import re
from pathlib import Path

from capsim.live.town import WORK

PAGE = (Path(__file__).parent.parent / "capsim/live/static/index.html").read_text(encoding="utf-8")


def block(name: str) -> str:
    start = PAGE.index(f"const {name} = {{")
    return PAGE[start:PAGE.index("};", start)]


def test_every_gauge_and_row_of_the_card_is_explained():
    about = block("ABOUT")
    gauges = re.findall(r"(\w+):'", block("STATE") + block("SOUL"))
    card = PAGE[PAGE.index("function about(p)"):PAGE.index("async function drawPerson")]
    rows = set(re.findall(r"row\('([^']+)'", card)) | set(re.findall(r"\? '([^']+)' : '([^']+)', r\.shift", card)[0])
    assert len(gauges) == 8 and len(rows) >= 8
    assert all(f"  {key}: '" in about for key in gauges)
    assert all(f"  '{row}': '" in about for row in rows)


def test_avatars_know_every_profession_but_the_unemployed():
    signs = block("SIGNS")
    assert {job for job in WORK if re.search(rf"\b{job}:", signs)} == set(WORK) - {"Unemployed"}
