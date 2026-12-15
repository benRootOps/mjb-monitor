"""Notifier Telegram de MJB Monitor Agent (bibliothèque standard uniquement).

Fichier autonome : il sera copié tel quel dans le conteneur du notifier.
Il interroge Prometheus, détecte les changements d'état, écrit chaque message dans une file
sur disque, puis l'envoie à Telegram. Un message non livré reste dans la file et repart
plus tard, dans l'ordre. Le jeton n'est jamais écrit dans les journaux.
"""
import json
import os
import signal
import hashlib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

POLL_INTERVAL = 15      # secondes entre deux relevés
CONFIRM_POLLS = 2       # relevés DOWN consécutifs avant d'alerter
BOOT_POLLS = 6          # idem pour Prometheus tant qu'il n'a jamais répondu (démarrage)
WARMUP_POLLS = 4        # relevés max avant le message « en place »
LATE_AFTER = 120        # un message plus vieux que ça est signalé « en retard »
MAX_BACKOFF = 300       # délai maximal entre deux tentatives d'envoi
MAX_REJECTIONS = 5      # refus « message invalide » (400) avant abandon
SERVER_JOB = "node"
SERVER_KEY = "serveur"

MAX_QUEUE = 200          # messages gardés dans la file (hors message de résumé)
MAX_TEXT = 3800          # Telegram refuse au-delà de 4096 caractères
MAX_FILE_BYTES = 2_000_000
ALERTS_PER_HOUR = 6      # alertes par cible et par heure avant suspension
RATE_WINDOW = 3600

def log(message):
    print(message, flush=True)


# --- textes ---------------------------------------------------------------

def explain_error(error):
    """Traduit une erreur de scrape Prometheus en phrase compréhensible."""
    text = str(error or "").strip()
    if not text:
        return "cause inconnue"
    low = text.lower()
    rules = (
        ("connection refused", "le service est arrêté ou son port est fermé"),
        ("no such host", "le nom du service est introuvable (réseau Docker ou nom incorrect)"),
        ("deadline exceeded", "le service met trop de temps à répondre"),
        ("timeout", "le service met trop de temps à répondre"),
        ("status 404", "l'adresse des métriques n'existe pas (erreur 404)"),
        ("http status", "l'adresse des métriques répond par une erreur"),
    )
    for needle, sentence in rules:
        if needle in low:
            return sentence
    return f"cause non reconnue ({text[:120]})"


def make_tz(env):
    """Fuseau d'affichage. L'image slim n'a pas toujours tzdata : repli sur un décalage fixe."""
    name = env.get("TZ") or "Africa/Douala"
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        try:
            hours = int(env.get("MJB_UTC_OFFSET", "1"))
        except ValueError:
            hours = 1
        return timezone(timedelta(hours=hours))


def fmt(ts, tz, ref=None):
    moment = datetime.fromtimestamp(ts, tz)
    if ref is not None and datetime.fromtimestamp(ref, tz).date() != moment.date():
        return moment.strftime("%d/%m %H:%M")
    return moment.strftime("%H:%M")


def duration_text(seconds):
    if seconds < 60:
        return "moins d'une minute"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest:02d} min"


def down_text(name, project, since, error, now, tz):
    if project:
        lines = [f"🔴 Problème : {name} ne répond plus", f"Projet : {project}"]
    else:
        lines = ["🔴 Problème : les métriques du serveur ne répondent plus"]
    lines.append(f"Depuis : {fmt(since, tz, now)}")
    lines.append(f"Cause probable : {explain_error(error)}")
    return "\n".join(lines)


def up_text(name, project, since, now, tz):
    title = (f"🟢 {name} fonctionne de nouveau" if project
             else "🟢 Les métriques du serveur sont de retour")
    return (f"{title}\nPanne de {duration_text(now - since)} "
            f"({fmt(since, tz, now)} → {fmt(now, tz, now)})")
def summary_text(count):
    return (f"⚠️ {count} alerte(s) supprimée(s) : la file d'attente était pleine après une "
            "longue coupure de connexion.\nLes plus anciennes sont perdues. "
            "Vérifie l'état avec « mjb-monitor status ».")


