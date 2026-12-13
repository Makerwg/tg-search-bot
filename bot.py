import asyncio
import datetime
import html
import logging
import math
import os
import random
import re
from urllib.parse import urlparse

import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import CommandStart
from aiogram.types import BufferedInputFile, KeyboardButton, ReplyKeyboardMarkup
from ddgs import DDGS
from openai import AsyncOpenAI

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
PIXABAY_API_KEY = os.getenv("PIXABAY_API_KEY", "")
GIPHY_API_KEY = os.getenv("GIPHY_API_KEY", "")
YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY", "")
# Бесплатный ключ TMDB (фильмы, сериалы, актёры): themoviedb.org -> Settings -> API
TMDB_API_KEY = os.getenv("TMDB_API_KEY", "")

if not TELEGRAM_TOKEN:
    raise RuntimeError("Не задана переменная окружения TELEGRAM_TOKEN")

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
bot = Bot(token=TELEGRAM_TOKEN)
dp = Dispatcher()
ai = AsyncOpenAI(api_key=GROQ_API_KEY, base_url="https://api.groq.com/openai/v1") if GROQ_API_KEY else None
AI_MODEL = "openai/gpt-oss-120b"

user_modes = {}
user_history = {}
user_locks = {}

# Ответ на вопросы про имя бота
BOT_NAME_REPLY = (
    "Меня зовут <b>MYLB</b> — это расшифровывается как "
    "<b>Make Your Life Better</b> («Сделай свою жизнь лучше») 🙂"
)

MEDIA_ALIASES = {
    "во все тяжкие": ("Во все тяжкие", "Breaking Bad", [
        "Breaking Bad Walter White Bryan Cranston",
        "Breaking Bad AMC series poster",
        "Breaking Bad Walter White Jesse Pinkman",
    ]),
    "breaking bad": ("Во все тяжкие", "Breaking Bad", [
        "Breaking Bad Walter White Bryan Cranston",
        "Breaking Bad AMC series poster",
        "Breaking Bad Walter White Jesse Pinkman",
    ]),
    "лучше звоните солу": ("Лучше звоните Солу", "Better Call Saul", [
        "Better Call Saul television series",
        "Better Call Saul Jimmy McGill promotional poster",
    ]),
    "игра престолов": ("Игра престолов", "Game of Thrones", [
        "Game of Thrones television series",
        "Game of Thrones cast promotional poster",
    ]),
    "человек паук": ("Человек-паук", "Spider-Man", [
        "Spider-Man movie character",
        "Spider-Man official movie poster",
    ]),
    "человек паук совершенно новый день": ("Человек-паук: Совершенно новый день", "Spider-Man: Brand New Day", [
        "Spider-Man Brand New Day",
        "Spider-Man Brand New Day movie poster",
        "Spider-Man Brand New Day Tom Holland",
    ]),
    "spider man brand new day": ("Человек-паук: Совершенно новый день", "Spider-Man: Brand New Day", [
        "Spider-Man Brand New Day",
        "Spider-Man Brand New Day movie poster",
        "Spider-Man Brand New Day Tom Holland",
    ]),
}

CONTEXT_HINTS = {
    "его", "её", "ее", "их", "этого", "этой", "эти", "того", "той", "тех",
    "лучшего", "лучший", "лучшая", "лучшие", "самого", "самый", "самая",
    "первого", "первый", "последнего", "последний", "выше", "раньше",
    "прошлого", "сериал", "сериала", "фильм", "фильма", "писал", "питсал",
    "упоминал", "говорил", "назвал", "которого", "который", "которое",
}
PRONOUN_ONLY = {
    "его", "её", "ее", "их", "он", "она", "оно", "они",
    "это", "этот", "эта", "эти", "того", "той", "тех",
}
QUESTION_STARTERS = (
    "выбери", "назови", "посоветуй", "подскажи", "расскажи",
    "какой", "какая", "какое", "какие", "кто", "что", "почему", "зачем", "сколько", "когда",
)

MODE_BUTTONS = {
    "🧠 Авто": "auto", "📸 Фото": "photo", "🎞 Гифки": "gif",
    "🎬 Видео": "video", "📰 Новости": "news", "🔎 Текст": "text",
}
MODE_NAMES = {
    "auto": "🧠 Умный авто-режим", "photo": "📸 Только картинки",
    "gif": "🎞 Только гифки", "video": "🎬 Только видео",
    "news": "📰 Только новости", "text": "🔎 Только текстовый поиск",
}
main_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="🧠 Авто"), KeyboardButton(text="📸 Фото"), KeyboardButton(text="🎞 Гифки")],
        [KeyboardButton(text="🎬 Видео"), KeyboardButton(text="📰 Новости"), KeyboardButton(text="🔎 Текст")],
    ],
    resize_keyboard=True,
    input_field_placeholder="Спросите что угодно или выберите режим...",
)

