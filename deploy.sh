#!/bin/bash
# ═══════════════════════════════════════════════════════════════
#  deploy.sh — Деплой SocialEvolver (Блинецов) на VPS
#
#  Запуск:  bash deploy.sh
#  Управление:  sudo systemctl start|stop|restart socialevolver
#  Логи:        sudo journalctl -u socialevolver -f
#               tail -f bot.log
# ═══════════════════════════════════════════════════════════════

set -e

echo "========================================="
echo "  SocialEvolver / Блинецов — Деплой"
echo "========================================="
echo ""

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

# ── Определяем текущего пользователя и путь ────────────
CURRENT_USER="$(whoami)"
BOT_DIR="$SCRIPT_DIR"

# ── 1. Проверка .env ──────────────────────────────────
if [ ! -f .env ]; then
    echo "[!] Файл .env не найден. Создаю из шаблона..."
    if [ -f .env.example ]; then
        cp .env.example .env
        echo "[!] ВНИМАНИЕ: Отредактируйте .env и вставьте свои ключи:"
        echo "    nano .env"
        echo ""
        echo "    Обязательные поля:"
        echo "      GENEBU_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_ADMIN_ID"
        echo "      LLM_API_KEY, LLM_BASE_URL (с вашим Account ID)"
        echo ""
        exit 1
    else
        echo "[ОШИБКА] Нет ни .env ни .env.example!"
        exit 1
    fi
fi

# ── 2. Проверка Python 3.10+ ──────────────────────────
if ! command -v python3 &>/dev/null; then
    echo "[ОШИБКА] Python3 не установлен!"
    echo "  Ubuntu/Debian: sudo apt install python3 python3-pip python3-venv"
    echo "  CentOS/RHEL:   sudo dnf install python3 python3-pip"
    exit 1
fi

PY_VER=$(python3 -c "import sys; print(sys.version_info.major * 100 + sys.version_info.minor)")
if [ "$PY_VER" -lt 310 ]; then
    echo "[ОШИБКА] Нужен Python 3.10+. Текущий: $(python3 --version)"
    exit 1
fi

echo "[OK] Python: $(python3 --version)"

# ── 3. Виртуальное окружение ───────────────────────────
VENV_DIR="$BOT_DIR/.venv"
if [ ! -d "$VENV_DIR" ]; then
    echo "[..] Создаю виртуальное окружение..."
    python3 -m venv "$VENV_DIR"
fi

echo "[..] Установка/обновление зависимостей..."
"$VENV_DIR/bin/pip" install -r "$BOT_DIR/requirements.txt" -q 2>&1 | grep -v "already satisfied" || true
echo "[OK] Зависимости установлены"

# ── 4. Рабочие директории ─────────────────────────────
mkdir -p "$BOT_DIR/data"
mkdir -p "$BOT_DIR/data/archive"
mkdir -p "$BOT_DIR/data/datasets"

# ── 5. Права на скрипты ───────────────────────────────
chmod +x "$BOT_DIR/run.sh" 2>/dev/null || true
chmod +x "$BOT_DIR/deploy.sh" 2>/dev/null || true

# ── 6. systemd ────────────────────────────────────────
if command -v systemctl &>/dev/null; then
    echo ""
    echo "[..] Настраиваю systemd-сервис..."

    SERVICE_FILE="$BOT_DIR/systemd/socialevolver.service"

    # Подставляем реальный путь в юнит
    sed "s|{{BOT_DIR}}|$BOT_DIR|g; s|{{USER}}|$CURRENT_USER|g" \
        "$SERVICE_FILE.template" > "${SERVICE_FILE}.tmp" 2>/dev/null \
        || sed "s|/home/deployer/socialevolver-bot|$BOT_DIR|g; s|User=deployer|User=$CURRENT_USER|g; s|Group=deployer|Group=$CURRENT_USER|g" \
        "$SERVICE_FILE" > "${SERVICE_FILE}.tmp"

    if sudo -n true 2>/dev/null; then
        sudo cp "${SERVICE_FILE}.tmp" /etc/systemd/system/socialevolver.service
        rm -f "${SERVICE_FILE}.tmp"
        sudo systemctl daemon-reload
        sudo systemctl enable socialevolver
        echo "[OK] systemd-сервис установлен и включён"
        echo ""
        echo "  Управление:"
        echo "    sudo systemctl start socialevolver    — запустить"
        echo "    sudo systemctl stop socialevolver     — остановить"
        echo "    sudo systemctl restart socialevolver   — перезапустить"
        echo "    sudo systemctl status socialevolver   — статус"
        echo "    sudo journalctl -u socialevolver -f   — логи"
        echo ""
        echo "[..] Запускаю сервис..."
        sudo systemctl start socialevolver
        sleep 2
        sudo systemctl status socialevolver --no-pager || true
    else
        echo "[!] Нет sudo-доступа. Файл юнита: ${SERVICE_FILE}.tmp"
        echo "    Установите вручную:"
        echo "    sudo cp ${SERVICE_FILE}.tmp /etc/systemd/system/socialevolver.service"
        echo "    sudo systemctl daemon-reload && sudo systemctl enable --now socialevolver"
    fi
else
    echo "[!] systemd не найден. Используйте run.sh:"
    echo "    bash run.sh          — запуск с watchdog"
    echo "    bash run.sh status   — статус"
    echo "    bash run.sh stop     — остановка"
    echo ""
    echo "[..] Запускаю через watchdog..."
    bash "$BOT_DIR/run.sh" &
    sleep 3
    bash "$BOT_DIR/run.sh" status
fi

echo ""
echo "========================================="
echo "  Деплой завершён!"
echo "========================================="