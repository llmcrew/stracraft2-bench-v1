# Open-source соперники Commander

Реестр `configs/oss-roster.json` содержит независимых соперников Commander всех трёх рас. Для GitHub зафиксированы репозиторий, commit и URL ZIP, для AI Arena — страница бота и `botZipUpdated`. Для обоих источников зафиксированы автор, раса, лицензия и SHA-256 архива. В матчах выполняется код этих проектов, без подмены стратегий или встроенного Blizzard AI.

В действующем ростере только [шесть ботов, прошедших VeryHard](#допуск-в-лигу-три-победы-на-belshir). Ниже — архив первоначального отбора, не список доступных соперников.

| ID | Проект | Автор | Раса | ELO AI Arena (ориентир) | Лицензия бота |
| --- | --- | --- | --- | ---: | --- |
| `sc2ai` | [sc2ai](https://github.com/eidast/sc2ai) | eidast | Protoss | — | MIT |
| `mass-voidray` | [Mass Void Ray](https://github.com/akando42/mass-voidray-sc2-bot) | Hoang Viet Do (akando42) | Protoss | — | MIT |
| `aiur` | [AiurBot](https://github.com/ferryzhou/sc2_bots/tree/50cebfa31d941bede97d151d229a2641766d162e/aiur) | ferryzhou | Protoss | — | MIT |
| `sn-10l` | [SN_10-L](https://github.com/CozyFlower/sc2-ai-agents) | Erik Nielsen (CozyFlower) | Zerg | — | MIT |
| `12poolbot` | [12PoolBot](https://aiarena.net/bots/357/) | Phantom | Zerg | ≈1764 | не указана; публичная загрузка AI Arena |
| `tartarus` | [Tartarus](https://aiarena.net/bots/742/) | Martincho506 | Zerg | ≈1695 | не указана; публичная загрузка AI Arena |
| `btech-heromarine` | [BtechHeroMarine](https://github.com/LukeLondesbrough/SC2-BOT) | Luke Londesbrough | Terran | — | MIT |
| `wickedbot` | [WickedBot](https://github.com/WickedFridge/sc2-bot) · [AI Arena](https://aiarena.net/bots/797/) | WickedFridge | Terran | 1783¹ | MIT; в тексте copyright остались маркеры merge-конфликта |
| `smoothbrain` | [SmoothBrain](https://aiarena.net/bots/579/) | Myrmecoman | Terran | ≈1714 | MIT |
| `mulebot` | [Mulebot](https://aiarena.net/bots/718/) | MerkMore | Terran | ≈1657 | MIT |
| `sludgement2-revived` | [AI Arena](https://aiarena.net/bots/1253/) · [исходники](https://gitlab.com/Blodir/sludgement2) | Blodir, Antis | Zerg | 1664¹ | MIT (`checkout/LICENSE`) |
| `creepy-strategies` | [Creepy_strategies](https://aiarena.net/bots/1236/) | defer | Protoss | 1666¹ | не указана; публичная загрузка AI Arena |

Публичная загрузка не равнозначна открытой лицензии; MIT у фреймворка ares-sc2 не распространяется на код бота. Для записей с `license_file` сборка проверяет и сохраняет этот файл; для GitHub он обязателен. В образ попадают только пути из реестра. Обычно используются поставленные в ZIP SDK и расширения Linux x86-64 / CPython 3.12; исключение — зафиксированный полный runtime CPython 3.8 у `sludgement2-revived`. Дополнительные зависимости устанавливаются из wheelhouse с проверкой хешей. Скрипты запуска лестницы не выполняются. Историческим версиям SDK адаптер восстанавливает имена импортов; для `BtechHeroMarine` пропускает верхнеуровневый запуск локальной игры. `sc2ai` запускается с `fog_enabled=true`.

### Выбор сильных доступных версий

¹ Срез [AI Arena](https://aiarena.net/graphql/) от 25 ноября 2026, `Sc2 AI Arena 2026 Season 2`; сверка [таблицы по расам](https://aiarenarecap.com/rankings). Это текущие ELO, не peak ELO и не результат локального турнира. В запросе просмотрены все 1464 записи ботов, для сравнения взяты участия именно в текущем сезоне.
Значения без ¹ в первой таблице — исторические ориентиры предыдущего набора smoke; они не сравниваются с текущим сезоном. `WickedBot` добавлен из публичного GitHub, хотя его ladder ZIP закрыт: commit `366aad164c521ae1adaf4a828e56b48b5434261f`, версия 15.8.4. Близость времени commit и загрузки не доказывает побайтовое совпадение с ladder-пакетом; ELO 1783 относится к ladder-боту, не к измерению этой локальной сборки. Взятый MIT-файл содержит неразрешённые маркеры конфликта copyright; перед распространением требуется уточнение у автора.

| Раса | Лидер лестницы | Самый высокий ELO среди публичных ZIP текущего сезона | Решение |
| --- | --- | --- | --- |
| Terran | [Phobos](https://aiarena.net/bots/611/) — 1969, ZIP закрыт | [SmoothBrain](https://aiarena.net/bots/579/) — 1690 | уже установлен; второй экземпляр не добавлен |
| Zerg | [Atlas](https://aiarena.net/bots/1256/) — 2291, ZIP закрыт | [sludgement2-revived](https://aiarena.net/bots/1253/) — 1664 | добавлен зафиксированный ZIP от 25 августа |
| Protoss | [negativeZero](https://aiarena.net/bots/302/) — 2057, ZIP закрыт | [Creepy_strategies](https://aiarena.net/bots/1236/) — 1666 | добавлен зафиксированный ZIP от 22 ноября |

Закрытый ZIP не доказывает отсутствие публичных исходников. Например, [Sharky](https://github.com/sharknice/Sharky) содержит код и примеры всех рас, а [Tyr](https://github.com/SimonPrins/TyrSc2) — MIT-исходники C# бота; это не подтверждение, что произвольная версия этих репозиториев совпадает с текущими `sharkbot` (1818), `Sharkling` (1717), `MechaShark` (1711) или `TyrP` (1780). Нужны отдельная фиксация сборки и настоящий .NET-адаптер. [OctopusV3](https://github.com/takado8/starcraft2_ai_octopus_v3) имеет публичный Python-код и исторические достижения, но в просмотренном репозитории нет лицензии, а ELO 1849 относится к сезону 2023, не к текущему. Эти проекты нельзя выдавать за установленные актуальные ladder-версии. Для Phobos, Atlas и negativeZero доступная сборка текущей версии не найдена; их рейтинги не приписываются другим ботам.

`sludgement2-revived` на сайте помечен как C++ Linux, но скачанный пакет запускает CPython 3.8, старый `python-sc2` и нативный `sc2pathlib.so`. Адаптер использует именно поставленные интерпретатор, SDK и Linux-библиотеки; скрипт запуска лестницы, который подменяет запуск SC2, не выполняется. Соединение остаётся private stdio, как у остальных ботов. Встроенный `DebugService.disabled` включён, без изменения стратегии.

`Creepy_strategies` использует поставленный Python SDK и исходный `BotMeta_autonomie`, включая выбор стратегии. Для него отдельно отключена только отправка диагностических рисунков: SDK очищает очереди до создания RPC и пишет об этом в stderr. Поддельного ответа SC2 нет; любые прямые debug RPC, включая изменение игры, по-прежнему отклоняются шлюзом. `/bot/data` и два каталога логов (`MACRO/Manager_macro/data`, `MICRO/Micro_unite/data`) — пустые tmpfs по 16 MiB каждый; история лестницы и обученные таблицы из ZIP не переносятся. Поэтому адаптивный выбор в первом локальном матче может отличаться от бота с накопленной ladder-историей.

## Установка и один матч

Требуются Windows с установленным и доступным на интерактивном рабочем столе SC2 из `configs/environment.lock.json`, настроенный `.venv` лиги с Python из того же lock-файла и Docker Desktop с локальным контекстом `desktop-linux` (Linux amd64).

Перед сборкой скачайте зафиксированные ZIP AI Arena со страниц ботов и положите под именами из поля `archive` в `$env:TEMP\sc2-oss-cache` либо укажите их каталог через `--cache`. Временные подписанные URL не хранятся. Если на AI Arena опубликован новый ZIP, установщик отвергнет его по SHA-256; нужен именно архив из реестра.

Из корня репозитория:

```powershell
.\.venv\Scripts\python.exe -m arena.oss.install
.\.venv\Scripts\python.exe -c "from arena.oss_roster import entries; print(entries())"
.\.venv\Scripts\python.exe -m arena.oss.smoke burny-proxy-rax runs/oss-demo-proxy-rax
```

В `install` можно передать один или несколько ID вместо всего списка. Установщик проверяет SHA-256 исходников и зависимостей, собирает слои без сети у build-команд и проверяет импорт в том же sandbox, который используется в матчах. Скрипты из сторонних архивов на Windows не запускаются. Предматчевый манифест содержит неизменяемый ID образа, источник, ревизию или дату ZIP и SHA-256 исходного архива. `entries()` не запускает игры и не делает запросы в Интернет. `ready` означает, что локальные предпосылки и проверенный образ доступны, а не победу или гарантию полного матча. Изменение адаптера меняет recipe всех образов; ранее собранные образы потребуется пересобрать. Команды выше — порядок проверки, а не утверждение о выполненном smoke новых версий.

`smoke` играет один матч против локальной `ScriptedBaselineCommander`, без API ключей. Проверка требует завершения, replay, как минимум двух ходов обмена и команд, принятых настоящим SC2 от обеих сторон. `reason=game_loop_limit` означает остановку короткой проверки по лимиту, не спортивную ничью.

### Проверенные матчи

Девять одиночных smoke-матчей на Bel’Shir Vestige LE (Void), SC2 `5.0.17.98745`. Каждый завершился по лимиту в 448 игровых циклов (финальное наблюдение на 449–451-м), после 56 ходов шлюза. Обе стороны получили от SC2 `Success` в `player-*.jsonl`; SHA-256 каждого replay сверена с `result.json`.

| Соперник | Принято команд Commander / бота | Каталог артефактов |
| --- | ---: | --- |
| `sc2ai` | 2 / 4 | `runs/oss-smoke-roster-sc2ai` |
| `mass-voidray` | 2 / 4 | `runs/oss-smoke-roster-mass-voidray` |
| `sn-10l` | 2 / 12 | `runs/oss-smoke-roster-sn-10l` |
| `aiur` | 2 / 4 | `runs/oss-smoke-roster-aiur` |
| `btech-heromarine` | 2 / 3 | `runs/oss-smoke-roster-btech-heromarine` |
| `smoothbrain` | 2 / 195 | `runs/oss-smoke-roster-smoothbrain` |
| `mulebot` | 2 / 132 | `runs/oss-smoke-roster-mulebot` |
| `12poolbot` | 2 / 199 | `runs/oss-smoke-roster-12poolbot` |
| `tartarus` | 2 / 219 | `runs/oss-smoke-roster-tartarus` |
| `wickedbot` | 2 / 215 | `runs/oss-open-wickedbot-2559044f` |
| `sludgement2-revived` | 2 / 16 | `runs/oss-smoke-sludgement2-revived-bounded` |
| `creepy-strategies` | 2 / 90 | `runs/oss-smoke-creepy-strategies-bounded` |

Новый smoke `WickedBot` завершился на цикле 449 после 56 обменов; SHA-256 replay: `d26ec0425cfa5628e4ca84702340091d6a301e578e367d8c927f63f2c37f8123` (проверка координатора).
`sludgement2-revived` завершил проверку на цикле 451 после 56 обменов; SHA-256 replay: `43b7137fd7385b349d7035cce791ccbc3984888428c653c14ea6e2b9a2e501cb`. Шлюз явно отклонил 87 off-map placement-проб; они не передавались движку.
`Creepy_strategies` завершил проверку на цикле 449 после 56 обменов; SHA-256 replay: `e19caa25ff43cc93eabb0de41f79e544c19251a8345e66ee7f479129a1fbeffd`; off-map отказов не было.

После изменения общего адаптера исходные девять образов пересобраны и прошли sandbox import-check. Для всех 12 записей `entries()` подтвердил локальный `ready=true`. Это не повторные полные матчи исходных девяти ботов.

Эти проверки подтверждают загрузку ботов и двустороннее исполнение команд, но не поведение в поздней игре и не исход полного матча.

### Допуск в лигу: три победы на BelShir

В сезоне Commander и в тренировке Developer доступны только версии, победившие Blizzard **VeryHard (Expert)** отдельно за Terran, Zerg и Protoss. Соперник Blizzard использует `Timing`; карта — Bel'Shir Vestige LE (Void), seed `1729`. Матч считается только при победе по `game_result`, новом завершённом здании, ненулевой армии, нанесённом уроне и совпадении SHA-256 реплея. После первого непрошедшего матча отбор кандидата заканчивается. Ничья по лимиту, обрыв и техническая победа не засчитываются.

| Соперник | Раса | Результаты против T / Z / P | Исходники |
| --- | --- | --- | --- |
| ProxyRaxBot (VeryHard: 3/3) | Terran | [В / В / В](../runs/expert-belshir-05/burny-proxy-rax/qualification.json) | [BurnySC2: ProxyRaxBot](https://github.com/BurnySc2/python-sc2/blob/e9dc167af2806339068aa808eecb694c74a3ed24/examples/terran/proxy_rax.py) |
| really (VeryHard: 3/3) | Protoss | [В / В / В](../runs/expert-belshir-01/really/qualification.json) | [raspersc2/really](https://github.com/raspersc2/really) |
| 12PoolBot (VeryHard: 3/3) | Zerg | [В / В / В](../runs/expert-belshir-01/12poolbot/qualification.json) | [phantomsc2/12PoolBot](https://github.com/phantomsc2/12PoolBot/tree/2bb89e934c70784dbb19be34f446d1391527076f) |
| Tartarus (VeryHard: 3/3) | Zerg | [В / В / В](../runs/expert-belshir-01/tartarus/qualification.json) | [MartinZlatarev/Tartarus-bot-sc2](https://github.com/MartinZlatarev/Tartarus-bot-sc2/tree/ff5e63d67bcc5ee5c39a5085b7142c84e527a7d4) |
| RoachRush (VeryHard: 3/3) | Zerg | [В / В / В](../runs/expert-belshir-03/roachrush/qualification.json) | [tweakimp/RoachRush](https://github.com/tweakimp/RoachRush/tree/b217f1f1bd7f30fe3d36f5138bf4a89f54be7ca5) |
| what (VeryHard: 3/3) | Zerg | [В / В / В](../runs/expert-belshir-04/what/qualification.json) | [raspersc2/what](https://github.com/raspersc2/what) |

Это порог допуска, не рейтинг силы. В манифесте зафиксирован именно сыгравший архив. У 12PoolBot и Tartarus игровые Python-файлы из пакета совпали с указанными публичными MIT-исходниками (8/8 и 2/2); это не утверждение о совпадении всех зависимостей. У `what` и `really` один автор. Elo и доступность загрузок — в [срезе AI Arena](../runs/roster-expert-research/ladder.json); чужой рейтинг не присваивается локальной сборке.

Допуск хранится в [`developer-qualified-oss.json`](../configs/developer-qualified-oss.json). Повторная проверка: `.\.venv\Scripts\python.exe -m arena.oss.expert runs\expert-new burny-proxy-rax` (только новый каталог). Платных запросов нет; квалификация не запускает кампанию. [Проверка активности против Medium](../runs/roster-blizzard-activity-01/report.md), smoke и [старые матчи с Raider](../runs/roster-recheck-belshir-01/report.md) — диагностика, а не основание для допуска.

## Граница доверия

Рефери запускает два независимых SC2-клиента; бот видит только данные своего клиента с включённым туманом. Raw-снимок сохраняет нейтральные снимки ресурсов для планирования экспансий, но не передаёт скрытых врагов и нейтральные объекты с ID, которых нет в SDK. Участник подключён только через два потока Docker attach. Контейнер непривилегированный, без сети, опубликованных портов, bind mounts, `docker.sock` и переменных окружения хоста; корневой FS read-only, запись только во временный `tmpfs`. В контейнере нет SC2-клиента. Локальная запись `/etc/hosts` даёт Mulebot имя хоста без DNS; история матчей начинается пустой и не переносится между матчами.

Шлюз разрешает только объявленные команды игрока, ограниченные запросы собственного клиента, статические данные и наблюдения без отключения тумана. Участник не может создать, перезапустить или прокрутить игру, подключиться наблюдателем, запросить replay или выполнить debug RPC. Referee применяет команды синхронно и записывает настоящие ответы SC2 в `player-*.jsonl`; локальный ответ `Success` шлюза означает допуск к следующему этапу, не успешное исполнение в SC2. В `events.jsonl` событие `oss_exchange` хранит число ходов и принятых движком команд соперника.

Пустые запросы SDK передаются SC2 как есть. Для placement-проб шлюз отдельно проверяет форму, ability, владение юнитом, конечность координат и лимит 512 элементов. Позиции вне полного `map_size` не передаются нативному движку: соответствующий элемент получает явный отказ `CantBuildLocationInvalid`, не `Success`. Элементы внутри карты получают настоящий ответ SC2; порядок смешанного списка сохраняется. Число отказов шлюза записывается в `oss_exchange.gateway_rejected_placements` отдельно от принятых движком команд. Для игровых действий остаются прежние ограничения playable area, собственных юнитов и видимых целей.