PHOTO_TRIGGERS = {"фотку", "фото", "фотографию", "картинку", "картинка", "снимок", "изображение", "нарисуй", "покажи"}
GIF_TRIGGERS = {"гиф", "гифку", "гифка", "анимацию", "анимация", "gif"}
VIDEO_TRIGGERS = {"видео", "ролик", "клип", "ютуб", "youtube"}
NEWS_TRIGGERS = {"новости", "новость", "свежее", "происшествия"}
TEXT_TRIGGERS = (
    "что такое", "кто такой", "кто такая", "кто такие", "почему", "зачем",
    "сколько", "когда", "где находится", "как сделать", "как работает",
    "рецепт", "переведи", "значение слова", "определение", "загугли", "поищи", "инфу",
)
STOP_WORDS = {
    "пришли", "скинь", "покажи", "найди", "дай", "хочу", "отправь",
    "фотку", "фото", "фотографию", "картинку", "снимок", "изображение",
    "гиф", "гифку", "анимацию", "видео", "ролик", "новости", "инфу",
    "из", "с", "про", "на", "тему", "мне", "пожалуйста", "загугли", "поищи",
}
IGNORE_RELEVANCE_WORDS = {
    "как", "что", "кто", "где", "когда", "почему", "зачем", "сколько",
    "для", "или", "это", "про", "над", "под", "без", "при", "через",
    "лет", "the", "and", "for", "with", "what", "how", "why", "when", "where",
}
BAD_IMAGE_DOMAINS = ("bing.com", "microsoft.com", "gstatic.com", "googleusercontent.com", "wikimedia.org", "wikipedia.org")
NOISE_URL_TOKENS = ("wave", "waves", "wallpaper", "background", "abstract", "placeholder", "icon", "logo", "avatar", "collage", "menu", "restaurant", "cafe", "buffet")
WEAK_KEY_WORDS = {"все", "сериал", "сериала", "фильм", "фильма", "игра", "игры", "series", "movie", "film", "show", "game", "the", "and", "tv", "amc"}
WIKI_UA = "TelegramSearchBot/1.0 (https://tg-search-bot-a9kn.onrender.com; personal hobby project)"
SPAM_NOISE_WORDS = {"cricket", "odi", "squad", "england", "india", "match", "scorecard", "batting", "bowling"}
MEDIA_HINTS = {
    "фильм", "фильма", "фильму", "фильмом", "сериал", "сериала", "сериалу", "сериалом",
    "сезон", "серия", "кино", "персонаж", "герой", "актер", "актёр", "актриса",
    "паук", "человек паук", "человек-паук", "spider", "spiderman", "spider-man",
    "brand new day", "совершенно новый день",
    "marvel", "dc", "netflix", "hbo", "amc", "disney", "аниме", "мультфильм",
}
FRESH_HINTS = {
    "сегодня", "вчера", "сейчас", "актуальн", "свеж", "последн", "новост",
    "вышел", "вышла", "вышло", "вышли", "анонс", "релиз", "результат",
    "счет", "счёт", "матч", "курс", "цена", "цены", "погода", "тренд",
    "2025", "2026",
}


def strip_markup(text):
    return (text or "").replace("**", "").replace("*", "").replace("\\(", "").replace("\\)", "").strip()


# ------------------------------------------------------------ имя бота
def is_name_question(text):
    """Вопросы вроде «как тебя зовут», «что у тебя за имя», «как расшифровывается MYLB»."""
    t = " ".join(re.sub(r"[^\w\s]", " ", (text or "").lower().replace("ё", "е")).split())
    if not t or len(t) > 80:
        return False
    if "mylb" in t:
        return True
    patterns = (
        r"\bкак (тебя|вас) (зовут|звать|называют)\b",
        r"\b(твое|ваше) (имя|название)\b",
        r"\bкакое у тебя (имя|название)\b",
        r"\bчто у тебя за (имя|название)\b",
        r"\bу тебя (какое то |какое-то )?(имя|название)\b",
        r"\bкто ты\b",
        r"\bты кто\b",
    )
    if any(re.search(p, t) for p in patterns):
        return True
    asks_decode = any(w in t for w in ("расшифр", "значит", "означает"))
    mentions_bot = any(p in t for p in ("твое имя", "твое название", "твоего имени", "твоего названия", "имя бота", "название бота", "у тебя"))
    return asks_decode and mentions_bot


def remember_turn(user_id, question, answer=""):
    history = user_history.setdefault(user_id, [])
    history.append({"q": (question or "")[:200], "a": (answer or "")[:800]})
    user_history[user_id] = history[-3:]


def clean_query(text):
    cleaned = re.sub(r"[^\w\s?\-.]", " ", text.lower())
    words = [w for w in cleaned.split() if w not in STOP_WORDS]
    return " ".join(words) if words else text.strip()


def fmt_number(value):
    return f"{value:.6f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value)


def try_solve_math(text):
    t = text.lower().strip().replace(",", ".")
    t = re.sub(r"^(сколько будет|посчитай|вычисли|реши|найди|чему равен|чему равно)\s+", "", t).rstrip("?=")
    match = re.search(r"(?:квадратный\s+)?корень\s+(?:из\s+)?(\d+(?:\.\d+)?)", t)
    if match:
        return f"🧮 <b>√{match.group(1)} = {fmt_number(math.sqrt(float(match.group(1))))}</b>"
    match = re.search(r"(\d+(?:\.\d+)?)\s*(?:в\s+степени|\^|\*\*)\s*(-?\d+(?:\.\d+)?)", t)
    if match:
        base, exp = float(match.group(1)), float(match.group(2))
        if abs(exp) > 1000:
            return "Слишком большая степень 🙈"
        try:
            return f"🧮 <b>{match.group(1)}^{match.group(2)} = {fmt_number(base ** exp)}</b>"
        except (OverflowError, ZeroDivisionError):
            return "Не получилось посчитать такую степень 🙈"
    expr = t.replace(":", "/").replace("х", "*").replace("x", "*")
    if len(expr) <= 60 and "**" not in expr and re.fullmatch(r"[\d\s+\-*/().]+", expr) and any(op in expr for op in "+-*/"):
        try:
            result = eval(expr, {"__builtins__": None}, {})
            if isinstance(result, (int, float)) and math.isfinite(result):
                return f"🧮 <b>{html.escape(text.rstrip('?='))} = {fmt_number(result)}</b>"
        except Exception:
            pass
    return None