def unstable_text(name, project):
    where = f"{name} (projet {project})" if project else name
    return (f"⚠️ {where} change d'état très souvent (plus de {ALERTS_PER_HOUR} alertes en 1 h).\n"
            "Ses alertes sont suspendues le temps que la situation se stabilise.")

# --- Prometheus -----------------------------------------------------------

def fetch_targets(base_url, timeout=5):
    """Cibles actives vues par Prometheus, ou None s'il est injoignable."""
    try:
        with urllib.request.urlopen(f"{base_url}/api/v1/targets", timeout=timeout) as response:
            payload = json.load(response)
        if payload.get("status") != "success":
            return None
        return list(payload["data"]["activeTargets"])
    except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def identify(item):
    """(clé, nom, projet) d'une cible, ou None si elle ne vient pas de MJB Monitor."""
    labels = item.get("labels") or {}
    if labels.get("job") == SERVER_JOB and "project" not in labels:
        return SERVER_KEY, "Serveur", ""
    project, target = labels.get("project"), labels.get("target")
    if project and target:
        return f"{project}/{target}", str(target), str(project)
    return None


# --- fichiers durables ----------------------------------------------------

def _write_json(path, data):
    path = str(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False)
    os.replace(tmp, path)


def _read_json(path, default):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default

def _clean_item(item):
    """Un élément de file valide, ou None (fichier modifié ou corrompu)."""
    if not isinstance(item, dict):
        return None
    text, ts = item.get("text"), item.get("event_ts")
    if not isinstance(text, str) or isinstance(ts, bool) or not isinstance(ts, (int, float)):
        return None
    rejections = item.get("rejections")
    clean = {"text": text[:MAX_TEXT], "event_ts": float(ts),
             "rejections": rejections if isinstance(rejections, int) else 0}
    count = item.get("count")
    if item.get("kind") == "summary" and isinstance(count, int) and count > 0:
        clean.update(kind="summary", count=count)
    return clean


class Queue:
    """File de messages sur disque : un message n'en sort que lorsqu'il est livré."""

    def __init__(self, path):
        self.path = path
        self.items = self._load()
        self._enforce_cap()

    def _load(self):
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return []
        if size > MAX_FILE_BYTES:
            log(f"File de messages trop volumineuse ({size} octets) : mise de côté (.bad).")
            try:
                os.replace(self.path, f"{self.path}.bad")
            except OSError:
                pass
            return []
        data = _read_json(self.path, [])
        if not isinstance(data, list):
            return []
        return [item for item in map(_clean_item, data) if item]

    def _save(self):
        try:
            _write_json(self.path, self.items)
        except OSError as e:
            log(f"Écriture de la file impossible ({e.__class__.__name__})")

    def _regular(self):
        return [i for i in self.items if i.get("kind") != "summary"]

    def _enforce_cap(self):
        while len(self._regular()) > MAX_QUEUE:
            index = next(n for n, i in enumerate(self.items) if i.get("kind") != "summary")
            self._count_dropped(self.items.pop(index)["event_ts"])

    def _count_dropped(self, ts):
        for item in self.items:
            if item.get("kind") == "summary":
                item["count"] += 1
                item["text"] = summary_text(item["count"])
                item["event_ts"] = min(item["event_ts"], ts)
                return
        self.items.insert(0, {"text": summary_text(1), "event_ts": ts, "rejections": 0,
                              "kind": "summary", "count": 1})

    def add(self, text, event_ts):
        self.items.append({"text": text, "event_ts": event_ts, "rejections": 0})
        self._enforce_cap()
        self._save()

    def first(self):
        return self.items[0] if self.items else None

    def pop(self):
        self.items.pop(0)
        self._save()

    def reject(self):
        self.items[0]["rejections"] += 1
        self._save()
        return self.items[0]["rejections"]
    

# --- détection ------------------------------------------------------------

def _fresh_state():
    return {"prom": {"fail": 0, "since": None, "notified": False, "seen": False},
            "targets": {}, "ready": None}


