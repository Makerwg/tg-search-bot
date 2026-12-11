import asyncio
import html
import logging
import math
import os
import random
import re

import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import CommandStart
from aiogram.types import BufferedInputFile, KeyboardButton, ReplyKeyboardMarkup
from ddgs import DDGS
from openai import AsyncOpenAI

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN") or "токен"
GROQ_API_KEY = os.getenv("GROQ_API_KEY") or "апи ключ"

logging.basicConfig(level=logging.INFO)
bot = Bot(token=TELEGRAM_TOKEN)
dp = Dispatcher()

ai = AsyncOpenAI(
    api_key=GROQ_API_KEY,
    base_url="https://api.groq.com/openai/v1",
) if GROQ_API_KEY else None
AI_MODEL = "openai/gpt-oss-120b"

user_modes = {}

MODE_BUTTONS = {
    "🧠 Авто": "auto",
    "📸 Фото": "photo",
    "🎞 Гифки": "gif",
    "🎬 Видео": "video",
    "📰 Новости": "news",
    "🔎 Текст": "text",
}

MODE_NAMES = {
    "auto": "🧠 Умный авто-режим",
    "photo": "📸 Только картинки",
    "gif": "🎞 Только гифки",
    "video": "🎬 Только видео",
    "news": "📰 Только новости",
    "text": "🔎 Только текстовый поиск",
}

main_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="🧠 Авто"), KeyboardButton(text="📸 Фото"), KeyboardButton(text="🎞 Гифки")],
        [KeyboardButton(text="🎬 Видео"), KeyboardButton(text="📰 Новости"), KeyboardButton(text="🔎 Текст")],
    ],
    resize_keyboard=True,
    input_field_placeholder="Спросите что угодно или выберите режим...",
)

PHOTO_TRIGGERS = ["фотку", "фото", "фотографию", "картинку", "картинка", "снимок", "изображение", "нарисуй", "покажи"]
GIF_TRIGGERS = ["гиф", "гифку", "гифка", "анимацию", "анимация", "gif"]
VIDEO_TRIGGERS = ["видео", "ролик", "клип", "ютуб", "youtube"]
NEWS_TRIGGERS = ["новости", "новость", "свежее", "происшествия"]
TEXT_TRIGGERS = [
    "что такое", "кто такой", "кто такая", "кто такие", "почему", "зачем",
    "сколько", "когда", "где находится", "как сделать", "как работает",
    "рецепт", "переведи", "значение слова", "определение", "загугли", "поищи", "инфу",
]

STOP_WORDS = [
    "пришли", "скинь", "покажи", "найди", "дай", "хочу", "отправь",
    "фотку", "фото", "фотографию", "картинку", "снимок", "изображение",
    "гиф", "гифку", "анимацию", "видео", "ролик", "новости", "инфу",
    "из", "с", "про", "на", "тему", "мне", "пожалуйста", "загугли", "поищи",
]

IGNORE_RELEVANCE_WORDS = {
    "как", "что", "кто", "где", "когда", "почему", "зачем", "сколько",
    "для", "или", "это", "про", "над", "под", "без", "при", "через",
    "the", "and", "for", "with", "what", "how", "why", "when", "where",
}

BAD_IMAGE_DOMAINS = (
    "bing.com",
    "microsoft.com",
    "gstatic.com",
    "googleusercontent.com",
    "wikimedia.org",
    "wikipedia.org",
)


# ---------------------------------------------------------------- математика
def fmt_number(value):
    if isinstance(value, float):
        return f"{value:.6f}".rstrip("0").rstrip(".")
    return str(value)