def _looks_contextual(query):
    words = set(re.findall(r"[а-яёa-z0-9]+", query.lower()))
    return bool(words & CONTEXT_HINTS) or any(w.startswith(("котор", "писа", "питс", "упомин")) for w in words)


def _extract_title_from_history(history):
    for turn in reversed(history[-2:]):
        answer = turn.get("a") or ""
        ru = re.search(r"«([^»]{2,60})»", answer)
        en = re.search(r"\(([A-Za-z0-9][A-Za-z0-9\s:'\-]{2,60})\)", answer)
        if ru and en:
            return f"{ru.group(1)} | {en.group(1)}"
        if ru:
            return ru.group(1)
        if en:
            return en.group(1)
    return ""


async def resolve_contextual_query(user_id, raw_text, cleaned_query):
    history = user_history.get(user_id)
    if not history or not (_looks_contextual(raw_text) or cleaned_query.lower() in PRONOUN_ONLY):
        return cleaned_query
    context = "\n".join(
        f"Пользователь: {turn['q']}\nБот: {turn['a']}" for turn in history[-2:]
    )
    if ai:
        try:
            response = await ai.chat.completions.create(
                model=AI_MODEL, max_tokens=100,
                messages=[
                    {"role": "system", "content": "По контексту определи название объекта, фильма, сериала или человека. Верни только конкретное название без местоимений и пояснений. Если не уверен, верни пустую строку."},
                    {"role": "user", "content": f"Контекст:\n{context}\nЗапрос: {raw_text}"},
                ],
            )
            result = strip_markup(response.choices[0].message.content).strip(" \"«».,!?")
            has_word = bool(re.findall(r"[а-яёa-z0-9]{2,}", result.lower()))
            if result and has_word and len(result) <= 80 and result.lower() not in PRONOUN_ONLY:
                return result
        except Exception as exc:
            logging.warning("Контекстный запрос: %s", exc)
    return _extract_title_from_history(history) or ("" if cleaned_query.lower() in PRONOUN_ONLY else cleaned_query)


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
    if "?" in text or any(p in lower for p in TEXT_TRIGGERS) or len(words) >= 4:
        return "text"
    return "photo"


def _alias_for(query):
    candidates = [query]
    if "|" in query:
        candidates.extend(part.strip() for part in query.split("|", 1))
    for cand in candidates:
        normalized = " ".join(re.sub(r"[^\w\s]", " ", cand.lower().replace("ё", "е")).split())
        if normalized in MEDIA_ALIASES:
            return MEDIA_ALIASES[normalized]
    return None


async def normalize_image_query(query):
    alias = _alias_for(query)
    if alias:
        return alias[0], alias[1]
    if not ai:
        return query, query
    try:
        response = await ai.chat.completions.create(
            model=AI_MODEL, max_tokens=120,
            messages=[
                {"role": "system", "content": "Подготовь точный запрос для поиска изображений. Названия фильмов, сериалов, игр и персонажей переводи по официальному названию. Ответ строго: русский вариант | English variant."},
                {"role": "user", "content": query},
            ],
        )
        line = strip_markup(response.choices[0].message.content)
        if "|" in line:
            ru, en = [part.strip().strip('"«»') for part in line.split("|", 1)]
            return ru[:80] or query, en[:80] or query
        en_clean = line[:80].strip('"«»')
        return query, en_clean if en_clean else query
    except Exception as exc:
        logging.warning("Нормализация изображения: %s", exc)
        return query, query


def _meaningful_tokens(text):
    tokens = re.findall(r"[а-яёa-z0-9]{3,}", (text or "").lower())
    return [t for t in tokens if t not in WEAK_KEY_WORDS and t not in IGNORE_RELEVANCE_WORDS and not t.isdigit()]


def _haystack(item):
    title = str(item.get("title") or "")
    source = str(item.get("source") or "")
    url = str(item.get("image") or "")
    return f"{title} {source} {urlparse(url).path}".lower()


def _has_spam(item):
    return bool(set(re.findall(r"[а-яёa-z0-9]+", _haystack(item))) & SPAM_NOISE_WORDS)


def _image_relevance(query, item):
    if _has_spam(item):
        return 0.0
    haystack = _haystack(item)
    tokens = _meaningful_tokens(query)
    if not tokens:
        return 0.0
    hits = 0
    for token in tokens:
        variants = {token}
        if len(token) >= 6:
            variants.update({token[:-1], token[:-2]})
        if any(v and v in haystack for v in variants):
            hits += 1
    if hits == 0:
        return 0.0
    ratio = hits / len(tokens)
    if len(tokens) >= 2 and hits < 2:
        return 0.15
    if hits >= 2:
        ratio += 0.6
    return ratio


def _has_noise_in_url(url, query):
    return any(token in url.lower() and token not in query.lower() for token in NOISE_URL_TOKENS)


