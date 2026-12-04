"""CLI de MJB Monitor Agent : config validate, up, down, doctor, status.

Usage :
    mjb-monitor config validate
    mjb-monitor up
    mjb-monitor down
    mjb-monitor doctor
    mjb-monitor status
"""
import argparse
import ipaddress
import os
import shutil
import socket
import yaml
import subprocess
import sys
from pathlib import Path
from core import verify as verify_mod
from core.compose_generator import (
    GRAFANA_DEFAULT_IMAGE,
    NODE_EXPORTER_DEFAULT_IMAGE,
    NOTIFIER_DEFAULT_IMAGE,
    PROMETHEUS_DEFAULT_IMAGE,
    generate_all,
    project_networks,
)

from core import envfile
from core import status as status_mod
from core.config_loader import ConfigError, load_config

DEFAULT_CONFIG = "config/config.yaml"
DEFAULT_OUTPUT = "docker/generated"
PASSWORD_VAR = "GRAFANA_ADMIN_PASSWORD"
MIN_PASSWORD_LENGTH = 8
# (nom affiché, variable d'environnement, port par défaut)
PORT_SETTINGS = (
    ("Grafana", "GRAFANA_PORT", 3000),
    ("Prometheus", "PROMETHEUS_PORT", 9090),
)
PORT_SUGGESTION_RANGE = 50
DEFAULT_ENV_FILE = ".env"
ENV_FILE_VAR = "MJB_ENV_FILE"  # chemin du fichier .env ; vide = ne pas en lire
PROBE_TIMEOUT = 20  # secondes, pour les sondes Docker (pas pour up/down, qui peuvent télécharger)
# (nom affiché, variable d'environnement, image par défaut)
IMAGE_SETTINGS = (
    ("Prometheus", "PROMETHEUS_IMAGE", PROMETHEUS_DEFAULT_IMAGE),
    ("Grafana", "GRAFANA_IMAGE", GRAFANA_DEFAULT_IMAGE),
)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
OK, WARN, FAIL = "OK", "WARN", "FAIL"

TELEGRAM_VARS = ("TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID")
TELEGRAM_HELP = {
    "TELEGRAM_TOKEN": "Crée un bot avec @BotFather sur Telegram, puis copie son jeton.",
    "TELEGRAM_CHAT_ID": ("Écris un message à ton bot, puis ouvre "
                         "https://api.telegram.org/bot<TON_JETON>/getUpdates : "
                         "le nombre après \"chat\":{\"id\": est ton chat id."),
}

def _err(message: str) -> None:
    print(message, file=sys.stderr)


def _load(path):
    try:
        return load_config(path)
    except ConfigError as e:
        _err(f"Erreur de configuration : {e}")
        return None


def _compose_file(output_dir) -> Path:
    return Path(output_dir) / "docker-compose.yml"


def _probe(cmd, **kwargs):
    """Lance une sonde Docker : renvoie le CompletedProcess, ou None si le délai est dépassé
    ou si la commande est introuvable."""
    try:
        return subprocess.run(cmd, capture_output=True, timeout=PROBE_TIMEOUT, **kwargs)
    except (subprocess.TimeoutExpired, OSError):
        return None


def _succeeds(cmd, **kwargs) -> bool:
    result = _probe(cmd, **kwargs)
    return result is not None and result.returncode == 0


def _read_text_or_none(path):
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None

def _prometheus_service(compose_text):
    """Définition du service prometheus dans un compose, ou None si illisible."""
    try:
        data = yaml.safe_load(compose_text or "")
    except yaml.YAMLError:
        return None
    if not isinstance(data, dict):
        return None
    services = data.get("services")
    return services.get("prometheus") if isinstance(services, dict) else None

def _run_compose(cmd, env) -> int:
    """Lance une commande Docker dont la sortie reste visible ; 1 si Docker est introuvable."""
    try:
        return subprocess.run(cmd, env=env).returncode
    except OSError as e:
        _err(f"Impossible de lancer Docker : {e}")
        return 1


