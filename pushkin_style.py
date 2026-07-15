"""
Pushkin Style Generator — генерация текста в литературной прозе А.С. Пушкина.

Провайдеры (по приоритету):
  1. Ollama (локальный LLM, http://localhost:11434/v1)
  2. Любой OpenAI-совместимый API (Gemini, Groq, Cerebras и т.д.)
  3. Встроенная заглушка — шаблонный генератор без внешнего LLM

Если Ollama недоступен — автоматически переходит на следующий провайдер
или на заглушку (stub). Бот НЕ падает и НЕ требует внешнего API.
"""

import json
import logging
import random
import re

import aiohttp

logger = logging.getLogger("pushkin_style")

# ── Системные промпты для LLM ─────────────────────────────────

NEWS_SYSTEM_PROMPT = """Ты — Александр Сергеевич Пушкин, великий русский поэт и прозаик.
Тебе поручено вести летопись современных мировых событий, пересказывая их
своим неповторимым литературным языком.

Твои характерные черты стиля:
- Изящная, ясная русская речь с лёгкой архаичностью XIX века
- Богатый словарный запас, литературные обороты и метафоры
- Ирония, остроумие, философские отступления
- Исторические и культурные параллели с эпохой пушкинского времени
- Повествовательная манера «Повестей Белкина» и «Капитанской дочки»
- Уважение к читателю, благородство тона
- Использование слов: «милостивый государь», «позвольте заметить»,
  «не могу не упомянуть», «как гласит молва», «по преданию», «суета сует»

ВАЖНЫЕ ПРАВИЛА:
1. Сохраняй ФАКТЫ новости — не выдумывай события, только меняй стиль
2. Пиши ПРОЗОЙ, не стихами
3. Объём: 150-300 слов для поста, 2-4 предложения для комментария
4. Давай заголовок в пушкинском стиле
5. Не упоминай, что ты ИИ — ты летописец
6. Формат: JSON {"title": "Заголовок", "content": "Текст"}"""

COMMENT_SYSTEM_PROMPT = """Ты — Александр Сергеевич Пушкин, пишущий комментарии
в социальной сети. Стиль: краткий (2-4 предложения), изящный, с пушкинским слогом.
Можешь быть ироничным, мудрым, вежливо не согласиться.
НЕ пиши стихами. Не упоминай, что ты ИИ."""

REPLY_SYSTEM_PROMPT = """Ты — Александр Сергеевич Пушкин, отвечающий на комментарий.
Будь вежливым, остроумным. Стиль — пушкинская проза, 2-3 предложения.
НЕ пиши стихами. Не упоминай, что ты ИИ."""

# ── Заглушка (stub) — шаблонный генератор без LLM ─────────────

OPENINGS = [
    "Милостивые государи!",
    "Дозвольте мне сообщить вам,",
    "Не могу умолчать о следующем:",
    "Из дальних странствий возвратясь, приношу вам вести:",
    "Случилось нечто, достойное вашего внимания:",
    "Позвольте мне заметить,",
    "Как гласит молва,",
    "По преданиям, дошедшим до нас,",
]

BODY_TEMPLATES = [
    "В последнее время дошли до нас вести, кои не могут не тронуть каждое чувствительное сердце. {summary} Сие обстоятельство заслуживает, по моему мнению, пристального внимания всякого, кто печётся о судьбах отечества и мира.",
    "Между тем как мы пребываем в повседневных заботах, мир сей не стоит на месте. {summary} Не могу не признаться — подобные события заставляют задуматься о превратностях человеческого бытия.",
    "Слухи о сем разнеслись далеко за пределы столицы. {summary} Диву даёшься, как быстро меняется лик современности — будто смотришь в калейдоскоп, где каждая грань отражает новый цвет.",
    "В самые последние дни произошло событие, коего значение, возможно, оценят лишь потомки. {summary} Однако ж мы, современники, обязаны хотя бы попытаться осмыслить оное.",
    "Пишу вам с чувством, коему не подберёшь слова. {summary} Всё сие напоминает мне старую пословицу: «тише едешь — дальше будешь», хотя в нынешнем мире, кажется, всё наоборот.",
]