def _to_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _ddgs_collect(queries, is_gif=False, lenient=False):
    if isinstance(queries, str):
        queries = [queries]
    strict, loose = {}, {}
    for query in [q.strip() for q in queries if q and q.strip()][:4]:
        region = "ru-ru" if re.search(r"[а-яё]", query.lower()) else "wt-wt"
        results = []
        for backend in ("bing", "duckduckgo"):
            try:
                with DDGS(timeout=8) as ddgs:
                    results = list(ddgs.images(
                        query=query,
                        region=region,
                        safesearch="moderate",
                        type_image="gif" if is_gif else None,
                        backend=backend,
                        max_results=25,
                    ))
            except Exception as exc:
                logging.warning("DDGS images %s / %s: %s", backend, query, exc)
                results = []
                continue
            if results:
                break

        rejected = {}

        def reject(reason):
            rejected[reason] = rejected.get(reason, 0) + 1

        accepted = 0
        for item in results:
            url = item.get("image", "")
            if not isinstance(url, str) or not url.startswith("https://"):
                reject("не https")
                continue
            if any(domain in url.lower() for domain in BAD_IMAGE_DOMAINS) or url.lower().endswith((".svg", ".ico")):
                reject("домен/формат")
                continue
            if _has_noise_in_url(url, query):
                reject("шум в ссылке")
                continue
            width, height = _to_int(item.get("width")), _to_int(item.get("height"))
            if not is_gif and ((width and width < 220) or (height and height < 180)):
                reject("мал размер")
                continue
            if _has_spam(item):
                reject("спам")
                continue
            score = _image_relevance(query, item)
            if url not in loose or score > loose[url][0]:
                loose[url] = (score, url)
            if score >= 0.35:
                accepted += 1
                if url not in strict or score > strict[url][0]:
                    strict[url] = (score, url)
            else:
                reject("нет совпадения с заголовком")
        logging.info("DDGS '%s': получено %s, принято %s, отброшено %s", query, len(results), accepted, rejected)
        if len(strict) >= 8:
            break

    chosen = strict or (loose if lenient else {})
    if chosen is loose and loose:
        logging.info("Мягкий режим: берём %s картинок без точного совпадения заголовков", len(loose))
    return [row[1] for row in sorted(chosen.values(), key=lambda row: row[0], reverse=True)]


def _looks_like_media(raw_query, en_query, ru_query, alias):
    if alias:
        return True
    combined = f"{raw_query} {en_query} {ru_query}".lower().replace("ё", "е")
    words = set(re.findall(r"[а-яa-z0-9\-]+", combined))
    return bool(words & MEDIA_HINTS) or any(h in combined for h in MEDIA_HINTS)


async def search_pixabay(query, lang="en"):
    if not PIXABAY_API_KEY or len(query.strip()) < 3:
        return []
    params = {"key": PIXABAY_API_KEY, "q": query[:100], "lang": lang, "image_type": "photo", "safesearch": "true", "per_page": 25}
    try:
        timeout = aiohttp.ClientTimeout(total=8)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get("https://pixabay.com/api/", params=params) as response:
                if response.status != 200:
                    logging.warning("Pixabay HTTP %s", response.status)
                    return []
                data = await response.json()
        tokens = _meaningful_tokens(query)
        urls = []
        for hit in data.get("hits", []):
            tags = str(hit.get("tags", "")).lower()
            matches = sum(1 for token in tokens if token in tags)
            if tokens and matches < min(2, len(tokens)):
                continue
            url = hit.get("largeImageURL") or hit.get("webformatURL")
            if url:
                urls.append(url)
        return urls
    except Exception as exc:
        logging.warning("Pixabay: %s", exc)
        return []


async def search_wikipedia_images(query, lang="en"):
    """Главные картинки статей Википедии по запросу (постеры, портреты, фото объектов). Без ключа."""
    if not query or len(query.strip()) < 2:
        return []
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": query[:100], "gsrlimit": 5,
        "prop": "pageimages", "piprop": "thumbnail", "pithumbsize": 960, "pilimit": 5,
    }
    try:
        timeout = aiohttp.ClientTimeout(total=8)
        headers = {"User-Agent": WIKI_UA}
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            async with session.get(f"https://{lang}.wikipedia.org/w/api.php", params=params) as response:
                if response.status != 200:
                    body = (await response.text())[:150].replace("\n", " ")
                    logging.warning("Wikipedia HTTP %s: %s", response.status, body)
                    return []
                data = await response.json()
        pages = sorted(data.get("query", {}).get("pages", {}).values(), key=lambda p: p.get("index", 0))
        urls = []
        for page in pages:
            url = (page.get("thumbnail") or {}).get("source")
            if url and url not in urls:
                urls.append(url)
        logging.info("Wikipedia (%s) '%s': картинок %s", lang, query, len(urls))
        return urls
    except Exception as exc:
        logging.warning("Wikipedia images: %s", exc)
        return []