def docker_available() -> bool:
    return shutil.which("docker") is not None


def network_exists(name: str) -> bool:
    return _succeeds(["docker", "network", "inspect", name])


def port_in_use(port: int) -> bool:
    """True si 127.0.0.1:<port> ne peut pas être réservé (déjà occupé)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False

def suggest_port(port: int):
    """Premier port libre juste après `port`, ou None."""
    last = min(port + PORT_SUGGESTION_RANGE, 65535)
    for candidate in range(port + 1, last + 1):
        if not port_in_use(candidate):
            return candidate
    return None


def stack_running(compose: Path, service=None) -> bool:
    """True si des conteneurs de la stack générée tournent déjà (ou ceux d'un seul service)."""
    # Compose interpole le fichier même pour 'ps' : sans mot de passe il échouerait.
    env = os.environ.copy()
    if not env.get(PASSWORD_VAR):
        env[PASSWORD_VAR] = "unused-for-ps"
    cmd = ["docker", "compose", "-f", str(compose), "ps", "--status", "running", "-q"]
    if service:
        cmd.append(service)
    result = _probe(cmd, text=True, env=env)
    return result is not None and result.returncode == 0 and bool(result.stdout.strip())

def docker_daemon_ok() -> bool:
    return _succeeds(["docker", "info"])


def compose_plugin_ok() -> bool:
    return _succeeds(["docker", "compose", "version"])


def image_exists(image: str) -> bool:
    return _succeeds(["docker", "image", "inspect", image])


def _image_repo(image: str) -> str:
    head, sep, tail = image.rpartition("/")
    return head + sep + tail.split("@")[0].split(":")[0]


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def check_ports() -> list:
    """Vérifie les ports publiés (GRAFANA_PORT / PROMETHEUS_PORT)."""
    problems = []
    chosen = {}
    for label, var, default in PORT_SETTINGS:
        raw = os.environ.get(var, "") or str(default)
        try:
            port = int(raw)
        except ValueError:
            port = 0
        if not 1 <= port <= 65535:
            problems.append(
                f"{var} invalide : '{raw}' (nombre entre 1 et 65535 attendu).")
            continue
        chosen[var] = port
        if port_in_use(port):
            hint = suggest_port(port)
            advice = (f"Essaie : export {var}={hint} (ou écris {var}={hint} dans .env)" if hint
                      else f"Choisis-en un autre avec {var}.")
            problems.append(f"Port {port} déjà utilisé ({label}). {advice}")
    if len(chosen) > 1 and len(set(chosen.values())) < len(chosen):
        problems.append("GRAFANA_PORT et PROMETHEUS_PORT doivent être différents.")
    return problems


def preflight(config, output_dir=DEFAULT_OUTPUT) -> list:
    """Vérifie les prérequis AVANT toute génération. Renvoie la liste des problèmes."""
    problems = []

    password = os.environ.get(PASSWORD_VAR, "")
    if not password:
        problems.append(
            f"Variable d'environnement {PASSWORD_VAR} absente. "
            f"Définis-la : export {PASSWORD_VAR}='...'")
    elif len(password) < MIN_PASSWORD_LENGTH:
        problems.append(
            f"{PASSWORD_VAR} trop court (minimum {MIN_PASSWORD_LENGTH} caractères).")
    if config.telegram_alerts:
        for var in TELEGRAM_VARS:
            if not os.environ.get(var):
                problems.append(
                    f"Variable {var} absente (alertes Telegram activées). "
                    f"{TELEGRAM_HELP[var]} Ajoute {var}=... dans ton fichier de variables.")
                
    if not docker_available():
        problems.append("Docker est introuvable dans le PATH.")
        return problems
    if not docker_daemon_ok():
        problems.append(
            "Le démon Docker est inaccessible (arrêté, ou ton utilisateur n'est pas dans le "
            "groupe docker). Essaie : sudo systemctl start docker")
        return problems
    if not compose_plugin_ok():
        problems.append("Le plugin 'docker compose' (v2) est introuvable. "
                        "Installe le paquet docker-compose-plugin.")
        return problems

    for name in project_networks(config):
        if not network_exists(name):
            problems.append(
                f"Réseau Docker '{name}' introuvable. "
                f"Crée-le : docker network create {name}")

    # Si la stack tourne déjà, ses propres ports sont occupés : on ne les vérifie pas.
    compose = _compose_file(output_dir)
    if not (compose.is_file() and stack_running(compose)):
        problems.extend(check_ports())
    return problems

def _verify_results(config, args):
    """Résultats de 'verify' sous la forme (niveau, message), pour doctor. Lecture seule."""
    root = Path(args.output_dir)
    if not os.path.lexists(root):
        return [(OK, f"Fichiers générés : {root} n'existe pas encore (lance 'up')")]
    try:
        findings = verify_mod.verify(config, root, args.config)
    except OSError as e:
        return [(WARN, f"Vérification des fichiers générés impossible ({e.__class__.__name__})")]
    results = []
    conform = sum(1 for f in findings if f.level == verify_mod.OK)
    for f in findings:
        if f.level == verify_mod.OK:
            continue
        text = f"Intégrité {f.path} : {f.message}"
        if f.detail:
            text += "\n" + "\n".join(f"    {line}" for line in f.detail.splitlines())
        results.append((f.level, text))
    if conform:
        results.insert(0, (OK, f"Fichiers générés : {conform} contrôle(s) conforme(s) "
                               "à la configuration (détail : 'mjb-monitor verify')"))
    return results

def run_doctor(args) -> int:
    """Diagnostique l'installation. Ne modifie rien (aucun fichier, aucun conteneur)."""
    results = []

    def add(level, message):
        results.append((level, message))

    config = None
    try:
        config = load_config(args.config)
        targets = sum(len(p.targets) for p in config.projects)
        add(OK, f"Configuration valide : {len(config.projects)} projet(s), {targets} target(s)")
    except ConfigError as e:
        add(FAIL, f"Configuration : {e}")

    env_path = getattr(args, "env_path", None)
    if env_path is not None and Path(env_path).is_file():
        if envfile.is_too_open(env_path):
            add(WARN, f"Fichier {env_path} lisible par d'autres utilisateurs : "
                      f"chmod 600 {env_path}")
        else:
            add(OK, f"Fichier {env_path} chargé (droits restreints)")

    docker_ok = docker_available()
    daemon_ok = False
    if not docker_ok:
        add(FAIL, "Docker introuvable dans le PATH. Installe Docker Engine : "
                  "https://docs.docker.com/engine/install/")
    else:
        add(OK, "Docker présent dans le PATH")
        daemon_ok = docker_daemon_ok()
        if daemon_ok:
            add(OK, "Démon Docker accessible")
        else:
            add(FAIL, "Démon Docker inaccessible. Vérifie qu'il tourne et que ton "
                      "utilisateur est dans le groupe docker "
                      "(sudo usermod -aG docker $USER, puis reconnexion).")
        if compose_plugin_ok():
            add(OK, "Plugin 'docker compose' disponible")
        else:
            add(FAIL, "Plugin 'docker compose' introuvable (Docker Compose v2 requis).")

    password = os.environ.get(PASSWORD_VAR, "")
    if not password:
        add(FAIL, f"{PASSWORD_VAR} absente. Définis-la : export {PASSWORD_VAR}='...'")
    elif len(password) < MIN_PASSWORD_LENGTH:
        add(FAIL, f"{PASSWORD_VAR} trop court (minimum {MIN_PASSWORD_LENGTH} caractères).")
    else:
        add(OK, f"{PASSWORD_VAR} définie")
    if config is not None and config.telegram_alerts:
        for var in TELEGRAM_VARS:
            if os.environ.get(var):
                add(OK, f"{var} définie")
            else:
                add(FAIL, f"{var} absente (alertes Telegram activées). "
                    f"{TELEGRAM_HELP[var]} Ajoute {var}=... dans ton fichier de variables.")
    if config is not None:
        if daemon_ok:
            for name in project_networks(config):
                if network_exists(name):
                    add(OK, f"Réseau Docker '{name}' trouvé")
                else:
                    add(FAIL, f"Réseau Docker '{name}' introuvable. "
                              f"Crée-le : docker network create {name}")
        for project in config.projects:
            if not project.network:
                add(WARN, f"Projet '{project.name}' sans réseau : Prometheus passera par "
                          "host.docker.internal (les cibles doivent être publiées sur l'hôte).")
            for target in project.targets:
                label = f"{project.name}/{target.name}"
                if target.host in LOCAL_HOSTS:
                    add(WARN, f"Cible {label} : '{target.host}' désigne le conteneur "
                              "Prometheus lui-même. Utilise 'host.docker.internal' "
                              "ou un réseau Docker partagé.")
                elif (not project.network and not _is_ip(target.host)
                      and target.host != "host.docker.internal"):
                    add(WARN, f"Cible {label} : l'hôte '{target.host}' ne sera pas résolu "
                              "sans réseau partagé (ajoute 'network' au projet ou utilise "
                              "host.docker.internal).")

    compose = _compose_file(args.output_dir)
    if daemon_ok and compose.is_file() and stack_running(compose):
        add(OK, "Stack MJB en cours d'exécution : ports non vérifiés (utilisés par elle)")
    else:
        port_problems = check_ports()
        for problem in port_problems:
            add(FAIL, problem)
        if not port_problems:
            add(OK, "Ports Grafana et Prometheus libres")

    if daemon_ok:
        settings = list(IMAGE_SETTINGS)
        if config is not None and config.host_metrics:
            settings.append(("node-exporter", "NODE_EXPORTER_IMAGE",
                             NODE_EXPORTER_DEFAULT_IMAGE))
        if config is not None and config.telegram_alerts:
            settings.append(("notifier", "NOTIFIER_IMAGE", NOTIFIER_DEFAULT_IMAGE))
        for label, var, default in settings:
            image = os.environ.get(var) or default
            if image_exists(image):
                add(OK, f"Image {label} disponible : {image}")
                continue
            latest = f"{_image_repo(image)}:latest"
            if image != latest and image_exists(latest):
                add(WARN, f"Image {label} absente : {image}. Hors connexion, utilise celle "
                          f"qui est en local : export {var}={latest}")
            else:
                add(WARN, f"Image {label} absente : {image}. Elle sera téléchargée "
                          "(connexion requise).")

    if config is not None:
        refs = []
        for plugin, conf in config.plugins.items():
            if plugin == "telegram" and config.telegram_alerts:
                continue
            if isinstance(conf, dict) and conf.get("enabled", True):
                for key, value in conf.items():
                    if key.endswith("_env") and isinstance(value, str):
                        refs.append((plugin, value))
        missing = [(plugin, var) for plugin, var in refs if not os.environ.get(var)]
        for plugin, var in missing:
            add(WARN, f"Plugin '{plugin}' : variable {var} non définie.")
        if refs and not missing:
            add(OK, "Variables secrètes des plugins définies")
    if config is not None:
        for level, message in _verify_results(config, args):
            add(level, message)
            
    for level, message in results:
        print(f"[{level}] {message}")
    counts = {level: sum(1 for lv, _ in results if lv == level) for level in (OK, WARN, FAIL)}
    print(f"Résultat : {counts[OK]} OK, {counts[WARN]} avertissement(s), "
          f"{counts[FAIL]} erreur(s)")
    if counts[FAIL]:
        print("Corrige les erreurs ci-dessus puis relance 'doctor'.")
        return 1
    return 0


def _resolve_env_file(cli_value):
    """--env-file, sinon la variable MJB_ENV_FILE, sinon .env. Chaîne vide = désactivé."""
    value = cli_value if cli_value is not None else os.environ.get(ENV_FILE_VAR, DEFAULT_ENV_FILE)
    return Path(value) if value else None


def _load_env(path) -> None:
    """Charge le fichier .env dans l'environnement (l'environnement existant gagne)."""
    if path is None:
        return
    result = envfile.load_env_file(path)
    if result.error:
        _err(f"Avertissement : {path} illisible ({result.error}).")
    for number in result.ignored_lines:
        _err(f"Avertissement : {path} ligne {number} ignorée (format KEY=VALEUR attendu).")
    if result.too_open:
        _err(f"Avertissement : {path} est lisible par d'autres utilisateurs. "
             f"Restreins-le : chmod 600 {path}")


def _interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _ask_yes_no(question: str, default: bool = True) -> bool:
    try:
        answer = input(question + (" [O/n] " if default else " [o/N] ")).strip().lower()
    except EOFError:
        return False
    if not answer:
        return default
    return answer in ("o", "oui", "y", "yes")


def _offer_free_ports(env_path) -> None:
    """Port occupé : propose un port libre et le mémorise dans .env, pour ne pas le redemander.

    Uniquement dans un terminal interactif et si un fichier .env est configuré."""
    if env_path is None or not _interactive():
        return
    for label, var, default in PORT_SETTINGS:
        try:
            port = int(os.environ.get(var, "") or default)
        except ValueError:
            continue
        if not 1 <= port <= 65535 or not port_in_use(port):
            continue
        free = suggest_port(port)
        if free is None:
            continue
        question = (f"Le port {port} ({label}) est déjà utilisé. "
                    f"Utiliser le port {free} et l'enregistrer dans {env_path} ?")
        if not _ask_yes_no(question):
            continue
        try:
            envfile.set_env_value(env_path, var, free)
        except OSError as e:
            _err(f"Impossible d'écrire {env_path} : {e}")
            continue
        os.environ[var] = str(free)
        print(f"{var}={free} enregistré dans {env_path}.")


def cmd_validate(args) -> int:
    config = _load(args.config)
    if config is None:
        return 1
    targets = sum(len(p.targets) for p in config.projects)
    print(f"Configuration valide : {len(config.projects)} projet(s), {targets} target(s).")
    return 0




def cmd_up(args) -> int:
    config = _load(args.config)
    if config is None:
        return 1

    compose = _compose_file(args.output_dir)
    was_running = compose.is_file() and stack_running(compose)
    prometheus_was_running = was_running and stack_running(compose, "prometheus")
    if not was_running:
        _offer_free_ports(getattr(args, "env_path", None))

    problems = preflight(config, args.output_dir)
    if problems:
        _err("Prérequis manquants :")
        for problem in problems:
            _err(f"  - {problem}")
        return 1

    previous = _read_text_or_none(Path(args.output_dir) / "prometheus.yml")
    previous_compose = _read_text_or_none(compose)

    try:
        paths = generate_all(config, args.output_dir)
    except OSError as e:
        _err(f"Impossible d'écrire les fichiers générés dans {Path(args.output_dir)} : {e}")
        return 1
    print(f"Fichiers générés dans {Path(args.output_dir)}")

    env = os.environ.copy()
   
    code = _run_compose(
        ["docker", "compose", "-f", str(paths["compose"]), "up", "-d", "--remove-orphans"],
        env)
    if code != 0:
        return code
    if (prometheus_was_running and previous != _read_text_or_none(paths["prometheus"])
            and _prometheus_service(previous_compose)
            == _prometheus_service(_read_text_or_none(paths["compose"]))):
        return _reload_prometheus(paths["compose"], env)
    return 0


def _reload_prometheus(compose, env) -> int:
    code = _run_compose(
        ["docker", "compose", "-f", str(compose), "kill", "-s", "SIGHUP", "prometheus"], env)
    if code != 0:
        _err("La stack tourne, mais Prometheus n'a pas rechargé sa configuration. "
             f"Redémarre-le : docker compose -f {compose} restart prometheus")
        return code
    print("Configuration Prometheus rechargée (SIGHUP).")
    return 0


def cmd_down(args) -> int:
    compose = _compose_file(args.output_dir)
    if not compose.is_file():
        _err(f"Rien à arrêter : {compose} introuvable. Lance d'abord 'up'.")
        return 1
    if not docker_available():
        _err("Docker est introuvable dans le PATH.")
        return 1

    # Compose interpole le fichier même pour 'down' : sans valeur, il échouerait.
    # Le mot de passe n'est pas utilisé pour arrêter, un placeholder suffit.
    env = os.environ.copy()
    if not env.get(PASSWORD_VAR):
        env[PASSWORD_VAR] = "unused-for-down"
    return _run_compose(["docker", "compose", "-f", str(compose), "down"], env)


def cmd_status(args) -> int:
    """État des cibles vu par Prometheus. Lecture seule ; code 1 si une cible n'est pas UP."""
    config = _load(args.config)
    if config is None:
        return 1
    try:
        prometheus = status_mod.prometheus_url()
    except ValueError as e:
        _err(f"Erreur : {e}")
        return 1
    try:
        grafana = status_mod.grafana_url()
    except ValueError:
        grafana = ""

    active = status_mod.fetch_targets(prometheus)
    if active is None:
        _err(f"Prometheus injoignable sur {prometheus}. "
             "La stack est-elle lancée ? (mjb-monitor up)")
        _err("Si tu as changé le port, exporte la même valeur de PROMETHEUS_PORT.")
        return 1
    report = status_mod.build_report(config, active)
    print(status_mod.format_report(report, prometheus, grafana))
    return 0 if status_mod.all_up(report) else 1

def cmd_verify(args) -> int:
    """Compare les fichiers générés à ce que la config doit produire. Lecture seule."""
    config = _load(args.config)
    if config is None:
        return 1
    findings = verify_mod.verify(config, args.output_dir, args.config)
    print(verify_mod.format_findings(findings, args.output_dir))
    return 1 if verify_mod.has_failures(findings) else 0

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mjb-monitor",
        description="MJB Monitor Agent : déploie une stack Prometheus + Grafana.")
    parser.add_argument("--config", default=DEFAULT_CONFIG,
                        help=f"fichier YAML (défaut : {DEFAULT_CONFIG})")
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT,
                        help=f"dossier des fichiers générés (défaut : {DEFAULT_OUTPUT})")
    parser.add_argument("--env-file", default=None,
                        help=f"fichier de variables (défaut : {DEFAULT_ENV_FILE}, ou la variable "
                             f"{ENV_FILE_VAR} ; vide pour désactiver)")
    sub = parser.add_subparsers(dest="command", required=True)

    config_cmd = sub.add_parser("config", help="outils de configuration")
    config_sub = config_cmd.add_subparsers(dest="config_command", required=True)
    validate = config_sub.add_parser("validate", help="valide le YAML sans rien lancer")
    validate.set_defaults(func=cmd_validate)

    up = sub.add_parser("up", help="génère les fichiers et lance la stack")
    up.set_defaults(func=cmd_up)

    down = sub.add_parser("down", help="arrête la stack")
    down.set_defaults(func=cmd_down)

    doctor = sub.add_parser("doctor", help="diagnostique l'installation sans rien modifier")
    doctor.set_defaults(func=run_doctor)

    status = sub.add_parser("status", help="état des cibles UP/DOWN par projet (lecture seule)")
    status.set_defaults(func=cmd_status)
    
    verify = sub.add_parser(
    "verify", help="vérifie que les fichiers générés n'ont pas été modifiés (lecture seule)")
    verify.set_defaults(func=cmd_verify)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    args.env_path = _resolve_env_file(args.env_file)
    _load_env(args.env_path)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        _err("Interrompu.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
