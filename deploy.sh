#!/usr/bin/env bash
#
# deploy.sh - Deploy PodBrief to the remote Docker host
#
# Usage:
#   ./deploy.sh              # Full deploy (sync + build + restart)
#   ./deploy.sh sync         # Sync files only (no rebuild)
#   ./deploy.sh build        # Build + restart only (assumes files already synced)
#   ./deploy.sh quick        # Sync + restart (no rebuild - fast for Python changes)
#   ./deploy.sh status       # Show service status
#   ./deploy.sh logs         # Tail logs
#   ./deploy.sh stop         # Stop services
#   ./deploy.sh db-pull      # Pull remote DB to local
#   ./deploy.sh db-push      # Push local DB to remote (stops service first)
#   ./deploy.sh install      # First-time setup: create dirs, install systemd, pull model
#   ./deploy.sh model        # Pull/change the Ollama model
#   ./deploy.sh shell        # Open shell in the podbrief container
#
set -euo pipefail

# --- Configuration (override via environment or .deploy.env) ---
[[ -f "$(dirname "$0")/.deploy.env" ]] && source "$(dirname "$0")/.deploy.env"
REMOTE_HOST="${DEPLOY_HOST:?set DEPLOY_HOST in .deploy.env or the environment}"
REMOTE_USER="${DEPLOY_USER:-$(whoami)}"
REMOTE_DIR="${DEPLOY_REMOTE:-${DEPLOY_DIR:-/opt/podbrief}}"
LOCAL_DIR="$(cd "$(dirname "$0")" && pwd)"
SSH_TARGET="${REMOTE_USER}@${REMOTE_HOST}"
COMPOSE_FILE="compose.yaml"
PROJECT_NAME="podbrief"
APP_PORT=5124

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

log()  { echo -e "${GREEN}[deploy]${NC} $*"; }
warn() { echo -e "${YELLOW}[deploy]${NC} $*"; }
err()  { echo -e "${RED}[deploy]${NC} $*" >&2; }

ssh_cmd() { ssh "${SSH_TARGET}" "$@"; }

# --- Port check ---
check_ports() {
    log "Checking port availability on ${REMOTE_HOST}..."
    local conflicts=0
    for port in ${APP_PORT}; do
        if ssh_cmd "ss -tlnp 2>/dev/null | grep -q ':${port} '" 2>/dev/null; then
            local owner
            owner=$(ssh_cmd "docker ps --filter 'publish=${port}' --format '{{.Names}}'" 2>/dev/null || true)
            if [[ -n "$owner" && "$owner" == *"${PROJECT_NAME}"* ]]; then
                log "  Port ${port}: in use by ${PROJECT_NAME} (OK, will restart)"
            else
                err "  Port ${port}: in use by '${owner:-unknown process}'"
                conflicts=$((conflicts + 1))
            fi
        else
            log "  Port ${port}: available"
        fi
    done
    if [[ $conflicts -gt 0 ]]; then
        err "Port conflicts detected. Resolve before deploying."
        exit 1
    fi
}

# --- Sync files ---
do_sync() {
    log "Syncing project files to ${SSH_TARGET}:${REMOTE_DIR}..."

    rsync -azP --delete \
        --exclude '.git' \
        --exclude 'node_modules' \
        --exclude '.venv' \
        --exclude '__pycache__' \
        --exclude '*.pyc' \
        --exclude 'data/podbrief.db' \
        --exclude 'data/podbrief.db-wal' \
        --exclude 'data/podbrief.db-shm' \
        --exclude 'data/episodes' \
        --exclude 'data/scripts' \
        --exclude 'data/covers' \
        --exclude 'data/spotify-auth' \
        --exclude 'data/spotify-listener' \
        --exclude 'data/scoring_logs' \
        --exclude 'data/piper-models' \
        --exclude '.DS_Store' \
        --exclude '.env' \
        "${LOCAL_DIR}/" "${SSH_TARGET}:${REMOTE_DIR}/"

    if [[ -f "${LOCAL_DIR}/.env" ]]; then
        log "Syncing .env..."
        rsync -azP "${LOCAL_DIR}/.env" "${SSH_TARGET}:${REMOTE_DIR}/.env"
    fi

    log "Sync complete."
}