async def search_wikimedia(query):
    if not query:
        return []
    clean_q = re.sub(r"\b(television|series|show|tv|movie|film|poster|cast|amc)\b", "", query, flags=re.I).strip() or query
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrnamespace": 6, "gsrsearch": clean_q, "gsrlimit": 15,
        "prop": "imageinfo", "iiprop": "url|mime|size", "iiurlwidth": 960,
    }
    try:
        timeout = aiohttp.ClientTimeout(total=8)
        headers = {"User-Agent": WIKI_UA}
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            async with session.get("https://commons.wikimedia.org/w/api.php", params=params) as response:
                if response.status != 200:
                    body = (await response.text())[:150].replace("\n", " ")
                    logging.warning("Wikimedia Commons HTTP %s: %s", response.status, body)
                    return []
                data = await response.json()
        tokens = _meaningful_tokens(clean_q)
        candidates = []
        for page in data.get("query", {}).get("pages", {}).values():
            title = str(page.get("title", "")).lower()
            matches = sum(1 for token in tokens if token in title)
            if tokens and matches < 1:
                continue
            info = (page.get("imageinfo") or [{}])[0]
            if info.get("mime") not in ("image/jpeg", "image/png"):
                continue
            if _to_int(info.get("width")) < 350 or _to_int(info.get("height")) < 220:
                continue
            url = info.get("thumburl") or info.get("url")
            if url:
                candidates.append((matches, url))
        candidates.sort(reverse=True)
        return [url for _, url in candidates]
    except Exception as exc:
        logging.warning("Wikimedia: %s", exc)
        return []


def _tmdb_name_matches(tokens, name):
    """Все слова запроса есть в названии, и в названии не больше одного лишнего слова."""
    name_tokens = re.findall(r"[а-яёa-z0-9]+", name.lower())
    if not name_tokens or len(name_tokens) > len(tokens) + 1:
        return False
    return all(any(nt.startswith(t if len(t) < 6 else t[:-2]) for nt in name_tokens) for t in tokens)


async def search_tmdb_images(queries):
    """Постеры и кадры фильмов/сериалов и фото актёров из TMDB (бесплатно, без дневных лимитов)."""
    if not TMDB_API_KEY:
        return []
    headers, base_params = {}, {}
    if TMDB_API_KEY.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {TMDB_API_KEY}"
    else:
        base_params["api_key"] = TMDB_API_KEY
    stop = {"the", "of", "and"}
    try:
        timeout = aiohttp.ClientTimeout(total=8)
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            for query in dict.fromkeys(q.strip() for q in queries if q and q.strip()):
                params = dict(base_params, query=query[:100], language="ru-RU", include_adult="false")
                async with session.get("https://api.themoviedb.org/3/search/multi", params=params) as response:
                    if response.status != 200:
                        logging.warning("TMDB search HTTP %s", response.status)
                        continue
                    data = await response.json()
                tokens = [t for t in re.findall(r"[а-яёa-z0-9]{2,}", query.lower()) if t not in stop]
                for item in data.get("results", [])[:6]:
                    media = item.get("media_type")
                    if media not in ("movie", "tv", "person") or not item.get("id"):
                        continue
                    name_fields = [str(item.get(k) or "") for k in ("title", "original_title", "name", "original_name")]
                    names = " / ".join(n for n in name_fields if n).lower()
                    if not tokens or not any(_tmdb_name_matches(tokens, n) for n in name_fields if n):
                        continue
                    img_params = dict(base_params, include_image_language="ru,en,null")
                    async with session.get(f"https://api.themoviedb.org/3/{media}/{item['id']}/images", params=img_params) as response:
                        images = await response.json() if response.status == 200 else {}
                    urls = []
                    if media == "person":
                        for p in sorted(images.get("profiles", []), key=lambda x: x.get("vote_average", 0), reverse=True)[:8]:
                            urls.append("https://image.tmdb.org/t/p/h632" + p["file_path"])
                        if not urls and item.get("profile_path"):
                            urls.append("https://image.tmdb.org/t/p/h632" + item["profile_path"])
                    else:
                        for b in sorted(images.get("backdrops", []), key=lambda x: x.get("vote_average", 0), reverse=True)[:6]:
                            urls.append("https://image.tmdb.org/t/p/w1280" + b["file_path"])
                        for p in sorted(images.get("posters", []), key=lambda x: x.get("vote_average", 0), reverse=True)[:3]:
                            urls.append("https://image.tmdb.org/t/p/w780" + p["file_path"])
                        if not urls:
                            for key, size in (("backdrop_path", "w1280"), ("poster_path", "w780")):
                                if item.get(key):
                                    urls.append(f"https://image.tmdb.org/t/p/{size}" + item[key])
                    if urls:
                        logging.info("TMDB '%s' -> %s (%s), картинок %s", query, names[:50], media, len(urls))
                        return urls
        return []
    except Exception as exc:
        logging.warning("TMDB: %s", exc)
        return []


async def send_from_tmdb(message, en_query, ru_query, caption):
    urls = await search_tmdb_images([en_query, ru_query])
    head = urls[:6]
    random.shuffle(head)
    return await try_send_photos(message, head + urls[6:], caption, fallback_url=True)


async def download_bytes(url):
    timeout = aiohttp.ClientTimeout(total=10)
    agent = WIKI_UA if "wikimedia.org" in url else "Mozilla/5.0 TelegramSearchBot/1.0"
    async with aiohttp.ClientSession(timeout=timeout, headers={"User-Agent": agent}) as session:
        async with session.get(url, allow_redirects=True) as response:
            if response.status != 200:
                raise RuntimeError(f"HTTP {response.status}")
            ctype = response.headers.get("Content-Type", "").lower()
            if ctype and not ctype.startswith("image/"):
                raise RuntimeError("Ссылка не является изображением")
            data = await response.read()
            if not data or len(data) > 8 * 1024 * 1024:
                raise RuntimeError("Пустой или слишком большой файл")
            return data