def try_solve_math(text):
    t = text.lower().strip().replace(",", ".")
    t = re.sub(r"^(сколько будет|посчитай|вычисли|реши|найди|чему равен|чему равно)\s+", "", t)
    t = t.rstrip("?=")

    sqrt_match = re.search(r"(?:квадратный\s+)?корень\s+(?:из\s+)?(\d+(?:\.\d+)?)", t)
    if sqrt_match:
        num = float(sqrt_match.group(1))
        return f"🧮 <b>√{sqrt_match.group(1)} = {fmt_number(math.sqrt(num))}</b>"

    pow_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:в\s+степени|\^|\*\*)\s*(-?\d+(?:\.\d+)?)", t)
    if pow_match:
        base, exp = float(pow_match.group(1)), float(pow_match.group(2))
        if abs(exp) > 1000:
            return "Слишком большая степень 🙈"
        try:
            res = base ** exp
        except (OverflowError, ZeroDivisionError):
            return "Не получилось посчитать такую степень 🙈"
        return f"🧮 <b>{pow_match.group(1)}^{pow_match.group(2)} = {fmt_number(res)}</b>"

    expr = t.replace(":", "/").replace("х", "*").replace("x", "*")
    if (
        len(expr) <= 60
        and "**" not in expr
        and re.fullmatch(r"[\d\s\+\-\*\/\(\)\.]+", expr)
        and any(op in expr for op in "+-*/")
    ):
        try:
            res = eval(expr, {"__builtins__": None}, {})
            if isinstance(res, (int, float)):
                return f"🧮 <b>{html.escape(text.rstrip('?='))} = {fmt_number(res)}</b>"
        except Exception:
            pass

    return None


# ------------------------------------------------------------ определение режима
def detect_intent(text, current_mode):
    lower = text.lower().strip()
    words = re.sub(r"[^\w\s]", "", lower).split()

    if any(w in words for w in GIF_TRIGGERS):
        return "gif"
    if any(w in words for w in VIDEO_TRIGGERS):
        return "video"
    if any(w in words for w in NEWS_TRIGGERS):
        return "news"

    if current_mode != "auto":
        return current_mode

    if any(w in words for w in PHOTO_TRIGGERS):
        return "photo"

    if "?" in text or any(phrase in lower for phrase in TEXT_TRIGGERS):
        return "text"
    if len(words) >= 4:
        return "text"

    return "photo"


def clean_query(text):
    clean_text = re.sub(r"[^\w\s\-]", " ", text.lower())
    words = clean_text.split()
    keywords = [w for w in words if w not in STOP_WORDS]
    return " ".join(keywords) if keywords else " ".join(words)


# ------------------------------------------------------------------- поиск
def _to_int(val):
    try:
        return int(val)
    except (TypeError, ValueError):
        return 0


def search_ddgs_images(query, is_gif=False):
    for backend in ("bing", "duckduckgo"):
        for attempt in range(2):
            try:
                with DDGS(timeout=15) as ddgs:
                    results = list(ddgs.images(
                        query=query,
                        region="ru-ru",
                        safesearch="moderate",
                        type_image="gif" if is_gif else None,
                        backend=backend,
                        max_results=35,
                    ))
                urls = []
                for item in results:
                    url = item.get("image", "")
                    if not isinstance(url, str) or not url.startswith("https://"):
                        continue
                    if any(bad in url.lower() for bad in BAD_IMAGE_DOMAINS):
                        continue
                    if url.lower().endswith((".svg", ".ico", ".webp")):
                        continue
                    w = _to_int(item.get("width"))
                    h = _to_int(item.get("height"))
                    if not is_gif and ((w and w < 250) or (h and h < 250)):
                        continue
                    urls.append(url)
                if urls:
                    return urls
            except Exception as e:
                logging.warning(f"DDGS картинки ({backend}, попытка {attempt + 1}): {e}")
    return []


