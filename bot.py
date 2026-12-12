import asyncio
import datetime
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
GROQ_API_KEY = os.getenv("GROQ_API_KEY") or ""
PIXABAY_API_KEY = os.getenv("PIXABAY_API_KEY") or ""
GIPHY_API_KEY = os.getenv("GIPHY_API_KEY") or ""
YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY") or ""

logging.basicConfig(level=logging.INFO)
bot = Bot(token=TELEGRAM_TOKEN)
dp = Dispatcher()

ai = AsyncOpenAI(
    api_key=GROQ_API_KEY,
    base_url="https://api.groq.com/openai/v1",
) if GROQ_API_KEY else None
AI_MODEL = "openai/gpt-oss-120b"

user_modes = {}
user_history = {}  # {user_id: [{"q": ..., "a": ...}, ...]}

CONTEXT_HINTS = (
    "его", "её", "ее", "их", "этого", "этой", "эти", "того", "той", "тех",
    "лучшего", "лучший", "лучшая", "лучшие", "самого", "самый", "самая",
    "первого", "первый", "последнего", "последний", "выше", "раньше", "прошлого",
    "сериал", "сериала", "фильм", "фильма", "писал", "питсал", "упоминал",
    "говорил", "назвал", "которого", "который", "которое",
)

PRONOUN_ONLY = {
    "его", "её", "ее", "их", "он", "она", "оно", "они",
    "это", "этот", "эта", "эти", "того", "той", "тех",
}

QUESTION_STARTERS = (
    "выбери", "назови", "посоветуй", "подскажи", "расскажи",
    "какой", "какая", "какое", "какие", "кто", "что", "почему", "зачем", "сколько", "когда",
)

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

BAD_IMAGE_DOMAINS = (
    "bing.com",
    "microsoft.com",
    "gstatic.com",
    "googleusercontent.com",
    "wikimedia.org",
    "wikipedia.org",
)

NOISE_URL_TOKENS = (
    "wave",
    "waves",
    "wallpaper",
    "background",
    "abstract",
    "placeholder",
    "icon",
    "logo",
    "avatar",
)

WEAK_KEY_WORDS = {
    "все", "сериал", "сериала", "фильм", "фильма", "игра", "игры",
    "series", "movie", "film", "show", "game", "the", "and", "tv",
}


# ------------------------------------------------------------ история диалога
def remember_turn(user_id, question, answer=""):
    items = user_history.setdefault(user_id, [])
    items.append({"q": (question or "")[:200], "a": (answer or "")[:800]})
    user_history[user_id] = items[-3:]


def _looks_contextual(query):
    words = set(re.findall(r"[а-яёa-z0-9]+", query.lower()))
    if words & set(CONTEXT_HINTS):
        return True
    return any(w.startswith(("котор", "писа", "питс", "упомин")) for w in words)


def _extract_title_from_history(history):
    """Запасной вариант без ИИ: достаёт название в кавычках или скобках из прошлого ответа."""
    for turn in reversed(history[-2:]):
        ans = turn.get("a") or ""
        m_ru = re.search(r"«([^»]{2,60})»", ans)
        m_en = re.search(r"\(([A-Za-z0-9][A-Za-z0-9\s:'\-]{2,60})\)", ans)
        if m_en and m_ru:
            return f"{m_en.group(1).strip()} | {m_ru.group(1).strip()}"
        if m_en:
            return m_en.group(1).strip()
        if m_ru:
            return m_ru.group(1).strip()
    return ""


