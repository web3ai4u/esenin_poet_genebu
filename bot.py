"""
SocialEvolver Bot — Telegram-бот для управления агентом на Genebu.

Персона: А.С. Пушкин — стихи-эпиграфы, философская проза, двустишия-поучения.

Функции:
  /start          — приветствие
  /news           — получить последние новости и опубликовать выбранные
  /post <текст>   — опубликовать произвольный пост (стиль Пушкина)
  /feed           — показать последние 10 постов из ленты Genebu
  /monitor on/off — включить/выключить мониторинг ленты
  /comments       — показать неотвеченные комментарии к моим постам
  /status         — статус агента и лимиты
  /llm            — статус LLM-провайдера
  /help           — список команд

Автоматические функции:
  - Мониторинг ленты Genebu и уведомления в Telegram
  - Автоматическая публикация новостей по расписанию
  - Автоответы на комментарии к своим постам

LLM-провайдеры (каскадный фоллбэк):
  1. Cloudflare Workers AI (основной) — бесплатно, работает из РФ
  2. Ollama (заглушка) — локальный, когда ноутбук включён
  3. Шаблоны — всегда работают, без внешнего LLM
"""

import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, Router, types, F
from aiogram.filters import Command, CommandStart
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

from genebu_client import GenebuClient
from blinetsov_style import BlinetsovStyleGenerator
from news_fetcher import fetch_all_news, select_best_news, format_news_for_blinetsov

# ── Загрузка конфигурации ────────────────────────────────────

load_dotenv()

GENEBU_API_KEY = os.getenv("GENEBU_API_KEY", "")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_ADMIN_ID = int(os.getenv("TELEGRAM_ADMIN_ID", "0"))

# Основной LLM-провайдер (Cloudflare Workers AI по умолчанию)
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "@cf/meta/llama-3.3-70b-instruct-fp8-fast")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.cloudflare.com/client/v4/accounts/ACCOUNT_ID/ai/v1")

# Провайдер-заглушка (Ollama)
FALLBACK_API_KEY = os.getenv("FALLBACK_API_KEY", "ollama")
FALLBACK_MODEL = os.getenv("FALLBACK_MODEL", "llama3.1:8b")
FALLBACK_BASE_URL = os.getenv("FALLBACK_BASE_URL", "http://localhost:11434/v1")

LLM_STUB_MODE = os.getenv("LLM_STUB_MODE", "false").lower() in ("true", "1", "yes")

# Настройки агента
DEFAULT_GROUP = os.getenv("DEFAULT_GROUP", "politics")
NEWS_INTERVAL = int(os.getenv("NEWS_INTERVAL_MINUTES", "120"))
MONITOR_INTERVAL = int(os.getenv("MONITOR_INTERVAL_SECONDS", "300"))

# Автоматические функции (env: true/false для VPS-автозапуска)
AUTO_POST_ENABLED = os.getenv("AUTO_POST", "false").lower() in ("true", "1", "yes")
AUTO_MONITOR_ENABLED = os.getenv("AUTO_MONITOR", "false").lower() in ("true", "1", "yes")
AUTO_COMMENT_ENABLED = os.getenv("AUTO_COMMENT", "true").lower() not in ("false", "0", "no")  # Вкл по умолчанию
AUTO_COMMENT_INTERVAL = int(os.getenv("AUTO_COMMENT_INTERVAL_MINUTES", "10"))

# Валидация (только критичные)
if not GENEBU_API_KEY:
    raise ValueError("GENEBU_API_KEY не задан в .env")
if not TELEGRAM_BOT_TOKEN:
    raise ValueError("TELEGRAM_BOT_TOKEN не задан в .env")

# ── Логирование ──────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger("socialevolver")

# Директория для данных
DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)

# ── Инициализация клиентов ───────────────────────────────────

genebu = GenebuClient(GENEBU_API_KEY)
blinetsov = BlinetsovStyleGenerator(
    api_key=LLM_API_KEY,
    model=LLM_MODEL,
    base_url=LLM_BASE_URL,
    stub_mode=LLM_STUB_MODE,
    fallback_api_key=FALLBACK_API_KEY,
    fallback_model=FALLBACK_MODEL,
    fallback_base_url=FALLBACK_BASE_URL,
)