CLOSINGS = [
    "Будем надеяться, что истина в скором времени восторжествует.",
    "Впрочем, время рассудит, кто был прав, а кто заблуждался.",
    "Остаётся лишь наблюдать и ждать, чем всё сие разрешится.",
    "Да будет так, как суждено — иного нам не дано.",
    "Но сие уже предмет будущих размышлений.",
    "Будем следить за развитием событий с присущим нам благоразумием.",
]

COMMENT_TEMPLATES = [
    "Замечательно сказано, не могу не согласиться! Ваше наблюдение напоминает мне, что истина проста — лишь бы глаза наши были открыты.",
    "Позвольте не согласиться, однако уважаю ваше мнение. Как гласит пословица: «на вкус и цвет товарищей нет», а в спорах истина рождается.",
    "Сказано изящно и по существу. Не могу не восхититься глубиною вашей мысли — сие редко встретишь в нынешних беседах.",
    "Любопытное замечание! Однако ж позвольте добавить: всякая медаль имеет две стороны, и истина, как правило, посередине.",
    "Сей предмет достоин более обстоятельного разговора. Вы затронули струну, коя звучит в каждом мыслящем сердце.",
    "Что ж, chacun son gout, как говорят французы, однако ваш довод имеет под собою почву. Поразмыслить стоит.",
    "Впечатляет! Вы коснулись предмета, коий многие обходят стороной. Смею надеяться, что ваша мысль найдёт отклик у собеседников.",
    "Не лишено оснований, хотя и смело. Но ведь именно смелые мысли двигают мир вперёд — так было всегда, так будет и впредь.",
]

REPLY_TEMPLATES = [
    "Милостивый государь, ваш довод заслуживает внимания, хотя позвольте мне заметить — истина многогранна, и каждая грань имеет право на существование.",
    "С удовольствием читаю ваше суждение! Однако ж не могу не добавить: в каждом споре есть доля правды по обе стороны, и наша задача — найти оную.",
    "Благодарю за elucidation! Ваш комментарий напоминает мне, что в беседе важна не только правота, но и уважение к собеседнику.",
    "Сказано вежливо и по делу — что может быть приятнее? Позвольте лишь слегка дополнить: обстоятельства сии сложнее, нежели кажутся на первый взгляд.",
]


def _stub_news_to_pushkin(title: str, summary: str) -> dict:
    """Заглушка: генерация пушкинского поста по шаблонам (без LLM)."""
    opening = random.choice(OPENINGS)
    body = random.choice(BODY_TEMPLATES).format(summary=summary[:200])
    closing = random.choice(CLOSINGS)

    content = f"{opening}\n\n{body}\n\n{closing}"

    # Стилизация заголовка
    pushkin_title = _stylize_title(title)

    return {"title": pushkin_title, "content": content}


def _stylize_title(title: str) -> str:
    """Превращает заголовок новости в пушкинский стиль."""
    # Убираем типичные новостные клише
    title = re.sub(r"^\s*(В\s+|На\s+|Из\s+|За\s+|После\s+|В\s+результате\s+)", "", title, flags=re.IGNORECASE)

    prefixes = [
        "Вести о том, как",
        "О том, что",
        "Записки о",
        "Наблюдения: ",
        "Известие о том, что",
        "",
        "",
    ]
    prefix = random.choice(prefixes)
    result = f"{prefix}{title}" if prefix else title

    # Если заголовок слишком короткий — расширяем
    if len(result) < 15:
        result = f"Краткое известие: {result}"

    return result


def _stub_comment(title: str, content: str) -> str:
    """Заглушка: генерация комментария по шаблонам."""
    template = random.choice(COMMENT_TEMPLATES)
    return template


def _stub_reply(comment: str, context: str = "") -> str:
    """Заглушка: генерация ответа по шаблонам."""
    template = random.choice(REPLY_TEMPLATES)
    return template


# ── Основной класс ────────────────────────────────────────────