async def resolve_contextual_query(user_id, raw_text, cleaned_query):
    """Если запрос ссылается на прошлый диалог, подставляет конкретное название из истории."""
    history = user_history.get(user_id)
    if not history:
        return cleaned_query

    if not (_looks_contextual(raw_text) or cleaned_query.lower() in PRONOUN_ONLY):
        return cleaned_query

    ctx_lines = []
    for turn in history[-2:]:
        if turn.get("q"):
            ctx_lines.append(f"Пользователь: {turn['q']}")
        if turn.get("a"):
            ctx_lines.append(f"Бот: {turn['a']}")
    context_text = "\n".join(ctx_lines)

    bad_words = PRONOUN_ONLY | {
        "этого сериала", "этого фильма", "лучшего сериала", "лучшего фильма", "сериал", "фильм"
    }

    if ai:
        try:
            resp = await ai.chat.completions.create(
                model=AI_MODEL,
                max_tokens=100,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "По контексту переписки определи конкретное название фильма, сериала, "
                            "человека или объекта, о котором идёт речь в запросе пользователя. "
                            "Верни ТОЛЬКО одно конкретное название (1-4 слова) без кавычек, точек и пояснений. "
                            "Никогда не возвращай местоимения ('его', 'это', 'он', 'сериал', 'фильм') "
                            "или одиночные буквы/инициалы. "
                            "Если вариантов несколько — выбери самый первый упомянутый."
                        ),
                    },
                    {
                        "role": "user",
                        "content": f"Контекст:\n{context_text}\n\nЗапрос пользователя: {raw_text}",
                    },
                ],
            )
            resolved = strip_markup(resp.choices[0].message.content or "").strip().strip('"«».,!?')
            has_real_word = bool(re.findall(r"[а-яёa-z0-9]{3,}", resolved.lower()))
            if (
                resolved
                and has_real_word
                and len(resolved) >= 2
                and resolved.lower() not in bad_words
                and len(resolved) <= 80
            ):
                logging.info(f"Контекст для user={user_id}: '{raw_text}' -> '{resolved}'")
                return resolved
        except Exception as e:
            logging.warning(f"Разрешение контекста: {e}")

    fallback_title = _extract_title_from_history(history)
    if fallback_title:
        logging.info(f"Контекст (fallback) для user={user_id}: '{raw_text}' -> '{fallback_title}'")
        return fallback_title

    return "" if cleaned_query.lower() in PRONOUN_ONLY else cleaned_query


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

    if current_mode == "photo":
        if "?" in text or (words and words[0] in QUESTION_STARTERS and not any(w in words for w in PHOTO_TRIGGERS)):
            return "text"
        return "photo"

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
    clean_text = re.sub(r"[^\w\s\?\-\.]", "", text.lower())
    words = clean_text.split()
    keywords = [w for w in words if w not in STOP_WORDS]
    return " ".join(keywords) if keywords else text


# ------------------------------------------------------------------- поиск
def _query_stems(query):
    words = re.findall(r"[а-яёa-z0-9]+", query.lower())
    long_words = [w for w in words if len(w) >= 4]
    words = long_words or [w for w in words if len(w) >= 3]
    return [w[:-2] if len(w) >= 6 else w for w in words]


async def search_pixabay(query, lang="ru"):
    if not PIXABAY_API_KEY or len(query.strip()) < 3:
        return []
    params = {
        "key": PIXABAY_API_KEY,
        "q": query[:100],
        "lang": lang,
        "image_type": "photo",
        "safesearch": "true",
        "per_page": 25,
    }
    try:
        timeout = aiohttp.ClientTimeout(total=8)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get("https://pixabay.com/api/", params=params) as response:
                if response.status != 200:
                    logging.warning(f"Pixabay: HTTP {response.status}")
                    return []
                data = await response.json()

        stems = _query_stems(query)
        urls = []
        for h in data.get("hits", []):
            tags = str(h.get("tags", "")).lower()
            if stems and not all(s in tags for s in stems):
                continue
            u = h.get("largeImageURL") or h.get("webformatURL")
            if u:
                urls.append(u)
        return urls
    except Exception as e:
        logging.warning(f"Pixabay: {e}")
        return []


