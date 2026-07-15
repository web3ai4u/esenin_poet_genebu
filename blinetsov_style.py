"""
Pushkin Style Generator — генерация постов в стиле А.С. Пушкина.

Структура публикации:
  1. Эпиграф — четверостишие в стиле А.С. Пушкина (4 строки)
  2. Суть новости — философская проза
  3. Заключение — двустишие (поучение / последствия / прописная истина)

Комментарии и ответы:
  Могут быть как в прозе, так и в стихах, в стиле Пушкина. Варируются.

LLM-провайдеры (каскадный фоллбэк):
  1. Cloudflare Workers AI (основной) — бесплатно, работает из РФ
  2. Ollama (заглушка) — локальный LLM, когда доступен
  3. Шаблоны — при недоступности обоих LLM (бот НЕ падает)
"""

import json
import logging
import random
import re

import aiohttp

logger = logging.getLogger("pushkin_style")

# ── Системные промпты для LLM ─────────────────────────────────

NEWS_SYSTEM_PROMPT = """Ты — А.С. Пушкин. Ты пишешь публикации на основе новостей в своём неповторимом стиле.

=== СТРУКТУРА ПОСТА (СТРОГО 3 ЧАСТИ) ===

ЧАСТЬ 1 — ЭПИГРАФ (поле "epigraph"):
Оригинальное четверостишие (ровно 4 строки) в твоём стиле. Классический ямб или хорей, рифма ABAB.
Высокая лексика, элегический или философский тон. Отражает НАСТРОЕНИЕ новости, а не пересказывает факты.
НЕ копируй свои настоящие стихи — пиши ОРИГИНАЛЬНО.

ЧАСТЬ 2 — СУТЬ НОВОСТИ (поле "content"):
Философская проза на 100-200 слов. Перескажи суть новости возвышенным, но понятным языком.
Рассуждай о причинах, смыслах и связях событий. Пушкинский слог: точные формулировки, 
лёгкая ирония, глубокие обобщения, исторические параллели. Без современных сленговых слов.

ЧАСТЬ 3 — ЗАКЛЮЧЕНИЕ (поле "couplet"):
Оригинальное двустишие (ровно 2 строки) — поучение, предположение о последствиях или прописная истина.
Часть — твое авторское предположение, часть — общеизвестная мудрость. В стиле твоих эпиграмм и пословиц.
РИФМУЙ. НЕ повторяй эпиграф.

=== ПРАВИЛА ===
- Все три части — ОРИГИНАЛЬНЫЕ, не цитируй свои настоящие произведения
- В content ТОЛЬКО проза, без стихов
- В epigraph ТОЛЬКО 4 строки стихов
- В couplet ТОЛЬКО 2 строки стихов

=== JSON (без markdown, без пояснений) ===
{"title": "Заголовок", "epigraph": "строка1\\nстрока2\\nстрока3\\nстрока4", "content": "Философская проза...", "couplet": "строка1\\nстрока2"}"""

COMMENT_SYSTEM_PROMPT = """Ты — А.С. Пушкин, оставляющий комментарий в современной социальной сети.
Стиль: благородный, изящный, с лёгкой иронией. 

ВАРИРУЙ формат ответа — иногда пиши краткую филосовскую прозу (2-3 предложения), 
иногда — небольшое стихотворение (2-4 строки, ямб или хорей, рифмованное).

Содержание: согласие, вежливое несогласие, вопрос, шутка, развитие мысли — как подскажет контекст.
Пиши на русском. НЕ упоминай, что ты ИИ. НЕ подписывайся."""

REPLY_SYSTEM_PROMPT = """Ты — А.С. Пушкин, отвечающий на комментарий собеседника.
Стиль: благородный, учтивый, с достоинством.

ВАРИРУЙ формат — иногда отвечай изящной прозой (2-3 предложения), 
иногда — двустишием или четверостишием в своём стихотворном стиле.

Можешь согласиться, вежливо не согласиться, развить мысль, задать встречный вопрос.
Пиши на русском. НЕ упоминай, что ты ИИ."""

POEM_SYSTEM_PROMPT = """Напиши оригинальное четверостишие в стиле А.С. Пушкина на заданную тему.
Правила:
- Ровно 4 строки
- Классический размер (ямб или хорей), рифма ABAB
- Пушкинский слог: элегия, романтика, философия, лёгкая ирония
- Отражай НАСТРОЕНИЕ темы, а не пересказывай факты
- НЕ подписывай, НЕ добавляй пояснений — только стихи
- Пиши ОРИГИНАЛЬНО, не копируй настоящие стихи Пушкина"""


