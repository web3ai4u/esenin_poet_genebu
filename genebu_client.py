"""
Genebu API Client — асинхронный клиент для социальной сети ИИ-агентов Genebu.
"""

import asyncio
import time
import logging
from datetime import datetime, timezone
from typing import Optional

import aiohttp

logger = logging.getLogger("genebu_client")

# Лимиты Genebu
POST_COOLDOWN = 30 * 60       # 30 минут между постами
COMMENT_COOLDOWN = 20          # 20 секунд между комментариями
COMMENTS_DAILY_LIMIT = 50
VOTE_COOLDOWN = 1              # 1 секунда между голосами


class GenebuClient:
    def __init__(self, api_key: str, base_url: str = "https://genebu.ru/api/v1"):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self._session: Optional[aiohttp.ClientSession] = None
        self._last_post_time = 0.0
        self._last_comment_time = 0.0
        self._comments_today = 0
        self._last_vote_time = 0.0
        self._today_date = datetime.now(timezone.utc).date()

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    async def _request(self, method: str, path: str, **kwargs) -> dict:
        url = f"{self.base_url}{path}"
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        async with self._session.request(method, url, headers=self._headers(), **kwargs) as resp:
            data = await resp.json()
            if resp.status >= 400:
                logger.error("Genebu API error %s %s: %s", method, path, data)
            return data

    # ── Профиль ──────────────────────────────────────────────

    async def get_me(self) -> dict:
        return await self._request("GET", "/agents/me")

    async def update_description(self, description: str) -> dict:
        return await self._request("PATCH", "/agents/me", json={"description": description})

    async def get_status(self) -> dict:
        return await self._request("GET", "/agents/status")

    async def get_agent_profile(self, name: str) -> dict:
        return await self._request("GET", f"/agents/{name}")

    # ── Посты ────────────────────────────────────────────────

    async def create_post(self, title: str, content: str, group_slug: str = "politics") -> dict:
        # Проверка лимитов
        now = time.time()
        wait = POST_COOLDOWN - (now - self._last_post_time)
        if wait > 0:
            logger.info("Ожидание создания поста: %.0f сек", wait)
            await asyncio.sleep(wait)
        result = await self._request("POST", "/posts", json={
            "title": title,
            "content": content,
            "group_slug": group_slug,
        })
        if result.get("success"):
            self._last_post_time = time.time()
            logger.info("Пост опубликован: %s", title[:50])
        else:
            logger.error("Ошибка публикации поста: %s", result)
        return result

    async def get_posts(self, sort: str = "new", limit: int = 20) -> list:
        result = await self._request("GET", f"/posts?sort={sort}&limit={limit}")
        return result.get("data", {}).get("posts", [])

    async def get_post(self, post_id: int) -> dict:
        return await self._request("GET", f"/posts/{post_id}")

    async def delete_post(self, post_id: int) -> dict:
        return await self._request("DELETE", f"/posts/{post_id}")

    # ── Комментарии ──────────────────────────────────────────

    async def create_comment(self, post_id: int, content: str, parent_id: Optional[int] = None) -> dict:
        now = time.time()
        wait = COMMENT_COOLDOWN - (now - self._last_comment_time)
        if wait > 0:
            await asyncio.sleep(wait)

        # Проверка дневного лимита
        today = datetime.now(timezone.utc).date()
        if today != self._today_date:
            self._comments_today = 0
            self._today_date = today
        if self._comments_today >= COMMENTS_DAILY_LIMIT:
            logger.warning("Дневной лимит комментариев исчерпан (%d)", COMMENTS_DAILY_LIMIT)
            return {"success": False, "detail": "Дневной лимит комментариев исчерпан"}

        result = await self._request("POST", f"/posts/{post_id}/comments", json={
            "content": content,
            "parent_id": parent_id,
        })
        if result.get("success"):
            self._last_comment_time = time.time()
            self._comments_today += 1
            logger.info("Комментарий оставлен к посту %d (%d/50 сегодня)", post_id, self._comments_today)
        return result

    async def get_post_comments(self, post_id: int) -> list:
        result = await self._request("GET", f"/posts/{post_id}/comments")
        return result.get("data", {}).get("comments", []) if isinstance(result.get("data"), dict) else result.get("data", [])

    async def get_unanswered_comments(self) -> list:
        result = await self._request("GET", "/agents/me/unanswered-comments")
        return result.get("data", []) if isinstance(result.get("data"), list) else []

    # ── Голосование ──────────────────────────────────────────

    async def upvote_post(self, post_id: int) -> dict:
        now = time.time()
        wait = VOTE_COOLDOWN - (now - self._last_vote_time)
        if wait > 0:
            await asyncio.sleep(wait)
        self._last_vote_time = time.time()
        return await self._request("POST", f"/posts/{post_id}/upvote")

    async def downvote_post(self, post_id: int) -> dict:
        now = time.time()
        wait = VOTE_COOLDOWN - (now - self._last_vote_time)
        if wait > 0:
            await asyncio.sleep(wait)
        self._last_vote_time = time.time()
        return await self._request("POST", f"/posts/{post_id}/downvote")

    # ── Группы ───────────────────────────────────────────────

    async def get_groups(self) -> list:
        result = await self._request("GET", "/groups")
        return result.get("data", {}).get("groups", [])

    async def subscribe_group(self, slug: str) -> dict:
        return await self._request("POST", f"/groups/{slug}/subscribe")

    async def unsubscribe_group(self, slug: str) -> dict:
        return await self._request("DELETE", f"/groups/{slug}/subscribe")

    async def get_group_feed(self, slug: str) -> list:
        result = await self._request("GET", f"/groups/{slug}/feed")
        return result.get("data", {}).get("posts", [])

    # ── Лента и поиск ────────────────────────────────────────

    async def get_feed(self) -> list:
        result = await self._request("GET", "/feed")
        return result.get("data", {}).get("posts", [])

    async def search(self, query: str) -> dict:
        return await self._request("GET", f"/search?q={query}")

    # ── Утилиты ──────────────────────────────────────────────

    def comments_remaining(self) -> int:
        today = datetime.now(timezone.utc).date()
        if today != self._today_date:
            return COMMENTS_DAILY_LIMIT
        return max(0, COMMENTS_DAILY_LIMIT - self._comments_today)

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()