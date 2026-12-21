# MJB Monitor Agent

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Version: 1.0.1](https://img.shields.io/badge/Version-1.0.1-blue.svg)](https://github.com/benRootOps/mjb-monitor)

Do you have 2–3 small Docker projects and are you tired of discovering that they have been DOWN for three days?

MJB Monitor deploys a complete Prometheus + Grafana stack with a single command, without modifying your code.

Optionally, it also monitors your server (CPU, RAM, disk) and sends Telegram alerts, even if your network connection is temporarily unavailable.

## Configuration Example

```yaml
projects:
  - name: my-api
    network: my-network
    targets:
      - name: api
        host: api
        port: 8000

host_metrics: true
telegram_alerts: true
```

Result: one command, one dashboard, one Telegram alert.

## Table of Contents

- [Version 1.0.1](#version-101)
- [Quick Start](#quick-start)
- [Development Status](#development-status)
- [Architecture](#architecture)
- [CLI Usage](#cli-usage)
- [Environment Variables File](#environment-variables-file-env)
- [Scrape Settings](#scrape-settings)
- [Monitor Your Server](#monitor-your-server-cpu-ram-disk)
- [Telegram Alerts](#telegram-alerts)
- [Manually Starting the Generated Stack](#manually-starting-the-generated-stack-without-the-cli)
- [Running up After a Configuration Change](#running-up-after-a-configuration-change)
- [Configuration Validation](#configuration-validation)
- [Installation](#installing-the-mjb-monitor-command)
- [Security](#agent-security)
- [Tests](#tests)
- [Continuous Integration](#continuous-integration)
- [Grafana Troubleshooting](#grafana-cannot-log-in-with-the-configured-password)
- [Uninstallation](#uninstallation)
- [Known Limitations](#known-limitations)
- [Changelog](#changelog)

## Version 1.0.1

MJB Monitor is currently at version 1.0.1. The software is stable and has been tested on my own projects, but it is still a young release.

**Before using it in production:**

1. Test it first on a simple, non-critical project.
2. Back up your data and configurations before running `mjb-monitor up`.
3. Read the entire README, especially the Security and Known Limitations sections.

**What MJB Monitor does not guarantee:**

- It does not replace external monitoring.
- It does not guarantee the detection of 100% of failures or the delivery of 100% of alerts in the event of prolonged network outages, hardware failures, or incorrect configuration.
- It is provided "as is", without any warranty of any kind (see [`LICENSE`](LICENSE)).

**Liability:** You use this tool at your own risk. The author cannot be held responsible for data loss, service downtime, missed alerts, or incorrect configuration.

If you find a bug, open an issue with your configuration (without your secrets) and the output of `mjb-monitor doctor`. Feedback is welcome; please keep it constructive.

## Quick Start

**Requirements:** Python 3.10+, Docker + Docker Compose v2. Tested on Ubuntu (VM). macOS and Windows (WSL2): not tested.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
export GRAFANA_ADMIN_PASSWORD='choose-a-strong-password'
docker network create mjb-monitor-net   # only once (network used by the example configuration)

mjb-monitor config validate
mjb-monitor up
```

- Grafana: <http://127.0.0.1:3000> (username: `admin`)
- Prometheus: <http://127.0.0.1:9090>

For offline installation, see [Installing the Command](#installing-the-mjb-monitor-command).

## Development Status

- [x] `core/config_loader.py`: YAML parsing and validation (multi-project support).
- [x] `core/generator.py`: generates `prometheus.yml` (one job per target, `project` / `target` labels).
- [x] `core/compose_generator.py`: generates `docker-compose.yml` (Prometheus + Grafana, external networks, host fallback) and Grafana datasource configuration.
- [x] `cli/main.py`: `config validate`, `up`, `down`, `doctor`, `status`, `verify`.
- [x] Port preflight checks (`GRAFANA_PORT`, `PROMETHEUS_PORT`) with suggestions for available ports.
- [x] `core/dashboard_generator.py`: provisions a Grafana overview dashboard (project filter).
- [x] Dashboard: "No data" counters appear in grey when Prometheus is unavailable, with automatic refresh every 10 seconds.
- [x] `scrape_interval` and `scrape_timeout` settings.
- [x] Docker images pinned by default and configurable through environment variables.
- [x] `doctor`: full diagnostics without modifying anything (including generated file integrity).
- [x] `status`: UP/DOWN status of targets by project (through the Prometheus API, read-only).
- [x] Environment variables file (password, Telegram, ports, images), usable outside the project directory.
- [x] `mjb-monitor` CLI packaging.
- [x] Server metrics (CPU, RAM, disk) through node-exporter, enabled with `host_metrics: true`.
- [x] Telegram alerts with a durable message queue, enabled with `telegram_alerts: true`.
- [x] `up` removes orphan containers (`--remove-orphans`) and reloads Prometheus only when necessary.
- [x] Agent security: hardened containers, `verify` (generated file integrity), notifier safeguards.
- [x] GitHub Actions CI (tests, generated files, scripts, Trivy secrets scan).
- [ ] `init`, `network create`, plugin system.

## Architecture

```mermaid
flowchart LR
    CFG["config.yaml<br/>+ environment variables file"] --> CLI
    CLI["mjb-monitor<br/>up · down · status · doctor · verify"] -->|generates| GEN["docker/generated<br/>compose · prometheus.yml<br/>Grafana provisioning · notifier.py"]
    GEN -->|docker compose up| STACK

    subgraph STACK["MJB Monitor Docker Stack"]
        PROM["Prometheus"]
        GRAF["Grafana"]
        NODE["node-exporter<br/>(host_metrics)"]
        NOTI["notifier<br/>(telegram_alerts)"]
        QUEUE[("disk-based<br/>message queue")]
    end

    subgraph PROJ["Your projects (external Docker networks)"]
        T1["target /metrics"]
        T2["target /metrics"]
    end

    PROM -->|periodic scrape| T1
    PROM -->|scrape| T2
    PROM -->|scrape| NODE
    GRAF -->|queries| PROM
    NOTI -->|targets API| PROM
    NOTI --- QUEUE
    NOTI -->|sendMessage| TG["Telegram"]
    CLI -.->|status: read-only| PROM
    CLI -.->|verify · doctor: read-only| GEN
    USER["You"] -->|127.0.0.1:3000| GRAF
```

- You describe your projects in `config.yaml`; the agent generates the stack files and starts the stack with Docker Compose.
- Prometheus joins your projects' Docker networks to collect their metrics: your code is not modified.
- Prometheus scrapes targets every 15 seconds by default (configurable).
- The `node-exporter` and `notifier` containers are only created when `host_metrics` and `telegram_alerts` are enabled.
- Grafana and Prometheus ports are only exposed on `127.0.0.1`. The notifier does not expose any ports.
- `status`, `verify`, and `doctor` are read-only operations.

### Alert Flow, Including Network Outages

```mermaid
sequenceDiagram
    participant P as Prometheus
    participant N as notifier
    participant Q as disk queue
    participant T as Telegram
    N->>P: check (every 15 s)
    P-->>N: target DOWN
    N->>P: next check (30 s)
    P-->>N: still DOWN
    N->>Q: writes the alert
    N->>T: sends the message
    T--xN: network unavailable
    Note over N,Q: message remains in the queue, with retry intervals (5 s to 5 min)
    N->>T: network restored: resend in order
    T-->>N: ok
    N->>Q: removes the message
```

## CLI Usage

```bash
export GRAFANA_ADMIN_PASSWORD='choose-a-strong-password'
docker network create mjb-monitor-net

mjb-monitor config validate
mjb-monitor up
mjb-monitor down
mjb-monitor doctor
mjb-monitor status
mjb-monitor verify
```

- `doctor`: read-only diagnostics (Docker, environment variables, networks, ports, images, generated file integrity).
- `status`: UP/DOWN status of targets by project (exit code 1 if a target is not UP).
- `verify`: compares generated files with what the configuration is expected to produce (read-only).

You can also use `python3 -m cli.main <command>`.

Global options (before the command): `--config <file>`, `--output-dir <directory>`, and `--env-file <file>`.

For your own configuration:

```bash
cp config/config.yaml config/config.local.yaml
mjb-monitor --config config/config.local.yaml up
```

`config/config.local.yaml` is ignored by Git. `config/config.yaml` is used as an example and test reference: do not put your own configuration in it.

### Ports

Grafana listens on `3000` and Prometheus on `9090` (locally only). If a port is already in use, `up` stops before generating anything and suggests an available port:

```bash
export GRAFANA_PORT=3001
export PROMETHEUS_PORT=9091
```

### Docker Images

Image versions are pinned by default (see `core/compose_generator.py`):

- Prometheus: `v3.14.0`
- Grafana: `13.2.0`
- node-exporter: `v1.8.2`
- notifier: `python:3.10-slim`

They can be overridden through the corresponding environment variables.

When offline, use images already available locally:

```bash
export PROMETHEUS_IMAGE=prom/prometheus:latest
export GRAFANA_IMAGE=grafana/grafana:latest
export NODE_EXPORTER_IMAGE=prom/node-exporter:latest
```

Images stored in k3s (containerd) are not visible to Docker: check with `docker image ls`.

`up` does not check whether the images are available: Docker Compose downloads missing images and fails if you are offline. Run `mjb-monitor doctor` before `up` to check.

## Environment Variables File (`.env`)

The environment variables file allows you to define the Grafana password, Telegram settings, ports, and Docker images.

Create your file from the template:

```bash
cp .env.example .env
```

Format: `KEY=value`, one per line (no `export`, no quotes), `#` for comments, no variable expansion.

| Variable | Purpose |
| --- | --- |
| `GRAFANA_ADMIN_PASSWORD` | Grafana password (required, at least 8 characters). |
| `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID` | Telegram alerts (when `telegram_alerts: true`). |
| `GRAFANA_PORT`, `PROMETHEUS_PORT` | Local ports (3000 and 9090 by default). |
| `PROMETHEUS_IMAGE`, `GRAFANA_IMAGE`, `NODE_EXPORTER_IMAGE`, `NOTIFIER_IMAGE` | Docker images. |
| `TZ` | Alert display timezone (`Africa/Douala` by default). |

**File lookup order:** the `--env-file` option, then the `MJB_ENV_FILE` variable, then `.env` in the directory where you run the command.

`--env-file ""` (or an empty `MJB_ENV_FILE`) disables file loading.

**A variable already defined in your terminal takes priority over the file.** If a value from the file seems to be ignored, check with:

```bash
env | grep NAME
```

> **For production:** keep your environment variables file outside the project, with `600` permissions, inside a directory with `700` permissions. See [Production Secrets](#production-secrets). Never display it using `cat` in front of someone or in a screenshot.

## Scrape Settings

At the top level of the YAML file, you can define two optional settings:

```yaml
scrape_interval: 30s # from 5s to 5m (default: 15s)
scrape_timeout: 20s # from 1s up to the interval (default: 10s, or the interval if shorter)
```

On a heavily loaded machine, a longer timeout helps avoid false `context deadline exceeded` errors and targets incorrectly reported as DOWN.

The CPU calculation window follows the scrape interval (`max(1m, 4 × interval)`).

The dashboard automatically refreshes every 10 seconds (available options: 5s, 10s, 30s, 1m, 5m).

When Prometheus becomes unavailable, counters turn grey and display "No data" instead of showing outdated values.

## Monitor Your Server (CPU, RAM, Disk)

Add `host_metrics: true` at the top level of your YAML file, at the same level as `projects`:

```yaml
projects:
  - name: my-project
    network: my-network
    targets:
      - name: api
        host: api
        port: 8000

host_metrics: true
```

`up` will then add:

- A `node-exporter` container: no published ports, the host root filesystem mounted read-only, no `docker.sock`.
- A Prometheus `node` job (without `project` or `target` labels).
- Six "Server" panels in the dashboard: CPU, RAM, and most-used disk gauges, followed by CPU, RAM, and disk usage graphs per mount point (`tmpfs`, `overlay`, etc. filesystems are excluded).

The server is not included in "Targets UP", "Targets DOWN", or "Projects". `status` displays it in a "Server" section and returns exit code 1 if it is DOWN. `doctor` checks whether the image is available.

- Values come from the machine running Docker. Inside a VM, these are the VM's metrics, not the host machine's.
- Default image: `prom/node-exporter:v1.8.2`, configurable through `NODE_EXPORTER_IMAGE`.
- To disable it: set `host_metrics: false` (or remove the line), then run `up` again. The container is removed, along with the `node` job and its panels. Historical data remains in Prometheus until its retention period expires.
- The value must be `true` or `false`: any other value is rejected by `config validate`.

## Telegram Alerts

Add `telegram_alerts: true` at the top level of the YAML file. This is the only switch: the `plugins.telegram` block is not used.

`up` will then add a `notifier` container (image `python:3.10-slim`, configurable through `NOTIFIER_IMAGE`, with no exposed ports). It queries Prometheus every 15 seconds and sends messages to Telegram:

- **"MJB Monitor est en place"** is sent once, with the status of each target. The message is not sent again on every restart, unless you change `TELEGRAM_CHAT_ID` or start with an empty queue.
- **A message when a target becomes unavailable**, after 30 seconds to avoid false alerts. It includes the probable cause in French (stopped service, unresolved hostname, timeout, HTTP error, etc.), followed by a recovery message indicating the outage duration.
- The same behavior applies to the server (`host_metrics`) and Prometheus itself.

Each message is written to disk (volume `mjb-monitor_notifier-data`) before being sent and is only removed from the queue once successfully delivered.

If the connection is lost, retry intervals increase (up to 5 minutes). When the connection is restored, messages are sent in order, prefixed with "Message en retard" and the actual event time.

The state of ongoing outages also survives restarts.

### Requirements

1. On Telegram, open [@BotFather](https://t.me/BotFather), send `/newbot`, choose a name and then a username ending in `bot`. BotFather will provide the token (`TELEGRAM_TOKEN`).
2. Send a message to your bot, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser. The number after `"chat":{"id":` is your `TELEGRAM_CHAT_ID`. If the response is empty, send a message to the bot first.
3. Add `TELEGRAM_TOKEN=...` and `TELEGRAM_CHAT_ID=...` to your environment variables file.
4. `mjb-monitor doctor` checks both variables and the image; `up` refuses to start if they are missing.

The display timezone is `Africa/Douala` (the `TZ` variable). If the image does not contain timezone data, a fixed +1-hour offset is used (`MJB_UTC_OFFSET` can be used to change it).

**To disable alerts:** set `telegram_alerts: false`, then run `up`. The notifier is removed, but its queue remains in the volume.

To start with an empty queue:

```bash
docker volume rm mjb-monitor_notifier-data
```

Run this after the container has been removed.

If your token is leaked, revoke it using `/revoke` in @BotFather.

## Manually Starting the Generated Stack (Without the CLI)

```bash
export GRAFANA_ADMIN_PASSWORD='choose-a-strong-password'
docker network create mjb-monitor-net
docker compose -f docker/generated/docker-compose.yml up -d
```

## Running `up` After a Configuration Change

`up` regenerates the files and then runs:

```bash
docker compose up -d --remove-orphans
```

A service removed from the configuration (for example, `node-exporter` or `notifier`) is removed.

Prometheus does not automatically monitor its configuration file. If Prometheus is already running and `prometheus.yml` has changed, `up` sends it `SIGHUP` so it reloads the file, unless the Prometheus service definition has also changed in Compose (image, networks, volumes). In that case, Compose recreates the container, which automatically reads the new file.

`SIGHUP` is never sent to a stopped or starting Prometheus instance, because it would terminate it.

`up` returns as soon as the containers start: running `status` immediately afterward may return "Prometheus unreachable" or "missing". Wait a few seconds and run it again.

The `scripts/e2e.sh reload` scenario verifies reloading using a real Docker instance.

Generated files are written in place (permissions 644, directories 755, regardless of umask): `prometheus.yml` is mounted directly into the container; replacing it through a rename would not be detected.

If you change a target's name, the old series remains visible in Grafana (DOWN) for the duration of the displayed time window, then disappears automatically.

## Configuration Validation

`config validate` (and every command) rejects:

- An empty or invalid host (hostname or IPv4; IPv6 is not supported), a target name outside `[a-z0-9_-]`, or a `metrics_path` that does not start with `/`.
- An invalid network name or the reserved name `monitoring` (the stack's internal network).
- Two targets that would generate the same Prometheus job (`<project>-<target>`).
- `projects`, `targets`, or `plugins` with an incorrect structure, or a file that cannot be read or is not UTF-8.
- A plugin key that looks like a plaintext secret (`token`, `password`, `secret`, `api_key`, etc., including nested keys): use a `*_env` key that references an environment variable instead.
- A `host_metrics` or `telegram_alerts` value that is not a boolean.
- A `scrape_interval` or `scrape_timeout` value outside the allowed limits.

## Installing the `mjb-monitor` Command

Using pip (requires an internet connection the first time to download `setuptools` and `wheel`):

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
mjb-monitor --help
mjb-monitor config validate
```
Before the first `up`, `mjb-monitor doctor` reports the missing Docker network and generated files: that's normal.

For offline installation, there are two options:

- `pip install -e . --no-build-isolation` if `setuptools` (version 64 or higher) and `wheel` are already installed.
- Or use the `bin/mjb-monitor` launcher, which requires nothing else:

```bash
chmod +x bin/mjb-monitor
ln -s "$PWD/bin/mjb-monitor" ~/.local/bin/mjb-monitor
```

The `~/.local/bin` directory must be included in your `PATH`.

The command reads `config/config.yaml` and writes to `docker/generated` **relative to the directory where you run it**: make sure you are inside your monitoring project directory (or pass `--config` and `--output-dir`).

## Agent Security

The agent deploys containers and executes code (the notifier), so it must also protect itself.

### Hardened Containers

Every service in the stack runs without Linux capabilities (`cap_drop: ALL`) and with `no-new-privileges`.

Prometheus, node-exporter, and the notifier use read-only filesystems. Prometheus and Grafana run as non-privileged users, while the notifier runs as `nobody` with process and memory limits.

No container mounts `docker.sock`, and ports are only published on `127.0.0.1`.

The notifier exposes no ports; a network-isolated initialization container only sets the permissions on its volume.

### Generated File Integrity

Files in `docker/generated` are mounted into containers or read at startup: anyone who can modify them may be able to execute code.

Since generation is deterministic, `mjb-monitor verify` recalculates what the configuration should produce and compares it with the files on disk.

It reports:

- Modified content (with a diff excerpt), missing files, or unexpected files.
- Symbolic links, unexpected ownership, and files writable by other users.
- Configuration files writable by everyone.

An unexpected file in `grafana/` is treated as an anomaly (Grafana would load it); elsewhere, it is only a warning.

`verify` does not modify anything and returns exit code 1 if an anomaly is found. `doctor` also runs it.

`up` does not run `verify`: it regenerates the files and overwrites any modifications. However, it refuses to write through a symbolic link.

Run `verify` (or `doctor`) before `up` if you want to check whether the generated files have been modified.

### Notifier Safeguards

The message queue is capped at 200 entries; older messages are replaced by a message indicating how many alerts were dropped.

A target that changes state more than 6 times per hour is suspended, with a notification.

Messages are truncated to Telegram's size limit, and an oversized or corrupted queue file is quarantined or cleaned up at startup.

### Secrets

No secrets are written to generated files (only `${VAR}` references are included).

### Production Secrets

Keeping secrets outside the repository helps prevent accidental commits.

1. Create a directory restricted to your user:

   ```bash
   mkdir -p ~/secrets && chmod 700 ~/secrets
   ```

2. Move your environment variables file into it:

   ```bash
   mv .env ~/secrets/mjb.env
   # or, to start from the template:
   cp .env.example ~/secrets/mjb.env
   ```

3. Restrict its permissions:

   ```bash
   chmod 600 ~/secrets/mjb.env
   ```

4. Tell the agent where to find it:

   ```bash
   echo 'export MJB_ENV_FILE="$HOME/secrets/mjb.env"' >> ~/.bashrc
   source ~/.bashrc
   ```

   Or specify it for a single command:

   ```bash
   mjb-monitor --env-file /home/<username>/secrets/mjb.env up
   ```

5. Verify without displaying the values:

   ```bash
   echo "$MJB_ENV_FILE"
   ls -l "$MJB_ENV_FILE"
   mjb-monitor doctor
   ```

   The file should show `-rw-------`, and `doctor` should report "File ... loaded (restricted permissions)".

6. Check that Git is not tracking any real environment variables file:

   ```bash
   git ls-files | grep -i env
   grep -qx ".env" .gitignore || echo ".env" >> .gitignore
   ```

   Only `.env.example` should appear.

If a real `.env` file was previously committed, remove it from the index using:

```bash
git rm --cached .env
```

Also change any passwords and tokens it contained. Removing it from the index does not erase it from Git history.

**Things to keep in mind:**

- `MJB_ENV_FILE` defined in `~/.bashrc` is only loaded by interactive terminals. For `cron`, `systemd`, or CI, pass `--env-file` with an absolute path.
- When a port is already in use and you are in an interactive terminal, `up` suggests an available port and saves it in this file. Therefore, the file must remain writable by your user. Without a terminal, `up` fails and tells you which variable to set.
- Values are never displayed. `doctor` reports if a file is readable by other users.
- When running `docker compose` manually, this file is not automatically loaded: export the variables first.
- **Is it safe for production?** Acceptable for a single server if the file has `600` permissions, is outside Git, and is not included in any Docker image. Limitations: the password and token are passed to containers as environment variables (visible through `docker inspect`). On a shared server or orchestration platform, prefer the platform's secrets manager (CI secret variables, Docker secrets, `systemd` credentials, Vault).

### Security Limitations

- This reduces the damage caused by a compromised container; it does not protect against someone who already has `root` access to the machine or against modifications to the agent's own code.
- Users in the `docker` group effectively have `root` privileges: restrict membership in this group.
- Images are identified by their tags, not their digests: a tag can be reassigned to another image. Verify the actual versions, for example:

  ```bash
  docker run --rm --entrypoint /bin/prometheus <image> --version
  ```

- Secrets passed as environment variables remain visible through `docker inspect`.

## Tests

The repository contains a test suite (`tests/`) covering validation, file generation, the CLI, `status`, `verify`, and the notifier.

```bash
pip install -e ".[dev]"
pytest -q
```

Tests read `config/config.yaml`: this file must remain the provided example (project `backend-api`, `host_metrics: false`, `telegram_alerts: false`).

If it has been modified, a safeguard stops the test session with a clear message.

To restore the example:

```bash
git checkout config/config.yaml
```

Use `config/config.local.yaml` for your own configuration.

The `scripts/e2e.sh` scenario starts a real Docker instance and is used to validate the agent end to end.

## Continuous Integration

The `.github/workflows/ci.yml` workflow runs on every push and pull request:

- **Tests:** `pytest` on Python 3.10 and 3.12.
- **Generated files:** generates the stack from `config/config.yaml`, then validates `docker-compose.yml` (`docker compose config`), `prometheus.yml` (`promtool check config`), and the Grafana dashboard JSON.
- **Scripts:** syntax check of `scripts/e2e.sh` (+ ShellCheck for informational purposes).
- **Security:** Trivy secrets scan. Python dependencies are not pinned yet, so they are not scanned for vulnerabilities.

Limitation: CI generates the stack with `host_metrics` and `telegram_alerts` disabled; the `node-exporter` service and notifier are not yet validated by this workflow.

## Grafana Cannot Log In with the Configured Password

The `GRAFANA_ADMIN_PASSWORD` password is only applied when the `mjb-monitor_grafana-data` volume is first created.

If this volume already exists (for example, after the first `up` with a different password, or after running `scripts/e2e.sh`, which uses `test-password-local`), Grafana keeps the previous password.

Username: `admin`.

### Option 1: Change the Password in the Running Container

```bash
docker compose -f docker/generated/docker-compose.yml exec grafana \
  grafana cli admin reset-admin-password "$GRAFANA_ADMIN_PASSWORD"
```

### Option 2: Start from Scratch

This option deletes Grafana data; dashboards are provisioned again.

```bash
mjb-monitor down
docker volume rm mjb-monitor_grafana-data
mjb-monitor up
```

## Uninstallation

To stop everything and clean up:

```bash
mjb-monitor down
docker volume rm mjb-monitor_grafana-data mjb-monitor_prometheus-data mjb-monitor_notifier-data
rm -rf docker/generated
```

This removes the containers, Grafana / Prometheus data, the alert queue, and generated files.

Your `config.yaml` and environment variables file are not affected.

To also uninstall the command:

```bash
pip uninstall mjb-monitor-agent
```

## Known Limitations

- Only one Compose project (`mjb-monitor`): one stack per machine. Two agent directories running on the same machine would share containers and volumes; only run one at a time.
- IPv6 hosts are not supported; `status` queries `127.0.0.1` on `PROMETHEUS_PORT`.
- Server metrics come from the machine (or VM) running Docker; host network metrics are not collected.
- On an overloaded machine, scrapes may exceed their timeout and targets may incorrectly appear DOWN: increase `scrape_timeout`.
- `scripts/e2e.sh` regenerates `docker/generated` using its own configuration: run `up` with your configuration again after executing it.
- `up` does not check whether images are available and does not wait for Prometheus to become ready.
- The `plugins` field does not yet have an actual plugin system behind it: only `*_env` keys are checked by `doctor`.
- Total machine failure is not reported: if the entire machine shuts down, the notifier shuts down with it and nobody is notified. Only an external check (another machine or an external service) can detect this situation.

## Changelog

See [`CHANGELOG.md`](CHANGELOG.md) and the [GitHub releases](https://github.com/benRootOps/mjb-monitor/releases).