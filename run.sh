#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════
#  SocialEvolver — Watchdog с автозапуском
#  Автоматически перезапускает бота при падении.
#  Запуск:  bash run.sh            (фон, с логами)
#  Статус:  bash run.sh status
#  Стоп:    bash run.sh stop
#  Логи:    tail -f bot.log
# ═══════════════════════════════════════════════════════════════

set -euo pipefail

BOT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="$BOT_DIR/.venv"
PYTHON="$VENV_DIR/bin/python3"
BOT_SCRIPT="$BOT_DIR/bot.py"
LOG_FILE="$BOT_DIR/bot.log"
PID_FILE="$BOT_DIR/bot.pid"
WATCHDOG_PID_FILE="$BOT_DIR/watchdog.pid"

# Пауза между перезапусками (секунды)
RESTART_DELAY=5
# Максимум рестартов за RESTART_WINDOW секунд (защита от флуда)
MAX_RESTARTS=10
RESTART_WINDOW=300

# ── Цвета ─────────────────────────────────────────────────────
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

log_info()  { echo -e "${GREEN}[INFO]${NC}  $(date '+%H:%M:%S') $*"; }
log_warn()  { echo -e "${YELLOW}[WARN]${NC}  $(date '+%H:%M:%S') $*"; }
log_error() { echo -e "${RED}[ERROR]${NC} $(date '+%H:%M:%S') $*"; }

# ── Проверки ──────────────────────────────────────────────────
check_env() {
    if [[ ! -f "$BOT_DIR/.env" ]]; then
        log_error "Файл .env не найден!"
        exit 1
    fi
    if [[ ! -d "$VENV_DIR" ]]; then
        log_info "Создаю виртуальное окружение..."
        python3 -m venv "$VENV_DIR"
        "$VENV_DIR/bin/pip" install -r "$BOT_DIR/requirements.txt" --quiet
    fi
    if [[ ! -x "$PYTHON" ]]; then
        log_error "Python не найден: $PYTHON"
        exit 1
    fi
}

# ── Убить процессы ───────────────────────────────────────────
stop_all() {
    local stopped=0
    if [[ -f "$PID_FILE" ]]; then
        local pid
        pid=$(cat "$PID_FILE" 2>/dev/null || echo "")
        if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
            kill "$pid" 2>/dev/null
            log_info "Бот (PID $pid) остановлен"
            stopped=1
        fi
        rm -f "$PID_FILE"
    fi
    if [[ -f "$WATCHDOG_PID_FILE" ]]; then
        local wpid
        wpid=$(cat "$WATCHDOG_PID_FILE" 2>/dev/null || echo "")
        if [[ -n "$wpid" ]] && kill -0 "$wpid" 2>/dev/null; then
            kill "$wpid" 2>/dev/null
            log_info "Watchdog (PID $wpid) остановлен"
            stopped=1
        fi
        rm -f "$WATCHDOG_PID_FILE"
    fi
    # Убить любые зависшие процессы bot.py
    pkill -f "python3.*bot.py" 2>/dev/null && stopped=1
    if [[ $stopped -eq 0 ]]; then
        log_info "Ничего не запущено"
    fi
}

# ── Статус ───────────────────────────────────────────────────
show_status() {
    echo ""
    echo -e "${CYAN}═══ SocialEvolver / Блинецов — Статус ═══${NC}"
    echo ""

    local bot_running=0
    local watchdog_running=0
    local bot_pid=""
    local watchdog_pid=""

    if [[ -f "$WATCHDOG_PID_FILE" ]]; then
        watchdog_pid=$(cat "$WATCHDOG_PID_FILE" 2>/dev/null || echo "")
        if [[ -n "$watchdog_pid" ]] && kill -0 "$watchdog_pid" 2>/dev/null; then
            watchdog_running=1
        fi
    fi

    if [[ -f "$PID_FILE" ]]; then
        bot_pid=$(cat "$PID_FILE" 2>/dev/null || echo "")
        if [[ -n "$bot_pid" ]] && kill -0 "$bot_pid" 2>/dev/null; then
            bot_running=1
        fi
    fi

    # Watchdog
    if [[ $watchdog_running -eq 1 ]]; then
        echo -e "  Watchdog:  ${GREEN}АКТИВЕН${NC} (PID $watchdog_pid)"
    else
        echo -e "  Watchdog:  ${RED}ОСТАНОВЛЕН${NC}"
    fi

    # Bot
    if [[ $bot_running -eq 1 ]]; then
        local uptime
        uptime=$(ps -o etimes= -p "$bot_pid" 2>/dev/null | tr -d ' ' || echo "?")
        if [[ "$uptime" != "?" ]] && [[ "$uptime" -gt 0 ]]; then
            local mins=$((uptime / 60))
            local secs=$((uptime % 60))
            echo -e "  Бот:       ${GREEN}ЗАПУЩЕН${NC} (PID $bot_pid, uptime: ${mins}м ${secs}с)"
        else
            echo -e "  Бот:       ${GREEN}ЗАПУЩЕН${NC} (PID $bot_pid)"
        fi
    else
        echo -e "  Бот:       ${RED}ОСТАНОВЛЕН${NC}"
    fi

    # Последние строки лога
    echo ""
    if [[ -f "$LOG_FILE" ]]; then
        echo -e "  ${CYAN}Последние строки лога:${NC}"
        tail -5 "$LOG_FILE" | while IFS= read -r line; do
            echo "    $line"
        done
    else
        echo "  Лог-файл не найден"
    fi

    echo ""
    echo -e "${CYAN}═══════════════════════════════════════════${NC}"
    echo ""
}

