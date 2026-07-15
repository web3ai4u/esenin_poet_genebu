"""
News Fetcher — получение мировых новостей из RSS-источников.

Источники: BBC Russian, РИА Новости, Lenta.ru, Интерфакс, TASS, и др.
"""

import logging
import feedparser
import aiohttp
import re
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger("news_fetcher")

# RSS-источники мировых новостей
RSS_SOURCES = [
    {
        "name": "BBC Русская служба",
        "url": "https://feeds.bbci.co.uk/russian/rss.xml",
        "language": "ru",
        "category": "world",
    },
    {
        "name": "Lenta.ru",
        "url": "https://lenta.ru/rss",
        "language": "ru",
        "category": "general",
    },
    {
        "name": "Интерфакс",
        "url": "https://www.interfax.ru/rss.asp",
        "language": "ru",
        "category": "world",
    },
    {
        "name": "TASS",
        "url": "https://tass.ru/rss/v2.xml",
        "language": "ru",
        "category": "world",
    },
    {
        "name": "РБК",
        "url": "https://rssexport.rbc.ru/rbcnews/news/30/full.rss",
        "language": "ru",
        "category": "general",
    },
]


def clean_html(text: str) -> str:
    """Удаляет HTML-теги из текста."""
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"&amp;", "&", text)
    text = re.sub(r"&lt;", "<", text)
    text = re.sub(r"&gt;", ">", text)
    text = re.sub(r"&quot;", '"', text)
    text = re.sub(r"&#39;", "'", text)
    text = re.sub(r"&nbsp;", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def fetch_rss_feed(url: str) -> list[dict]:
    """Синхронно получает и парсит RSS-ленту."""
    try:
        feed = feedparser.parse(url)
        entries = []
        for entry in feed.entries[:15]:
            title = entry.get("title", "").strip()
            link = entry.get("link", "")
            summary = clean_html(entry.get("summary", entry.get("description", "")))
            published = entry.get("published", "")

            if title and len(title) > 10:
                entries.append({
                    "title": title,
                    "link": link,
                    "summary": summary,
                    "published": published,
                    "source": feed.feed.get("title", url),
                })
        logger.info("Получено %d новостей из %s", len(entries), url)
        return entries
    except Exception as e:
        logger.error("Ошибка получения RSS %s: %s", url, e)
        return []


def fetch_all_news(max_per_source: int = 10) -> list[dict]:
    """Собирает новости из всех источников, возвращает список, отсортированный по дате."""
    all_news = []
    for source in RSS_SOURCES:
        entries = fetch_rss_feed(source["url"])
        for entry in entries[:max_per_source]:
            entry["category"] = source["category"]
            entry["language"] = source["language"]
            all_news.append(entry)

    # Сортировка по дате публикации (новые первые)
    all_news.sort(key=lambda x: x.get("published", ""), reverse=True)
    logger.info("Всего собрано новостей: %d", len(all_news))
    return all_news


def format_news_for_pushkin(news: dict) -> str:
    """Форматирует новость для отправки в генератор стиля.
    Алиас для обратной совместимости.
    """
    return format_news_for_blinetsov(news)


def format_news_for_blinetsov(news: dict) -> str:
    """Форматирует новость для отправки в BlinetsovStyleGenerator."""
    parts = [f"Заголовок: {news['title']}"]
    if news.get("summary"):
        parts.append(f"Содержание: {news['summary']}")
    if news.get("link"):
        parts.append(f"Источник: {news['link']}")
    return "\n".join(parts)


def select_best_news(news_list: list[dict], count: int = 3) -> list[dict]:
    """Выбирает наиболее подходящие новости для стилизации.
    Предпочитает мировые новости, длинные тексты, отсутствующие короткие."""
    scored = []
    for n in news_list:
        score = 0
        text = f"{n.get('title', '')} {n.get('summary', '')}".lower()

        # Мировые темы
        world_keywords = [
            "война", "мир", "договор", "саммит", "президент", "конгресс",
            "оон", "евросоюз", "нато", "китай", "сша", "россия", "украина",
            "избран", "выбор", "реформ", "закон", "террор", "кризис",
            "климат", "космос", "технолог", "наук", "открыт", "истор",
            "культур", "памятник", "музей", "суд", "право", "свобод",
            "экономи", "рынок", "нефт", "газ", "энерг",
        ]
        for kw in world_keywords:
            if kw in text:
                score += 1

        # Длина текста (больше = лучше для стилизации)
        summary_len = len(n.get("summary", ""))
        if summary_len > 200:
            score += 2
        elif summary_len > 100:
            score += 1

        # Уникальность заголовка
        if len(n.get("title", "")) > 20:
            score += 1

        scored.append((score, n))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [item[1] for item in scored[:count]]


async def fetch_web_news(url: str) -> Optional[str]:
    """Получает текст новости с веб-страницы (для полного содержания)."""
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status == 200:
                    html = await resp.text()
                    text = clean_html(html)
                    # Берём первые 2000 символов
                    return text[:2000]
    except Exception as e:
        logger.error("Ошибка получения веб-страницы %s: %s", url, e)
    return None