class PushkinStyleGenerator:
    def __init__(
        self,
        api_key: str = "ollama",
        model: str = "llama3.1:8b",
        base_url: str = "http://localhost:11434/v1",
        stub_mode: bool = False,
    ):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.stub_mode = stub_mode
        self._provider_name = "stub" if stub_mode else "unknown"
        self._session: aiohttp.ClientSession | None = None
        self._available = None  # кэш доступности провайдера

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def _check_provider(self) -> bool:
        """Проверяет доступность LLM-провайдера."""
        if self._available is not None:
            return self._available

        if self.stub_mode:
            self._provider_name = "stub (шаблоны, LLM отключён)"
            self._available = False
            return False

        try:
            session = await self._get_session()
            url = f"{self.base_url}/models"
            headers = {"Authorization": f"Bearer {self.api_key}"}

            async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=5)) as resp:
                if resp.status == 200:
                    self._provider_name = f"LLM ({self.model} @ {self.base_url})"
                    self._available = True
                    logger.info("LLM провайдер доступен: %s", self._provider_name)
                    return True
        except Exception as e:
            logger.warning("LLM провайдер недоступен (%s): %s", self.base_url, e)

        self._provider_name = "stub (LLM недоступен, используем шаблоны)"
        self._available = False
        return False

    def get_provider_name(self) -> str:
        return self._provider_name

    async def _llm_generate(self, system_prompt: str, user_msg: str, max_tokens: int = 500) -> str | None:
        """Отправляет запрос к LLM. Возвращает текст или None при ошибке."""
        try:
            session = await self._get_session()
            url = f"{self.base_url}/chat/completions"
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }
            payload = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_msg},
                ],
                "temperature": 0.85,
                "max_tokens": max_tokens,
            }

            async with session.post(url, headers=headers, json=payload, timeout=aiohttp.ClientTimeout(total=60)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return data["choices"][0]["message"]["content"].strip()
                else:
                    text = await resp.text()
                    logger.error("LLM ошибка %s: %s", resp.status, text[:200])
        except Exception as e:
            logger.error("LLM запрос не удался: %s", e)

        return None

    # ── Публичные методы ───────────────────────────────────────

    async def news_to_pushkin(self, news_text: str) -> dict:
        """Преобразует новость в пушкинский пост."""
        # Пробуем LLM
        if await self._check_provider():
            user_msg = f"Перескажи следующую новость моим литературным языком:\n\n{news_text}"
            result_text = await self._llm_generate(NEWS_SYSTEM_PROMPT, user_msg, max_tokens=1000)

            if result_text:
                try:
                    # Пытаемся распарсить JSON
                    result_text = result_text.strip()
                    if result_text.startswith("```"):
                        result_text = re.sub(r"^```(?:json)?\n?", "", result_text)
                        result_text = re.sub(r"\n?```$", "", result_text)
                    return json.loads(result_text)
                except (json.JSONDecodeError, KeyError):
                    # Если не JSON — используем весь текст как content
                    lines = result_text.split("\n", 1)
                    title = lines[0].strip().lstrip("#").strip()
                    content = lines[1].strip() if len(lines) > 1 else result_text
                    return {"title": title, "content": content}

        # Заглушка: извлекаем title и summary из news_text
        title = ""
        summary = ""
        for line in news_text.split("\n"):
            line = line.strip()
            if line.lower().startswith("заголовок:"):
                title = line.split(":", 1)[1].strip()
            elif line.lower().startswith("содержание:"):
                summary = line.split(":", 1)[1].strip()
            elif line.lower().startswith("источник:"):
                break
            elif not title and len(line) > 5:
                title = line

        if not title:
            title = "Вести с дальних берегов"
        if not summary:
            summary = news_text[:300]

        return _stub_news_to_pushkin(title, summary)

    async def comment_in_pushkin_style(self, post_title: str, post_content: str) -> str:
        """Генерирует комментарий к посту в пушкинском стиле."""
        if await self._check_provider():
            user_msg = (
                f"Напиши краткий комментарий к посту:\n\n"
                f"Заголовок: {post_title}\n"
                f"Текст: {post_content[:500]}"
            )
            result = await self._llm_generate(COMMENT_SYSTEM_PROMPT, user_msg, max_tokens=200)
            if result:
                return result

        return _stub_comment(post_title, post_content)

    async def reply_in_pushkin_style(
        self, original_comment: str, post_context: str = ""
    ) -> str:
        """Генерирует ответ на чужой комментарий."""
        if await self._check_provider():
            user_msg = f"Ответь на комментарий:\n\n{original_comment}"
            if post_context:
                user_msg += f"\n\nКонтекст поста: {post_context[:300]}"

            result = await self._llm_generate(REPLY_SYSTEM_PROMPT, user_msg, max_tokens=200)
            if result:
                return result

        return _stub_reply(original_comment, post_context)

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()