# ----------------------------------------------------- проверка картинок через Google Vision
VISION_TERMS = {
    "кот": {"cat", "kitten", "feline", "felidae", "whiskers"},
    "кошка": {"cat", "kitten", "feline", "felidae", "whiskers"},
    "котёнок": {"cat", "kitten", "feline", "felidae"},
    "котенок": {"cat", "kitten", "feline", "felidae"},
    "собака": {"dog", "puppy", "canidae"},
    "пёс": {"dog", "puppy", "canidae"},
    "пес": {"dog", "puppy", "canidae"},
    "щенок": {"dog", "puppy", "canidae"},
    "машина": {"car", "vehicle", "automotive"},
    "автомобиль": {"car", "vehicle", "automotive"},
    "компьютер": {"computer", "desktop computer", "computer hardware"},
    "ноутбук": {"laptop", "computer", "personal computer"},
    "телефон": {"mobile phone", "smartphone", "phone"},
    "самолёт": {"aircraft", "airplane", "plane"},
    "самолет": {"aircraft", "airplane", "plane"},
    "дом": {"house", "building", "home"},
    "цветок": {"flower", "plant", "flora"},
    "цветы": {"flower", "plant", "flora"},
    "дерево": {"tree", "plant"},
    "лес": {"forest", "woodland", "tree"},
    "море": {"sea", "ocean", "water"},
    "океан": {"ocean", "sea", "water"},
    "человек": {"person", "human"},
    "люди": {"person", "people", "human"},
    "птица": {"bird"},
    "лошадь": {"horse", "equine"},
    "рыба": {"fish"},
    "еда": {"food", "cuisine", "dish"},
    "пицца": {"pizza", "food"},
    "торт": {"cake", "dessert"},
    "игровой": {"gaming", "video game", "computer hardware"},
    "игровая": {"gaming", "video game"},
    "рыжий": {"orange", "ginger", "red"},
    "рыжая": {"orange", "ginger", "red"},
    "чёрный": {"black"},
    "черный": {"black"},
    "белый": {"white"},
    "белая": {"white"},
}
VISION_STOP_WORDS = {
    "покажи", "найди", "пришли", "скинь", "фото", "фотку", "картинку",
    "изображение", "снимок", "мне", "пожалуйста", "красивый", "красивая",
    "красивое", "милый", "милая", "милое", "на", "с", "из", "про",
}


def verify_image_with_vision(image_bytes, query):
    from google.cloud import vision

    client = vision.ImageAnnotatorClient()
    image = vision.Image(content=image_bytes)
    response = client.label_detection(image=image, max_results=20)
    if response.error.message:
        raise RuntimeError(response.error.message)

    labels = {
        label.description.lower()
        for label in response.label_annotations
        if label.score >= 0.55
    }
    if not labels:
        return False, "Vision не распознал объекты"

    query_words = re.findall(r"[а-яёa-z0-9]+", query.lower())
    query_words = [w for w in query_words if w not in VISION_STOP_WORDS and len(w) > 2]
    expected = set()
    for word in query_words:
        expected.update(VISION_TERMS.get(word, {word}))

    matched = any(
        term in label or label in term
        for term in expected
        for label in labels
    )
    return matched, ", ".join(sorted(labels))


async def download_image(url):
    timeout = aiohttp.ClientTimeout(total=15)
    headers = {"User-Agent": "Mozilla/5.0"}
    async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
        async with session.get(url, allow_redirects=True) as response:
            if response.status != 200:
                raise RuntimeError(f"HTTP {response.status}")
            content_type = response.headers.get("Content-Type", "").lower()
            if not content_type.startswith("image/"):
                raise RuntimeError("Ссылка не ведёт на изображение")
            data = await response.read()
            if len(data) > 8 * 1024 * 1024:
                raise RuntimeError("Изображение больше 8 МБ")
            if not data:
                raise RuntimeError("Пустой файл")
            return data


def search_videos(query):
    try:
        with DDGS(timeout=15) as ddgs:
            return list(ddgs.videos(query=query, region="ru-ru", safesearch="moderate", max_results=5))
    except Exception as e:
        logging.warning(f"Поиск видео: {e}")
        return []


def search_news(query):
    try:
        with DDGS(timeout=15) as ddgs:
            return list(ddgs.news(query=query, region="ru-ru", safesearch="moderate", max_results=5))
    except Exception as e:
        logging.warning(f"Поиск новостей: {e}")
        return []


def is_relevant(query, results):
    words = [
        w for w in re.findall(r"[а-яёa-z0-9]{4,}", query.lower())
        if w not in IGNORE_RELEVANCE_WORDS
    ]
    if not words:
        return True
    blob = " ".join(
        f"{r.get('title', '')} {r.get('body', '')}".lower()
        for r in results
    )
    return any(w in blob for w in words)


def search_text(query):
    for backend in ("duckduckgo", "startpage", "brave", "wikipedia", "auto"):
        try:
            with DDGS(timeout=15) as ddgs:
                results = list(ddgs.text(
                    query=query,
                    region="ru-ru",
                    safesearch="moderate",
                    backend=backend,
                    max_results=5,
                ))
            if results and is_relevant(query, results):
                logging.info(f"Текстовый поиск: ответил {backend}")
                return results
        except Exception as e:
            logging.warning(f"Текстовый поиск ({backend}): {e}")
    return []


