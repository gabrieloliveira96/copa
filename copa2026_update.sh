#!/bin/bash
# ─────────────────────────────────────────────────────────────
# update.sh — Sincroniza dados da Copa 2026 com o repositório
# público openfootball/worldcup.json
# Rodar manualmente ou via cron: */30 * * * * /caminho/update.sh
# ─────────────────────────────────────────────────────────────

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="$SCRIPT_DIR/data"
REPO_URL="https://github.com/openfootball/worldcup.json.git"
REPO_DIR="$SCRIPT_DIR/worldcup.json"
LOG="$SCRIPT_DIR/update.log"
TIMESTAMP=$(date '+%Y-%m-%d %H:%M:%S')

log() { echo "[$TIMESTAMP] $1" | tee -a "$LOG"; }

mkdir -p "$DATA_DIR"

# Clona na primeira vez, faz pull nas seguintes
if [ ! -d "$REPO_DIR/.git" ]; then
  log "Clonando repositório pela primeira vez..."
  git clone "$REPO_URL" "$REPO_DIR" >> "$LOG" 2>&1
  CHANGED=true
else
  log "Atualizando repositório..."
  cd "$REPO_DIR"
  BEFORE=$(git rev-parse HEAD)
  git pull origin master >> "$LOG" 2>&1
  AFTER=$(git rev-parse HEAD)
  if [ "$BEFORE" != "$AFTER" ]; then
    log "✅ Novos dados detectados! ($BEFORE → $AFTER)"
    CHANGED=true
  else
    log "ℹ️  Sem mudanças desde a última verificação."
    CHANGED=false
  fi
fi

# Copia os JSONs para a pasta data/
if [ "$CHANGED" = true ]; then
  log "Copiando arquivos JSON..."
  cp "$REPO_DIR/2026/worldcup.json"        "$DATA_DIR/worldcup.json"
  cp "$REPO_DIR/2026/worldcup.groups.json" "$DATA_DIR/worldcup.groups.json" 2>/dev/null || true
  cp "$REPO_DIR/2026/worldcup.teams.json"  "$DATA_DIR/worldcup.teams.json"  2>/dev/null || true
  cp "$REPO_DIR/2026/worldcup.squads.json" "$DATA_DIR/worldcup.squads.json" 2>/dev/null || true

  # Gera metadata com timestamp da última atualização
  cat > "$DATA_DIR/meta.json" << METAEOF
{
  "last_updated": "$TIMESTAMP",
  "commit": "$(cd "$REPO_DIR" && git rev-parse --short HEAD)",
  "commit_message": "$(cd "$REPO_DIR" && git log -1 --pretty=%s)"
}
METAEOF

  log "✅ Dados atualizados em $DATA_DIR"
else
  log "Nenhuma cópia necessária."
fi
