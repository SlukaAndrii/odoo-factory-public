# odoo-factory

Фабрика агентів для Odoo 19 CE (проєкт курсу fwdays «Software Factories», 15 і 17.12.2026).
Форма: dispatcher без LLM, `claude -p` по одній сесії на стадію,
свіжий контейнер на кожен запуск стадії, мережа лише до API моделі, рішення «ready» тільки за фактами.
Устрій і план: [docs/PLAN.md](docs/PLAN.md). Журнал рішень: [docs/decisions.md](docs/decisions.md).
Здача курсу: справжня функція — [картка задачі](docs/task-card-replay-03.md) і
[proof pack](docs/proof-pack-replay-03.md) для OCA PR #2580; навчальна — [картка](docs/task-card-smoke.md) і
[proof pack](docs/proof-pack-smoke.md) для `smoke_note`; [самооцінка за 35 принципами](docs/self-assessment.md),
[factory-assessment.md](factory-assessment.md).

Історія розробки лишилася в приватному репозиторії, тому хеші версій самої фабрики в документах
(`472ba71`, `04de8b0`) тут не знайти. Хеші кандидатів `smoke-*` відтворює `python3 -m replay.smoke --check`,
а diff кожного прогону лежить у `docs/proof/<id>/r*/diff.patch`.

## Приховані тести в цьому репозиторії

`store/holdouts/` лежить у тому самому репозиторії, що й фабрика, бо це навчальний проєкт. Агент
не може їх прочитати: `store/` не монтується в жоден контейнер implement чи review, контейнер
implement виходить у мережу лише до API моделі, а у feedback агент отримує тільки id проваленого
тесту.

**Межа цього захисту.** Приховані тести виконуються в тому самому процесі Odoo, що й код, який
написав агент. Guard зупиняє відомі способи вплинути на них: підміну `assert*` і `TestCase`,
`exec`/`eval`/`importlib`/`sys.modules`, пакети всередині `tests/` і будь-що, крім
`from . import …`, у `tests/__init__.py`, бінарні файли в модулі. Контейнери тестів і holdouts
не мають ні файла входу Claude, ні виходу в мережу. Але правила guard — це список відомих
обходів, а не доказ, що інших немає; надійніше рішення — запускати приховані тести окремим
процесом без коду агента в тому самому інтерпретаторі (відкрите питання в `docs/decisions.md`). Приховані тести
задач `replay-*` взяті з уже публічних PR OCA. Власні тести фабрики (`replay-02`
`test_holdout_lot_quantities.py`, `smoke-*`) після публікації цього репозиторію стають відомими: для
справжньої оцінки агента їх треба тримати поза репозиторієм, який бачить хтось, крім контролера, і
замінити новими (`docs/decisions.md`, рішення 30).

## Структура

| Шлях | Зона | Що |
|---|---|---|
| `core/` | Control | dispatcher, guards, evidence, cost, kill switch, file tracker. Нічого не знає про Odoo |
| `factory.toml` | Control | ліміти, модель, docker |
| `stages/*.md` | Control | командні файли стадій для `claude -p` |
| `adapters/odoo/` | Control | workspace (docker compose), тести модулів, lint, risk rules, holdouts |
| `store/` | Store | specs, holdouts, tasks, людські diff для replay. Ніколи не монтується агенту цілим |
| `replay/` | Control | корпус P0b (11 OCA PR) і `cut.py` |
| `runs/` | Store | proof pack: `runs/<task>/r<N>/<stage>/` (prompt, session, cost, verdict, report) |
| `docs/proof/` | — | копія доказів з `runs/` для читача без прогону: вердикти, diff, звіти, рев'ю, вартість (`python3 -m core.export runs docs/proof`) |
| `work/` | — | клони dispatcher, робочі каталоги контейнерів (gitignored) |

## Потік задачі

