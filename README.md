# MJB Monitor Agent



[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[![Version: 1.0.0](https://img.shields.io/badge/Version-1.0.0-blue.svg)](https://github.com/benRootOps/mjb-monitor)



Agent DevOps modulaire pour déployer une stack Prometheus + Grafana, sans modifier le projet monitoré.

Il surveille tes projets et le serveur, et t'alerte sur Telegram quand quelque chose ne répond plus.



## ⚠️ Version 1.0.0 - Version initiale



MJB Monitor est en version 1.0.0. Le logiciel est solide et testé sur mes propres projets,

mais il s'agit d'une première version publique.



**Avant toute utilisation en production :**



1. Testez-le d'abord sur un projet simple, non critique.

2. Faites une sauvegarde de vos données et de vos configurations avant `mjb-monitor up`.

3. Lisez le README en entier, surtout les sections Sécurité et Limites connues.



**Ce que MJB Monitor ne garantit pas :**



- Il ne remplace pas une supervision externe : si toute la machine s'arrête, le notifier

  s'arrête avec elle et aucune alerte ne peut être envoyée.

- Il ne garantit pas la détection de 100% des pannes, ni la livraison de 100% des alertes

  en cas de coupure réseau prolongée, de panne matérielle ou de mauvaise configuration.

- Il est fourni "tel quel", sans garantie d'aucune sorte (voir `LICENSE`).



**Responsabilité :** Vous utilisez cet outil sous votre propre responsabilité.

L'auteur ne peut être tenu responsable d'une perte de données, d'une indisponibilité,

d'une alerte manquée ou d'une mauvaise configuration.



Si vous trouvez un bug, ouvrez une issue avec votre config (sans vos secrets) et

la sortie de `mjb-monitor doctor`. Je corrigerai les problèmes identifiés dans les

versions suivantes. Les retours sont bienvenus, mais merci de rester constructif.



## Architecture



```mermaid

flowchart LR

    CFG["config.yaml<br/>+ fichier de variables"] --> CLI

    CLI["mjb-monitor<br/>up · down · status · doctor · verify"] -->|génère| GEN["docker/generated<br/>compose · prometheus.yml<br/>provisioning Grafana · notifier.py"]

    GEN -->|docker compose up| STACK



    subgraph STACK["Stack Docker mjb-monitor"]

        PROM["Prometheus"]

        GRAF["Grafana"]

        NODE["node-exporter<br/>(host_metrics)"]

        NOTI["notifier<br/>(telegram_alerts)"]

        QUEUE[("file d'attente<br/>sur disque")]

    end



    subgraph PROJ["Tes projets (réseaux Docker externes)"]

        T1["cible /metrics"]

        T2["cible /metrics"]

    end



    PROM -->|scrape toutes les 15 s| T1

    PROM -->|scrape| T2

    PROM -->|scrape| NODE

    GRAF -->|requêtes| PROM

    NOTI -->|API targets| PROM

    NOTI --- QUEUE

    NOTI -->|sendMessage| TG["Telegram"]

    CLI -.->|status : lecture seule| PROM

    CLI -.->|verify · doctor : lecture seule| GEN

    USER["Toi"] -->|127.0.0.1:3000| GRAF

```



- Tu décris tes projets dans `config.yaml` ; l'agent génère tous les fichiers de la stack et la lance avec Docker Compose.

- Prometheus rejoint les réseaux Docker de tes projets pour lire leurs métriques : ton code n'est pas modifié.

- Les conteneurs `node-exporter` et `notifier` n'existent que si `host_metrics` et `telegram_alerts` sont activés.

- Les ports de Grafana et de Prometheus ne sont publiés que sur `127.0.0.1`. Le notifier n'ouvre aucun port.

- `status`, `verify` et `doctor` ne font que lire.



### Chemin d'une alerte, y compris hors connexion



```mermaid

sequenceDiagram

    participant P as Prometheus

    participant N as notifier

    participant Q as file sur disque

    participant T as Telegram

    N->>P: relevé (toutes les 15 s)

    P-->>N: cible DOWN

    N->>P: relevé suivant (30 s)

    P-->>N: toujours DOWN

    N->>Q: écrit l'alerte

    N->>T: envoie le message

    T--xN: pas de réseau

    Note over N,Q: le message reste dans la file, essais espacés (5 s à 5 min)

    N->>T: réseau revenu : renvoi dans l'ordre

    T-->>N: ok

    N->>Q: retire le message

```



## Démarrage



```bash

python -m venv .venv && source .venv/bin/activate

pip install -r requirements-dev.txt

pytest -v

```



## État d'avancement



- [x] `core/config_loader.py` : parsing + validation YAML (multi-projets)

- [x] `core/generator.py` : génération de `prometheus.yml` (un job par target, labels `project`/`target`)

- [x] `core/compose_generator.py` : `docker-compose.yml` (Prometheus + Grafana, réseaux externes, fallback hôte) + datasource Grafana

- [x] `cli/main.py` : `config validate`, `up`, `down`, `doctor`, `status`, `verify`

- [x] Preflight des ports (`GRAFANA_PORT`, `PROMETHEUS_PORT`) avec suggestion d'un port libre

- [x] `core/dashboard_generator.py` : dashboard Grafana « vue d'ensemble » provisionné (filtre par projet)

- [x] Images Docker épinglées par défaut, surchargeables (`PROMETHEUS_IMAGE`, `GRAFANA_IMAGE`, `NODE_EXPORTER_IMAGE`, `NOTIFIER_IMAGE`)

- [x] `doctor` : diagnostic complet sans rien modifier (y compris l'intégrité des fichiers générés)

- [x] `status` : état UP/DOWN des cibles par projet (via l'API de Prometheus, lecture seule)

- [x] Fichier de variables (mot de passe, Telegram, ports, images), utilisable hors du dossier du projet

- [x] Packaging de la commande `mjb-monitor`

- [x] Métriques du serveur (CPU, RAM, disque) via node-exporter, activées par `host_metrics: true`

- [x] Alertes Telegram avec file d'attente durable, activées par `telegram_alerts: true`

- [x] `up` retire les conteneurs orphelins (`--remove-orphans`) et ne recharge Prometheus que si nécessaire

- [x] Sécurité de l'agent : conteneurs durcis, `verify` (intégrité des fichiers générés), garde-fous du notifier

- [x] CI GitHub Actions validée (tests, fichiers générés, scripts, Trivy)

- [ ] `init`, `network create`, système de plugins



## Utilisation du CLI



```bash

export GRAFANA_ADMIN_PASSWORD='choisis-un-mot-de-passe-fort'   # ou dans ton fichier de variables

docker network create mjb-monitor-net     # une seule fois, si tes projets l'utilisent

mjb-monitor config validate

mjb-monitor up

mjb-monitor down

mjb-monitor doctor     # diagnostic en lecture seule : Docker, variables, réseaux, ports, images, intégrité des fichiers générés

mjb-monitor status     # état UP/DOWN des cibles par projet (code 1 si une cible n'est pas UP)

mjb-monitor verify     # compare les fichiers générés à ce que la configuration doit produire (lecture seule)

```



`python3 -m cli.main <commande>` fonctionne aussi.



Options globales (avant la commande) : `--config <fichier>`, `--output-dir <dossier>` et `--env-file <fichier>`.



Pour ta propre configuration : `cp config/config.yaml config/config.local.yaml`, puis

`mjb-monitor --config config/config.local.yaml up`. `config/config.local.yaml` est ignoré par git ;

`config/config.yaml` sert d'exemple et de référence pour les tests, ne mets pas ta configuration dedans.



Ports : Grafana écoute sur 3000 et Prometheus sur 9090 (en local uniquement). Si un port est occupé,

`up` s'arrête avant de générer quoi que ce soit et propose un port libre :



```bash

export GRAFANA_PORT=3001

export PROMETHEUS_PORT=9091

```



Images : versions épinglées par défaut (voir `core/compose_generator.py`) : Prometheus `v3.14.0`,

Grafana `13.2.0`, node-exporter `v1.8.2` et `python:3.10-slim` pour le notifier. Hors connexion, utilise celles

que tu as déjà en local :



```bash

export PROMETHEUS_IMAGE=prom/prometheus:latest

export GRAFANA_IMAGE=grafana/grafana:latest

export NODE_EXPORTER_IMAGE=prom/node-exporter:latest

```



Les images de k3s (containerd) ne sont pas visibles par Docker : vérifie avec `docker image ls`.

`up` ne vérifie pas la présence des images : Docker Compose télécharge celles qui manquent, et échoue hors

connexion. Lance `mjb-monitor doctor` avant `up` pour le savoir.



## Fichier de variables (`.env`) : mot de passe, Telegram, ports, images



Les commandes lisent un fichier de variables, au format `CLE=valeur`, une par ligne (sans `export`, sans

guillemets), avec `#` pour les commentaires et sans expansion de variables. Variables reconnues :



| Variable                                                                     | Rôle                                                        |

| ---------------------------------------------------------------------------- | ----------------------------------------------------------- |

| `GRAFANA_ADMIN_PASSWORD`                                                     | mot de passe de Grafana (obligatoire, 8 caractères minimum) |

| `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID`                                         | alertes Telegram (si `telegram_alerts: true`)               |

| `GRAFANA_PORT`, `PROMETHEUS_PORT`                                            | ports locaux (3000 et 9090 par défaut)                      |

| `PROMETHEUS_IMAGE`, `GRAFANA_IMAGE`, `NODE_EXPORTER_IMAGE`, `NOTIFIER_IMAGE` | images Docker                                               |

| `TZ`                                                                         | fuseau d'affichage des alertes (`Africa/Douala` par défaut) |



**Où l'agent cherche le fichier**, dans cet ordre : l'option `--env-file`, la variable `MJB_ENV_FILE`, puis

`.env` dans le dossier où tu lances la commande. `--env-file ""` (ou `MJB_ENV_FILE` vide) désactive la lecture.

**Une variable déjà définie dans ton terminal a priorité sur le fichier** : si une valeur du fichier semble

ignorée, vérifie avec `env | grep NOM`.



### Déplacer le fichier hors du dossier du projet (recommandé)



Garder les secrets en dehors du dépôt évite de les committer par erreur. Procédure :



1. Crée un dossier réservé à ton utilisateur :

   ```bash

   mkdir -p ~/secrets && chmod 700 ~/secrets

   ```

2. Place le fichier dedans :

   ```bash

   mv .env ~/secrets/mjb.env          # si tu as déjà un .env dans le projet

   # ou, pour partir du modèle :

   cp .env.example ~/secrets/mjb.env

   ```

3. Restreins ses droits, puis renseigne les valeurs avec ton éditeur :

   ```bash

   chmod 600 ~/secrets/mjb.env

   ```

4. Dis à l'agent où le trouver, une fois pour toutes :

   ```bash

   echo 'export MJB_ENV_FILE="$HOME/secrets/mjb.env"' >> ~/.bashrc

   source ~/.bashrc

   ```

   Ou ponctuellement, avec un chemin absolu : `mjb-monitor --env-file /home/<utilisateur>/secrets/mjb.env up`.

5. Vérifie sans afficher les valeurs :

   ```bash

   echo "$MJB_ENV_FILE"

   ls -l "$MJB_ENV_FILE"          # doit afficher -rw-------

   mjb-monitor doctor             # doit afficher « Fichier ... chargé (droits restreints) »

   ```

6. Vérifie que git ne suit aucun vrai fichier de variables :

   ```bash

   git ls-files | grep -i env     # seul .env.example peut apparaître

   grep -qx ".env" .gitignore || echo ".env" >> .gitignore

   ```

   Si un vrai `.env` avait été committé, retire-le de l'index avec `git rm --cached .env` **et change les mots

   de passe et jetons qu'il contenait** : le retirer de l'index n'efface pas l'historique.



Points à connaître :



- N'affiche pas le contenu avec `cat` devant quelqu'un ou dans une capture d'écran : il contient tes secrets.

  Pour contrôler sans les montrer, utilise `doctor` ou `grep -c . "$MJB_ENV_FILE"` (nombre de lignes).

- `MJB_ENV_FILE` défini dans `~/.bashrc` n'est lu que par les terminaux interactifs. Pour `cron`, `systemd` ou

  une CI, passe `--env-file` avec un chemin absolu.

- Quand un port est occupé et que tu es dans un terminal interactif, `up` propose un port libre et

  l'**enregistre dans ce fichier** : il doit donc rester modifiable par ton utilisateur. Sans terminal, `up`

  échoue en indiquant la variable à définir.

- Les valeurs ne sont jamais affichées. `doctor` signale un fichier lisible par d'autres utilisateurs.

- Lancée à la main, `docker compose` ne lit pas ce fichier : exporte d'abord les variables.

- **Est-ce sûr en production ?** Acceptable pour un seul serveur si le fichier est en 600, hors de git

  et hors de toute image Docker. Limites : le mot de passe et le jeton sont transmis aux conteneurs comme

  variables d'environnement (visibles avec `docker inspect`). Sur un serveur partagé ou une plateforme

  d'orchestration, préfère le gestionnaire de secrets de la plateforme (variables secrètes de la CI,

  Docker secrets, `systemd` credentials, Vault).



## Surveiller le serveur (CPU, RAM, disque)



Ajoute `host_metrics: true` au premier niveau du YAML, au même niveau que `projects` :



```yaml

projects:

  - name: mon-projet

    network: mon-reseau

    targets:

      - name: api

        host: api

        port: 8000



host_metrics: true

```



`up` ajoute alors :



- un conteneur `node-exporter` : aucun port publié, racine de l'hôte montée en lecture seule, pas de `docker.sock` ;

- un job Prometheus `node` (sans labels `project` ni `target`) ;

- six panneaux « Serveur » dans le dashboard : jauges CPU, RAM et disque le plus rempli, puis courbes CPU,

  RAM et disque par point de montage (les systèmes `tmpfs`, `overlay`, etc. sont exclus).



Le serveur n'est pas compté dans « Cibles UP », « Cibles DOWN » ni « Projets ». `status` l'affiche dans une

section « Serveur » et renvoie le code 1 s'il est DOWN. `doctor` vérifie la présence de l'image.



- Les valeurs sont celles de la machine où tourne Docker. Dans une VM, ce sont celles de la VM, pas de l'hôte :

  elles bougent avec celles du système hôte sans lui être égales.

- Image par défaut `prom/node-exporter:v1.8.2`, surchargeable avec `NODE_EXPORTER_IMAGE`.

- Désactivation : mets `host_metrics: false` (ou retire la ligne) puis relance `up`. Le conteneur est supprimé,

  le job `node` et les panneaux disparaissent. L'historique reste dans Prometheus jusqu'à la fin de sa rétention.

- La valeur doit être `true` ou `false` : toute autre valeur est refusée par `config validate`.



## Alertes Telegram



Ajoute `telegram_alerts: true` au premier niveau du YAML. C'est l'unique interrupteur : le bloc

`plugins.telegram` n'est pas utilisé. `up` ajoute alors un conteneur `notifier` (image `python:3.10-slim`,

surchargeable avec `NOTIFIER_IMAGE`, sans port ouvert) qui interroge Prometheus toutes les 15 secondes et écrit

sur Telegram :



- **« MJB Monitor est en place »** au démarrage, avec l'état de chaque cible ;

- **un message quand une cible ne répond plus**, après 30 secondes pour éviter les fausses alertes, avec la

  cause probable en français (service arrêté, nom introuvable, délai dépassé, erreur HTTP...), puis un message

  de rétablissement avec la durée de la panne ;

- la même chose pour le serveur (`host_metrics`) et pour Prometheus lui-même.



**Aucune alerte n'est perdue.** Chaque message est écrit sur disque (volume `mjb-monitor_notifier-data`) avant

l'envoi et n'en sort que lorsqu'il est livré. Si la connexion est coupée, les essais sont espacés (jusqu'à

5 minutes) et les messages partent dans l'ordre à la reconnexion, précédés de « Message en retard » avec l'heure

réelle de l'événement. L'état des pannes en cours survit aussi à un redémarrage.



Prérequis :



1. Sur Telegram, ouvre @BotFather, envoie `/newbot`, choisis un nom puis un identifiant finissant par `bot` :

   il te donne le jeton (`TELEGRAM_TOKEN`).

2. Écris un message à ton bot, puis ouvre `https://api.telegram.org/bot<JETON>/getUpdates` dans un navigateur :

   le nombre après `"chat":{"id":` est `TELEGRAM_CHAT_ID`. Si la réponse est vide, écris d'abord au bot.

3. Ajoute `TELEGRAM_TOKEN=...` et `TELEGRAM_CHAT_ID=...` dans ton fichier de variables (voir plus haut).

4. `mjb-monitor doctor` vérifie les deux variables et l'image ; `up` refuse de démarrer si elles manquent.



Le fuseau d'affichage est `Africa/Douala` (variable `TZ`) ; si l'image n'a pas les données de fuseau, un

décalage fixe de +1 h est utilisé (`MJB_UTC_OFFSET` pour le changer).



Désactivation : `telegram_alerts: false`, puis `up` : le notifier est retiré, mais sa file reste dans le volume.

Pour repartir d'une file vide : `docker volume rm mjb-monitor_notifier-data` (une fois le conteneur retiré).

Si le jeton fuite, révoque-le avec `/revoke` dans @BotFather.



Limite : si toute la machine s'arrête, le notifier s'arrête avec elle et personne n'est prévenu. Seul un

contrôle extérieur (une autre machine, un service externe) peut détecter ce cas.



## Lancer la stack générée manuellement (sans le CLI)



```bash

export GRAFANA_ADMIN_PASSWORD='choisis-un-mot-de-passe-fort'

docker network create mjb-monitor-net   # si le réseau n'existe pas encore

docker compose -f docker/generated/docker-compose.yml up -d

```



Grafana : http://127.0.0.1:3000 (utilisateur `admin`). Prometheus : http://127.0.0.1:9090



## Relancer `up` après un changement de configuration



`up` régénère les fichiers puis lance `docker compose up -d --remove-orphans` : un service retiré de la

configuration (par exemple `node-exporter` ou `notifier`) est supprimé.



Prometheus ne surveille pas son fichier de configuration. Si Prometheus tournait déjà et que `prometheus.yml`

a changé, `up` lui envoie `SIGHUP` pour qu'il le relise, **sauf** si la définition du service `prometheus` a

elle aussi changé dans le compose (image, réseaux, volumes) : Compose recrée alors le conteneur, qui lit déjà

le nouveau fichier. Le `SIGHUP` n'est jamais envoyé à un Prometheus arrêté ou en train de démarrer, car il

le tuerait.



`up` rend la main dès que les conteneurs démarrent : un `status` lancé aussitôt peut répondre « Prometheus

injoignable » ou « absente ». Attends quelques secondes et relance.



Le scénario `scripts/e2e.sh reload` vérifie le rechargement avec un vrai Docker.



Les fichiers générés sont écrits en place (droits 644, dossiers 755, indépendamment de l'umask) : le

fichier `prometheus.yml` est monté tel quel dans le conteneur, un remplacement par rename ne serait pas vu.



Si tu changes le nom d'une cible, l'ancienne série reste visible dans Grafana (état DOWN) pendant la durée de

la fenêtre affichée, puis disparaît d'elle-même.



## Validation de la configuration



`config validate` (et chaque commande) refuse :



- un hôte vide ou invalide (nom d'hôte ou IPv4 ; IPv6 non géré), un nom de cible hors `[a-z0-9_-]`,

  un `metrics_path` qui ne commence pas par `/` ;

- un nom de réseau invalide, ou le nom réservé `monitoring` (réseau interne de la stack) ;

- deux cibles qui produiraient le même job Prometheus (`<projet>-<cible>`) ;

- `projects`, `targets` ou `plugins` qui n'ont pas la bonne forme, ou un fichier non lisible / non UTF-8 ;

- une clé de plugin qui ressemble à un secret en clair (`token`, `password`, `secret`, `api_key`, ...,

  même imbriquée) : utilise une clé `*_env` qui nomme une variable d'environnement ;

- un `host_metrics` ou un `telegram_alerts` qui n'est pas un booléen.



## Installation de la commande `mjb-monitor`



Avec pip (nécessite une connexion la première fois, pour récupérer `setuptools` et `wheel`) :



```bash

python3 -m venv .venv && source .venv/bin/activate

pip install -e .

mjb-monitor --help

mjb-monitor doctor

```



Hors connexion, deux solutions :



- `pip install -e . --no-build-isolation` si `setuptools` (version 64 ou plus) et `wheel` sont déjà installés ;

- ou le lanceur `bin/mjb-monitor`, qui n'a besoin de rien : `chmod +x bin/mjb-monitor`, puis

  `ln -s "$PWD/bin/mjb-monitor" ~/.local/bin/mjb-monitor` (le dossier `~/.local/bin` doit être dans ton `PATH`).



La commande lit `config/config.yaml` et écrit dans `docker/generated` **relativement au dossier où tu la lances** :

place-toi dans le dossier de ton projet de monitoring (ou passe `--config` et `--output-dir`).



## Sécurité de l'agent



L'agent déploie des conteneurs et exécute du code (le notifier) : il faut aussi le protéger lui-même.



**Conteneurs durcis.** Chaque service de la stack tourne sans capacités (`cap_drop: ALL`) et avec

`no-new-privileges`. Prometheus, node-exporter et le notifier ont un système de fichiers en lecture seule ;

Prometheus et Grafana tournent en utilisateur non privilégié, le notifier en `nobody` avec une limite de

processus et de mémoire. Aucun conteneur ne monte `docker.sock`, et les ports ne sont publiés que sur

`127.0.0.1`. Le notifier n'a aucun port ouvert ; un conteneur d'initialisation, sans réseau, ne fait que

régler les droits de son volume.



**Intégrité des fichiers générés.** Les fichiers de `docker/generated` sont montés dans les conteneurs ou lus

au démarrage : celui qui peut les modifier peut faire exécuter du code. Comme la génération est déterministe,

`mjb-monitor verify` recalcule ce que la configuration doit produire et le compare au disque. Il signale :



- un contenu modifié (avec un extrait de la différence), un fichier absent ou en trop ;

- un lien symbolique, un propriétaire inattendu, des fichiers modifiables par d'autres utilisateurs ;

- une configuration modifiable par tous.



Un fichier en trop dans `grafana/` est une anomalie (Grafana le chargerait) ; ailleurs, un simple avertissement.

`verify` ne modifie rien et renvoie 1 en cas d'anomalie. `doctor` l'exécute aussi.



`up` ne lance pas `verify` : il régénère les fichiers et écrase toute modification. Il refuse en revanche

d'écrire à travers un lien symbolique. Lance `verify` (ou `doctor`) avant un `up` si tu veux savoir si les

fichiers ont été touchés.



**Garde-fous du notifier.** La file de messages est plafonnée (200 ; les plus anciens sont remplacés par un

message qui dit combien d'alertes ont été supprimées), une cible qui change d'état plus de 6 fois par heure est

suspendue avec un message, les messages sont coupés à la limite de Telegram, et un fichier de file trop gros

ou corrompu est mis de côté ou nettoyé au démarrage.



**Secrets.** Aucun secret n'est écrit dans les fichiers générés (uniquement des références `${VAR}`). Garde

ton fichier de variables hors du projet, en 600, dans un dossier en 700.



**Limites**



- Ça réduit les dégâts d'un conteneur compromis ; ça ne protège pas contre quelqu'un qui est déjà `root`

  sur la machine, ni contre une modification du code de l'agent lui-même.

- L'utilisateur du groupe `docker` a de fait les droits de `root` : limite ce groupe.

- Les images sont repérées par leur tag, pas par leur digest : un tag peut être retagué sur une autre image

  (en local, `v3.0.1` et `latest` pouvaient désigner la même image). Vérifie les versions réelles, par exemple

  `docker run --rm --entrypoint /bin/prometheus <image> --version`.

- Les secrets passés en variables d'environnement restent visibles par `docker inspect`.

- Le notifier s'arrête avec la machine : une panne totale n'est pas signalée.



## Intégration continue



Le workflow `.github/workflows/ci.yml` s'exécute à chaque push et pull request :



- **Tests** : `pytest` sur Python 3.10 et 3.12.

- **Fichiers générés** : génère la stack depuis `config/config.yaml`, puis valide `docker-compose.yml`

  (`docker compose config`), `prometheus.yml` (`promtool check config`) et le JSON du dashboard Grafana.

- **Scripts** : syntaxe de `scripts/e2e.sh` (+ ShellCheck à titre informatif).

- **Sécurité** : scan Trivy, bloquant sur HIGH et CRITICAL.



Limite : la CI génère la stack avec `host_metrics` et `telegram_alerts` désactivés ; le service

`node-exporter` et le notifier ne sont pas encore validés par ce workflow.



<!-- Le ci présent concerne uniquement la phase de conception de l'agent celui si pouvant se lancer si tu

commite l'agent sur ton depôt git mais le worflow ne bloque pas le push si github pas configurer

 -->



Le workflow `.github/workflows/ci.yml` est prévu pour s'exécuter à chaque push et pull request :



- **Tests** : `pytest` sur Python 3.10 et 3.12.

- **Fichiers générés** : génère la stack depuis `config/config.yaml`, puis valide `docker-compose.yml`

  (`docker compose config`), `prometheus.yml` (`promtool check config`) et le JSON du dashboard Grafana.

- **Scripts** : syntaxe de `scripts/e2e.sh` (+ ShellCheck à titre informatif).

- **Sécurité** : scan Trivy (dépendances, secrets, configuration), bloquant sur HIGH et CRITICAL.



Dependabot est configuré pour mettre à jour chaque semaine les actions GitHub et les dépendances Python.



## Grafana : impossible de se connecter avec le mot de passe défini



Le mot de passe `GRAFANA_ADMIN_PASSWORD` n'est appliqué qu'à la **création** du volume `mjb-monitor_grafana-data`.

Si ce volume existe déjà (premier `up` avec un autre mot de passe, ou lancé par `scripts/e2e.sh` qui

utilise `test-password-local`), Grafana garde l'ancien mot de passe. Utilisateur : `admin`.



```bash

# Option 1 : changer le mot de passe dans le conteneur qui tourne

docker compose -f docker/generated/docker-compose.yml exec grafana \

  grafana cli admin reset-admin-password "$GRAFANA_ADMIN_PASSWORD"



# Option 2 : repartir de zéro (supprime les données Grafana ; les dashboards sont reprovisionnés)

mjb-monitor down

docker volume rm mjb-monitor_grafana-data

mjb-monitor up

```



## Limites connues



- Un seul projet Compose (`mjb-monitor`) : une seule stack par machine.

- Hôtes IPv6 non gérés ; `status` interroge `127.0.0.1` sur `PROMETHEUS_PORT`.

- Les métriques serveur sont celles de la machine (ou VM) où tourne Docker ; pas de métriques réseau de l'hôte.

- `scripts/e2e.sh` régénère `docker/generated` avec sa propre config : relance `up` avec ta config après l'avoir lancé.

- `up` ne vérifie pas les images et n'attend pas que Prometheus réponde (voir plus haut).

- Le champ `plugins` n'a pas encore de système de plugins derrière lui : seules les clés `*_env` sont contrôlées

  par `doctor`.


