# Development

**Language:** English | [Español](es/development.md) · **Last synced:** 1.4.7

Everything a contributor needs to change this proxy safely: layout, commands, CI and the release checklist. The commands below are the ones CI actually runs, so a green local run means a green build.

## Repository layout

```
visonic_proxy/            package (run.py is the entry point)
  connections/            listeners (ALARM, ALARM_MONITOR), cloud client, HTTPS server, WebSocket
  managers/               flow manager, message router, msg_id mapper, command/storage managers
  transcoders/            B0/standard codecs, PowerLink 3.1 framing, CRC16 references
  helpers/                add-on options/env resolution, TLS certificates, CRC16, redaction
tests/                    unittest suites plus _stubs.py
docs/                     documentation (EN) and docs/es/ (ES)
docs/es/                  Spanish mirror of docs/
rootfs/run.sh             add-on entrypoint copied to /run.sh by the Dockerfile
scripts/                  local helper scripts (build, start)
translations/             add-on option translations (en.yaml, es.yaml)
config.yaml               add-on manifest, options schema and ports
build.yaml / Dockerfile   image build definition
```

## Setup

```bash
python -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt ruff mypy
```

Python **3.12+** is required (`requires-python = ">=3.12"`); CI runs 3.12 and 3.13.

## Checks

```bash
# Unit tests (68 tests, 8 suites)
python -m unittest discover -s tests -v

# Linting
python -m ruff check visonic_proxy

# Static typing (the exact scope CI uses)
python -m mypy --ignore-missing-imports \
  visonic_proxy/const.py \
  visonic_proxy/events.py \
  visonic_proxy/logger.py \
  visonic_proxy/message.py \
  visonic_proxy/proxy.py \
  visonic_proxy/helpers/env.py \
  visonic_proxy/helpers/ssl.py \
  visonic_proxy/helpers/crc16.py \
  visonic_proxy/connections/protocol.py \
  visonic_proxy/managers/command_manager.py \
  visonic_proxy/managers/message_filter.py \
  visonic_proxy/managers/message_id_mapper.py \
  visonic_proxy/transcoders/b0_basic_decoder.py \
  visonic_proxy/transcoders/helpers.py \
  visonic_proxy/transcoders/pl31_decoder.py
```

Run a single suite or test:

```bash
python -m unittest tests.test_concurrency_flow_and_mapper -v
python -m unittest tests.test_p0_security_and_stability.TestClassName.test_name -v
```

### About the tests

- The suites are unit tests with stubbed Home Assistant/WebSocket objects (`tests/_stubs.py`); they never open a socket to a real panel.
- `test_concurrency_flow_and_mapper.py` covers per-link pipelines, non-blocking HA deferral and `TCP_NODELAY`; the `test_p0_*`, `test_p1_*` and `test_p2_*` suites cover the security, reliability and add-on lifecycle fixes.
- If a test needs a temporary directory and the environment blocks temp-file creation (some sandboxes), that is an environment error, not a regression: reproduce outside the sandbox before investigating.

## CI

| Workflow | Trigger | What it does |
| :--- | :--- | :--- |
| `.github/workflows/ci.yml` | push to `main`/`dev`, pull requests | Matrix Python 3.12/3.13 → `unittest`, `ruff check visonic_proxy`, `mypy` (15 modules). |
| `.github/workflows/test.yml` | release published, push to `main` | Home Assistant builder test build for each architecture in `build.yaml`. |

## Conventions

- **Code, identifiers, log messages and service/option keys stay in English.** User-facing documentation is bilingual (EN canonical, ES mirror).
- Keep the async path non-blocking: no `time.sleep`, no synchronous HTTP, no blocking file I/O; use `asyncio.to_thread` for unavoidable blocking calls.
- Always pair resource creation with cleanup (sockets, tasks, listeners, sessions) and cancel tasks on disconnect.
- New protocol constants belong in `visonic_proxy/const.py`; new timeouts must be documented in [architecture.md](architecture.md#9-constants-that-shape-the-behaviour).
- Log secrets through `redact_config_value`; never add tokens or credentials to log lines, URLs or diagnostics.

## Documentation map

Each fact has exactly one owner document; everything else links to it.

| Fact | Owner |
| :--- | :--- |
| Mode/port decision for Home Assistant | [`DOCS.md`](../DOCS.md) (and its Spanish mirror) |
| Add-on options, defaults and panel setup | [install.md](install.md) |
| Protocol behaviour, timeouts and lifecycle | [architecture.md](architecture.md) |
| PIR camera images and *on demand* video (verified behaviour, diagnosis, workarounds) | [camera-video.md](camera-video.md) |
| WebSocket request/response contract | [websocket-api.md](websocket-api.md) |
| Comparison with upstream | [fork-changes.md](fork-changes.md) |
| Verification commands | [development.md](development.md) and [fork-changes.md](fork-changes.md#10-how-to-verify) |
| Version history | [`CHANGELOG.md`](../CHANGELOG.md) |

Reading order for newcomers: [`README.md`](../README.md) → [install.md](install.md) → [architecture.md](architecture.md).

## Documentation rules

1. Every document carries a `Last synced: <version>` line and a language switcher.
2. A content change is made **in both languages in the same commit**.
3. Each fact has exactly one owner document; other documents link to it (see the table above).
4. Claims about behaviour cite `file:line` so they can be re-verified after a refactor.

## Release checklist

1. Update the version in **three** places: `config.yaml` (`version`), `visonic_proxy/__init__.py` (`__VERSION__`) and `Dockerfile` (`io.hass.version`).
2. Add a `CHANGELOG.md` entry (Added / Changed / Fixed / Removed) for the new version.
3. Update the version badge and `Last synced` lines in the documentation, in both languages.
4. Run the three checks above and confirm the results match the previous baseline.
5. Confirm the docs links resolve: every relative Markdown link must point to an existing file.
6. Commit, tag and publish the release; the builder workflow produces the image.