async def download_bytes(url):
    timeout = aiohttp.ClientTimeout(total=6)
    async with aiohttp.ClientSession(
        timeout=timeout,
        headers={"User-Agent": "TelegramSearchBot/1.0 (personal hobby project)"},
    ) as session:
        async with session.get(url, allow_redirects=True) as response:
            if response.status != 200:
                raise RuntimeError(f"HTTP {response.status}")
            ctype = response.headers.get("Content-Type", "").lower()
            if ctype and not ctype.startswith("image/"):
                raise RuntimeError("Не изображение")
            data = await response.read()
            if not data or len(data) > 8 * 1024 * 1024:
                raise RuntimeError("Пустой или слишком большой файл")
            return data


def _to_int(val):
    try:
        return int(val)
    except (TypeError, ValueError):
        return 0


def _has_noise_in_url(url, query_lower):
    u = url.lower()
    for token in NOISE_URL_TOKENS:
        if token in u and token not in query_lower:
            return True
    return False


def _ddgs_collect(queries, is_gif=False):
    if isinstance(queries, str):
        queries = [queries]

    query_blob = " ".join(queries).lower()
    key_sets = []
    for q in queries:
        ks = set()
        for w in re.findall(r"[а-яёa-z0-9]{3,}", q.lower()):
            if w in WEAK_KEY_WORDS or w.isdigit():
                continue
            stem = w[:-1] if len(w) >= 7 else (w[:-2] if len(w) >= 6 else w)
            ks.add(stem)
        if ks:
            key_sets.append(ks)

    matched = {}

    for q in queries[:2]:
        region = "ru-ru" if re.search(r"[а-яё]", q.lower()) else "wt-wt"
        for backend in ("bing", "duckduckgo"):
            try:
                with DDGS(timeout=8) as ddgs:
                    results = list(ddgs.images(
                        query=q,
                        region=region,
                        safesearch="moderate",
                        type_image="gif" if is_gif else None,
                        backend=backend,
                        max_results=35,
                    ))
            except Exception as e:
                logging.warning(f"DDGS картинки ({backend}, '{q}'): {e}")
                continue

            for item in results:
                url = item.get("image", "")
                if not isinstance(url, str) or not url.startswith("https://"):
                    continue
                if any(bad in url.lower() for bad in BAD_IMAGE_DOMAINS):
                    continue
                if url.lower().endswith((".svg", ".ico")):
                    continue
                if _has_noise_in_url(url, query_blob):
                    continue
                w = _to_int(item.get("width"))
                h = _to_int(item.get("height"))
                if not is_gif and ((w and w < 200) or (h and h < 200)):
                    continue

                title = str(item.get("title", "")).lower()
                url_lower = url.lower()
                best_score = 0.0
                for ks in key_sets:
                    title_hits = sum(1 for k in ks if re.search(r"\b" + re.escape(k), title))
                    url_hits = sum(1 for k in ks if k in url_lower)
                    hits = max(title_hits, url_hits)
                    ratio = hits / len(ks)
                    if len(ks) >= 2 and hits < 2:
                        ratio *= 0.4
                    if hits >= 2:
                        ratio += 1.0
                    best_score = max(best_score, ratio)

                if best_score >= 0.35 and url not in matched:
                    matched[url] = best_score

            if len(matched) >= 8:
                break
        if len(matched) >= 8:
            break

    return sorted(matched, key=lambda u: -matched[u])


def search_ddgs_images(queries, is_gif=False):
    return _ddgs_collect(queries, is_gif)


async def normalize_image_query(query):
    if not ai:
        return query, ""
    try:
        resp = await ai.chat.completions.create(
            model=AI_MODEL,
            max_tokens=200,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Преобразуй запрос в короткий точный поисковый запрос для картинок. "
                        "Учитывай названия фильмов, сериалов, игр и мемов, исправляй опечатки и сленг. "
                        "Не добавляй лишние слова вроде 'сериал', 'фильм', 'TV series' — пиши само название. "
                        "Пример: 'сериал во все тяжкие' -> 'Во все тяжкие | Breaking Bad'. "
                        "Ответь в формате: русский запрос | english query. Только эта строка."
                    ),
                },
                {"role": "user", "content": query},
            ],
        )
        line = strip_markup(resp.choices[0].message.content or "")
        if "|" in line:
            ru, en = [p.strip().strip('"«»') for p in line.split("|", 1)]
            return (ru[:80] or query), en[:80]
        return (line[:80] or query), ""
    except Exception as e:
        logging.warning(f"Нормализация запроса: {e}")
        return query, ""