```
spec gate + хеш схваленого spec → claim → implement (контейнер A) → bundle → guard (risk/size)
      → push у pushed.git → lint + тести модулів (свіжий контейнер)
      → holdouts (свіжий контейнер, приховані тести, точні значення)
      → review: spec / security / architecture (свіжі контейнери, лише spec + diff, свій чекліст)
      → evidence.decide → Review / hand-back
```

Повернення на доопрацювання: review або holdouts — до `review_rounds`; тести — до `test_rounds`
(стадія triage). Агент дізнається лише id проваленого прихованого тесту, не його код.

Spec gate не пускає задачу без `AC-n` або з `TODO` (до claim, без жодної сесії). Spec має
збігатися з SHA-256, який записала людина командою `approve`; інакше задача не стартує. Стадії
читають знімок схваленого spec (`runs/<id>/spec.approved.md`), а не файл у `store/`. Holdouts
ідуть до платних рев'ю: провал повертає задачу без жодної сесії рев'ю.

Черга рішень людини має межу (`review_queue_limit = 3`): поки стільки задач у стані Review чекають
рішення, нова задача не стартує, а лишається `Confirmed` (подія `waiting` у журналі). Місце звільняє
`dispatcher decide`: він пише `outcome.json` з SHA, який людина прийняла чи відхилила, і ніколи не
перезаписує вже ухвалене рішення.

Виняток політики (`core/policy.py`) знімає одне правило guard для названих файлів однієї задачі:
хто схвалив, причина, термін. Перевіряється до claim, показується агенту й рев'юерам, guard знімає
правило лише на цих шляхах, а використання записується в `guard.json` і `evidence.json`. Правила, що
стережуть самі докази (`test_tampering`, `test_report_markers`, `private_terms`, `test_skipped`,
`test_removed`), не знімаються ніколи.

Кожен AC має механічний доказ: прихований тест позначає, що перевіряє (`# @ac AC-2` над
`def test_...` або `@ac AC-2` у docstring). AC, який тестом не перевірити, людина явно позначає в
`store/holdouts/<id>/criteria.toml`, секція `[review_only]`, з причиною. Без цього задача не
стартує (до claim). «Ready» вимагає, щоб усі приховані тести кожного AC пройшли; таблиця
«AC → тести → результат» лежить у `runs/<id>/evidence.json`, поле `criteria_evidence`.

Guard також зупиняє задачу, якщо назва зі списку приватних термінів з'явилася в diff (будь-який
файл, також тести й документація), у шляху файлу, у повідомленні чи авторі коміту агента. Сам
список не в репозиторії: guard читає його з хоста (`$FACTORY_DENYLIST`, типово
`~/.config/git/denylist.txt`, той самий, що й глобальні git-хуки), а в причині hand-back
називає лише файл, не шаблон. Без списку правило не діє. Перед кожною
сесією перевіряється бюджет задачі `task_budget_usd`; вичерпаний — hand-back. Прохід рев'ю `spec`
мусить позначити кожен AC як `met`.

## Команди

```bash
python3 -m unittest discover -s tests -t .           # тести ядра (фейкові workspace і агент)
python3 -m replay.cut list                           # корпус replay
python3 -m replay.cut prepare replay-03              # обрізаний origin, spec, holdouts, задача Draft
python3 -m replay.cut validate replay-03             # holdouts: падають на base, проходять на merge
python3 -m core.dispatcher approve replay-03 --by <хто>   # схвалити spec: хеш, ai_ready, Confirmed
python3 -m core.dispatcher except replay-01 --rule sudo_or_sql --path <file> --reason "…" --by <хто> --expires YYYY-MM-DD
                                                     # виняток політики: одне правило guard, названі файли, термін
python3 -m core.dispatcher task replay-03            # прогнати одну задачу
python3 -m core.dispatcher serve --interval 60       # polling
python3 -m core.cost runs                            # вартість прийнятої зміни
python3 -m core.dashboard runs                       # runs/dashboard.html: задачі, спроби, стадії, AC, рев'ю
python3 -m core.export runs docs/proof               # копія доказів у репозиторій (відносні шляхи)
python3 -m core.experiment replay-03-bad --off holdouts --label no-holdouts   # 9.3: вимкнути механізм (docs/experiment-9.3.md)
python3 -m core.flaky replay-03-fix --runs 10        # 7.3: стабільність перевірок на одному SHA (docs/flaky-7.3.md)
python3 -m core.dispatcher queue                     # 8.1: задачі, що чекають рішення людини
python3 -m core.dispatcher decide <id> --accept|--reject --by <хто> --note "…"   # рішення, прив'язане до SHA
touch control/STOP                                   # kill switch: жодна стадія не стартує
sudo docker build --network host -t odoo-factory-agent:19.0 adapters/odoo/image
```

