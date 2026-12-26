"""
Пишет запас готовых фраз config/phrases.json. Нужен один раз, сервер им не пользуется.

    OPENCODE_API_KEY=... python -m capsim.live.phrasebook

Запросы платные: весь запас стоит меньше доллара. Готовые ячейки пропускаются, поэтому прерванную
работу можно продолжить той же командой.
"""

import asyncio
import json
import re
import sys
from collections import Counter
from typing import Dict, Iterator, List, Tuple

from .storyteller import DEFAULT_MODEL, PRICES, TOKENS_IN_PRICE, make_client
from .voice import ANY_TOPIC, MANNERS, PHRASES_PATH, PROFESSION_VOICE
from .world import JOB_NAMES, TONE_NAMES, TOPIC_NAMES

TONES = ("Positive", "Negative")
MAX_SPEND = 1.0
AT_ONCE = 12
MAX_LENGTH = 200
SIZES = {"posts": 40, "replies": 14, "jobs": 14}

INSTRUCTIONS = """\
Ты пишешь фразы для жителей вымышленного русскоязычного города. Их показывают в городской ленте.
Одну фразу может сказать любой житель с нужным характером, поэтому:
- Мужчина и женщина говорят её одинаково. Никаких слов о себе в прошедшем времени и кратких форм с родом:
  нельзя «я видел», «купила», «рад», «готова», «сам». Можно настоящее и будущее время, безличные
  обороты и рассказ о других: «вижу», «завтра пойду», «на рынке открыли», «сосед принёс».
- Не называй свою профессию, если о ней не попросили, своё имя, погоду, время года и сегодняшнюю дату.
- Одно или два коротких предложения, до 150 знаков. Живая разговорная речь, конкретные мелочи города.
- Все фразы разные: свой предмет, своё место, своё начало. Не повторяй конструкции.
- Без хэштегов, эмодзи, длинных тире, реальных людей, партий, компаний и стран.
- По самой фразе должно быть слышно, какой характер говорит. Характер не называй.\
"""
SCHEMA = {"type": "object", "properties": {"phrases": {"type": "array", "items": {"type": "string"}}},
          "required": ["phrases"], "additionalProperties": False}

# Род говорящего выдают прошедшее время первого лица и краткие формы
GENDERED = re.compile(
    r"\bя\b[^.!?,:;]{0,40}\b\w{2,}(?:л|ла|лся|лась)\b"
    r"|(?:^|[.!?]\s+)(?:(?:Сегодня|Вчера|Утром|Опять|Уже|Только|Наконец|Тоже|И|А|Ну|Вот)\s+)*"
    r"\w{2,}(?:ал|ел|ил|ул|ыл|ала|ела|ила|ула|ыла|лся|лась)\b"
    r"|\b(?:рад|рада|готов|готова|должен|должна|согласен|согласна|уверен|уверена|сам|сама|устал|устала)\b", re.I)

# Погоду и время года решает мир
WEATHER = re.compile(r"\b(?:дожд|ливн|ливень|гроз[аыу]\b|снег|снеж|мороз|метел|жар[аыуе]\b|туман|сирен[иь]|зим|осен|весн|лет(?:о|ом|ний|няя|ние)\b)", re.I)

Cell = Tuple[str, ...]