# ── Шаблоны-заглушки (stub) — когда оба LLM недоступны ────────

# Эпиграфы-четверостишия в стиле Пушкина (по темам)
EPIGRAPH_STUBS = {
    "война": (
        "Гремит оружье, дымом покрыта даль,\n"
        "И в зареве кровавом тают села.\n"
        "О, скольких ждёт немая печаль\n"
        "И скольких могила ждёт ещё, увы."
    ),
    "мир": (
        "Промчалась буря, яснеет небосклон,\n"
        "И солнце льёт на мир свой золотой поток.\n"
        "Как сладок мир после тревожных снов,\n"
        "Когда надежда вновь в груди живёт."
    ),
    "политика": (
        "Во храме власти, средь молвы и торжеств,\n"
        "Кружится колесо судьбы незримо.\n"
        "Слепая толпа венчает вожделённо\n"
        "Того, кто правит словом — не великим."
    ),
    "наука": (
        "О, наука — свет во тьме ночной,\n"
        "Ты путь пробьёшь сквозь сумрак и года.\n"
        "Созвездия манят нас красой незримой,\n"
        "И тайны мира ждут, чтобы их открыть."
    ),
    "технолог": (
        "Машина служит молча, словно раб,\n"
        "Всё быстрее несётся век железный.\n"
        "И в медном гуле колокол удар\n"
        "Звучит над пеплом лет незабвенных."
    ),
    "экономика": (
        "Златой телец влачит свой тяжкий след,\n"
        "И рынки пляшут в золотом гостиной.\n"
        "Богатство — тень, что мчится вдаль и свет,\n"
        "Бедность — удел, что после ждёт не к добру."
    ),
    "кризис": (
        "Глагол времён! Звучит, как набат,\n"
        "И эхо катится по странам.\n"
        "Всё рушится — и новый взгляд\n"
        "Рождается из пепла и тумана."
    ),
    "культура": (
        "Волшебный звук рождается из струн,\n"
        "И кисть творит миры на белом холсте.\n"
        "Искусство — луч сквозь сумрак временных минут,\n"
        "Что дарит нам бессмертье в красоте."
    ),
    "погода": (
        "Хмурится небо, ветр завывает в поле,\n"
        "Дождь застучал по кровле, как певец.\n"
        "И природа, матушка, поникла в доле,\n"
        "Но после бури солнце греет наконец."
    ),
    "default": (
        "Мгновенье вдохновенья — и летит строка,\n"
        "Как лёгкий сон, как утренняя роса.\n"
        "Жизнь промелькнёт, как искра на облаке,\n"
        "Прекрасна и неуловима для глаза."
    ),
}

# Заключения-двустишия (поучение / последствия / прописная истина)
COUPLET_STUBS = {
    "война": [
        "Мечом даётся честь — но миром держится,\nВойна кончается — а скорбь не умирает.",
        "Кто сеет бури — жатву горя соберёт,\nИ пепел городов ему в наследство оставляет.",
    ],
    "мир": [
        "Мир — дар небес, что стоило беречь,\nВойной нажитое — войною не избыть.",
        "Перо мудрее меча — оно не ранит,\nНо след его на сердце вечно длится.",
    ],
    "политика": [
        "Народ безмолвствует — но безмолвье зла,\nКогда молчание — дозволенье власти.",
        "Кто правит словом — тот и отвечает,\nИли молва его до небес возвысит.",
    ],
    "наука": [
        "Знание — свет, а невежество — цепь,\nРазрушь оковы — и увидишь вечность.",
        "Ум без сердца — холодный инструмент,\nСердце без ума — пожар без управленья.",
    ],
    "технолог": [
        "Создал орудие — орудие владеет,\nМудр тот, кто знает меру в своём творенье.",
        "Машина мыслит — но не чувствует,\nА чувство — то, что делает нас людьми.",
    ],
    "экономика": [
        "Злато не греет, коль душа пуста,\nБогатство без совести — лишь бремя жизни.",
        "Кто копит деньги — время теряет,\nКто бережёт время — всё наживёт.",
    ],
    "кризис": [
        "После зимы — весна, после тьмы — рассвет,\nКто перетерпит — тот и победит.",
        "В каждом падении — семя возрожденья,\nГлупец тот, кто не видит в кризисе урока.",
    ],
    "культура": [
        "Без искусства жизнь — лишь серый день,\nА с ним — как вечность в кратком миге бытия.",
        "Красота спасёт мир — не слова пустые,\nНо истина, проверенная долгим веком.",
    ],
    "default": [
        "Что будет — будет, мудрец не гадает,\nНо тот, кто мыслит — тот и управляет.",
        "Всё проходит — и пройдёт и это,\nНо след оставленный не исчезнет никогда.",
        "Умом Россию не понять — но можно сердцем,\nИ это, друг мой, высшая из наук.",
    ],
}