async def search_wikimedia(query):
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrnamespace": 6,
        "gsrsearch": f"{query} filetype:bitmap",
        "gsrlimit": 10,
        "prop": "imageinfo",
        "iiprop": "url|mime|size",
        "iiurlwidth": 1024,
    }
    headers = {"User-Agent": "TelegramSearchBot/1.0 (personal hobby project)"}
    try:
        timeout = aiohttp.ClientTimeout(total=8)
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            async with session.get("https://commons.wikimedia.org/w/api.php", params=params) as response:
                if response.status != 200:
                    logging.warning(f"Wikimedia: HTTP {response.status}")
                    return []
                data = await response.json()
        pages = sorted(data.get("query", {}).get("pages", {}).values(), key=lambda p: p.get("index", 0))
        urls = []
        for page in pages:
            info = (page.get("imageinfo") or [{}])[0]
            if info.get("mime") not in ("image/jpeg", "image/png"):
                continue
            if _to_int(info.get("width")) < 400 or _to_int(info.get("height")) < 300:
                continue
            url = info.get("thumburl") or info.get("url")
            if url:
                urls.append(url)
        return urls
    except Exception as e:
        logging.warning(f"Wikimedia: {e}")
        return []


async def try_send_photos(message, urls, caption, fallback_url=False):
    for url in urls[:6]:
        try:
            try:
                data = await download_bytes(url)
                photo = BufferedInputFile(data, filename="photo.jpg")
            except Exception:
                if not fallback_url:
                    raise
                photo = url
            await message.answer_photo(photo=photo, caption=caption)
            return True
        except Exception as e:
            logging.info(f"Фото, пропуск {url}: {e}")
    return False


async def to_english(query):
    if not ai:
        return query
    try:
        resp = await ai.chat.completions.create(
            model=AI_MODEL,
            max_tokens=200,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Переведи запрос для поиска гифок на английский, учитывай названия фильмов/сериалов/мемов, "
                        "исправь опечатки и сленг. Ответь только переводом, без кавычек."
                    ),
                },
                {"role": "user", "content": query},
            ],
        )
        fixed = strip_markup(resp.choices[0].message.content or "").strip().strip('"')
        return fixed[:50] if fixed else query
    except Exception as e:
        logging.warning(f"Перевод запроса: {e}")
        return query


async def search_giphy(query):
    if not GIPHY_API_KEY:
        return []
    q = await to_english(query)
    logging.info(f"GIPHY: '{query}' -> '{q}'")
    params = {"api_key": GIPHY_API_KEY, "q": q, "limit": 12, "rating": "pg-13"}
    try:
        timeout = aiohttp.ClientTimeout(total=8)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get("https://api.giphy.com/v1/gifs/search", params=params) as response:
                if response.status != 200:
                    logging.warning(f"GIPHY: HTTP {response.status}")
                    return []
                data = await response.json()
        urls = []
        for item in data.get("data", []):
            images = item.get("images", {})
            url = (
                images.get("downsized", {}).get("url")
                or images.get("original", {}).get("url")
            )
            if url:
                urls.append(url)
        return urls
    except Exception as e:
        logging.warning(f"GIPHY: {e}")
        return []


async def search_youtube(query):
    if not YOUTUBE_API_KEY:
        return []
    params = {
        "key": YOUTUBE_API_KEY,
        "part": "snippet",
        "type": "video",
        "maxResults": 5,
        "q": query[:100],
        "relevanceLanguage": "ru",
        "safeSearch": "moderate",
    }
    try:
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get("https://www.googleapis.com/youtube/v3/search", params=params) as response:
                if response.status != 200:
                    logging.warning(f"YouTube: HTTP {response.status} {await response.text()}")
                    return []
                data = await response.json()
        videos = []
        for item in data.get("items", []):
            video_id = item.get("id", {}).get("videoId")
            snippet = item.get("snippet", {})
            if video_id:
                videos.append({
                    "title": html.unescape(snippet.get("title", "Без названия")),
                    "channel": html.unescape(snippet.get("channelTitle", "")),
                    "url": f"https://www.youtube.com/watch?v={video_id}",
                })
        return videos
    except Exception as e:
        logging.warning(f"YouTube: {e}")
        return []


