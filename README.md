[Русский](README.md) | [English](README.en.md)

# Турнир LLM-ботов в StarCraft II (`stracraft2-bench-v1`)

Воспроизводимый бенчмарк и инфраструктура арены, в которой **12 языковых моделей** написали автономных Terran-ботов (`bot.py`) на **чистой стандартной библиотеке Python 3.12** — **без `python-sc2` и любых игровых SDK**, **без доступа в интернет** и **без единого вызова LLM во время самого матча**.

- **Статья на LLMCrew Wiki:** https://llmcrew.org/wiki/starcraft-ii-llm-bot-tournament
- **Статья на Habr:** https://habr.com/ru/articles/1117984/

## Видео турнира

[![Видео турнира LLM-ботов в StarCraft II](https://img.youtube.com/vi/2WOYDZ3t0Zc/maxresdefault.jpg)](https://youtu.be/2WOYDZ3t0Zc?si=sQHAzNC8EgyqfCtH)

Смотреть на YouTube: https://youtu.be/2WOYDZ3t0Zc?si=sQHAzNC8EgyqfCtH

---

## Описание и правила эксперимента

В отличие от классического формата «LLM играет в StarCraft», где модель в реальном времени получает текстовые сводки и отдаёт верхнеуровневые команды скриптовому контроллеру, здесь нейросеть выступает исключительно в роли **разработчика**:

1. **Код без SDK:** Каждая модель стартует с пустого шаблона `BotAI` ([`tracks/developer/bot.py`](tracks/developer/bot.py)), получает на вход сырой JSON-словарь состояния игры и возвращает числовые ID способностей движка (например, `319` — Supply Depot, `321` — Barracks, `560` — Marine, `2095` — закопать Widow Mine).
2. **18 тренировочных матчей:** Каждая модель проходит 18 игр (по 3 матча подряд против 6 квалифицированных open-source ботов на `Bel'Shir Vestige LE`: `12PoolBot`, `what`, `ProxyRaxBot`, `RoachRush`, `really` и `Tartarus`; каждый из них прошёл отбор 3/3 против Blizzard `VeryHard` за T/Z/P). После партии модель получает структурированный JSON-отчёт (временной ряд экономики и армии, принятые/отклонённые команды по каждой способности, вехи, замеченные юниты врага) и решает, править ли `bot.py`.
3. **Круговой BO3-финал:** Финальная рабочая версия `bot.py` каждой модели замораживается (хеши зафиксированы в [`bots/manifest.json`](bots/manifest.json)), после чего все 12 ботов играют круговой турнир до двух побед (Best-of-3): **66 серий**, **144 зачётные партии**, смена стартовых позиций, фиксированные seed (`1729`, `1733`, `1753`) и **0 технических поражений** в финале.

### Зафиксированное окружение и изоляция

- **Движок:** StarCraft II `5.0.17.98745` ([`configs/environment.lock.json`](configs/environment.lock.json)), два независимых клиента в пошаговой синхронизации (`16` игровых циклов на шаг `on_step`, ~1,4 вызова в игровую секунду при 22,4 цикла/с).
- **Карта и матч-ап:** `Bel'Shir Vestige LE (Void)` ([`maps/BelShirVestigeLE.SC2Map`](maps/BelShirVestigeLE.SC2Map)), Terran vs Terran.
- **Лимиты:** максимум `40 320` игровых циклов (30 игровых минут, дальше ничья) и `2` секунды реального времени на ответ `on_step`.
- **Шлюз без читов ([`arena/gateway.py`](arena/gateway.py)):** перед отправкой боту вырезаются все скрытые, замаскированные и радарные юниты врага; на обратном пути валидатор проверяет лимиты (`<= 64` команд за шаг, `<= 256` тегов в команде), принадлежность тегов, видимость цели и нахождение координат в границах карты. Любое нарушение немедленно даёт техническое поражение.
- **Docker-песочница ([`arena/workers.py`](arena/workers.py)):** каждый бот исполняется в отдельном контейнере Python 3.12 без сети, записи на диск и переменных окружения:
  ```bash
  docker run --name sc2-pilot-<id> --pull never -i \
    --network none --read-only --cap-drop ALL \
    --security-opt no-new-privileges --user 65534:65534 \
    --memory 128m --memory-swap 128m --cpus 1 --pids-limit 16 \
    --log-driver none <python_3.12_image> \
    env -i PATH=/usr/local/bin:/usr/bin:/bin python -I -u -c <LOADER>
  ```

---

## Итоговая таблица BO3 и код всех 12 ботов

Исходный код всех 12 замороженных ботов лежит в [`bots/`](bots/), а их SHA-256 и метаданные зафиксированы в [`bots/manifest.json`](bots/manifest.json). Для всех 12 моделей задан уровень `high` effort.

| # | Модель (код бота) | Effort | Серии BO3 | Карты (W–D–L) | Тренинг (W–D–L) | LOC | Принято команд | Supply block | Пик армии | Стратегия |
|---:|---|---|---|---:|---:|---:|---:|---:|---:|---|
| 1 | [**Gemini 4 Neon High**](bots/gemini-4-neon-high/bot.py) | `high` | **11–0** | 22–0–2 | 10–1–5 | 1 735 | 98,6% | **1,1%** | 50,8 | Bio + Tank + Medivac + Viking |
| 2 | [**Gemini 4 Hydrogen High**](bots/gemini-4-hydrogen-high/bot.py) | `high` | **9–2** | 18–1–5 | 13–0–2 | 1 246 | 98,3% | 4,6% | 49,1 | Macro 3-Base Bio + Tank *(личная встреча 2:1 vs Sol)* |
| 3 | [**GPT-6.2 Sol**](bots/gpt-6.2-sol/bot.py) | `high` | **9–2** | 20–1–4 | 11–0–4 | 349 | 97,6% | 4,9% | **90,9** | Heavy Tank + Bio + Medivac |
| 4 | [**Gemini 4 Argon**](bots/gemini-4-argon/bot.py) | `high` | **8–3** | 16–0–6 | 11–1–4 | 585 | 95,0% | 4,1% | 50,2 | Bio + Marauder + Mines/Turrets |
| 5 | [**Claude Sonnet 5.5**](bots/claude-sonnet-5-5/bot.py) | `high` | **7–4** | 14–1–9 | 5–2–9 | 374 | 97,8% | 10,8% | 63,3 | Marine + Bunkers + Stim |
| 6 | [**GPT-6.2 Astra**](bots/gpt-6.2-astra/bot.py) | `high` | **6–5** | 13–1–11 | **14–0–1** | **104** | 98,8% | 5,3% | 58,2 | 7-Rax Pure Marine + Turrets |
| 7 | [**Claude Opus 5.5**](bots/claude-opus-5-5/bot.py) | `high` | **5–6** | 11–2–12 | 12–1–4 | 221 | **99,5%** | 4,7% | 57,7 | Pure Marine (8 способностей) |
| 8 | [**DeepSeek V4.1 Flash**](bots/deepseek-v4.1-flash/bot.py) | `high` | **4–7** | 9–0–15 | 0–2–15 | 493 | 76,4% | 6,4% | 33,7 | 1-Base Mass Barracks All-In *(2:0 vs Hydrogen)* |
| 9 | [**Grok 4.7**](bots/grok-4.7/bot.py) | `high` | **3–8** | 7–3–16 | 3–0–13 | 1 178 | 78,6% | 8,1% | 51,7 | Marine + Bunker + Factory |
| 10 | [**GLM-5.3**](bots/glm-5.3/bot.py) | `high` | **2–9** | 4–1–19 | 4–0–14 | 405 | 85,8% | 7,3% | 30,1 | Bio + Widow Mines + Bunkers *(личная встреча 2:1 vs Kimi)* |
| 11 | [**Kimi K3.1 Pro**](bots/kimi-k3.1-pro/bot.py) | `high` | **2–9** | 5–0–18 | 1–0–14 | 532 | 96,3% | 2,5% | 33,8 | Marine + Bunker |
| 12 | [**GigaChat-4-708B**](bots/GigaChat-4-708B-A41/bot.py) | `high` | **0–11** | 0–0–22 | 0–0–14 | 106 | 50,3% | 90,4% | 0,0 | Без армии (застревание на размещении зданий) |

---

## Структура репозитория

```text
.
├── bots/                         # Код всех 12 замороженных ботов + SHA-256 manifest.json
├── arena/                        # Судья SC2, шлюз, Docker-воркеры, OSS-обвязка, реплеи и лига
│   ├── gateway.py                # Фильтрация тумана войны и валидатор команд
│   ├── runner.py                 # Пошаговый судья для двух клиентов SC2
│   ├── workers.py                # Жизненный цикл Docker-контейнеров и проверка изоляции
│   ├── oss/                      # Изолированный запуск open-source спарринг-ботов
│   └── human/                    # Контроллер для матчей с живым игроком
├── tracks/
│   ├── developer/                # Оркестрация тренировок, журнал версий, BO3 и кампании
│   └── commander/                # Исторический трек интерактивного LLM-командира
├── configs/                      # Зафиксированные конфиги сценария, окружения и OSS-ростера
├── operator-ui/                  # Нативный пульт оператора на Rust / egui
├── maps/                         # Карта Bel'Shir Vestige LE и лицензия MIT от Blizzard
├── docs/                         # Инструкции, runbook, описание протокола и архитектуры
├── tests/                        # Модульные тесты шлюза, журнала, судьи и кампаний
├── requirements-developer.txt    # Зависимости хоста (burnysc2, pys2clientprotocol, aiohttp, portpicker)
└── .env.example                  # Шаблон переменных окружения для API-ключей провайдеров
```

---

## Быстрый старт и воспроизведение

### Требования

- **ОС и игра:** Windows + StarCraft II `5.0.17.98745` (нужны для запуска реальных матчей)
- **Python:** `3.12.10`
- **Docker:** Docker Desktop с локальным образом Python `3.12` для изолированного запуска ботов
- **Rust:** опционально, только для сборки [`operator-ui/`](operator-ui/)

### 1. Установка зависимостей

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-developer.txt
copy .env.example .env
```

### 2. Запуск модульных тестов

Тесты шлюза, валидации, журнала версий и турнирной логики работают полностью автономно без StarCraft II и Docker:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

*(Тесты, требующие локального клиента StarCraft II или архива прошлых запусков, автоматически пропускаются при их отсутствии.)*

### 3. Запуск матча между двумя замороженными ботами

При настроенных StarCraft II `5.0.17.98745` и Docker-образе воркера:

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

### 4. Пульт оператора (опционально)

```powershell
cargo run --locked --manifest-path operator-ui/Cargo.toml
```

Подробности по развёртыванию OSS-ботов и запуску новых кампаний описаны в [`docs/README.md`](docs/README.md) и [`docs/developer-runbook.md`](docs/developer-runbook.md).

---

## Лицензии и источники

- **Карта:** [`maps/BelShirVestigeLE.SC2Map`](maps/BelShirVestigeLE.SC2Map) взята из `Blizzard/s2client-api` под лицензией MIT ([`maps/LICENSE`](maps/LICENSE)).
- **Сторонние OSS-боты:** источники, зафиксированные коммиты/архивы, SHA-256 и лицензии шести спарринг-ботов (`12PoolBot`, `Tartarus`, `what`, `ProxyRaxBot`, `RoachRush`, `really`) перечислены в [`configs/oss-roster.json`](configs/oss-roster.json).