# Тематические ключи для выбора заглушки
THEME_KEYWORDS = {
    "война": ["войн", "бой", "бои", "армии", "удар", "нападен", "оборон", "конфликт", "стрелк", "ракет", "сражен", "битв", "воен"],
    "мир": ["мирн", "договор", "перемири", "соглашени", "саммит", "переговор", "примирен"],
    "политика": ["президент", "парламент", "закон", "выбор", "голосован", "оппозиция", "министр", "указ", "санкци", "дипломат"],
    "наука": ["наук", "исследован", "открыт", "космос", "физик", "учён", "эксперимент", "теори", "биолог", "химик"],
    "технолог": ["технолог", "программ", "ии", "робот", "искусственн", "алгоритм", "нейро", "чип", "смартфон", "приложен"],
    "экономика": ["экономик", "рынок", "акци", "банк", "инвестиц", "ВВП", "торговл", "бизнес", "доход", "финанс"],
    "кризис": ["кризис", "крах", "паде", "обвал", "рецесси", "инфляц", "долг", "дефолт"],
    "культура": ["искусств", "музык", "картин", "театр", "кино", "фильм", "выставк", "музей", "литератур", "книг"],
    "погода": ["погод", "ураган", "наводнен", "землетряс", "тайфун", "засух", "температур"],
}

# Философские зачины для прозы (пушкинский стиль)
PROSE_OPENINGS = [
    "Между тем как европейские державы ведут свои обычные заботы,",
    "Среди множества повседневных событий, что наполняют нашу жизнь,",
    "Сей день принёс нам весть, что заслуживает внимания мыслящего человека:",
    "Читая известия, что доходят до нас из дальних краёв, нельзя не заметить:",
    "Есть новости, что заставляют остановиться и задуматься о путях мирозданья.",
    "Известие, коего мы ныне коснёмся, примечательно во многих отношениях:",
    "В летописях наших дней находится немало того, что заслуживает размышления.",
    "Невозможно оставаться равнодушным, когда:",
]

# Шаблоны философской прозы
PROSE_BODY_TEMPLATES = [
    "События развиваются своим чередом, и {summary} — одна из тех вестей, что заставляют нас взглянуть на привычное с новым взглядом. За внешней простотой кроется нечто большее: цепь причин и следствий, что тянется далеко за горизонт обозримого. История не раз показывала, что именно в такие моменты определяются пути будущего, и мудр тот, кто способен разглядеть зёрна грядущего в суете настоящего.",
    "Так уж устроен свет: {summary} — и уже толки не смолкают. Если вдуматься, всякое значительное событие есть лишь вершина айсберга, коего основание тянется в глубину времён. Причины его сокрыты, но последствия неминуемы, и всякий разумный человек обязан извлечь из сего урок.",
    "Не могу не упомянуть о том, что {summary} Весьма примечательно, как одно событие влечёт за собой другое, подобно тому как камень, брошенный в воду, поднимает круги, что расходятся всё шире. Кто предскажет, где они остановятся? Тот лишь, кто понимает законы, коими управляется человеческое общежитие.",
    "Вот обстоятельство, коего нельзя обойти молчанием: {summary} Подобные явления, хоть и редки, имеют свойство изменять ход вещей незаметно, но неотвратимо. Мудрость состоит в том, чтобы замечать их своевременно и делать надлежащие выводы, пока время ещё не ушло безвозвратно.",
    "Заметим для начала, что {summary} Из чего можно заключить следующее: всякое действие порождает противодействие, и нет в мире силы, коей удалось бы избежать этого закона. Осталось лишь наблюдать, как развернутся события далее — с уверенностью можно сказать лишь то, что неожиданностей не избежать.",
]