def search_videos(query):
    try:
        with DDGS(timeout=10) as ddgs:
            return list(ddgs.videos(query=query, region="ru-ru", safesearch="moderate", max_results=5))
    except Exception as e:
        logging.warning(f"Поиск видео: {e}")
        return []


def search_news(query):
    try:
        with DDGS(timeout=10) as ddgs:
            return list(ddgs.news(query=query, region="ru-ru", safesearch="moderate", max_results=5))
    except Exception as e:
        logging.warning(f"Поиск новостей: {e}")
        return []


IGNORE_RELEVANCE_WORDS = {
    "как", "что", "кто", "где", "когда", "почему", "зачем", "сколько",
    "для", "или", "это", "про", "над", "под", "без", "при", "через",
    "лет", "the", "and", "for", "with", "what", "how", "why", "when", "where",
}


def is_relevant(query, results):
    stems = []
    for w in re.findall(r"[а-яёa-z0-9]{4,}", query.lower()):
        if w not in IGNORE_RELEVANCE_WORDS:
            stems.append(w[:-3] if len(w) >= 8 else w[:-1] if len(w) >= 5 else w)
    if not stems:
        return True
    blob = " ".join(f"{r.get('title', '')} {r.get('body', '')}".lower() for r in results)
    return any(s in blob for s in stems)