class Notifier:
    def __init__(self, fetch, queue, state_path, clock=time.time, tz=timezone.utc,
                 ready_key=""):
        self.fetch, self.queue, self.state_path = fetch, queue, state_path
        self.clock, self.tz, self.ready_key = clock, tz, ready_key
        state = _read_json(state_path, None)
        known = isinstance(state, dict) and "prom" in state
        self.state = state if known else _fresh_state()
        self.state.setdefault("targets", {})
        if known and "ready" not in self.state:
            self.state["ready"] = ready_key     # état d'une version antérieure : déjà annoncé
        self.state.setdefault("ready", None)
        self.polls_ok = 0

    def _save(self):
        try:
            _write_json(self.state_path, self.state)
        except OSError as e:
            log(f"Écriture de l'état impossible ({e.__class__.__name__})")

    def poll(self):
        now = self.clock()
        active = self.fetch()
        if active is None:
            self._prometheus_failed(now)
        else:
            self._prometheus_ok(now)
            self._check_targets(active, now)
            self._check_ready(active, now)
        self._save()

    def _prometheus_failed(self, now):
        prom = self.state["prom"]
        prom["fail"] += 1
        if prom["since"] is None:
            prom["since"] = now
        needed = CONFIRM_POLLS if prom["seen"] else BOOT_POLLS
        if prom["fail"] >= needed and not prom["notified"]:
            prom["notified"] = True
            self.queue.add(
                "🔴 Prometheus ne répond plus\n"
                "La surveillance est suspendue : les pannes de vos projets ne seront pas "
                "détectées tant qu'il ne répond pas.\n"
                f"Depuis : {fmt(prom['since'], self.tz, now)}", prom["since"])

    def _prometheus_ok(self, now):
        prom = self.state["prom"]
        if prom["notified"]:
            self.queue.add(
                "🟢 Prometheus répond de nouveau\n"
                f"La surveillance a repris après {duration_text(now - prom['since'])}.", now)
        prom.update(fail=0, since=None, notified=False, seen=True)

    def _allowed(self, st, now, name, project):
        """Une cible instable ne doit pas inonder Telegram : limite d'alertes par heure."""
        st["sent"] = [t for t in st["sent"] if now - t < RATE_WINDOW]
        if len(st["sent"]) >= ALERTS_PER_HOUR:
            if not st.get("muted"):
                st["muted"] = True
                self.queue.add(unstable_text(name, project), now)
            return False
        st["muted"] = False
        return True

    def _check_targets(self, active, now):
        targets = self.state["targets"]
        seen = set()
        for item in active:
            ident = identify(item)
            if ident is None:
                continue
            key, name, project = ident
            seen.add(key)
            st = targets.setdefault(key, {})
            st.setdefault("polls", 0)
            st.setdefault("since", None)
            st.setdefault("notified", False)
            st.setdefault("announced", st["notified"])   # anciens états : déjà annoncé
            st.setdefault("sent", [])
            health = str(item.get("health") or "").lower()
            if health == "down":
                st["polls"] += 1
                if st["since"] is None:
                    st["since"] = now
                if st["polls"] >= CONFIRM_POLLS:
                    st["notified"] = True
                    if not st["announced"] and self._allowed(st, now, name, project):
                        st["announced"] = True
                        st["sent"].append(now)
                        self.queue.add(down_text(name, project, st["since"],
                                                 item.get("lastError"), now, self.tz),
                                       st["since"])
            elif health == "up":
                if st["notified"] and st["announced"]:    # toute panne annoncée est close
                    st["sent"].append(now)
                    self.queue.add(up_text(name, project, st["since"], now, self.tz), now)
                st.update(polls=0, since=None, notified=False, announced=False)
        for key in list(targets):
            if key not in seen:
                del targets[key]

    def _check_ready(self, active, now):
        if self.state.get("ready") == self.ready_key:
            return
        self.polls_ok += 1
        known = [(identify(i), i) for i in active]
        known = [(ident, i) for ident, i in known if ident]
        pending = any(str(i.get("health") or "").lower() not in ("up", "down")
                      for _, i in known)
        if pending and self.polls_ok < WARMUP_POLLS:
            return
        self.state["ready"] = self.ready_key
        lines = ["✅ MJB Monitor est en place", f"Surveillance active depuis {fmt(now, self.tz)}."]
        for ident, item in sorted(known, key=lambda p: (p[0][0] == SERVER_KEY, p[0][0])):
            key, name, project = ident
            label = "Serveur" if key == SERVER_KEY else f"{project} / {name}"
            health = str(item.get("health") or "").lower()
            if health == "up":
                state = "surveillé" if key == SERVER_KEY else "fonctionne"
            elif health == "down":
                state = f"ne répond pas ({explain_error(item.get('lastError'))})"
            else:
                state = "pas encore mesuré"
            lines.append(f"• {label} : {state}")
        self.queue.add("\n".join(lines), now)