def cells() -> Iterator[Tuple[Cell, str]]:
    """Каждая ячейка запаса и просьба, по которой она пишется."""
    for manner, spec in MANNERS.items():
        voice = f"Характер: {spec['title']}. {spec['speech']}\n"
        for topic, title in TOPIC_NAMES.items():
            for tone in TONES:
                yield ("posts", manner, topic, tone), voice + f"Тема: {title}. Пост {TONE_NAMES[tone]} читателя. Это самостоятельные посты."
        for topic, title in {**TOPIC_NAMES, ANY_TOPIC: "что угодно, объявление города"}.items():
            for before in TONES:
                for tone in TONES:
                    mood = "подхватывает настроение" if before == tone else "спорит с настроением"
                    name = ("Говорящий обращается ко всем, а не к автору." if topic == ANY_TOPIC else
                            "Примерно в половине фраз обратись к автору, подставив вместо имени {name}. На «вы».")
                    yield ("replies", manner, topic, before, tone), voice + (
                        f"Это ответы на чужой пост. Тема поста: {title}, пост {TONE_NAMES[before]}. "
                        f"Ответ {mood}: он {TONE_NAMES[tone]}. Что именно в посте, неизвестно, поэтому ответ "
                        f"должен подойти любому посту на эту тему. {name}")
    for job in PROFESSION_VOICE:
        for tone in TONES:
            yield ("jobs", job, tone), (
                f"Говорит {JOB_NAMES[job]}. Это короткая концовка, до 70 знаков: её добавляют после чужой новости на любую "
                f"тему, от цен до спорта, которая {TONE_NAMES[tone]} читателя. Концовка показывает, как на эту новость "
                "смотрит человек такой профессии. В ней нет советов, новых событий и подробностей самой новости. "
                "Образцы: «За прилавком такое слышишь по сто раз на дню», «Завтра расскажу об этом классу», "
                "«Считаю убытки и делаю выводы», «Хочется сразу взять краски».")


def usable(phrase: str) -> bool:
    return (0 < len(phrase) <= MAX_LENGTH and not GENDERED.search(phrase) and not WEATHER.search(phrase)
            and set(re.findall(r"\{.*?\}", phrase)) <= {"{name}"} and not re.search(r"[#{}]", phrase.replace("{name}", "")))


def _place(book: Dict, cell: Cell) -> Tuple[Dict, str]:
    for part in cell[:-1]:
        book = book.setdefault(part, {})
    return book, cell[-1]


async def main() -> None:
    client = make_client()
    book = json.loads(PHRASES_PATH.read_text(encoding="utf-8")) if PHRASES_PATH.exists() else {}
    price_in, price_out = PRICES[DEFAULT_MODEL]
    spent, dropped, gate = 0.0, Counter(), asyncio.Semaphore(AT_ONCE)

    async def fill(cell: Cell, wish: str) -> None:
        nonlocal spent
        shelf, key = _place(book, cell)
        size = SIZES[cell[0]]
        for _ in range(2):  # второй раз, если слишком много фраз не подошло
            have: List[str] = shelf.get(key, [])
            if len(have) >= size * 0.7:
                return
            async with gate:
                if spent >= MAX_SPEND:
                    return
                answer = await client.messages.create(
                    model=DEFAULT_MODEL, max_tokens=8000, system=INSTRUCTIONS, thinking={"type": "disabled"},
                    messages=[{"role": "user", "content": f"{wish}\nНапиши {size} фраз."}],
                    output_config={"format": {"type": "json_schema", "schema": SCHEMA}})
                spent += (answer.usage.input_tokens * price_in + answer.usage.output_tokens * price_out) / TOKENS_IN_PRICE
            if answer.stop_reason != "end_turn":
                continue
            fresh = [" ".join(p.split()) for p in json.loads(answer.content[-1].text)["phrases"]]
            good = [p for p in fresh if usable(p)]
            dropped[cell[0]] += len(fresh) - len(good)
            shelf[key] = list(dict.fromkeys(have + good))

    results = await asyncio.gather(*(fill(cell, wish) for cell, wish in cells()), return_exceptions=True)
    PHRASES_PATH.write_text(json.dumps(book, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    failed = [r for r in results if isinstance(r, Exception)]
    print(f"Потрачено ${spent:.3f}, отброшено {dict(dropped)}, ячеек с ошибкой {len(failed)}")
    if failed:
        sys.exit(f"{type(failed[0]).__name__}. Запустите ещё раз: допишутся только недостающие ячейки.")


if __name__ == "__main__":
    asyncio.run(main())