async def try_send_photos(message, urls, caption, fallback_url=False):
    for url in urls[:8]:
        try:
            try:
                data = await download_bytes(url)
                photo = BufferedInputFile(data, filename="search-result.jpg")
            except Exception as dl_exc:
                if not fallback_url:
                    raise
                logging.info("Скачивание не удалось (%s), пробуем прямой URL %s", dl_exc, url)
                photo = url
            await message.answer_photo(photo=photo, caption=caption)
            return True
        except Exception as exc:
            logging.warning("Не удалось отправить фото %s: %s", url, exc)
    return False


async def send_from_wikipedia(message, en_query, ru_query, caption):
    """Пробует главные картинки статей Википедии: сначала по английскому запросу, потом по русскому."""
    tried = set()
    for lang, query in (("en", en_query), ("ru", ru_query)):
        if not query or (lang, query) in tried:
            continue
        tried.add((lang, query))
        urls = await search_wikipedia_images(query, lang)
        if await try_send_photos(message, urls, caption, fallback_url=True):
            return True
    return False


async def to_english(query):
    alias = _alias_for(query)
    if alias:
        return alias[1]
    if not ai:
        return query
    try:
        response = await ai.chat.completions.create(
            model=AI_MODEL, max_tokens=100,
            messages=[
                {"role": "system", "content": "Переведи запрос для поиска GIF на английский. Названия фильмов и сериалов сохраняй точными. Верни только перевод."},
                {"role": "user", "content": query},
            ],
        )
        return strip_markup(response.choices[0].message.content).strip('"')[:80] or query
    except Exception as exc:
        logging.warning("Перевод GIF: %s", exc)
        return query


async def search_giphy(query):
    if not GIPHY_API_KEY:
        return []
    english = await to_english(query)
    params = {"api_key": GIPHY_API_KEY, "q": english, "limit": 12, "rating": "pg-13"}
    try:
        timeout = aiohttp.ClientTimeout(total=8)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get("https://api.giphy.com/v1/gifs/search", params=params) as response:
                if response.status != 200:
                    logging.warning("GIPHY HTTP %s", response.status)
                    return []
                data = await response.json()
        urls = []
        for item in data.get("data", []):
            images = item.get("images", {})
            url = images.get("downsized", {}).get("url") or images.get("original", {}).get("url")
            if url:
                urls.append(url)
        return urls
    except Exception as exc:
        logging.warning("GIPHY: %s", exc)
        return []


async def search_youtube(query):
    if not YOUTUBE_API_KEY:
        return []
    params = {"key": YOUTUBE_API_KEY, "part": "snippet", "type": "video", "maxResults": 5, "q": query[:100], "relevanceLanguage": "ru", "safeSearch": "moderate"}
    try:
        timeout = aiohttp.ClientTimeout(total=8)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get("https://www.googleapis.com/youtube/v3/search", params=params) as response:
                if response.status != 200:
                    logging.warning("YouTube HTTP %s: %s", response.status, await response.text())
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
    except Exception as exc:
        logging.warning("YouTube: %s", exc)
        return []


def search_videos(query):
    try:
        with DDGS(timeout=8) as ddgs:
            return list(ddgs.videos(query=query, region="ru-ru", safesearch="moderate", max_results=5))
    except Exception as exc:
        logging.warning("Поиск видео: %s", exc)
        return []


def search_news(query):
    try:
        with DDGS(timeout=8) as ddgs:
            return list(ddgs.news(query=query, region="ru-ru", safesearch="moderate", max_results=5))
    except Exception as exc:
        logging.warning("Новости: %s", exc)
        return []


def is_relevant(query, results):
    tokens = _meaningful_tokens(query)
    if not tokens:
        return True
    blob = " ".join(f"{r.get('title', '')} {r.get('body', '')}".lower() for r in results)
    return sum(1 for token in tokens if token in blob) >= min(2, len(tokens))


def _needs_fresh_web(question):
    lower = (question or "").lower().replace("ё", "е")
    return any(h in lower for h in FRESH_HINTS)


def search_text(query, include_news=False):
    merged, seen_urls = [], set()
    for backend in ("brave", "startpage", "wikipedia", "auto"):
        try:
            with DDGS(timeout=7) as ddgs:
                results = list(ddgs.text(query=query, region="ru-ru", safesearch="moderate", backend=backend, max_results=5))
            if results and is_relevant(query, results):
                logging.info("Текстовый поиск: %s", backend)
                for r in results:
                    href = r.get("href") or ""
                    if href not in seen_urls:
                        seen_urls.add(href)
                        merged.append(r)
                break
        except Exception as exc:
            logging.warning("Текстовый поиск (%s): %s", backend, exc)

    if include_news or not merged:
        news_items = search_news(query)
        for n in news_items:
            href = n.get("url") or ""
            if href and href in seen_urls:
                continue
            if href:
                seen_urls.add(href)
            date_prefix = f"[{n.get('date')}] " if n.get("date") else ""
            src_suffix = f" ({n.get('source')})" if n.get("source") else ""
            merged.insert(0, {
                "title": f"{date_prefix}{n.get('title', 'Новость')}{src_suffix}",
                "body": n.get("body", ""),
                "href": href,
            })
    return merged[:6]