# Комбинированные проко-поэтические комментарии (проза и стихи вперемешку)
COMMENT_STUBS_PROSE = [
    "Примечательное наблюдение. История не раз убеждала нас, что истина рождается в споре, и каждая мысль, даже ошибочная, служит ступенью к пониманию.",
    "Справедливо сказано, однако позволю себе добавить: всякое обобщение таит в себе опасность упрощения. Мир сложнее, чем кажется издали.",
    "Не могу не согласиться с сей мыслью. Как говорил мой добрый знакомец: «Мнение — как шляпа — оно должно сидеть, но не давить».",
    "Весьма любопытное суждение. Оно напоминает мне одну историю, о коей, пожалуй, нелишне рассказать — но в другой раз и при других обстоятельствах.",
    "Вот так всегда: стоит заговорить о важном, как каждый находит своё. И каждый, пожалуй, по-своему прав — что, впрочем, и составляет прелесть живой беседы.",
    "Сие замечание наводит на размышления. Если копнуть глубже, обнаружатся корни, о коих мы даже не подозреваем. Таково свойство истинных мыслей.",
]

COMMENT_STUBS_VERSE = [
    "Согласен с вами, друг мой, от души:\nИстина проста — но путь к ней труден.\nИ каждый, кто искал её в тиши,\nЗнал: ложь красива — а правда мудра и суша.",
    "Хорошо сказано! Позволь в ответ:\nУм — как клинок, что нужно точить смело.\nКто мыслит — тот не пропадёт и нет\nТакой беды, коей мысль не победила бы.",
    "Мудрость ваша мне по сердцу пришла,\nХоть и не со всем я согласен, признателен.\nНо в споре рождается истина — как всегда\nТак было, есть и будет — бесспорен тот закон.",
    "Остроумно! Но позволь заметить:\nНе всё, что блестит — есть золото. Всяк знает,\nЧто истина — как утренняя звезда:\nЯрка лишь для того, кто ранним утром зрит.",
]

# Ответы на комментарии — проза и стихи вперемешку
REPLY_STUBS_PROSE = [
    "Благодарю за внимание к моим мыслям. Вы затронули нить, что заслуживает продолжения — и, пожалуй, не стоит обрывать её на полуслове.",
    "Прекрасно сказано! Позволю себе лишь добавить: истина, как правило, оказывается сложнее любого из наших предположений. В этом и заключается её красота.",
    "Согласен с вами в главном, хотя в деталях допускаю иное мнение. Но разве не в этом смысл живой беседы — не искать согласия, а искать истину?",
    "Ваше замечание навело меня на мысль, коей прежде не приходило в голову. Весьма признателен за сей подарок — такова, знаете ли, польза общения.",
]

REPLY_STUBS_VERSE = [
    "Друг мой, вы правы — и я не спорю,\nНо позвольте добавить от себя:\nТолько в споре рождается истина, верю,\nИ каждое слово — как нить бытия.",
    "Справедливо! Но вспомним старину:\nДвух мнений не бывало без труда.\nИ истина, как солнце, хороша —\nКогда она светит и на наш, и на ваш двор.",
    "Вы сказали верно, как по писанию:\nУмному достаточно и намёка.\nА глупому, увы, и объяснения\nНе помогут — такова уж человеческая доля.",
    "Любезный собеседник! Ваше слово\nКак бальзам на рану мысли моей.\nПриму его с благодарностью, как сокровище\nСокрытых в нём крупиц истины, скажу, скорей.",
]


# ── Вспомогательные функции ─────────────────────────────────

def _detect_theme(text: str) -> str:
    """Определяет тему по тексту новости для выбора заглушки."""
    text_lower = text.lower()
    for theme, keywords in THEME_KEYWORDS.items():
        for kw in keywords:
            if kw in text_lower:
                return theme
    return "default"


def _stub_epigraph(text: str) -> str:
    """Заглушка: выбирает четверостишие-эпиграф по теме."""
    theme = _detect_theme(text)
    return EPIGRAPH_STUBS[theme]


def _stub_couplet(text: str) -> str:
    """Заглушка: выбирает двустишие-заключение по теме."""
    theme = _detect_theme(text)
    couplets = COUPLET_STUBS[theme]
    return random.choice(couplets)


