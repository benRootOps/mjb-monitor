#!/usr/bin/env bash
# Test de bout en bout de MJB Monitor Agent (vraie stack Docker).
# Usage : scripts/e2e.sh {up|check|reload|down|reset|all}
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

CONFIG="${CONFIG:-config/test.yaml}"
TARGET_HOST="${TARGET_HOST:-host.docker.internal}"
TARGET_PORT="${TARGET_PORT:-9100}"
export GRAFANA_PORT="${GRAFANA_PORT:-3001}"
export PROMETHEUS_PORT="${PROMETHEUS_PORT:-9090}"
export GRAFANA_ADMIN_PASSWORD="${GRAFANA_ADMIN_PASSWORD:-test-password-local}"
export MJB_ENV_FILE=""   # le test ne lit jamais ton vrai .env

PROM_URL="http://127.0.0.1:${PROMETHEUS_PORT}"
GRAFANA_URL="http://127.0.0.1:${GRAFANA_PORT}"
CLI=(python3 -m cli.main --config "$CONFIG")

log()  { printf '==> %s\n' "$*"; }
warn() { printf 'ATTENTION : %s\n' "$*" >&2; }
die()  { printf 'ERREUR : %s\n' "$*" >&2; exit 1; }

need() {
  command -v "$1" >/dev/null 2>&1 || die "commande '$1' introuvable"
}