Задача з `prepare` має стан `Draft` і `ai_ready: false`. Людина пише критерії приймання в
`store/specs/<id>/spec.md`, запускає `validate`, і лише тоді схвалює spec командою
`python3 -m core.dispatcher approve <id> --by <хто>`: це записує `spec_sha256`, `ai_ready` і
`Confirmed` у `store/tasks/<id>.json`. Будь-яка правка spec після цього потребує нового схвалення.

Прийняття — рішення людини: `python3 -m core.dispatcher decide <id> --accept|--reject --by <хто>`
пише `runs/<id>/outcome.json` з SHA. `--by` — це підпис, а не автентифікація, тому `approve`,
`except` і `decide` відмовляються працювати з сесії агента (її позначають змінні середовища
`CLAUDECODE`, `AI_AGENT` тощо) і без терміналу, а людина вводить id задачі після того, як прочитала,
що підписує (`core/human.py`). Це перешкода, а не доказ: агент, який очистить середовище й
підробить термінал, пройде. Усі схвалення, виняток і рішення в цьому репозиторії людина ввела у
своєму терміналі 20.12.2026; попередні прогони, де ці команди виконував асистент, перенесено в
архів поза репозиторієм.

## Доказ на справжній функції: OCA PR #2580 (20.12.2026)

```bash
python3 -m replay.cut prepare replay-03       # обрізаний origin до base, spec, holdouts із PR
python3 -m replay.cut deps replay-03          # OCA/server-ux:base_line_numbering на коміті до base
python3 -m replay.cut validate replay-03      # прихований тест: падає на base, проходить на злитті
python3 -m replay.cut candidates replay-03    # кандидати: людське злиття і bad.patch
python3 -m core.dispatcher task replay-03     # пише агент
python3 -m core.dispatcher task replay-03-bad # відомий дефект: сортування ігнорує напрямок
python3 -m core.dispatcher task replay-03-fix # людське злиття PR
```

| Задача | Кандидат | Тести модуля | Holdouts | Рев'ю | Вердикт | Вартість |
|---|---|---|---|---|---|---|
| replay-03-bad | `d5df82c` без `direction` | 8/8 | 7/8, впав `test_order_by_position_is_numeric` | critical на AC-2 (spec, architecture) | **REJECTED** | $0.19 |
| replay-03-fix | `7e44d98` людське злиття | 8/8 | 8/8 | лише minor | **ready** (людина відхилила: не робота фабрики) | $0.24 |
| replay-03 | `4655915` агент | 11/11 | 8/8 | лише minor | **ready**, прийнято | $1.05 |
| replay-03-loop | раунд 1 `d5df82c`, далі агент | 8/8 | r1 7/8 → r2 8/8 | лише minor | **ready**, прийнято | $0.61 |

Деталі: [proof pack](docs/proof-pack-replay-03.md).

## Доказ: дефект відхилено, виправлення прийнято (20.12.2026)

Origin будується скриптом з фіксованими датами, тому SHA однакові на будь-якій машині:

```bash
python3 -m replay.smoke --check                     # work/smoke/origin.git; SHA збігаються із задачами
python3 -m core.dispatcher approve smoke-02 --by <хто>   # тільки якщо spec змінено; хеш уже в задачі
python3 -m core.dispatcher task smoke-02            # кандидат з відомим дефектом
python3 -m core.dispatcher task smoke-03            # виправлений кандидат
python3 -m core.dispatcher task smoke-01            # те саме завдання, але пише агент
```