def _stub_news(title: str, summary: str) -> dict:
    """Заглушка: генерация поста по шаблонам (эпиграф + проза + двустишие)."""
    combined = f"{title} {summary}"
    epigraph = _stub_epigraph(combined)
    couplet = _stub_couplet(combined)

    opening = random.choice(PROSE_OPENINGS)
    body = random.choice(PROSE_BODY_TEMPLATES).format(summary=summary[:250])
    prose = f"{opening} {body}"

    pushkin_title = _stylize_title(title)

    return {
        "title": pushkin_title,
        "epigraph": epigraph,
        "content": prose,
        "couplet": couplet,
    }


def _stylize_title(title: str) -> str:
    """Стилизует заголовок в пушкинском духе."""
    # Убираем типовые газетные зачины
    title = re.sub(
        r"^\s*(В\s+|На\s+|Из\s+|За\s+|После\s+|В\s+результате\s+|В\s+ходе\s+)",
        "", title, flags=re.IGNORECASE,
    )

    prefixes = [
        "Краткая летопись: ",
        "Заметки современника: ",
        "Известие: ",
        "Отголоски дней: ",
        "На заметку мыслящему: ",
        "",
        "",
    ]
    prefix = random.choice(prefixes)
    result = f"{prefix}{title}" if prefix else title

    if len(result) < 15:
        result = f"Заметки дня: {result}"

    return result


def _stub_comment(title: str, content: str) -> str:
    """Заглушка: генерация комментария — случайно проза или стихи."""
    if random.random() < 0.5:
        return random.choice(COMMENT_STUBS_PROSE)
    else:
        return random.choice(COMMENT_STUBS_VERSE)


def _stub_reply(comment: str, context: str = "") -> str:
    """Заглушка: генерация ответа — случайно проза или стихи."""
    if random.random() < 0.5:
        return random.choice(REPLY_STUBS_PROSE)
    else:
        return random.choice(REPLY_STUBS_VERSE)


def _strip_epigraph_from_content(epigraph: str, content: str) -> str:
    """Удаляет эпиграф из начала content, если LLM продублировал."""
    if not epigraph or not content:
        return content
    epigraph_first_line = epigraph.strip().split("\n")[0].strip()
    content_stripped = content.strip()
    if content_stripped.startswith(epigraph_first_line):
        lines = content_stripped.split("\n")
        cut = 0
        for i, line in enumerate(lines):
            if i > 0 and line.strip() == "":
                cut = i + 1
                break
            if len(line.strip()) > 80 and i > 0:
                cut = i
                break
            cut = i + 1
        if cut < len(lines):
            content_stripped = "\n".join(lines[cut:]).strip()
    return content_stripped


def _strip_couplet_from_content(couplet: str, content: str) -> str:
    """Удаляет двустишие-заключение из конца content, если LLM продублировал."""
    if not couplet or not content:
        return content
    couplet_last_line = couplet.strip().split("\n")[-1].strip()
    if not couplet_last_line:
        return content
    # Проверяем, не заканчивается ли content этим двустишием
    content_stripped = content.strip()
    lines = content_stripped.split("\n")
    # Ищем последнюю строку couplet в content
    for i in range(len(lines) - 1, -1, -1):
        if couplet_last_line in lines[i]:
            # Удаляем 2-3 последних строки (двустишие)
            cut = max(0, i - 2)
            # Убираем trailing пустые строки
            while cut > 0 and lines[cut - 1].strip() == "":
                cut -= 1
            content_stripped = "\n".join(lines[:cut]).strip()
            break
    return content_stripped


def _assemble_post(title: str, epigraph: str, content: str, couplet: str = "") -> dict:
    """Собирает финальный пост: эпиграф + проза + двустишие-заключение."""
    # Защита от дублирования
    content = _strip_epigraph_from_content(epigraph, content)
    if couplet:
        content = _strip_couplet_from_content(couplet, content)

    # Собираем 3-частную структуру
    parts = []
    if epigraph:
        parts.append(epigraph)
    if content:
        parts.append(content)
    if couplet:
        parts.append(couplet)

    full_content = "\n\n".join(parts)
    return {"title": title, "epigraph": epigraph, "content": full_content, "couplet": couplet}


# ── Основной класс ────────────────────────────────────────────