async def answer_with_ai(question, results):
    sources = "\n\n".join(f"[{i+1}] {r.get('title', '')}\n{r.get('body', '')}" for i, r in enumerate(results)) if results else "Источники не найдены."
    today_str = datetime.date.today().strftime("%d.%m.%Y")
    cur_year = datetime.date.today().year
    response = await ai.chat.completions.create(
        model=AI_MODEL, max_tokens=1000,
        messages=[
            {
                "role": "system",
                "content": (
                    f"Ты помощник в Telegram. Сегодня {today_str} (текущий год — {cur_year}). "
                    f"Опирайся в первую очередь на переданные источники и учитывай актуальную дату {today_str}: "
                    f"не утверждай, что события {cur_year} года ещё не произошли, если они уже отражены в источниках, "
                    f"и не приписывай давним событиям статус «сегодняшних». "
                    f"Отвечай по-русски, кратко и по делу (2-5 предложений). Не выдумывай факты и ссылки. "
                    f"Если вопрос про свежие события, а источников нет, честно предупреди. Не используй Markdown и LaTeX."
                ),
            },
            {"role": "user", "content": f"Вопрос: {question}\n\nИсточники:\n{sources}"},
        ],
    )
    return strip_markup(response.choices[0].message.content)


@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    user_modes[message.from_user.id] = "auto"
    user_history.pop(message.from_user.id, None)
    await message.answer(
        "Привет! Я работаю в <b>🧠 Умном авто-режиме</b>:\n\n"
        "🧮 <b>Математика:</b> «корень из 17» или «125 * 48»\n"
        "📸 <b>Картинки:</b> «рыжий кот» или «покажи Во все тяжкие»\n"
        "🔎 <b>Вопросы:</b> «что такое квантовый компьютер?»\n"
        "🎞 <b>Гифки</b>, 🎬 <b>видео</b>, 📰 <b>новости</b> — добавь нужное слово или выбери режим.",
        reply_markup=main_keyboard, parse_mode="HTML",
    )


@dp.message(F.text.in_(MODE_BUTTONS.keys()))
async def switch_mode(message: types.Message):
    selected = MODE_BUTTONS[message.text]
    user_modes[message.from_user.id] = selected
    await message.answer(f"✅ Выбран режим: <b>{MODE_NAMES[selected]}</b>", parse_mode="HTML")