# ---------------------------------------------------------------------- ИИ
def strip_markup(text):
    text = text.replace("**", "").replace("*", "")
    text = text.replace("\\(", "").replace("\\)", "")
    return text.strip()


async def answer_with_ai(question, results):
    if results:
        sources = "\n\n".join(
            f"[{i + 1}] {r.get('title', '')}\n{r.get('body', '')}"
            for i, r in enumerate(results)
        )
        user_prompt = f"Вопрос: {question}\n\nИсточники:\n{sources}"
    else:
        user_prompt = f"Вопрос: {question}\n\nИсточники не найдены, ответь на основе своих знаний."

    resp = await ai.chat.completions.create(
        model=AI_MODEL,
        max_tokens=1000,
        messages=[
            {
                "role": "system",
                "content": (
                    "Ты помощник в Telegram-боте. Ответь на вопрос пользователя по-русски, "
                    "кратко и по делу (2-5 предложений). Опирайся на найденные источники, "
                    "а если источников нет или они не относятся к вопросу — ответь на основе своих знаний. "
                    "Не используй markdown, звёздочки и LaTeX. Формулы пиши обычным текстом, "
                    "например: D = b² - 4ac, x = (-b ± √D) / (2a)."
                ),
            },
            {"role": "user", "content": user_prompt},
        ],
    )
    return strip_markup(resp.choices[0].message.content)


# ---------------------------------------------------------------- хендлеры
@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    user_modes[message.from_user.id] = "auto"
    await message.answer(
        "Привет! Теперь я работаю в <b>🧠 Умном авто-режиме</b> и сам понимаю, что тебе нужно:\n\n"
        "🧮 <b>Математика:</b> «корень из 17» или «125 * 48» — посчитаю сам\n"
        "📸 <b>Картинки:</b> «рыжий кот» или «покажи закат»\n"
        "🔎 <b>Вопросы и текст:</b> «что такое квантовый компьютер?» или «сколько население Минска»\n"
        "🎞 <b>Гифки / 🎬 Видео / 📰 Новости:</b> просто добавь нужное слово или выбери режим кнопкой внизу.",
        reply_markup=main_keyboard,
        parse_mode="HTML",
    )


@dp.message(F.text.in_(MODE_BUTTONS.keys()))
async def switch_mode(message: types.Message):
    selected_mode = MODE_BUTTONS[message.text]
    user_modes[message.from_user.id] = selected_mode
    await message.answer(
        f"✅ Выбран режим: <b>{MODE_NAMES[selected_mode]}</b>",
        parse_mode="HTML",
    )