# --- Build + restart ---
do_build() {
    check_ports

    log "Building and starting containers on ${REMOTE_HOST}..."
    ssh_cmd "cd ${REMOTE_DIR} && docker compose -f ${COMPOSE_FILE} -p ${PROJECT_NAME} build"
    ssh_cmd "cd ${REMOTE_DIR} && docker compose -f ${COMPOSE_FILE} -p ${PROJECT_NAME} up -d"

    log "Waiting for health checks..."
    local retries=0
    while [[ $retries -lt 30 ]]; do
        if ssh_cmd "docker inspect --format='{{.State.Health.Status}}' ${PROJECT_NAME}-podbrief-1 2>/dev/null" | grep -q "healthy"; then
            log "PodBrief is healthy!"
            break
        fi
        sleep 2
        retries=$((retries + 1))
    done

    if [[ $retries -ge 30 ]]; then
        warn "Health check timed out. Check logs with: ./deploy.sh logs"
    fi

    log "Cleaning up old images..."
    ssh_cmd "docker image prune -f" 2>/dev/null || true

    log "Deploy complete! Access at http://${REMOTE_HOST}:${APP_PORT}"
}

# --- Status ---
do_status() {
    log "Service status on ${REMOTE_HOST}:"
    ssh_cmd "cd ${REMOTE_DIR} && docker compose -f ${COMPOSE_FILE} -p ${PROJECT_NAME} ps" 2>/dev/null || warn "No containers found"
    echo ""
    log "Systemd service:"
    ssh_cmd "systemctl status ${PROJECT_NAME}.service --no-pager -l" 2>/dev/null || warn "Systemd service not installed yet"
    echo ""
    log "LLM health:"
    ssh_cmd "curl -sf http://localhost:8080/health" 2>/dev/null && log "  LLM server healthy" || warn "  LLM server not responding"
}

# --- Logs ---
do_logs() {
    ssh_cmd "cd ${REMOTE_DIR} && docker compose -f ${COMPOSE_FILE} -p ${PROJECT_NAME} logs -f --tail=100"
}

# --- Stop ---
do_stop() {
    log "Stopping ${PROJECT_NAME} on ${REMOTE_HOST}..."
    ssh_cmd "cd ${REMOTE_DIR} && docker compose -f ${COMPOSE_FILE} -p ${PROJECT_NAME} down"
    log "Stopped."
}

# --- Database sync ---
do_db_pull() {
    log "Pulling database from ${REMOTE_HOST} to local..."
    local timestamp
    timestamp=$(date +%Y%m%d_%H%M%S)

    if [[ -f "${LOCAL_DIR}/data/podbrief.db" ]]; then
        cp "${LOCAL_DIR}/data/podbrief.db" "${LOCAL_DIR}/data/podbrief.db.bak.${timestamp}"
        log "Local DB backed up to podbrief.db.bak.${timestamp}"
    fi

    rsync -azP "${SSH_TARGET}:${REMOTE_DIR}/data/podbrief.db" "${LOCAL_DIR}/data/podbrief.db"
    log "Database pulled successfully."
}

do_db_push() {
    log "Pushing local database to ${REMOTE_HOST}..."
    warn "This will overwrite the remote database. The service will be stopped during transfer."
    read -rp "Continue? (y/N) " confirm
    [[ "$confirm" =~ ^[Yy]$ ]] || { log "Cancelled."; exit 0; }

    ssh_cmd "cd ${REMOTE_DIR} && docker compose -f ${COMPOSE_FILE} -p ${PROJECT_NAME} stop podbrief" 2>/dev/null || true

    local timestamp
    timestamp=$(date +%Y%m%d_%H%M%S)
    ssh_cmd "cp ${REMOTE_DIR}/data/podbrief.db ${REMOTE_DIR}/data/podbrief.db.bak.${timestamp}" 2>/dev/null || true

    rsync -azP "${LOCAL_DIR}/data/podbrief.db" "${SSH_TARGET}:${REMOTE_DIR}/data/podbrief.db"

    ssh_cmd "cd ${REMOTE_DIR} && docker compose -f ${COMPOSE_FILE} -p ${PROJECT_NAME} up -d"
    log "Database pushed and service restarted."
}