@dp.message()
async def handle_request(message: types.Message):
    if not message.text:
        return
    user_id = message.from_user.id
    lock = user_locks.setdefault(user_id, asyncio.Lock())
    async with lock:
        if is_name_question(message.text):
            remember_turn(user_id, message.text, BOT_NAME_REPLY)
            await message.answer(BOT_NAME_REPLY, parse_mode="HTML")
            return

        math_answer = try_solve_math(message.text)
        if math_answer:
            remember_turn(user_id, message.text, math_answer)
            await message.answer(math_answer, parse_mode="HTML")
            return

        intent = detect_intent(message.text, user_modes.get(user_id, "auto"))
        query = clean_query(message.text) if intent in ("photo", "gif", "video", "news") else message.text.strip()
        if intent in ("photo", "gif", "video"):
            query = await resolve_contextual_query(user_id, message.text.strip(), query)
            if not query:
                await message.answer("Уточни, о ком или о чём именно прислать фото/видео 🙂")
                return

        safe_query = html.escape(query)
        statuses = {
            "photo": f"📸 Ищу картинку: «{safe_query}»...",
            "gif": f"🎞 Ищу гифку: «{safe_query}»...",
            "video": f"🎬 Ищу видео: «{safe_query}»...",
            "news": f"📰 Ищу новости: «{safe_query}»...",
            "text": f"🔎 Ищу ответ: «{safe_query}»...",
        }
        wait = await message.answer(statuses[intent])
        try:
            if intent == "photo":
                alias = _alias_for(query)
                if alias:
                    ru_query, en_query, queries = alias
                    logging.info("Алиас %s -> %s", query, en_query)
                elif "|" in query:
                    ru_part, en_part = [p.strip() for p in query.split("|", 1)]
                    ru_query, en_query = ru_part[:80], en_part[:80]
                    queries = [en_query, ru_query]
                else:
                    ru_query, en_query = await normalize_image_query(query)
                    queries = [q for q in (en_query, ru_query, query) if q]

                is_media = _looks_like_media(query, en_query, ru_query, alias)
                sent = False

                if is_media and TMDB_API_KEY:
                    sent = await send_from_tmdb(message, en_query, ru_query, f"📸 «{safe_query}» · TMDB")

                if not sent:
                    # Для медиа-запросов ставим английский вариант первым и не шлём мягкий шум по русскому запросу
                    ddgs_queries = [en_query] if (is_media and en_query and re.search(r"[a-z]", en_query.lower())) else queries
                    if is_media and query.lower() not in [q.lower() for q in ddgs_queries] and re.search(r"[a-z]", query.lower()):
                        ddgs_queries.append(query)
                    urls = await asyncio.to_thread(_ddgs_collect, ddgs_queries, False, False)
                    sent = await try_send_photos(message, urls, f"📸 «{safe_query}»", fallback_url=True)

                if not sent and is_media:
                    sent = await send_from_wikipedia(message, en_query, ru_query, f"📸 «{safe_query}» · Wikipedia")

                if not sent:
                    for wiki_query in (en_query, ru_query):
                        if not wiki_query:
                            continue
                        wiki_urls = await search_wikimedia(wiki_query)
                        sent = await try_send_photos(message, wiki_urls, f"📸 «{safe_query}» · Wikimedia Commons")
                        if sent:
                            break

                if not sent and not is_media:
                    pix_urls = await search_pixabay(en_query, "en")
                    if not pix_urls and ru_query:
                        pix_urls = await search_pixabay(ru_query, "ru")
                    sent = await try_send_photos(message, pix_urls, f"📸 «{safe_query}» · Pixabay")

                if not sent and not is_media:
                    sent = await send_from_wikipedia(message, en_query, ru_query, f"📸 «{safe_query}» · Wikipedia")

                if sent:
                    remember_turn(user_id, message.text, f"Фото по запросу: «{query}» ({en_query})")
                    try:
                        await wait.delete()
                    except Exception:
                        pass
                else:
                    await wait.edit_text(f"Не нашёл достаточно подходящих картинок по запросу «{safe_query}» 😔 Попробуй уточнить запрос.")

            elif intent == "gif":
                urls = await search_giphy(query)
                if not urls:
                    _, en_query = await normalize_image_query(query)
                    urls = await asyncio.to_thread(_ddgs_collect, [en_query, query], True, False)
                random.shuffle(urls)
                sent = False
                for url in urls[:6]:
                    try:
                        await message.answer_animation(animation=url, caption=f"🎞 «{safe_query}»")
                        sent = True
                        break
                    except Exception as exc:
                        logging.info("GIF пропущен: %s", exc)
                if sent:
                    remember_turn(user_id, message.text, f"Гифка по запросу: {query}")
                    await wait.delete()
                else:
                    await wait.edit_text(f"Гифок по запросу «{safe_query}» не нашлось 😔")

            elif intent == "video":
                videos = await search_youtube(query)
                lines = [f"🎬 <b>Видео по запросу «{safe_query}»:</b>\n"]
                if videos:
                    for video in videos[:5]:
                        link = html.escape(video["url"], quote=True)
                        lines.append(f"• <a href=\"{link}\">{html.escape(video['title'])}</a> <i>({html.escape(video['channel'])})</i>")
                else:
                    videos = await asyncio.to_thread(search_videos, query)
                    for video in videos[:4]:
                        title = html.escape(video.get("title", "Без названия"))
                        link = html.escape(video.get("content", ""), quote=True)
                        lines.append(f"• <a href=\"{link}\">{title}</a>" if link.startswith("https://") else f"• {title}")
                if len(lines) == 1:
                    await wait.edit_text(f"Видео по запросу «{safe_query}» не нашлось 😔")
                else:
                    remember_turn(user_id, message.text, f"Видео по запросу: {query}")
                    await wait.edit_text("\n".join(lines), parse_mode="HTML")

            elif intent == "news":
                news = await asyncio.to_thread(search_news, query)
                if not news:
                    await wait.edit_text(f"Новостей по теме «{safe_query}» не нашлось 😔")
                else:
                    lines = [f"📰 <b>Новости по теме «{safe_query}»:</b>\n"]
                    for item in news[:5]:
                        title = html.escape(item.get("title", "Новость"))
                        link = html.escape(item.get("url", ""), quote=True)
                        source = html.escape(item.get("source", ""))
                        suffix = f" <i>({source})</i>" if source else ""
                        lines.append(f"• <a href=\"{link}\">{title}</a>{suffix}" if link.startswith("https://") else f"• {title}{suffix}")
                    remember_turn(user_id, message.text, f"Новости по теме: {query}")
                    await wait.edit_text("\n".join(lines), parse_mode="HTML", disable_web_page_preview=True)

            elif intent == "text":
                include_news = _needs_fresh_web(query)
                results = await asyncio.to_thread(search_text, query, include_news)
                answer = None
                if ai:
                    try:
                        answer = await answer_with_ai(query, results)
                    except Exception as exc:
                        logging.warning("Groq: %s", exc)
                if answer:
                    remember_turn(user_id, message.text, answer)
                    output = html.escape(answer)
                    links = []
                    for item in results[:3]:
                        title = html.escape(item.get("title", "Источник")[:80])
                        link = html.escape(item.get("href", ""), quote=True)
                        if link.startswith("https://"):
                            links.append(f"• <a href=\"{link}\">{title}</a>")
                    if links:
                        output += "\n\n<b>Источники:</b>\n" + "\n".join(links)
                elif results:
                    remember_turn(user_id, message.text, "; ".join(r.get("title", "") for r in results[:3]))
                    output = "🔎 <b>Вот что удалось найти:</b>\n\n"
                    for item in results[:3]:
                        title = html.escape(item.get("title", "Источник"))
                        body = html.escape(item.get("body", ""))
                        link = html.escape(item.get("href", ""), quote=True)
                        output += f"<b><a href=\"{link}\">{title}</a></b>\n{body}\n\n" if link.startswith("https://") else f"<b>{title}</b>\n{body}\n\n"
                else:
                    output = ""
                if output:
                    await wait.edit_text(output, parse_mode="HTML", disable_web_page_preview=True)
                else:
                    await wait.edit_text(f"По запросу «{safe_query}» ничего не нашлось 😔")

        except Exception as exc:
            logging.exception("Ошибка обработки %s: %s", intent, exc)
            try:
                await wait.edit_text("Произошла ошибка при поиске. Попробуй ещё раз через пару секунд.")
            except Exception:
                pass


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
    logging.info("HTTP-сервер запущен на порту %s", port)


async def main():
    await start_web_server()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