Задача з `meta.candidate = {repo: <sha>}` бере готовий коміт з origin замість сесії implement.
Раундів доопрацювання немає: кожна перевірка відбувається один раз, і будь-який провал дає
вердикт `REJECTED` (`runs/<id>/rejected.json`). Рев'ю йдуть навіть після проваленого
holdout, щоб доказ показував усі перевірки, які заблокували кандидата (звичайна задача
повертається агенту одразу, без платних рев'ю).

Spec однаковий для всіх трьох задач: `store/specs/smoke-0N/spec.md` (AC-1..AC-5, рахунок слів у
`body`), холдаути `store/holdouts/smoke-0N/` (4 тести; агент їх не бачить).

| Задача | Кандидат | Власні тести | Рев'ю (spec) | Холдаути | Вердикт | Вартість |
|---|---|---|---|---|---|---|
| smoke-02 | `82dfe30` `split(" ")` | 4/4 пройшли | critical: `split(" ")`; AC-2 `not_met` | 2/4, впали `test_counts_words`, `test_empty_body` | **REJECTED** (20.12 і повтор 23.12) | $0.37 за два раунди |
| smoke-03 | `160611c` `split()` | 4/4 | усі AC `met`, лише minor | 4/4 | **ready** (людина відхилила: не робота фабрики) | $0.13 |
| smoke-01 | агент `a7740ec` | 4/4 | усі AC `met`, без зауважень | 4/4 | **ready**, прийнято | $0.28 |

Після прогону задачі лишаються в станах `Handed back` / `Done`: для повтору людина знову схвалює
spec (`approve`).

Дефект проходить власні тести кандидата, бо ті використовують лише одинарні пробіли. Ловлять
його два незалежні шари: рев'ю за специфікацією (сесія, яка не бачить нотаток автора) і
прихований тест з точним значенням (`"   "` має дати 0, дефект дає 4).

Вартість усіх спроб — у `python3 -m core.cost runs`; кандидати, яких писала не фабрика
(smoke-03, replay-03-fix), людина відхиляє з приміткою «not factory output», щоб вони не
занижували ціну прийнятої зміни.

## Що готово і що ні (20.12.2026)

Готово й покрито тестами (131): dispatcher з усіма стадіями, spec gate і хеш схваленого spec,
покриття AC прихованими тестами, guard з Odoo-правилами, винятки політики, holdouts перед
рев'ю, рев'ю трьома вузькими проходами, рішення «ready» лише за фактами, ліміт черги рішень, людські команди лише з терміналу людини,
облік вартості, kill switch, дашборд, задачі на кілька репозиторіїв і вкладені модулі,
`cut.py prepare/deps/validate/candidates`, експеримент 9.3 і вимір нестабільності 7.3.

Перевірено наживо: 4 реальні PR OCA (replay-01/02/03/05), кандидати з відомим дефектом і
виправлені, цикл доопрацювання (`replay-03-loop`). Чистий прогін 20.12.2026: людина схвалила spec
і виняток та ухвалила всі рішення у своєму терміналі; 6 прийнятих змін.
Разом із повтором smoke-02 для демо 23.12 — $6.21 за всі спроби, $1.03 за прийняту зміну
(на 20.12 було $6.03 і $1.00; ці числа видно на відео).

Не зроблено: `-u` на БД з даними, OCA pre-commit (pylint-odoo), трекер для P1 (Odoo Project або
GitHub Issues), відкриття PR, асинхронні зовнішні перевірки й профілі доказів
(`docs/portability.md`, пп. 3–4), відкат і моніторинг після релізу.

## Ліцензія

Код фабрики — MIT ([LICENSE](LICENSE)). Тести й diff із PR OCA у `store/` лишаються під ліцензіями
своїх модулів (AGPL-3 або LGPL-3): перелік і джерела в [NOTICE](NOTICE).