usage() {
  cat <<USAGE
Usage : scripts/e2e.sh {up|check|reload|down|reset|all}

  up     prépare la config de test et les images, puis lance la stack
  check  vérifie cibles, requête 'up', commande status, Grafana et dashboard
  reload ajoute une cible puis relance 'up' : Prometheus doit la voir sans redémarrage manuel
  down   arrête la stack
  reset  down + supprime les volumes de données (repart de zéro)
  all    up, check, reload, puis down automatique (même en cas d'échec)

Variables (valeurs par défaut) :
  CONFIG=${CONFIG}  TARGET_HOST=${TARGET_HOST}  TARGET_PORT=${TARGET_PORT}
  GRAFANA_PORT=${GRAFANA_PORT}  PROMETHEUS_PORT=${PROMETHEUS_PORT}
  GRAFANA_ADMIN_PASSWORD (mot de passe de test local par défaut)
USAGE
}

ensure_config() {
  if [ -f "$CONFIG" ]; then
    return
  fi
  log "Création de $CONFIG (cible ${TARGET_HOST}:${TARGET_PORT})"
  cat > "$CONFIG" <<YAML
projects:
  - name: demo
    targets:
      - name: fake
        host: ${TARGET_HOST}
        port: ${TARGET_PORT}
YAML
}

# Hors connexion : si l'image épinglée manque mais que ':latest' existe en local,
# on l'utilise via la variable d'environnement dédiée (aucune fausse étiquette).
resolve_image() {
  local var="$1" default="$2" repo
  if [ -n "${!var:-}" ]; then
    return
  fi
  repo="${default%%:*}"
  if docker image inspect "$default" >/dev/null 2>&1; then
    return
  fi
  if docker image inspect "${repo}:latest" >/dev/null 2>&1; then
    warn "${default} absente : utilisation de ${repo}:latest (test local uniquement)"
    export "${var}=${repo}:latest"
  else
    warn "${default} absente en local : Docker va la télécharger (connexion requise)"
  fi
}

cmd_up() {
  need docker
  need python3
  ensure_config

  local prom_default grafana_default
  read -r prom_default grafana_default < <(python3 -c \
    'from core.compose_generator import PROMETHEUS_DEFAULT_IMAGE as P, GRAFANA_DEFAULT_IMAGE as G; print(P, G)')
  resolve_image PROMETHEUS_IMAGE "$prom_default"
  resolve_image GRAFANA_IMAGE "$grafana_default"

  if command -v curl >/dev/null 2>&1 \
     && ! curl -fs --max-time 2 "http://127.0.0.1:${TARGET_PORT}/metrics" >/dev/null; then
    warn "rien ne répond sur http://127.0.0.1:${TARGET_PORT}/metrics : la cible sera DOWN"
  fi

  log "Validation de la configuration"
  "${CLI[@]}" config validate
  log "Lancement de la stack"
  "${CLI[@]}" up
  log "Grafana    : ${GRAFANA_URL} (admin / mot de passe de GRAFANA_ADMIN_PASSWORD)"
  log "Prometheus : ${PROM_URL}/targets"
}

cmd_down() {
  need python3
  log "Arrêt de la stack"
  "${CLI[@]}" down
}

cmd_reset() {
  cmd_down || true
  log "Suppression des volumes de données"
  docker volume rm mjb-monitor_prometheus-data mjb-monitor_grafana-data >/dev/null 2>&1 || true
}

cmd_check() {
  need curl
  need python3
  local fail=0 out i ds uid
  ok() { printf '  [OK] %s\n' "$*"; }
  ko() { printf '  [KO] %s\n' "$*"; fail=1; }

  log "Prometheus : état des cibles"
  out=""
  for i in $(seq 1 15); do
    out="$(curl -fsS --max-time 5 "${PROM_URL}/api/v1/targets" 2>/dev/null | python3 -c '
import json, sys
for t in json.load(sys.stdin)["data"]["activeTargets"]:
    print(t["labels"].get("job", "?"), t["health"])' 2>/dev/null || true)"
    if [ -n "$out" ] && ! grep -qv ' up$' <<<"$out"; then
      break
    fi
    sleep 2
  done
  if [ -n "$out" ] && ! grep -qv ' up$' <<<"$out"; then
    ok "cibles UP : $(tr '\n' ' ' <<<"$out")"
  else
    ko "cibles non UP : ${out:-aucune réponse de Prometheus}"
  fi

  log "Prometheus : requête 'up' (labels project/target)"
  out="$(curl -fsS --max-time 5 "${PROM_URL}/api/v1/query?query=up" 2>/dev/null | python3 -c '
import json, sys
for r in json.load(sys.stdin)["data"]["result"]:
    m = r["metric"]
    print("project=%s target=%s value=%s" % (m.get("project"), m.get("target"), r["value"][1]))' 2>/dev/null || true)"
  if grep -q 'project=[^N ]' <<<"$out" && grep -q 'value=1' <<<"$out"; then
    ok "$(tr '\n' ' ' <<<"$out")"
  else
    ko "requête 'up' inattendue : ${out:-pas de résultat}"
  fi

  log "CLI : commande status"
  if out="$("${CLI[@]}" status 2>&1)"; then
    ok "status : $(tail -n 1 <<<"$out")"
  else
    ko "status signale un problème :
${out}"
  fi

  log "Grafana : santé"
  for i in $(seq 1 15); do
    if curl -fsS --max-time 5 "${GRAFANA_URL}/api/health" 2>/dev/null | grep -q '"database"'; then
      break
    fi
    sleep 2
  done
  if curl -fsS --max-time 5 "${GRAFANA_URL}/api/health" 2>/dev/null | grep -q '"database"'; then
    ok "Grafana répond sur ${GRAFANA_URL}"
  else
    ko "Grafana ne répond pas sur ${GRAFANA_URL}"
  fi

  log "Grafana -> Prometheus (datasource provisionnée)"
  ds="$(curl -fsS --max-time 5 -u "admin:${GRAFANA_ADMIN_PASSWORD}" \
        "${GRAFANA_URL}/api/datasources/name/Prometheus" 2>/dev/null || true)"
  uid="$(python3 -c 'import json, sys; print(json.load(sys.stdin).get("uid", ""))' \
        <<<"$ds" 2>/dev/null || true)"
  if [ -z "$ds" ]; then
    ko "datasource 'Prometheus' introuvable ou identifiants refusés (ancien volume Grafana avec un autre mot de passe ? essaie : scripts/e2e.sh reset)"
  elif [ -z "$uid" ]; then
    ko "réponse Grafana sans uid : $(head -c 200 <<<"$ds")"
  elif curl -fsS --max-time 5 -u "admin:${GRAFANA_ADMIN_PASSWORD}" \
        "${GRAFANA_URL}/api/datasources/proxy/uid/${uid}/api/v1/query?query=up" 2>/dev/null \
        | grep -q '"status":"success"'; then
    ok "Grafana interroge Prometheus avec succès (datasource uid=${uid})"
  else
    ko "datasource trouvée (uid=${uid}) mais la requête vers Prometheus échoue"
  fi

  log "Grafana : dashboard provisionné"
  for i in $(seq 1 10); do
    if curl -fsS --max-time 5 -u "admin:${GRAFANA_ADMIN_PASSWORD}" \
         "${GRAFANA_URL}/api/dashboards/uid/mjb-overview" 2>/dev/null \
         | grep -q '"uid":"mjb-overview"'; then
      break
    fi
    sleep 2
  done
  if curl -fsS --max-time 5 -u "admin:${GRAFANA_ADMIN_PASSWORD}" \
       "${GRAFANA_URL}/api/dashboards/uid/mjb-overview" 2>/dev/null \
       | grep -q '"uid":"mjb-overview"'; then
    ok "dashboard disponible : ${GRAFANA_URL}/d/mjb-overview"
  else
    ko "dashboard 'mjb-overview' introuvable dans Grafana"
  fi

  if [ "$fail" -eq 0 ]; then
    log "Tous les contrôles sont OK"
  else
    log "Des contrôles ont échoué"
    return 1
  fi
}

cmd_reload() {
  need curl
  local backup found=0 i
  backup="$(mktemp)"
  cp "$CONFIG" "$backup"
  log "Ajout d'une seconde cible puis nouveau 'up' (rechargement de Prometheus)"
  cat > "$CONFIG" <<YAML
projects:
  - name: demo
    targets:
      - name: fake
        host: ${TARGET_HOST}
        port: ${TARGET_PORT}
      - name: second
        host: ${TARGET_HOST}
        port: ${TARGET_PORT}
YAML
  "${CLI[@]}" up
  for i in $(seq 1 15); do
    if curl -fsS --max-time 5 "${PROM_URL}/api/v1/targets" 2>/dev/null | grep -q 'demo-second'; then
      found=1
      break
    fi
    sleep 2
  done
  cp "$backup" "$CONFIG"
  rm -f "$backup"
  if [ "$found" -eq 1 ]; then
    log "[OK] Prometheus a pris en compte la nouvelle cible sans redémarrage manuel"
  else
    log "[KO] la cible 'demo-second' n'est jamais apparue dans Prometheus"
    return 1
  fi
}

cmd_all() {
  trap 'cmd_down || true' EXIT
  cmd_up
  cmd_check
  cmd_reload
}

case "${1:-help}" in
  up)    cmd_up ;;
  check) cmd_check ;;
  reload) cmd_reload ;;
  down)  cmd_down ;;
  reset) cmd_reset ;;
  all)   cmd_all ;;
  help|-h|--help) usage ;;
  *) usage >&2; exit 1 ;;
esac
