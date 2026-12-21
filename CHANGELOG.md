# Changelog

All notable changes to MJB Monitor Agent are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [1.0.1] - 2026-12-21

### Added

- Added `scrape_interval` (from 5s to 5m, default `15s`) and `scrape_timeout` (from 1s up to the interval, default `10s`) as top-level YAML settings. These settings address the root cause of "context deadline exceeded" errors on heavily loaded machines. The CPU calculation window now follows the scrape interval (`max(1m, 4 × interval)`), and `verify` takes this into account.
- Added a test guard (`tests/test_00_example_guard.py`): the test session stops with a clear message if `config/config.yaml` is no longer the provided example configuration.
- Added "Testing", "Scrape Settings", and "Uninstallation" sections to the README, along with a table of contents.

### Changed

- Dashboard: counters now display "No data" in grey when Prometheus is unavailable, instead of a misleading `0` (removed `or vector(0)` and neutralized thresholds when no data is available).
- Telegram "MJB Monitor is up and running" message: now sent only once (using the `ready` field in `state.json`), rather than on every notifier restart. State from a previous version is treated as already announced; changing `TELEGRAM_CHAT_ID` triggers the message again.
- README: added a "Quick Start" section (including command installation with `pip install -e .`), a configuration example, an architecture diagram, and a note about the "saturated machine" limitation.
- Aligned the package version with the release version (`pyproject.toml` previously declared `0.1.0`).

### Fixed

- Automatic dashboard refresh: the previous `15s` value was not included in Grafana's refresh interval options, causing the refresh setting to remain "Off". The dashboard now uses `10s`, with the following options: `5s`, `10s`, `30s`, `1m`, and `5m`.

### Removed

- Removed the short `mj` command. Only `mjb-monitor` is retained.

## [1.0.0]

Initial public release.

### Added

- YAML multi-project configuration loading and validation; generation of `prometheus.yml`, `docker-compose.yml`, Grafana datasource, and dashboard files.
- Commands: `config validate`, `up`, `down`, `doctor`, `status`, and `verify`.
- `up` removes orphaned containers (`--remove-orphans`) and reloads Prometheus via `SIGHUP` only when necessary.
- Host metrics (CPU, RAM, disk) through node-exporter, enabled with `host_metrics: true`.
- Telegram alerts (`telegram_alerts: true`): durable on-disk queue, delayed messages explicitly identified, error causes reported in French, a limit of 200 messages, and a maximum of 6 alerts per hour per target.
- Agent security: hardened containers (`cap_drop: ALL`, read-only filesystems, non-root users), `verify` for generated-file integrity, and protection against writing through symbolic links.
- Environment variable file support outside the project directory (`MJB_ENV_FILE`); suggests an available port when a port is already in use.
- GitHub Actions CI: tests, generated-file validation (`promtool`), shell script checks, and Trivy secret scanning.

[1.0.1]: https://github.com/benRootOps/mjb-monitor/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/benRootOps/mjb-monitor/releases/tag/v1.0.0