class BlinetsovStyleGenerator:
    """
    Генератор постов в стиле А.С. Пушкина.
    Структура: эпиграф (четверостишие) + философская проза + двустишие (поучение).
    Каскадный фоллбэк LLM-провайдеров: Cloudflare → Ollama → шаблоны.
    """

    def __init__(
        self,
        api_key: str = "",
        model: str = "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
        base_url: str = "https://api.cloudflare.com/client/v4/accounts/ACCOUNT_ID/ai/v1",
        stub_mode: bool = False,
        fallback_api_key: str = "ollama",
        fallback_model: str = "llama3.1:8b",
        fallback_base_url: str = "http://localhost:11434/v1",
    ):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.stub_mode = stub_mode

        self.fallback_api_key = fallback_api_key
        self.fallback_model = fallback_model
        self.fallback_base_url = fallback_base_url.rstrip("/")

        self._provider_name = "stub (шаблоны)"
        self._session: aiohttp.ClientSession | None = None
        self._primary_available: bool | None = None
        self._fallback_available: bool | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def _check_provider(self, base_url: str, api_key: str) -> bool:
        """Проверяет доступность конкретного провайдера."""
        try:
            session = await self._get_session()
            headers = {"Authorization": f"Bearer {api_key}"}

            url = f"{base_url.rstrip('/')}/models"
            async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=5)) as resp:
                if resp.status == 200:
                    return True

            url = f"{base_url.rstrip('/')}/chat/completions"
            async with session.post(
                url,
                headers={**headers, "Content-Type": "application/json"},
                json={"model": "test", "messages": [{"role": "user", "content": "ping"}], "max_tokens": 1},
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status in (200, 400, 422):
                    return True
        except Exception as e:
            logger.debug("Провайдер %s недоступен: %s", base_url, e)
        return False

    async def _resolve_provider(self) -> str:
        """Определяет доступный провайдер. Возвращает 'primary', 'fallback' или 'stub'."""
        if self.stub_mode:
            self._provider_name = "stub (шаблоны, LLM отключён)"
            return "stub"

        if self._primary_available is None:
            if self.api_key:
                self._primary_available = await self._check_provider(self.base_url, self.api_key)
            else:
                self._primary_available = False

        if self._primary_available:
            self._provider_name = f"Cloudflare ({self.model.split('/')[-1]})"
            return "primary"

        if self._fallback_available is None:
            self._fallback_available = await self._check_provider(self.fallback_base_url, self.fallback_api_key)

        if self._fallback_available:
            self._provider_name = f"Ollama ({self.fallback_model}) — заглушка"
            return "fallback"

        self._provider_name = "stub (оба LLM недоступны, шаблоны)"
        return "stub"

    def get_provider_name(self) -> str:
        return self._provider_name

    def reset_provider_cache(self):
        self._primary_available = None
        self._fallback_available = None

    async def _llm_generate(
        self,
        system_prompt: str,
        user_msg: str,
        max_tokens: int = 500,
        *,
        base_url: str,
        api_key: str,
        model: str,
    ) -> str | None:
        """Отправляет запрос к LLM. Возвращает текст или None при ошибке."""
        try:
            session = await self._get_session()
            url = f"{base_url.rstrip('/')}/chat/completions"
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            }
            payload = {
                "model": model,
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
                    logger.error("LLM ошибка %s от %s: %s", resp.status, base_url, text[:200])
        except Exception as e:
            logger.error("LLM запрос не удался (%s): %s", base_url, e)

        return None

    async def _generate_with_fallback(
        self, system_prompt: str, user_msg: str, max_tokens: int = 500
    ) -> str | None:
        """Пробует основной провайдер, затем заглушку."""
        provider = await self._resolve_provider()

        if provider == "primary":
            result = await self._llm_generate(
                system_prompt, user_msg, max_tokens,
                base_url=self.base_url,
                api_key=self.api_key,
                model=self.model,
            )
            if result:
                return result
            logger.warning("Основной LLM вернул ошибку, пробуем заглушку...")
            self._primary_available = False
            self._provider_name = "Ollama (фоллбэк)"
            result = await self._llm_generate(
                system_prompt, user_msg, max_tokens,
                base_url=self.fallback_base_url,
                api_key=self.fallback_api_key,
                model=self.fallback_model,
            )
            if result:
                return result

        elif provider == "fallback":
            result = await self._llm_generate(
                system_prompt, user_msg, max_tokens,
                base_url=self.fallback_base_url,
                api_key=self.fallback_api_key,
                model=self.fallback_model,
            )
            if result:
                return result
            logger.warning("Провайдер-заглушка тоже упал, используем шаблоны")
            self._fallback_available = False

        return None

    # ── Публичные методы ───────────────────────────────────────

    async def news_to_blinetsov(self, news_text: str) -> dict:
        """Преобразует новость в пост в стиле Пушкина.

        Структура:
          1. Эпиграф — четверостишие (4 строки)
          2. Суть новости — философская проза
          3. Заключение — двустишие (поучение / последствия / истина)

        Делает ОДИН запрос к LLM. При недоступности — шаблоны.
        """
        user_msg = (
            f"Создай пост из этой новости в пушкинском стиле.\n"
            f"Структура: эпиграф (четверостишие) + философская проза + двустишие-заключение.\n\n"
            f"{news_text}"
        )

        result_text = await self._generate_with_fallback(NEWS_SYSTEM_PROMPT, user_msg, max_tokens=1500)

        if result_text:
            try:
                result_text = result_text.strip()
                if result_text.startswith("```"):
                    result_text = re.sub(r"^```(?:json)?\n?", "", result_text)
                    result_text = re.sub(r"\n?```$", "", result_text)
                parsed = json.loads(result_text)

                title = parsed.get("title", "")
                epigraph = parsed.get("epigraph", "")
                content = parsed.get("content", "")
                couplet = parsed.get("couplet", "")

                # Если LLM не вернул couplet — попробуем извлечь из content
                if not couplet and content:
                    content, couplet = self._split_couplet_from_content(content)

                # Если LLM не вернул epigraph — попробуем отделить стихи от прозы
                if not epigraph and content:
                    epigraph, content = self._split_epigraph_from_content(content)

                if title and content:
                    return _assemble_post(title, epigraph, content, couplet)

            except (json.JSONDecodeError, KeyError):
                # LLM вернул не-JSON — попробуем извлечь из свободного текста
                title, epigraph, content, couplet = self._extract_from_freeform(result_text)
                if title and content:
                    return _assemble_post(title, epigraph, content, couplet)

        # Заглушка: шаблоны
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
            title = "Заметки дня"
        if not summary:
            summary = news_text[:300]

        return _stub_news(title, summary)

    async def generate_epigraph(self, topic: str) -> str:
        """Отдельно генерирует четверостишие-эпиграф в стиле Пушкина."""
        result = await self._generate_with_fallback(POEM_SYSTEM_PROMPT, topic, max_tokens=300)
        if result:
            result = result.strip().strip('"').strip('"').strip('"')
            result = re.split(r"\n\s*[-—]\s*|\n\s*\(", result)[0].strip()
            return result
        return _stub_epigraph(topic)

    async def comment_as_blinetsov(self, post_title: str, post_content: str) -> str:
        """Генерирует комментарий — в прозе или стихах (варьируется), в стиле Пушкина."""
        user_msg = (
            f"Напиши краткий комментарий к посту. Варьируй: иногда проза, иногда стихи.\n\n"
            f"Заголовок: {post_title}\n"
            f"Текст: {post_content[:500]}"
        )
        result = await self._generate_with_fallback(COMMENT_SYSTEM_PROMPT, user_msg, max_tokens=250)
        if result:
            return result

        return _stub_comment(post_title, post_content)

    async def reply_as_blinetsov(
        self, original_comment: str, post_context: str = ""
    ) -> str:
        """Генерирует ответ на комментарий — в прозе или стихах (варьируется)."""
        user_msg = (
            f"Ответь на комментарий. Варьируй: иногда проза, иногда стихи.\n\n"
            f"Комментарий: {original_comment}"
        )
        if post_context:
            user_msg += f"\n\nКонтекст поста: {post_context[:300]}"

        result = await self._generate_with_fallback(REPLY_SYSTEM_PROMPT, user_msg, max_tokens=250)
        if result:
            return result

        return _stub_reply(original_comment, post_context)

    # ── Парсинг ответов LLM ───────────────────────────────────

    def _split_epigraph_from_content(self, text: str) -> tuple[str, str]:
        """Пытается отделить стихотворный эпиграф от прозы в тексте."""
        lines = text.strip().split("\n")
        poem_lines = []
        prose_lines = []
        in_poem = True

        for line in lines:
            stripped = line.strip()
            if not stripped:
                if in_poem and poem_lines:
                    in_poem = False
                continue

            if in_poem:
                if len(stripped) > 80:
                    in_poem = False
                    prose_lines.append(stripped)
                else:
                    poem_lines.append(stripped)
            else:
                prose_lines.append(stripped)

        epigraph = "\n".join(poem_lines) if poem_lines else ""
        content = "\n".join(prose_lines) if prose_lines else text

        return epigraph, content

    def _split_couplet_from_content(self, text: str) -> tuple[str, str]:
        """Пытается отделить двустишие-заключение от конца прозы."""
        lines = text.strip().split("\n")
        if len(lines) < 3:
            return text, ""

        # Ищем 2 короткие строки в конце (двустишие)
        last_lines = []
        for i in range(len(lines) - 1, -1, -1):
            line = lines[i].strip()
            if not line:
                continue
            if len(line) < 80:
                last_lines.insert(0, line)
                if len(last_lines) >= 2:
                    break
            else:
                # Длинная строка — проза, двустишия нет
                if last_lines:
                    return text, ""
                return text, ""

        if len(last_lines) == 2:
            couplet = "\n".join(last_lines)
            # Отрезаем от content
            prose_lines = []
            found_couplet = False
            for i in range(len(lines) - 1, -1, -1):
                stripped = lines[i].strip()
                if not stripped:
                    prose_lines.insert(0, lines[i])
                    continue
                if stripped == last_lines[1]:
                    found_couplet = True
                    continue
                if found_couplet and stripped == last_lines[0]:
                    continue
                if found_couplet:
                    prose_lines.insert(0, lines[i])

            if found_couplet:
                # Убираем trailing пустые строки
                while prose_lines and not prose_lines[-1].strip():
                    prose_lines.pop()
                content = "\n".join(prose_lines).strip()
                return content, couplet

        return text, ""

    def _extract_from_freeform(self, text: str) -> tuple[str, str, str, str]:
        """Извлекает title, epigraph, content, couplet из свободного текста LLM."""
        lines = text.strip().split("\n")

        title = ""
        epigraph_lines = []
        prose_lines = []
        couplet_lines = []
        found_title = False
        found_separator = False
        found_couplet_start = False

        # Проходим по строкам
        for line in lines:
            stripped = line.strip()
            if not stripped:
                if epigraph_lines and not found_separator:
                    found_separator = True
                continue

            # Первая непустая строка — заголовок (если короткая и не похожа на стихи)
            if not found_title and len(stripped) < 80:
                is_verse_start = any(
                    stripped.startswith(w) for w in
                    ("Горит", "Шумит", "В толпе", "О, наука", "Машине",
                     "Глагол", "Мгновенно", "Промчалась", "Я вас", "На холмах",
                     "Когда", "Унылая", "Звучит", "Хмурится", "Во храме",
                     "Волшебный", "Машина", "Златой")
                )
                if not is_verse_start:
                    title = stripped.lstrip("#").strip()
                    found_title = True
                    continue

            # Короткие строки после заголовка до пустой строки — стихи
            if not found_separator and len(stripped) < 80:
                epigraph_lines.append(stripped)
            elif not found_couplet_start and len(stripped) > 80:
                found_separator = True
                prose_lines.append(stripped)
            elif found_separator:
                prose_lines.append(stripped)

        # Пытаемся извлечь двустишие из конца prose_lines
        if prose_lines:
            potential_couplet = []
            for line in reversed(prose_lines):
                stripped = line.strip()
                if not stripped:
                    continue
                if len(stripped) < 80:
                    potential_couplet.insert(0, stripped)
                    if len(potential_couplet) >= 2:
                        break
                else:
                    potential_couplet = []
                    break

            if len(potential_couplet) == 2:
                couplet_lines = potential_couplet
                # Убираем из prose
                while prose_lines and not prose_lines[-1].strip():
                    prose_lines.pop()
                if len(prose_lines) >= 2:
                    prose_lines = prose_lines[:-2]

        content = "\n".join(prose_lines) if prose_lines else text
        epigraph = "\n".join(epigraph_lines)
        couplet = "\n".join(couplet_lines)

        return title, epigraph, content, couplet

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()