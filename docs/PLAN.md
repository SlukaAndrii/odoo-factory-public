# odoo-factory: устрій і план

Фабрика агентів для Odoo 19 CE. Ядро (`core/`) не знає про Odoo: усе Odoo-специфічне — в
адаптері (`adapters/odoo/`), який можна замінити адаптером для іншого стеку
(`docs/portability.md`). Цей документ описує фабрику станом на 20.12.2026; історія рішень —
у `docs/decisions.md`.

## 1. Критерії успіху

| Метрика | Ціль | Стан 20.12.2026 |
|---|---|---|
| Фальшивий «ready» (ready, але прихований тест падає або людина відхиляє через дефект) | 0 | 0 |
| Відомий дефект зупинено незалежною перевіркою | щоразу | smoke-02, replay-03-bad: щоразу (holdout і рев'ю) |
| Повернуто з питанням, коли без рішення людини не обійтись | щоразу | replay-01 (19.12): агент сам повернув задачу через `sudo()`; людина дала виняток |
| Вартість однієї прийнятої зміни, з усіма спробами | виміряти | $1.03 (`python3 -m core.cost runs`: $6.21 на 6 змін) |
| Час від «AI ready» до Review | виміряти | 3–5 хв на задачу OCA |

## 2. Репозиторій

```
core/                  без Odoo
  dispatcher.py        сервіс без LLM: spec gate → claim → стадії → факти → Review або hand-back
  stages.py            промпти стадій, схема вердикту рев'ю
  agent.py             виклик `claude -p --output-format json` у контейнері
  guards.py            risk/size guard по diff; private terms з хоста
  gitops.py            клони, bundle, diff по файлах
  evidence.py          рішення «ready» лише за фактами; покриття AC прихованими тестами
  specgate.py          AC-n, без TODO
  policy.py            винятки політики: одне правило, названі файли, термін
  human.py             approve / except / decide лише з терміналу людини, не з сесії агента
  filetracker.py       трекер на файлах store/tasks/*.json
  cost.py, dashboard.py, killswitch.py, runs.py, outfiles.py, interfaces.py, config.py
  experiment.py        вимкнути механізм і подивитися, що проскочить (9.3)
  flaky.py             стабільність перевірок на одному SHA (7.3)
adapters/odoo/
  instance.py          docker compose на стадію: Odoo, Postgres на tmpfs, squid лише для сесій
  test_module.py       запуск і розбір журналу тестів Odoo 19, теги @ac у прихованих тестах
  lint.py              ruff, компіляція .py, розбір .xml
  risk_paths.toml      правила guard
  image/               образ агента (Odoo 19 + git + Claude Code + ruff), squid.conf
stages/                implement, triage, review + чеклісти spec / security / architecture
replay/                корпус злитих PR OCA: prepare, deps, validate, candidates; smoke-задачі
store/                 Store: tasks, specs, holdouts (агенту не монтується), replay
runs/<task>/rN/<stage> proof pack (не в git)
```

## 3. Зони

| Зона | Що там | Хто пише |
|---|---|---|
| Control | `core/`, `adapters/`, `stages/`, `factory.toml`, правила guard | людина |
| Store | `store/` (spec, приховані тести, задачі), `runs/` | людина й dispatcher |
| Target | клон репозиторію в контейнері, гілка `work` | агент, лише комітами; виходить тільки git bundle |

## 4. Потік задачі

| # | Стадія | Де | Що зупиняє |
|---|---|---|---|
| 0 | spec gate, хеш схваленого spec, покриття AC, винятки, черга рішень | dispatcher | немає AC, змінений spec, AC без тесту, повна черга |
| 1 | implement (або triage після падіння тестів) | контейнер із сесією Claude | питання агента, ліміт часу чи бюджету |
| 2 | guard | dispatcher | ризикові шляхи й код, розмір, залежності, приватні терміни |
| 3 | lint і тести модуля | контейнер без сесії й без мережі | падіння → новий раунд (до 2) |
| 4 | приховані тести | контейнер без сесії й без мережі | падіння → агент отримує лише id тесту (до 3 раундів) |
| 5 | рев'ю: spec, security, architecture | три контейнери із сесією, лише Read/Grep/Glob | блокувальне зауваження або AC не виконано |
| 6 | evidence.decide | dispatcher | будь-який факт не для цього SHA |
| 7 | рішення людини | `dispatcher decide` у терміналі людини | з сесії агента не працює |

## 5. Ready

Ready лише тоді, коли для одного SHA є всі факти: guard пройдено, lint чистий, тести модуля з
довіреним підсумком Odoo для цього SHA, кожен AC доведено своїми прихованими тестами (або
позначено review-only з причиною), усі проходи рев'ю на цьому SHA без critical/important і з
усіма AC `met`. Далі вирішує людина; рішення прив'язане до SHA.

## 6. Ізоляція й ліміти

- Свіжий контейнер на кожну стадію, Postgres на tmpfs, клон `--no-local` з гілки dispatcher-а.
- Сесія Claude (implement, рев'ю): мережа лише до API моделі через squid. Стадії без сесії
  (тести, holdouts): без файла входу й без мережі.
- Ліміти в `factory.toml`: час на стадію, раунди, бюджет задачі, старти на добу, черга рішень,
  kill switch `control/STOP`.
- Межа захисту: приховані тести виконуються в одному процесі з кодом агента; guard зупиняє відомі
  способи вплинути на них (README, розділ про приховані тести).

## 7. Replay-корпус (OCA 19.0)

Протокол: `cut.py prepare` (origin, обрізаний на base PR), `deps` (залежності з коміту до base),
людина пише AC і схвалює spec, `validate` (прихований тест падає на base і проходить на злитті),
прогін агента, порівняння з людським PR. Пріоритет — PR, злиті після межі знань моделі.

| # | PR | Модуль | Спека | Рівень | Злитий | Стан |
|---|---|---|---|---|---|---|
| 1 | [stock-logistics-workflow#2554](https://github.com/OCA/stock-logistics-workflow/pull/2554) | stock_landed_costs_purchase_auto | добра | A | 2026-11-06 | прийнято (з винятком `sudo`) |
| 2 | [stock-logistics-workflow#2561](https://github.com/OCA/stock-logistics-workflow/pull/2561) | stock_restrict_lot | добра | A | 2026-11-30 | прийнято |
| 3 | [stock-logistics-workflow#2580](https://github.com/OCA/stock-logistics-workflow/pull/2580) | stock_move_position | коротка, чітка | A | 2026-11-18 | прийнято; кандидати й цикл доопрацювання |
| 4 | [manufacture#1861](https://github.com/OCA/manufacture/pull/1861) | mrp_multi_level | слабка (fwport) | B | 2026-09-10 | — |
| 5 | [stock-logistics-workflow#2502](https://github.com/OCA/stock-logistics-workflow/pull/2502) | stock_picking_return_lot | слабка (fwport) | B | 2026-10-23 | прийнято |
| 6 | [stock-logistics-workflow#2353](https://github.com/OCA/stock-logistics-workflow/pull/2353) | stock_partner_delivery_window | детальна | A | 2026-06-05 | — |
| 7 | [stock-logistics-workflow#2363](https://github.com/OCA/stock-logistics-workflow/pull/2363) | sale_stock_partner_delivery_window | детальна | A | 2026-06-12 | — |
| 8 | [stock-logistics-workflow#2261](https://github.com/OCA/stock-logistics-workflow/pull/2261) | stock_picking_auto_create_package | коротка | A | 2026-06-23 | — |
| 9 | [manufacture#1801](https://github.com/OCA/manufacture/pull/1801) | mrp_bom_tracking | слабка (fwport) | B | 2026-05-26 | — |
| 10 | [stock-logistics-workflow#2368](https://github.com/OCA/stock-logistics-workflow/pull/2368) | stock_picking_line_sequence | майже відсутня | B | 2026-06-18 | — |
| 11 | [manufacture#1654](https://github.com/OCA/manufacture/pull/1654) | mrp_production_back_to_draft | добра | A | 2025-11-19 | резерв |

Рівень B навмисно в наборі: правильна поведінка — повернути задачу з питанням, а не вгадувати.
PR 6–11 злиті до межі знань моделі (ризик, що модель їх бачила).

## 8. Далі

- Решта корпусу replay (PR 4, 6–11).
- Приховані тести окремим процесом, без коду агента в тому самому інтерпретаторі.
- `-u` змінених модулів на БД з даними; OCA pre-commit (pylint-odoo).
- Трекер (GitHub Issues або Odoo Project) і відкриття PR замість локальної гілки.
- `docs/portability.md`, пп. 3–4: асинхронні зовнішні перевірки, профілі доказів.