@dp.message()
async def handle_request(message: types.Message):
    if not message.text:
        return

    math_answer = try_solve_math(message.text)
    if math_answer:
        await message.answer(math_answer, parse_mode="HTML")
        return

    current_mode = user_modes.get(message.from_user.id, "auto")
    intent = detect_intent(message.text, current_mode)
    query = clean_query(message.text) if intent in ("photo", "gif", "video", "news") else message.text.strip()
    safe_query = html.escape(query)

    status_map = {
        "photo": f"📸 Ищу картинку: «{query}»...",
        "gif": f"🎞 Ищу гифку: «{query}»...",
        "video": f"🎬 Ищу видео: «{query}»...",
        "news": f"📰 Ищу новости: «{query}»...",
        "text": f"🔎 Ищу ответ: «{query}»...",
    }
    wait_msg = await message.answer(status_map[intent])

    try:
        if intent in ("photo", "gif"):
            is_gif = intent == "gif"
            urls = await asyncio.to_thread(search_ddgs_images, query, is_gif)
            if not urls:
                await wait_msg.edit_text(f"По запросу «{query}» ничего не нашлось 😔")
                return

            random.shuffle(urls)
            vision_errors = 0

            for url in urls[:25]:
                try:
                    if is_gif:
                        await message.answer_animation(animation=url, caption=f"🎞 «{query}»")
                    else:
                        image_bytes = await download_image(url)
                        try:
                            is_match, detected = await asyncio.to_thread(
                                verify_image_with_vision, image_bytes, query
                            )
                        except Exception as vision_error:
                            vision_errors += 1
                            logging.warning(f"Google Vision: {vision_error}")
                            continue

                        logging.info(
                            f"Vision для запроса '{query}': "
                            f"{'подходит' if is_match else 'не подходит'}; метки: {detected}"
                        )
                        if not is_match:
                            continue

                        photo = BufferedInputFile(image_bytes, filename="search_result.jpg")
                        await message.answer_photo(photo=photo, caption=f"📸 «{query}»")

                except Exception as e:
                    logging.info(f"Пропуск URL ({url}): {e}")
                    continue

                try:
                    await wait_msg.delete()
                except Exception:
                    pass
                return

            if not is_gif and vision_errors:
                await wait_msg.edit_text(
                    "Не удалось проверить изображения через Google Vision. "
                    "Проверь подключение API и Secret File в Render."
                )
            else:
                await wait_msg.edit_text(
                    f"Не нашёл изображение, которое точно подходит под «{query}». "
                    "Попробуй уточнить запрос."
                )

        elif intent == "video":
            videos = await asyncio.to_thread(search_videos, query)
            if not videos:
                await wait_msg.edit_text(f"Видео по запросу «{query}» не нашлось 😔")
                return

            lines = [f"🎬 <b>Видео по запросу «{safe_query}»:</b>\n"]
            for v in videos[:4]:
                title = html.escape(v.get("title", "Без названия"))
                link = html.escape(v.get("content", ""), quote=True)
                duration = v.get("duration", "")
                dur_str = f" ({html.escape(str(duration))})" if duration else ""
                lines.append(f"• <a href=\"{link}\">{title}</a>{dur_str}")

            await wait_msg.edit_text("\n".join(lines), parse_mode="HTML")

        elif intent == "news":
            news_list = await asyncio.to_thread(search_news, query)
            if not news_list:
                await wait_msg.edit_text(f"Новостей по теме «{query}» не нашлось 😔")
                return

            lines = [f"📰 <b>Новости по теме «{safe_query}»:</b>\n"]
            for item in news_list[:5]:
                title = html.escape(item.get("title", "Новость"))
                link = html.escape(item.get("url", ""), quote=True)
                source = html.escape(item.get("source", ""))
                src_str = f" <i>({source})</i>" if source else ""
                lines.append(f"• <a href=\"{link}\">{title}</a>{src_str}")

            await wait_msg.edit_text("\n".join(lines), parse_mode="HTML", disable_web_page_preview=True)

        elif intent == "text":
            results = await asyncio.to_thread(search_text, query)

            answer = None
            if ai:
                try:
                    answer = await answer_with_ai(query, results)
                except Exception as e:
                    logging.warning(f"Ошибка ИИ: {e}")

            if answer:
                text = html.escape(answer)
                if results:
                    links = []
                    for item in results[:3]:
                        title = html.escape(item.get("title", "Источник")[:80])
                        link = html.escape(item.get("href", ""), quote=True)
                        links.append(f"• <a href=\"{link}\">{title}</a>")
                    text += "\n\n<b>Источники:</b>\n" + "\n".join(links)
            elif results:
                text = "🔎 <b>Вот что удалось найти:</b>\n\n"
                for item in results[:3]:
                    title = html.escape(item.get("title", "Источник"))
                    body = html.escape(item.get("body", ""))
                    link = html.escape(item.get("href", ""), quote=True)
                    text += f"<b><a href=\"{link}\">{title}</a></b>\n{body}\n\n"
            else:
                await wait_msg.edit_text(f"По запросу «{query}» ничего не нашлось 😔")
                return

            await wait_msg.edit_text(text, parse_mode="HTML", disable_web_page_preview=True)

    except Exception as e:
        logging.error(f"Ошибка ({intent}): {e}")
        try:
            await wait_msg.edit_text("Произошла ошибка при поиске. Попробуй через пару секунд.")
        except Exception:
            pass


# ------------------------------------------------- мини-сервер для Render
async def health_handler(request):
    return web.Response(text="Bot is alive")


async def start_web_server():
    app = web.Application()
    app.router.add_get("/", health_handler)
    app.router.add_get("/health", health_handler)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", "8080"))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logging.info(f"HTTP-сервер запущен на порту {port}")


async def main():
    await start_web_server()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