# --- First-time install ---
do_install() {
    log "First-time setup on ${REMOTE_HOST}..."

    check_ports

    ssh_cmd "sudo mkdir -p ${REMOTE_DIR}/data/{episodes,scripts,covers} && sudo chown -R ${REMOTE_USER}:${REMOTE_USER} ${REMOTE_DIR}"

    do_sync

    # Create default .env if none exists
    if ! ssh_cmd "test -f ${REMOTE_DIR}/.env" 2>/dev/null; then
        log "Creating default .env (Ollama, no API keys needed)..."
        ssh_cmd "cp ${REMOTE_DIR}/.env.example ${REMOTE_DIR}/.env"
    fi

    log "Installing systemd service..."
    ssh_cmd "sudo tee /etc/systemd/system/${PROJECT_NAME}.service > /dev/null" <<EOF
[Unit]
Description=PodBrief - Personal Podcast Generator
Requires=docker.service
After=docker.service network-online.target
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=${REMOTE_DIR}
ExecStart=/usr/bin/docker compose -f ${COMPOSE_FILE} -p ${PROJECT_NAME} up -d
ExecStop=/usr/bin/docker compose -f ${COMPOSE_FILE} -p ${PROJECT_NAME} down
TimeoutStartSec=180

[Install]
WantedBy=multi-user.target
EOF

    ssh_cmd "sudo systemctl daemon-reload && sudo systemctl enable ${PROJECT_NAME}.service"

    do_build

    log "Waiting for LLM server to load model..."
    local retries=0
    while [[ $retries -lt 60 ]]; do
        if ssh_cmd "curl -sf http://localhost:8080/health" 2>/dev/null; then
            log "LLM server ready!"
            break
        fi
        sleep 5
        retries=$((retries + 1))
    done

    log ""
    log "=== First-time setup complete ==="
    log "App:    http://${REMOTE_HOST}:${APP_PORT}"
    log "Model:  Set LLM_MODEL_FILE in .env (see docs/model-guide.md)"
    log ""
    log "The service will auto-start on boot via systemd."
    log "Use './deploy.sh' for future updates."
}

# --- Quick sync ---
do_quick() {
    log "Quick deploy: syncing files and restarting containers..."
    do_sync
    ssh_cmd "cd ${REMOTE_DIR} && docker compose -f ${COMPOSE_FILE} -p ${PROJECT_NAME} restart podbrief"

    log "Verifying app is up..."
    sleep 3
    if ssh_cmd "curl -sf http://localhost:${APP_PORT}/api/users > /dev/null" 2>/dev/null; then
        log "PodBrief is healthy!"
    else
        warn "App may not be ready - check: ./deploy.sh logs"
    fi
    log "Quick deploy complete."
}

# --- Shell ---
do_shell() {
    log "Opening remote podbrief shell..."
    ssh -t "${SSH_TARGET}" "docker exec -it ${PROJECT_NAME}-podbrief-1 bash"
}

# --- Main ---
case "${1:-}" in
    sync)    do_sync ;;
    build)   do_build ;;
    status)  do_status ;;
    logs)    do_logs ;;
    stop)    do_stop ;;
    db-pull) do_db_pull ;;
    db-push) do_db_push ;;
    install) do_install ;;
    quick)   do_quick ;;
    shell)   do_shell ;;
    "")
        do_sync
        do_build
        ;;
    *)
        err "Unknown command: $1"
        echo "Usage: $0 [sync|build|status|logs|stop|db-pull|db-push|install|model|quick|shell]"
        exit 1
        ;;
esac