def search_text(query):
    for backend in ("yahoo", "brave", "startpage", "wikipedia", "duckduckgo", "auto"):
        try:
            with DDGS(timeout=10) as ddgs:
                results = list(ddgs.text(
                    query=query,
                    region="ru-ru",
                    safesearch="moderate",
                    backend=backend,
                    max_results=4,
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
    else:
        sources = "Источники не найдены, ответь на основе своих знаний."
    resp = await ai.chat.completions.create(
        model=AI_MODEL,
        max_tokens=1000,
        messages=[
            {
                "role": "system",
                "content": (
                    f"Ты помощник в Telegram-боте. Сегодня {datetime.date.today().strftime('%d.%m.%Y')}. "
                    "Ответь на вопрос пользователя по-русски, кратко и по делу (2-5 предложений). "
                    "Опирайся на найденные источники, но если в них нет прямого ответа, "
                    "ответь на основе своих знаний и при необходимости посчитай сам "
                    "(например, возраст по дате рождения и сегодняшней дате). "
                    "Если вопрос про свежие события, а данных нет, честно скажи об этом. "
                    "Не используй markdown, звёздочки и LaTeX. Формулы пиши обычным текстом, "
                    "например: D = b² - 4ac, x = (-b ± √D) / (2a)."
                ),
            },
            {"role": "user", "content": f"Вопрос: {question}\n\nИсточники:\n{sources}"},
        ],
    )
    return strip_markup(resp.choices[0].message.content)


# ---------------------------------------------------------------- хендлеры
@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    user_modes[message.from_user.id] = "auto"
    user_history.pop(message.from_user.id, None)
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

    user_id = message.from_user.id
    math_answer = try_solve_math(message.text)
    if math_answer:
        remember_turn(user_id, message.text, math_answer)
        await message.answer(math_answer, parse_mode="HTML")
        return

    current_mode = user_modes.get(user_id, "auto")
    intent = detect_intent(message.text, current_mode)
    query = clean_query(message.text) if intent in ("photo", "gif", "video", "news") else message.text.strip()
    if intent in ("photo", "gif", "video"):
        query = await resolve_contextual_query(user_id, message.text.strip(), query)
        if not query:
            await message.answer("Уточни, о ком или о чём именно прислать фото/видео 🙂")
            return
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
        if intent == "photo":
            if "|" in query:
                ru_part, en_part = [p.strip() for p in query.split("|", 1)]
                ru_q, en_q = ru_part[:80], en_part[:80]
            else:
                ru_q, en_q = await normalize_image_query(query)
            logging.info(f"Фото: '{query}' -> ru='{ru_q}', en='{en_q}'")

            queries = [q for q in (en_q, ru_q) if q]
            ddg_matched = await asyncio.to_thread(_ddgs_collect, queries, False)

            if not ddg_matched and en_q:
                extra_queries = [f"{en_q} poster", f"{en_q} cast"]
                ddg_matched = await asyncio.to_thread(_ddgs_collect, extra_queries, False)

            done = await try_send_photos(message, ddg_matched, f"📸 «{query}»", fallback_url=True)

            if not done:
                wiki = await search_wikimedia(en_q or ru_q)
                if not wiki and en_q and ru_q:
                    wiki = await search_wikimedia(ru_q)
                done = await try_send_photos(message, wiki, f"📸 «{query}» · Wikimedia Commons")

            if not done:
                pix = await search_pixabay(en_q, "en") if en_q else []
                pix += [u for u in await search_pixabay(ru_q, "ru") if u not in pix]
                head = pix[:8]
                random.shuffle(head)
                done = await try_send_photos(message, head, f"📸 «{query}» · Pixabay")

            if done:
                remember_turn(user_id, message.text, f"Фото по запросу: {query}")
                try:
                    await wait_msg.delete()
                except Exception:
                    pass
            else:
                await wait_msg.edit_text(
                    f"Не нашёл подходящих картинок по запросу «{query}» 😔 Попробуй уточнить."
                )

        elif intent == "gif":
            gif_urls = await search_giphy(query)
            if not gif_urls:
                _, en_q = await normalize_image_query(query)
                gif_urls = await asyncio.to_thread(search_ddgs_images, [query, en_q], True)
            if not gif_urls:
                await wait_msg.edit_text(f"Гифок по запросу «{query}» не нашлось 😔")
                return

            head = gif_urls[:6]
            random.shuffle(head)
            for url in head[:4]:
                try:
                    await message.answer_animation(animation=url, caption=f"🎞 «{query}»")
                except Exception as e:
                    logging.info(f"GIF, пропуск {url}: {e}")
                    continue
                remember_turn(user_id, message.text, f"Гифка по запросу: {query}")
                try:
                    await wait_msg.delete()
                except Exception:
                    pass
                return

            await wait_msg.edit_text("Не удалось загрузить гифку в Telegram. Попробуй другой запрос!")

        elif intent == "video":
            yt = await search_youtube(query)
            if yt:
                lines = [f"🎬 <b>Видео по запросу «{safe_query}»:</b>\n"]
                for v in yt:
                    link = html.escape(v["url"], quote=True)
                    lines.append(
                        f"• <a href=\"{link}\">{html.escape(v['title'])}</a> "
                        f"<i>({html.escape(v['channel'])})</i>"
                    )
                remember_turn(user_id, message.text, f"Видео по запросу: {query}")
                await wait_msg.edit_text("\n".join(lines), parse_mode="HTML")
                return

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

            remember_turn(user_id, message.text, f"Видео по запросу: {query}")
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

            remember_turn(user_id, message.text, f"Новости по теме: {query}")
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
                remember_turn(user_id, message.text, answer)
                text = html.escape(answer)
                if results:
                    links = []
                    for item in results[:3]:
                        title = html.escape(item.get("title", "Источник")[:80])
                        link = html.escape(item.get("href", ""), quote=True)
                        links.append(f"• <a href=\"{link}\">{title}</a>")
                    text += "\n\n<b>Источники:</b>\n" + "\n".join(links)
            elif results:
                summary = "; ".join(item.get("title", "") for item in results[:3] if item.get("title"))
                remember_turn(user_id, message.text, summary)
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