# --- envoi ----------------------------------------------------------------

def send_telegram(token, chat_id, text, timeout=10):
    """Envoie un message. Renvoie (genre, détail) : ok, rate, auth, rejected ou network."""
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode()
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage", data=data)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return ("ok", None) if response.status == 200 else ("network", response.status)
    except urllib.error.HTTPError as e:
        if e.code == 429:
            try:
                return "rate", int(json.load(e)["parameters"]["retry_after"])
            except Exception:
                return "rate", 5
        if e.code in (401, 403, 404):
            return "auth", e.code          # jeton ou chat id refusé : on garde le message
        if 400 <= e.code < 500:
            return "rejected", e.code
        return "network", e.code
    except (urllib.error.URLError, OSError, ValueError):
        return "network", None


class Sender:
    def __init__(self, queue, send, clock=time.time, tz=timezone.utc, pause=time.sleep):
        self.queue, self.send, self.clock, self.tz, self.pause = queue, send, clock, tz, pause
        self.next_try = 0
        self.backoff = 0

    def _render(self, item, now):
        text = item["text"]
        if now - item["event_ts"] > LATE_AFTER:
            text = (f"⏳ Message en retard : événement de "
                    f"{fmt(item['event_ts'], self.tz, now)}, envoyé à {fmt(now, self.tz)} "
                    "après une coupure de connexion.\n\n") + text
        if len(text) > MAX_TEXT:
            text = text[:MAX_TEXT - 1] + "…"
        return text

    def _later(self, now, seconds):
        self.next_try = now + seconds

    def flush(self):
        now = self.clock()
        if now < self.next_try:
            return
        while True:
            item = self.queue.first()
            if item is None:
                self.backoff = 0
                return
            kind, detail = self.send(self._render(item, now))
            if kind == "ok":
                self.queue.pop()
                self.backoff = 0
                if self.queue.first() is not None:
                    self.pause(1)           # limite de Telegram : environ 1 message/s
                continue
            if kind == "rate":
                self._later(now, max(1, int(detail or 5)))
                return
            if kind == "auth":
                log(f"Telegram refuse le jeton ou le chat id (code {detail}) : "
                    "message conservé, nouvel essai plus tard.")
                self._later(now, MAX_BACKOFF)
                return
            if kind == "rejected":
                if self.queue.reject() >= MAX_REJECTIONS:
                    log(f"Message abandonné après {MAX_REJECTIONS} refus (code {detail}).")
                    self.queue.pop()
                    continue
            self.backoff = min(MAX_BACKOFF, self.backoff * 2 or 5)
            self._later(now, self.backoff)
            return


def main(env=None):
    env = os.environ if env is None else env
    token, chat_id = env.get("TELEGRAM_TOKEN", ""), env.get("TELEGRAM_CHAT_ID", "")
    if not token or not chat_id:
        log("TELEGRAM_TOKEN et TELEGRAM_CHAT_ID sont requis.")
        return 2
    base = env.get("PROMETHEUS_URL", "http://prometheus:9090")
    data_dir = env.get("NOTIFIER_DATA_DIR", "/data")
    tz = make_tz(env)
    queue = Queue(os.path.join(data_dir, "queue.json"))
    ready_key = hashlib.sha256(chat_id.encode("utf-8")).hexdigest()[:12]
    notifier = Notifier(lambda: fetch_targets(base), queue,
                        os.path.join(data_dir, "state.json"), tz=tz, ready_key=ready_key)
    sender = Sender(queue, lambda text: send_telegram(token, chat_id, text), tz=tz)
    signal.signal(signal.SIGTERM, lambda *args: sys.exit(0))
    log(f"Notifier démarré (Prometheus : {base}, {len(queue.items)} message(s) en attente).")
    last_poll = 0.0
    while True:
        if time.time() - last_poll >= POLL_INTERVAL:
            notifier.poll()
            last_poll = time.time()
        sender.flush()
        time.sleep(1)


if __name__ == "__main__":
    sys.exit(main())