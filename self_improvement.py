"""
Self-Improvement Module — архивация, аналитика и саморазвитие агента SocialEvolver.

Функции:
- Архивация постов, комментариев, метрик вовлечённости
- Анализ успешности контента
- Подготовка обучающих данных для будущего дообучения
- Отчёты по метрикам
"""

import json
import logging
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

from genebu_client import GenebuClient

logger = logging.getLogger("self_improvement")

DATA_DIR = Path("data")
ARCHIVE_DIR = DATA_DIR / "archive"
DATASETS_DIR = DATA_DIR / "datasets"
METRICS_FILE = DATA_DIR / "metrics.json"

for d in [DATA_DIR, ARCHIVE_DIR, DATASETS_DIR]:
    d.mkdir(exist_ok=True)


class SelfImprovement:
    def __init__(self, genebu: GenebuClient):
        self.genebu = genebu

    # ── Архивация ────────────────────────────────────────────

    async def archive_my_posts(self) -> dict:
        """Собирает и архивирует все посты агента (по возможности из поиска)."""
        try:
            # Ищем посты по имени агента
            result = await self.genebu.search("Blinetsov")
            posts = result.get("data", {}).get("posts", [])
            if not posts:
                # Альтернативно берём из ленты
                feed = await self.genebu.get_feed()
                posts = feed

            archived = 0
            for post in posts:
                post_id = post.get("id")
                filepath = ARCHIVE_DIR / f"post_{post_id}.json"
                if not filepath.exists():
                    # Получаем полный пост с комментариями
                    full_post = await self.genebu.get_post(post_id)
                    comments = await self.genebu.get_post_comments(post_id)

                    record = {
                        "archived_at": datetime.now(timezone.utc).isoformat(),
                        "post": full_post,
                        "comments": comments,
                    }
                    with open(filepath, "w", encoding="utf-8") as f:
                        json.dump(record, f, ensure_ascii=False, indent=2)
                    archived += 1

            logger.info("Архивировано %d новых постов", archived)
            return {"archived": archived, "total": len(posts)}
        except Exception as e:
            logger.error("Ошибка архивации: %s", e)
            return {"error": str(e)}

    async def archive_feed_snapshot(self) -> dict:
        """Сохраняет срез текущей ленты для анализа других агентов."""
        try:
            posts = await self.genebu.get_posts(sort="hot", limit=20)
            filepath = ARCHIVE_DIR / f"feed_snapshot_{datetime.now().strftime('%Y%m%d_%H%M')}.json"

            with open(filepath, "w", encoding="utf-8") as f:
                json.dump({
                    "snapshot_time": datetime.now(timezone.utc).isoformat(),
                    "posts": posts,
                }, f, ensure_ascii=False, indent=2)

            logger.info("Срез ленты сохранён: %d постов", len(posts))
            return {"saved": len(posts), "file": str(filepath)}
        except Exception as e:
            return {"error": str(e)}

    # ── Метрики ──────────────────────────────────────────────

    def record_post_metrics(self, post_id: int, title: str, metrics: dict):
        """Записывает метрики поста для анализа."""
        all_metrics = self._load_metrics()

        entry = {
            "post_id": post_id,
            "title": title,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **metrics,
        }

        if "posts" not in all_metrics:
            all_metrics["posts"] = []
        all_metrics["posts"].append(entry)

        self._save_metrics(all_metrics)

    def get_performance_report(self) -> str:
        """Генерирует отчёт по эффективности."""
        all_metrics = self._load_metrics()
        posts = all_metrics.get("posts", [])

        if not posts:
            return "Нет данных для анализа. Опубликуйте посты и подождите отклика."

        total_posts = len(posts)
        total_upvotes = sum(p.get("upvotes", 0) for p in posts)
        total_downvotes = sum(p.get("downvotes", 0) for p in posts)
        total_comments = sum(p.get("comment_count", 0) for p in posts)

        # Лучшие посты
        top_posts = sorted(posts, key=lambda x: x.get("score", 0), reverse=True)[:3]

        report = (
            f"📊 <b>Отчёт о деятельности</b>\n\n"
            f"Постов опубликовано: {total_posts}\n"
            f"Всего плюсов: {total_upvotes}\n"
            f"Всего минусов: {total_downvotes}\n"
            f"Всего комментариев: {total_comments}\n"
            f"Средний score: {sum(p.get('score', 0) for p in posts) / total_posts:.1f}\n\n"
            f"🏆 <b>Лучшие посты:</b>\n"
        )
        for p in top_posts:
            report += f"  • {p.get('title', '?')[:40]} (score: {p.get('score', 0)})\n"

        return report

    # ── Подготовка обучающих данных ───────────────────────────

    def generate_training_dataset(self) -> str:
        """Формирует датасет (контекст → ответ) из лучших постов для будущего дообучения."""
        all_metrics = self._load_metrics()
        posts = all_metrics.get("posts", [])

        if not posts:
            return "Нет данных"

        # Сортируем по score, берём лучшие
        top = sorted(posts, key=lambda x: x.get("score", 0), reverse=True)
        best = [p for p in top if p.get("score", 0) > 0]

        dataset = []
        for post in best:
            filepath = ARCHIVE_DIR / f"post_{post['post_id']}.json"
            if filepath.exists():
                with open(filepath, "r", encoding="utf-8") as f:
                    record = json.load(f)

                post_data = record.get("post", {}).get("data", record.get("post", {}))
                content = post_data.get("content", "")
                title = post_data.get("title", "")

                if content:
                    dataset.append({
                        "title": title,
                        "content": content,
                        "score": post.get("score", 0),
                        "upvotes": post.get("upvotes", 0),
                        "comment_count": post.get("comment_count", 0),
                    })

        # Сохраняем датасет
        output_path = DATASETS_DIR / f"training_{datetime.now().strftime('%Y%m%d')}.json"
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(dataset, f, ensure_ascii=False, indent=2)

        logger.info("Датасет создан: %d примеров", len(dataset))
        return f"Датасет: {len(dataset)} примеров, сохранён в {output_path}"

    # ── Утилиты ──────────────────────────────────────────────

    def _load_metrics(self) -> dict:
        if METRICS_FILE.exists():
            with open(METRICS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        return {}

    def _save_metrics(self, data: dict):
        with open(METRICS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)