# ── Основной watchdog-цикл ───────────────────────────────────
wd_log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] [watchdog] $*" >> "$LOG_FILE"
}

run_watchdog() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] [watchdog] INFO: Watchdog запущен" >> "$LOG_FILE"
    echo "$$" > "$WATCHDOG_PID_FILE"

    # Массив временных меток рестартов (для rate-limit)
    declare -a restart_times=()

    # Флаг штатной остановки watchdog (не бота)
    _WATCHDOG_STOP=0
    trap '_WATCHDOG_STOP=1; wd_log "Получен сигнал остановки. Завершаю..."; rm -f "$WATCHDOG_PID_FILE" "$PID_FILE"; exit 0' INT TERM

    while true; do
        # Запуск бота (вывод напрямую в лог-файл)
        wd_log "Запуск бота..."
        PYTHONUNBUFFERED=1 "$PYTHON" -u "$BOT_SCRIPT" >> "$LOG_FILE" 2>&1 &
        BOT_PID=$!
        echo "$BOT_PID" > "$PID_FILE"

        wd_log "Бот запущен (PID $BOT_PID)"

        # Ожидание завершения
        wait "$BOT_PID" 2>/dev/null
        EXIT_CODE=$?

        # Бот завершился
        rm -f "$PID_FILE"

        # Если watchdog получил сигнал — выходим
        if [[ $_WATCHDOG_STOP -eq 1 ]]; then
            break
        fi

        # Бот упал — перезапускаем (любой код выхода кроме 0 = упал,
        # но даже 0 при нормальном polling не бывает — значит убит извне)
        wd_log "WARN: Бот остановился (код $EXIT_CODE). Перезапуск..."

        # Rate-limit: проверяем сколько рестартов за окно
        local now
        now=$(date +%s)
        # Удаляем старые записи
        local new_times=()
        for t in "${restart_times[@]}"; do
            if [[ $((now - t)) -lt $RESTART_WINDOW ]]; then
                new_times+=("$t")
            fi
        done
        restart_times=("${new_times[@]}")
        restart_times+=("$now")

        if [[ ${#restart_times[@]} -ge $MAX_RESTARTS ]]; then
            wd_log "ERROR: Слишком много рестартов (${#restart_times[@]} за ${RESTART_WINDOW}с). Пауза 60 сек..."
            sleep 60
            restart_times=()
        fi

        wd_log "Перезапуск через ${RESTART_DELAY} сек..."
        sleep "$RESTART_DELAY"
    done

    rm -f "$WATCHDOG_PID_FILE"
}

# ── Точка входа ──────────────────────────────────────────────
cd "$BOT_DIR"

case "${1:-start}" in
    status)
        show_status
        ;;
    stop)
        stop_all
        ;;
    restart)
        stop_all
        sleep 2
        check_env
        run_watchdog
        ;;
    start|*)
        # Проверяем, не запущен ли уже
        if [[ -f "$WATCHDOG_PID_FILE" ]]; then
            existing_wpid=$(cat "$WATCHDOG_PID_FILE" 2>/dev/null || echo "")
            if [[ -n "$existing_wpid" ]] && kill -0 "$existing_wpid" 2>/dev/null; then
                log_warn "Watchdog уже запущен (PID $existing_wpid)"
                show_status
                exit 0
            fi
            rm -f "$WATCHDOG_PID_FILE"
        fi

        check_env

        # Запуск watchdog в фоне, если не на переднем плане
        if [[ -t 0 ]]; then
            log_info "Интерактивный режим (Ctrl+C для остановки)"
            trap 'log_info "Получен SIGINT — остановка..."; stop_all; exit 0' INT TERM
            run_watchdog
        else
            # Фоновый режим (через nohup или systemd)
            run_watchdog &
            echo "$!" > "$WATCHDOG_PID_FILE"
            log_info "Watchdog запущен в фоне (PID $(cat "$WATCHDOG_PID_FILE"))"
            disown 2>/dev/null || true
        fi
        ;;
esac