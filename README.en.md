[Русский](README.md) | [English](README.en.md)

# StarCraft II LLM Bot Tournament (`stracraft2-bench-v1`)

A reproducible benchmark and referee infrastructure where **12 frontier LLMs** wrote autonomous StarCraft II Terran bots (`bot.py`) in **pure Python 3.12 standard library** — with **no `python-sc2` or game SDKs**, **no internet access**, and **zero runtime LLM calls during matches**.

- **LLMCrew Wiki Article (Russian):** https://llmcrew.org/wiki/starcraft-ii-llm-bot-tournament
- **Habr Article (Russian):** https://habr.com/ru/articles/1117984/

## Tournament Video

[![StarCraft II LLM Bot Tournament Video](https://img.youtube.com/vi/2WOYDZ3t0Zc/maxresdefault.jpg)](https://youtu.be/2WOYDZ3t0Zc?si=sQHAzNC8EgyqfCtH)

Watch on YouTube: https://youtu.be/2WOYDZ3t0Zc?si=sQHAzNC8EgyqfCtH

---

## Overview & Benchmark Rules

Unlike interactive "LLM plays SC2" setups where a model receives text summaries and emits high-level commands mid-game through a scripted controller, here each model acts strictly as a **software engineer**:

1. **Pure-Stdlib Bot Authoring:** Each model starts from an empty `BotAI` template (`tracks/developer/bot.py`), receives raw JSON game-state observations, and outputs raw numeric SC2 ability IDs (e.g. `319` for Supply Depot, `321` for Barracks, `560` for Marine, `2095` to burrow a Widow Mine).
2. **18-Game Training Ladder:** Each model plays 18 training games (3 games each against 6 qualified open-source sparring bots on `Bel'Shir Vestige LE`: `12PoolBot`, `what`, `ProxyRaxBot`, `RoachRush`, `really`, and `Tartarus`, each verified 3/3 against Blizzard `VeryHard` AI in T/Z/P). After each match, the model receives a structured JSON telemetry report (resource/army time series, accepted vs. rejected commands per ability, milestones, visible enemy units) and may update `bot.py`.
3. **Frozen Round-Robin BO3 Finals:** Each model's final working `bot.py` is frozen (SHA-256 locked in [`bots/manifest.json`](bots/manifest.json)) and all 12 bots play a full round-robin Best-of-3 tournament: **66 series**, **144 scored games**, alternating spawn positions, fixed seeds (`1729`, `1733`, `1753`), and **0 technical losses** in the finals.

### Locked Match & Sandbox Environment

- **Engine:** StarCraft II `5.0.17.98745` (`configs/environment.lock.json`), two independent clients in lockstep (`16` game loops per `on_step`, ~1.4 steps/sec at 22.4 loops/sec).
- **Map & Matchup:** `Bel'Shir Vestige LE (Void)` (`maps/BelShirVestigeLE.SC2Map`), Terran vs Terran.
- **Limits:** `40,320` max game loops (30 in-game minutes, draw on timeout) and `2` seconds wall-clock budget per `on_step`.
- **Cheat-Proof Fog-of-War Gateway (`arena/gateway.py`):** Strips hidden, cloaked, and radar-blip enemy units before sending observations; validates every returned command (max 64 commands/step, max 256 unit tags/command, strict ownership checks, visible-target checks, finite in-bounds coordinates). Any violation triggers an immediate technical loss.
- **Hardened Docker Worker (`arena/workers.py`):** Each bot executes inside an isolated Python 3.12 container:
  ```bash
  docker run --name sc2-pilot-<id> --pull never -i \
    --network none --read-only --cap-drop ALL \
    --security-opt no-new-privileges --user 65534:65534 \
    --memory 128m --memory-swap 128m --cpus 1 --pids-limit 16 \
    --log-driver none <python_3.12_image> \
    env -i PATH=/usr/local/bin:/usr/bin:/bin python -I -u -c <LOADER>
  ```

---

## Final BO3 Leaderboard & All 12 Frozen Bots

All 12 frozen tournament bots are included in [`bots/`](bots/) with SHA-256 checksums in [`bots/manifest.json`](bots/manifest.json). All 12 models are configured with `high` effort.

| # | Model (Bot Code) | Effort | BO3 Series | BO3 Maps (W–D–L) | Training (W–D–L) | LOC | Accepted Cmds | Supply Block | Avg Peak Army | Strategy |
|---:|---|---|---|---:|---:|---:|---:|---:|---:|---|
| 1 | [**Gemini 4 Neon High**](bots/gemini-4-neon-high/bot.py) | `high` | **11–0** | 22–0–2 | 10–1–5 | 1,735 | 98.6% | **1.1%** | 50.8 | Bio + Tank + Medivac + Viking |
| 2 | [**Gemini 4 Hydrogen High**](bots/gemini-4-hydrogen-high/bot.py) | `high` | **9–2** | 18–1–5 | 13–0–2 | 1,246 | 98.3% | 4.6% | 49.1 | Macro 3-Base Bio + Tank *(H2H 2:1 vs Sol)* |
| 3 | [**GPT-6.2 Sol**](bots/gpt-6.2-sol/bot.py) | `high` | **9–2** | 20–1–4 | 11–0–4 | 349 | 97.6% | 4.9% | **90.9** | Heavy Tank + Bio + Medivac |
| 4 | [**Gemini 4 Argon**](bots/gemini-4-argon/bot.py) | `high` | **8–3** | 16–0–6 | 11–1–4 | 585 | 95.0% | 4.1% | 50.2 | Bio + Marauder + Mines/Turrets |
| 5 | [**Claude Sonnet 5.5**](bots/claude-sonnet-5-5/bot.py) | `high` | **7–4** | 14–1–9 | 5–2–9 | 374 | 97.8% | 10.8% | 63.3 | Marine + Bunkers + Stim |
| 6 | [**GPT-6.2 Astra**](bots/gpt-6.2-astra/bot.py) | `high` | **6–5** | 13–1–11 | **14–0–1** | **104** | 98.8% | 5.3% | 58.2 | 7-Rax Pure Marine + Turrets |
| 7 | [**Claude Opus 5.5**](bots/claude-opus-5-5/bot.py) | `high` | **5–6** | 11–2–12 | 12–1–4 | 221 | **99.5%** | 4.7% | 57.7 | Pure Marine (8 abilities) |
| 8 | [**DeepSeek V4.1 Flash**](bots/deepseek-v4.1-flash/bot.py) | `high` | **4–7** | 9–0–15 | 0–2–15 | 493 | 76.4% | 6.4% | 33.7 | 1-Base Mass Barracks All-In *(2:0 vs Hydrogen)* |
| 9 | [**Grok 4.7**](bots/grok-4.7/bot.py) | `high` | **3–8** | 7–3–16 | 3–0–13 | 1,178 | 78.6% | 8.1% | 51.7 | Marine + Bunker + Factory |
| 10 | [**GLM-5.3**](bots/glm-5.3/bot.py) | `high` | **2–9** | 4–1–19 | 4–0–14 | 405 | 85.8% | 7.3% | 30.1 | Bio + Widow Mines + Bunkers *(H2H 2:1 vs Kimi)* |
| 11 | [**Kimi K3.1 Pro**](bots/kimi-k3.1-pro/bot.py) | `high` | **2–9** | 5–0–18 | 1–0–14 | 532 | 96.3% | 2.5% | 33.8 | Marine + Bunker |
| 12 | [**GigaChat-4-708B**](bots/GigaChat-4-708B-A41/bot.py) | `high` | **0–11** | 0–0–22 | 0–0–14 | 106 | 50.3% | 90.4% | 0.0 | No army (placement stall) |

---

## Repository Structure

```text
.
├── bots/                         # 12 frozen tournament bots + SHA-256 manifest.json
├── arena/                        # Core SC2 referee, gateway, Docker workers, OSS harness, replay & league tools
│   ├── gateway.py                # Fog-of-war observation filter & command validator
│   ├── runner.py                 # Lockstep two-client SC2 match referee
│   ├── workers.py                # Hardened Docker worker lifecycle & isolation probe
│   ├── oss/                      # Containerized open-source sparring bot harness
│   └── human/                    # Optional human-vs-LLM match controller
├── tracks/
│   ├── developer/                # Author-benchmark orchestration, telemetry ledger, BO3 & campaign scripts
│   └── commander/                # Legacy live-LLM commander track
├── configs/                      # Scenario lock, environment lock, OSS roster & dependency pins
├── operator-ui/                  # Rust/egui desktop operator console
├── maps/                         # Locked Bel'Shir Vestige LE map + Blizzard MIT license
├── docs/                         # Runbooks, protocol specifications & design notes (Russian)
├── tests/                        # Unit test suite for gateway, ledger, referee & campaign logic
├── requirements-developer.txt    # Host Python dependencies (burnysc2, pys2clientprotocol, aiohttp, portpicker)
└── .env.example                  # Template for provider API key environment variables
```

---

## Quickstart & Reproducibility

### Prerequisites

- **OS & Game:** Windows with StarCraft II `5.0.17.98745` installed (required only when running live matches)
- **Python:** `3.12.10`
- **Docker:** Docker Desktop with a local Python `3.12` worker image (required for isolated bot execution)
- **Rust toolchain:** Optional, required only to build [`operator-ui/`](operator-ui/)

### 1. Environment Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-developer.txt
copy .env.example .env
```

### 2. Run Unit Tests

All core unit tests (gateway filtering, validation, ledger invariants, campaign/BO3 logic) run offline without StarCraft II or Docker:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

*(Tests requiring a local StarCraft II installation or historical local run archives automatically skip when those assets are absent.)*

### 3. Run a Match Between Two Frozen Bots

With StarCraft II `5.0.17.98745` and the Docker worker image configured:

```powershell
.\.venv\Scripts\python.exe -c "
import asyncio
from pathlib import Path
from arena.runner import match

asyncio.run(match(
    Path('runs/local-neon-vs-sol'),
    source=Path('bots/gemini-4-neon-high/bot.py').read_bytes(),
    opponent_source=Path('bots/gpt-6.2-sol/bot.py').read_bytes(),
    player_names=('gemini-4-neon-high', 'gpt-6.2-sol'),
))
"
```

### 4. Launch the Operator UI (Optional)

```powershell
cargo run --locked --manifest-path operator-ui/Cargo.toml
```

For full campaign setup, OSS sparring bot installation, and tournament execution details, see [`docs/README.md`](docs/README.md) and [`docs/developer-runbook.md`](docs/developer-runbook.md).

---

## Credits & Licenses

- **Map:** [`maps/BelShirVestigeLE.SC2Map`](maps/BelShirVestigeLE.SC2Map) is sourced from `Blizzard/s2client-api` under the MIT License ([`maps/LICENSE`](maps/LICENSE)).
- **OSS Sparring Opponents:** Provenance, pinned commits/archives, SHA-256 digests, and upstream licenses for the 6 sparring bots (`12PoolBot`, `Tartarus`, `what`, `ProxyRaxBot`, `RoachRush`, `really`) are documented in [`configs/oss-roster.json`](configs/oss-roster.json).