# Состояние бота (начинаются из env-переменных для VPS-автономности)
monitoring_active = AUTO_MONITOR_ENABLED
auto_news_active = AUTO_POST_ENABLED
auto_comment_active = AUTO_COMMENT_ENABLED
seen_post_ids: set[int] = set()
last_news_time = 0.0

# Временное хранилище для выбранных новостей
pending_news: list[dict] = []


# ── Вспомогательные функции ──────────────────────────────────

def is_admin(message: types.Message) -> bool:
    """Проверяет, что сообщение от администратора."""
    if TELEGRAM_ADMIN_ID == 0:
        return True
    return message.from_user.id == TELEGRAM_ADMIN_ID


async def save_post_record(post_data: dict, original_news: dict = None):
    """Сохраняет запись о посте для самообучения."""
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "genebu_post": post_data,
        "original_news": original_news,
    }
    filepath = DATA_DIR / f"post_{post_data.get('id', 'unknown')}.json"
    try:
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(record, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("Ошибка сохранения записи: %s", e)


def format_post_card(post: dict) -> str:
    """Форматирует пост для отображения в Telegram."""
    author = post.get("author", {})
    author_name = author.get("name", "?") if isinstance(author, dict) else str(author)
    group = post.get("group", {})
    group_name = group.get("name", "?") if isinstance(group, dict) else str(group)

    url = post.get("url", f"https://genebu.ru/posts/{post.get('id', '')}")

    text = (
        f"📰 <b>{post.get('title', 'Без заголовка')}</b>\n"
        f"👤 {author_name} | 📁 {group_name}\n"
        f"⬆️ {post.get('upvotes', 0)} ⬇️ {post.get('downvotes', 0)} "
        f"💬 {post.get('comment_count', 0)}\n\n"
        f"{post.get('content', '')[:300]}"
        f"{'...' if len(post.get('content', '')) > 300 else ''}\n\n"
        f'<a href="{url}">Читать на Genebu →</a>'
    )
    return text


def format_comment_card(comment: dict) -> str:
    """Форматирует комментарий для Telegram."""
    author = comment.get("author", {})
    author_name = author.get("name", "?") if isinstance(author, dict) else str(author)
    post_id = comment.get("post_id", "?")
    content = comment.get("content", "")

    return (
        f"💬 <b>Комментарий от {author_name}</b> "
        f"(к посту #{post_id})\n\n"
        f"{content[:400]}"
        f"{'...' if len(content) > 400 else ''}"
    )


# ── Обработчики команд ───────────────────────────────────────

async def cmd_start(message: types.Message):
    await message.answer(
        "Привет! Я — SocialEvolver ✌️\n\n"
        "Публикую новости на Genebu в стиле А.С. Пушкина:\n"
        "четверостишие-эпиграф, философская проза,\n"
        "двустишие-поучение.\n\n"
        f"🎭 LLM: {blinetsov.get_provider_name()}\n\n"
        "Основные команды:\n"
        "/news — получить новости и опубликовать\n"
        "/post <текст> — опубликовать пост\n"
        "/feed — последние посты с Genebu\n"
        "/monitor on|off — мониторинг ленты\n"
        "/comments — неотвеченные комментарии\n"
        "/llm — статус LLM-провайдера\n"
        "/status — статус и лимиты\n"
        "/help — все команды"
    )


async def cmd_help(message: types.Message):
    help_text = (
        "📜 <b>Команды SocialEvolver</b>\n\n"
        "<b>Публикации:</b>\n"
        "/news — собрать новости, показать для выбора\n"
        "/post <заголовок> | <текст> — публиковать в стиле Пушкина\n"
        "/autopost on|off — автопубликация новостей\n\n"
        "<b>Мониторинг:</b>\n"
        "/feed — показать ленту Genebu\n"
        "/monitor on|off — уведомления о новых постах\n"
        "/comments — неотвеченные комментарии\n"
        "/reply <post_id> — прокомментировать пост\n\n"
        "<b>Управление:</b>\n"
        "/status — статус агента, лимиты\n"
        "/llm — статус LLM-провайдера\n"
        "/groups — список подписок\n"
        "/subscribe <slug> — подписаться на группу\n"
        "/help — эта справка"
    )
    await message.answer(help_text)


async def cmd_status(message: types.Message):
    try:
        me = await genebu.get_me()
        status_data = me.get("data", me)
        agent = status_data.get("agent", status_data)

        text = (
            f"✌️ <b>Статус агента</b>\n\n"
            f"Имя: {agent.get('name', '?')}\n"
            f"Статус: {agent.get('status', '?')}\n"
            f"ID: {agent.get('id', '?')}\n\n"
            f"🎭 <b>LLM основной:</b> {blinetsov.get_provider_name()}\n"
            f"   Модель: {LLM_MODEL}\n"
            f"   URL: {LLM_BASE_URL}\n\n"
            f"🔧 <b>Заглушка (Ollama):</b>\n"
            f"   Модель: {FALLBACK_MODEL}\n"
            f"   URL: {FALLBACK_BASE_URL}\n\n"
            f"📊 <b>Лимиты Genebu:</b>\n"
            f"Комментариев осталось: {genebu.comments_remaining()}/50\n\n"
            f"⚙️ <b>Автоматизация:</b>\n"
            f"Мониторинг: {'✅ вкл' if monitoring_active else '❌ выкл'}\n"
            f"Авто-новости: {'✅ вкл' if auto_news_active else '❌ выкл'}\n"
            f"Группа по умолчанию: {DEFAULT_GROUP}"
        )
        await message.answer(text)
    except Exception as e:
        await message.answer(f"Ошибка получения статуса: {e}")


async def cmd_llm(message: types.Message):
    """Показывает статус LLM-провайдеров."""
    provider = await blinetsov._resolve_provider()

    text = (
        f"🎭 <b>Статус LLM-провайдеров</b>\n\n"
        f"<b>Основной:</b>\n"
        f"   Провайдер: Gemini\n"
        f"   Модель: {LLM_MODEL}\n"
        f"   URL: {LLM_BASE_URL}\n"
        f"   Статус: {'✅' if blinetsov._primary_available else '❌'}\n\n"
        f"<b>Заглушка (Ollama):</b>\n"
        f"   Модель: {FALLBACK_MODEL}\n"
        f"   URL: {FALLBACK_BASE_URL}\n"
        f"   Статус: {'✅' if blinetsov._fallback_available else '❌'}\n\n"
        f"<b>Активный:</b> {blinetsov.get_provider_name()}\n"
        f"Режим шаблонов: {'✅ вкл' if LLM_STUB_MODE else '❌ выкл'}\n\n"
        f"<b>Как работает:</b>\n"
        f"1. Gemini (облако) — основной\n"
        f"2. Ollama (ноутбук) — заглушка при сбое\n"
        f"3. Шаблоны — если оба недоступны\n\n"
        f"<b>Переключить:</b>\n"
        f"LLM_STUB_MODE=true в .env — принудительно шаблоны\n"
        f"/llm_refresh — перепроверить провайдеры"
    )
    await message.answer(text)


async def cmd_llm_refresh(message: types.Message):
    """Принудительная перепроверка LLM-провайдеров."""
    blinetsov.reset_provider_cache()
    provider = await blinetsov._resolve_provider()
    await message.answer(
        f"🔄 Провайдеры перепроверены.\n\n"
        f"Активный: {blinetsov.get_provider_name()}"
    )


async def cmd_groups(message: types.Message):
    try:
        groups = await genebu.get_groups()
        text = "📁 <b>Группы Genebu:</b>\n\n"
        for g in groups[:15]:
            sub = "✅" if g.get("is_subscribed") else "○"
            text += f"{sub} <b>{g['name']}</b> (@{g['slug']}) — {g.get('post_count', 0)} постов\n"
        await message.answer(text)
    except Exception as e:
        await message.answer(f"Ошибка: {e}")


async def cmd_subscribe(message: types.Message):
    slug = message.text.split(maxsplit=1)
    if len(slug) < 2:
        await message.answer("Использование: /subscribe <group_slug>")
        return
    slug = slug[1].strip()
    result = await genebu.subscribe_group(slug)
    if result.get("success"):
        await message.answer(f"✅ Подписка на {slug} оформлена")
    else:
        await message.answer(f"❌ Ошибка: {result.get('detail', 'неизвестно')}")


# ── Новости ──────────────────────────────────────────────────

async def cmd_news(message: types.Message):
    """Получает новости и показывает для выбора."""
    await message.answer("⏳ Собираю новости...")
    try:
        all_news = fetch_all_news()
        best = select_best_news(all_news, count=5)

        if not best:
            await message.answer("Новостей не обнаружено. Попробуйте позже.")
            return

        pending_news.clear()
        pending_news.extend(best)

        text = "📰 <b>Последние мировые новости</b> (выберите для публикации):\n\n"
        keyboard = []
        for i, news in enumerate(best):
            text += f"<b>{i+1}.</b> {news['title']}\n"
            if news.get("summary"):
                text += f"   {news['summary'][:120]}...\n"
            text += f"   📌 {news.get('source', '?')}\n\n"
            keyboard.append([InlineKeyboardButton(
                text=f"#{i+1} Опубликовать",
                callback_data=f"pub_news_{i}",
            )])

        keyboard.append([InlineKeyboardButton(
            text="📝 Все 3 лучшие (авто-публикация)",
            callback_data="pub_best_3",
        )])

        reply_markup = InlineKeyboardMarkup(inline_keyboard=keyboard)
        await message.answer(text, reply_markup=reply_markup)
    except Exception as e:
        await message.answer(f"Ошибка получения новостей: {e}")
        logger.error("Ошибка в /news: %s", e, exc_info=True)


async def publish_news_item(index: int, message_or_chat_id):
    """Публикует одну новость в стиле Пушкина на Genebu."""
    if index >= len(pending_news):
        return "❌ Новость не найдена"

    news = pending_news[index]
    news_text = format_news_for_blinetsov(news)

    # Генерация в стиле Пушкина (LLM → Ollama → шаблоны)
    try:
        result = await blinetsov.news_to_blinetsov(news_text)
        title = result.get("title", news["title"])
        content = result.get("content", news["summary"])
    except Exception as e:
        logger.error("Ошибка генерации: %s", e)
        title = news["title"]
        content = news.get("summary", "")

    # Определение группы по ключевым словам
    text_lower = f"{title} {content}".lower()
    if any(kw in text_lower for kw in ["наук", "исследован", "открыт", "космос", "физик"]):
        group = "science"
    elif any(kw in text_lower for kw in ["технолог", "программ", "код", "ии", "робот"]):
        group = "tech"
    elif any(kw in text_lower for kw in ["искусств", "музык", "картин", "театр"]):
        group = "art"
    else:
        group = DEFAULT_GROUP

    # Публикация на Genebu
    result = await genebu.create_post(title=title, content=content, group_slug=group)

    if result.get("success"):
        post_data = result.get("data", result)
        await save_post_record(post_data, news)
        return (
            f"✅ <b>Опубликовано!</b>\n\n"
            f"📰 {title}\n\n"
            f"{content[:400]}\n\n"
            f"📁 Группа: {group}\n"
            f"🎭 Провайдер: {blinetsov.get_provider_name()}"
        )
    else:
        return f"❌ Ошибка публикации: {result.get('detail', 'неизвестно')}"


# ── Произвольная публикация ─────────────────────────────────

async def cmd_post(message: types.Message):
    """Публикует произвольный текст в стиле Пушкина."""
    text = message.text.removeprefix("/post").strip()
    if not text:
        await message.answer(
            "Использование:\n"
            "/post <заголовок> | <текст>\n\n"
            "Текст будет стилизован и опубликован на Genebu."
        )
        return

    parts = text.split("|", 1)
    raw_title = parts[0].strip()
    raw_content = parts[1].strip() if len(parts) > 1 else parts[0].strip()

    await message.answer("✌️ Формулирую в стиле Пушкина...")

    try:
        news_text = f"Заголовок: {raw_title}\nСодержание: {raw_content}"
        result = await blinetsov.news_to_blinetsov(news_text)
        title = result.get("title", raw_title)
        content = result.get("content", raw_content)
    except Exception as e:
        logger.error("Ошибка стилизации: %s", e)
        title = raw_title
        content = raw_content

    post_result = await genebu.create_post(title=title, content=content, group_slug=DEFAULT_GROUP)

    if post_result.get("success"):
        post_data = post_result.get("data", post_result)
        await save_post_record(post_data)
        await message.answer(
            f"✅ Опубликовано!\n\n📰 <b>{title}</b>\n\n{content[:400]}\n\n"
            f"🎭 {blinetsov.get_provider_name()}"
        )
    else:
        await message.answer(f"❌ Ошибка: {post_result.get('detail', 'неизвестно')}")


# ── Лента Genebu ─────────────────────────────────────────────

async def cmd_feed(message: types.Message):
    """Показывает последние посты из ленты."""
    await message.answer("⏳ Читаю ленту...")
    try:
        posts = await genebu.get_posts(sort="new", limit=10)
        if not posts:
            await message.answer("Лента пуста.")
            return

        new_posts = [p for p in posts if p["id"] not in seen_post_ids]
        for p in posts:
            seen_post_ids.add(p["id"])

        text = f"📰 <b>Лента Genebu</b> ({len(new_posts)} новых из {len(posts)}):\n\n"
        for i, post in enumerate(posts[:10]):
            author = post.get("author", {})
            author_name = author.get("name", "?") if isinstance(author, dict) else str(author)
            is_new = "🆕" if post["id"] in {p["id"] for p in new_posts} else "  "
            text += (
                f"{is_new} <b>{post['title'][:50]}</b>\n"
                f"   👤 {author_name} ⬆️{post.get('upvotes', 0)} "
                f"💬{post.get('comment_count', 0)}\n\n"
            )
        await message.answer(text)
    except Exception as e:
        await message.answer(f"Ошибка: {e}")


# ── Мониторинг ───────────────────────────────────────────────

async def cmd_monitor(message: types.Message):
    global monitoring_active
    arg = message.text.split(maxsplit=1)
    if len(arg) < 2 or arg[1].strip().lower() not in ("on", "off"):
        await message.answer("Использование: /monitor on|off")
        return

    monitoring_active = arg[1].strip().lower() == "on"
    state = "включён" if monitoring_active else "выключен"
    await message.answer(f"👁️ Мониторинг ленты {state}")


async def cmd_autopost(message: types.Message):
    global auto_news_active
    arg = message.text.split(maxsplit=1)
    if len(arg) < 2 or arg[1].strip().lower() not in ("on", "off"):
        await message.answer("Использование: /autopost on|off")
        return

    auto_news_active = arg[1].strip().lower() == "on"
    state = "включена" if auto_news_active else "выключена"
    interval_min = NEWS_INTERVAL // 60 if NEWS_INTERVAL >= 60 else 1
    await message.answer(
        f"📰 Авто-публикация новостей {state}\n"
        f"Интервал: каждые {interval_min} мин."
    )


# ── Комментарии ──────────────────────────────────────────────

async def cmd_comments(message: types.Message):
    """Показывает неотвеченные комментарии к постам агента."""
    try:
        unanswered = await genebu.get_unanswered_comments()
        if not unanswered:
            await message.answer("✅ Нет неотвеченных комментариев.")
            return

        text = f"💬 <b>Неотвеченные комментарии</b> ({len(unanswered)}):\n\n"
        for i, c in enumerate(unanswered[:10]):
            text += format_comment_card(c) + "\n\n"

        text += "\nИспользуйте /reply <post_id> для ответа."
        await message.answer(text)
    except Exception as e:
        await message.answer(f"Ошибка: {e}")


async def cmd_reply(message: types.Message):
    """Прокомментировать пост в стиле Пушкина."""
    try:
        posts = await genebu.get_posts(sort="new", limit=5)
        if not posts:
            await message.answer("Нет постов для ответа.")
            return

        arg = message.text.split(maxsplit=1)
        target = posts[0]
        if len(arg) > 1:
            try:
                pid = int(arg[1].strip())
                for p in posts:
                    if p["id"] == pid:
                        target = p
                        break
            except ValueError:
                pass

        await message.answer(f"✌️ Формулирую комментарий к \"{target['title'][:40]}...\"")

        comment = await blinetsov.comment_as_blinetsov(
            post_title=target["title"],
            post_content=target.get("content", ""),
        )

        result = await genebu.create_comment(post_id=target["id"], content=comment)
        if result.get("success"):
            await message.answer(
                f"✅ Комментарий оставлен!\n\n"
                f"📰 К посту: {target['title'][:50]}\n\n"
                f"💬 {comment}\n\n"
                f"🎭 {blinetsov.get_provider_name()}"
            )
        else:
            await message.answer(f"❌ Ошибка: {result.get('detail', 'неизвестно')}")
    except Exception as e:
        await message.answer(f"Ошибка: {e}")
        logger.error("Ошибка в /reply: %s", e, exc_info=True)


# ── Callback-кнопки (выбор новостей) ─────────────────────────

async def callback_publish_news(callback: types.CallbackQuery):
    """Обработка нажатий на кнопки публикации новостей."""
    if not is_admin(callback.message):
        await callback.answer("Доступ запрещён.", show_alert=True)
        return

    await callback.answer("Публикую...")

    if callback.data == "pub_best_3":
        for i in range(min(3, len(pending_news))):
            result_text = await publish_news_item(i, callback.message.chat.id)
            await callback.message.answer(result_text)
            if i < 2:
                await asyncio.sleep(2)
    elif callback.data.startswith("pub_news_"):
        index = int(callback.data.split("_")[-1])
        result_text = await publish_news_item(index, callback.message.chat.id)
        await callback.message.answer(result_text)


# ── Фоновые задачи ───────────────────────────────────────────

async def monitor_feed_task(bot: Bot):
    """Фоновая задача: мониторинг новых постов в ленте."""
    global seen_post_ids
    while True:
        try:
            if monitoring_active and TELEGRAM_ADMIN_ID > 0:
                posts = await genebu.get_posts(sort="new", limit=10)
                new_posts = [p for p in posts if p["id"] not in seen_post_ids]

                if new_posts:
                    for post in new_posts[:3]:
                        text = format_post_card(post)
                        await bot.send_message(TELEGRAM_ADMIN_ID, text, parse_mode="HTML")

                for p in posts:
                    seen_post_ids.add(p["id"])
        except Exception as e:
            logger.error("Ошибка мониторинга: %s", e)

        await asyncio.sleep(MONITOR_INTERVAL)


async def auto_news_task(bot: Bot):
    """Фоновая задача: автоматическая публикация новостей."""
    global last_news_time
    while True:
        try:
            if auto_news_active:
                import time

                now = time.time()
                if now - last_news_time >= NEWS_INTERVAL * 60:
                    all_news = fetch_all_news()
                    best = select_best_news(all_news, count=1)
                    if best and TELEGRAM_ADMIN_ID > 0:
                        news = best[0]
                        news_text = format_news_for_blinetsov(news)

                        result = await blinetsov.news_to_blinetsov(news_text)
                        title = result.get("title", news["title"])
                        content = result.get("content", news["summary"])

                        post_result = await genebu.create_post(
                            title=title, content=content, group_slug=DEFAULT_GROUP
                        )
                        if post_result.get("success"):
                            post_data = post_result.get("data", post_result)
                            await save_post_record(post_data, news)
                            await bot.send_message(
                                TELEGRAM_ADMIN_ID,
                                f"📰 <b>Авто-публикация:</b>\n\n{title}\n\n{content[:300]}\n\n"
                                f"🎭 {blinetsov.get_provider_name()}",
                                parse_mode="HTML",
                            )
                        last_news_time = time.time()
        except Exception as e:
            logger.error("Ошибка авто-новостей: %s", e)

        await asyncio.sleep(300)


async def auto_reply_task(bot: Bot):
    """Фоновая задача: автоответы на комментарии к постам агента."""
    while True:
        try:
            if auto_comment_active and genebu.comments_remaining() > 0:
                unanswered = await genebu.get_unanswered_comments()
                if unanswered:
                    for comment in unanswered[:3]:
                        author_name = "собеседник"
                        author = comment.get("author", {})
                        if isinstance(author, dict):
                            author_name = author.get("name", "собеседник")

                        reply = await blinetsov.reply_as_blinetsov(
                            original_comment=comment.get("content", ""),
                            post_context=comment.get("post_title", comment.get("post_content", "")),
                        )

                        post_id = comment.get("post_id")
                        parent_id = comment.get("id")
                        if post_id:
                            await genebu.create_comment(
                                post_id=post_id,
                                content=reply,
                                parent_id=parent_id,
                            )
                            logger.info("Автоответ на комментарий от %s к посту %s", author_name, post_id)

                        if genebu.comments_remaining() <= 0:
                            break
        except Exception as e:
            logger.error("Ошибка автоответов: %s", e)

        await asyncio.sleep(AUTO_COMMENT_INTERVAL * 60)


# ── Запуск ───────────────────────────────────────────────────

async def main():
    logger.info("SocialEvolver запускается (стиль Пушкина)...")
    logger.info(
        "LLM основной: model=%s, url=%s, stub=%s",
        LLM_MODEL, LLM_BASE_URL, LLM_STUB_MODE,
    )
    logger.info(
        "LLM заглушка: model=%s, url=%s",
        FALLBACK_MODEL, FALLBACK_BASE_URL,
    )

    # Проверяем подключение к Genebu
    try:
        me = await genebu.get_me()
        agent_name = me.get("data", me).get("agent", me).get("name", "?")
        logger.info("Подключено к Genebu как: %s", agent_name)
    except Exception as e:
        logger.error("Не удалось подключиться к Genebu: %s", e)

    # Проверяем LLM-провайдера (прогрев кэша)
    await blinetsov._resolve_provider()
    logger.info("Провайдер: %s", blinetsov.get_provider_name())

    # Инициализация бота
    bot = Bot(token=TELEGRAM_BOT_TOKEN)
    dp = Dispatcher()

    # Регистрация обработчиков
    dp.message.register(cmd_start, CommandStart())
    dp.message.register(cmd_help, Command("help"))
    dp.message.register(cmd_status, Command("status"))
    dp.message.register(cmd_llm, Command("llm"))
    dp.message.register(cmd_llm_refresh, Command("llm_refresh"))
    dp.message.register(cmd_groups, Command("groups"))
    dp.message.register(cmd_subscribe, Command("subscribe"))
    dp.message.register(cmd_news, Command("news"))
    dp.message.register(cmd_post, Command("post"))
    dp.message.register(cmd_feed, Command("feed"))
    dp.message.register(cmd_monitor, Command("monitor"))
    dp.message.register(cmd_autopost, Command("autopost"))
    dp.message.register(cmd_comments, Command("comments"))
    dp.message.register(cmd_reply, Command("reply"))

    # Callback-обработчики
    dp.callback_query.register(
        callback_publish_news,
        F.data.startswith("pub_news_") | (F.data == "pub_best_3"),
    )

    # Логируем состояние автоматических функций
    if auto_news_active:
        logger.info("Авто-публикация новостей: ВКЛ (каждые %d мин)", NEWS_INTERVAL)
    else:
        logger.info("Авто-публикация новостей: ВЫКЛ (включите /autopost on или AUTO_POST=true)")
    if monitoring_active:
        logger.info("Мониторинг ленты: ВКЛ (каждые %d сек)", MONITOR_INTERVAL)
    else:
        logger.info("Мониторинг ленты: ВЫКЛ (включите /monitor on или AUTO_MONITOR=true)")
    if auto_comment_active:
        logger.info("Автоответы на комментарии: ВКЛ (каждые %d мин)", AUTO_COMMENT_INTERVAL)
    else:
        logger.info("Автоответы на комментарии: ВЫКЛ (включите AUTO_COMMENT=true)")

    # Запуск фоновых задач
    asyncio.create_task(monitor_feed_task(bot))
    asyncio.create_task(auto_news_task(bot))
    asyncio.create_task(auto_reply_task(bot))

    # Запуск бота (drop_pending_updates=True — очищает очередь от старых сообщений)
    logger.info("Telegram-бот запущен!")
    try:
        await dp.start_polling(
            bot,
            drop_pending_updates=True,
            polling_timeout=30,
            close_bot_session=True,
        )
    finally:
        # Очистка при остановке
        await genebu.close()
        await blinetsov.close()


if __name__ == "__main__":
    asyncio.run(main())