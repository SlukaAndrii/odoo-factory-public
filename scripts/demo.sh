#!/usr/bin/env bash
# Video demo in one take, no editing: captions, commands and pauses in one terminal.
#
#   bash scripts/demo.sh            # live: the person approves smoke-02, the factory runs it (~$0.19)
#   bash scripts/demo.sh --recorded # no run: shows the last recorded run from docs/proof
#
# The person types the task id once, at the approval. Everything else runs by itself.
set -euo pipefail
cd "$(dirname "$0")/.."
MODE=${1:-live}
FAST=${DEMO_FAST:-1}          # DEMO_FAST=0 for a rehearsal without pauses

B=$'\e[1m'; C=$'\e[1;36m'; G=$'\e[1;32m'; R=$'\e[1;31m'; D=$'\e[2m'; N=$'\e[0m'

say()   { printf '\n%s▌ %s%s\n' "$C" "$*" "$N"; }
cmd()   { printf '%s$ %s%s\n' "$B" "$*" "$N"; }
pause() { [ "$FAST" = 1 ] && sleep "$1" || true; }
title() { clear; printf '%s%s%s\n%s\n' "$B" "$*" "$N" "$(printf '─%.0s' $(seq 1 72))"; }

# ── 1. The task ─────────────────────────────────────────────────────────────────────────────
title "odoo-factory · фабрика агентів для модулів Odoo 19"
say "Одна вимога, два кандидати: з відомим дефектом і правильний."
say "Вимога й критерії зафіксовані до запуску:"
pause 2
cmd "cat store/specs/smoke-02/spec.md"
sed -n '1,13p' store/specs/smoke-02/spec.md
pause 6
say "На кожен AC є прихований тест у store/holdouts. Агент і рев'юери його не бачать."
pause 4

# ── 2. A person approves ────────────────────────────────────────────────────────────────────
title "Крок 1 · людина схвалює вимогу"
if [ "$MODE" = live ]; then
  say "Spec схвалюю я, у своєму терміналі. З сесії агента ця команда відмовляє."
  pause 2
  cmd "python3 -m core.dispatcher approve smoke-02 --by \"Andrii Sluka\""
  python3 -m core.dispatcher approve smoke-02 --by "Andrii Sluka" >/dev/tty </dev/tty
  say "Хеш spec записано: зміна після схвалення зупинить задачу."
else
  say "Spec схвалено командою approve у моєму терміналі (23.12):"
  cmd "jq .spec_sha256 docs/proof/smoke-02/claim.json"
  jq .spec_sha256 docs/proof/smoke-02/claim.json
fi
pause 4

# ── 3. The defect ───────────────────────────────────────────────────────────────────────────
title "Крок 2 · кандидат з відомим дефектом"
say "Кандидат рахує слова через split(\" \"), тобто лише одинарні пробіли:"
cmd "git show 82dfe30 -- smoke_note/models"
git -C work/smoke/origin.git show 82dfe30 -- smoke_note/models | grep '^+' | grep -v '^+++'
pause 5
say "Його власні тести використовують лише одинарні пробіли, тож вони зелені."
pause 3

# ── 4. The factory runs ─────────────────────────────────────────────────────────────────────
title "Крок 3 · запуск фабрики"
say "Кожна стадія — свіжий контейнер. Приховані тести — без мережі й без сесії."
say "Рев'юери — окремі сесії, лише читання файлів."
if [ "$MODE" = live ]; then
  cmd "python3 -m core.dispatcher task smoke-02"
  last_round() { find runs/smoke-02 -maxdepth 1 -type d -name 'r[0-9]*' -printf '%f\n' 2>/dev/null | sort -V | tail -n 1; }
  before=$(last_round); LOG=$(mktemp)
  python3 -m core.dispatcher task smoke-02 > "$LOG" 2>&1 &
  pid=$!
  seen=""
  while kill -0 "$pid" 2>/dev/null; do
    now=$(last_round); rd=runs/smoke-02/$now
    if [ -n "$now" ] && [ "$now" != "$before" ]; then
      for st in candidate guard test holdout review-spec review-security review-architecture; do
        if [ -d "$rd/$st" ] && [[ " $seen " != *" $st "* ]]; then
          seen="$seen $st"
          printf '%s  %s  ▶ %s%s\n' "$D" "$(date +%H:%M:%S)" "$st" "$N"
        fi
      done
    fi
    sleep 1
  done
  wait "$pid" || true
  printf '%s  результат: %s%s\n' "$B" "$(tail -n 1 "$LOG")" "$N"
  SRC=runs/smoke-02
  if [ ! -f "$SRC/rejected.json" ]; then
    printf '%sФабрика не дала вердикту (збій середовища?). Журнал:%s\n' "$R" "$N"; tail -n 5 "$LOG"; exit 1
  fi
else
  cmd "jq -c . docs/proof/smoke-02/events.jsonl"
  jq -c '{at, event, round, source}' docs/proof/smoke-02/events.jsonl
  SRC=docs/proof/smoke-02
fi
pause 3

# ── 5. The rejection ────────────────────────────────────────────────────────────────────────
title "Крок 4 · відмова з конкретної причини"
cmd "jq .verdict,.reasons $SRC/rejected.json"
printf '%s' "$R"; jq -r .verdict "$SRC/rejected.json"; printf '%s' "$N"
jq -r '.reasons[]' "$SRC/rejected.json" | cut -c1-300 | sed 's/^/  • /'
pause 8
say "Приховані тести впали на \"a\\tb\\nc\" і \"   \"; spec-рев'ю — critical на AC-2."
say "Холдаути спрацювали першими: вони дешеві й детерміновані."
pause 5

# ── 6. The working result ───────────────────────────────────────────────────────────────────
title "Крок 5 · робочий результат"
say "Ту саму вимогу агент розв'язав сам (smoke-01): split() без аргументу."
cmd "cat docs/proof/smoke-01/r1/diff.patch   # smoke_note/models"
sed '/^diff .*tests/,$d' docs/proof/smoke-01/r1/diff.patch | grep '^+' | grep -v '^+++'
pause 5
say "Усі перевірки для одного SHA, і я прийняв його командою decide:"
cmd "jq '{accepted, by, shas}' docs/proof/smoke-01/outcome.json"
jq -c '{accepted, by, shas}' docs/proof/smoke-01/outcome.json | sed "s/^/$G/;s/$/$N/"
pause 6

# ── 7. The limits and the dashboard ─────────────────────────────────────────────────────────
title "Межі"
say "Холдаути виконуються в одному процесі з кодом агента."
say "Релізу немає; міграції, права й залежності лишаються людині."
pause 6
title "Крок 6 · усі прогони"
say "Чистий прогін 20.12: 4 реальні PR OCA і навчальний модуль, 6 прийнятих змін,"
say "\$1.00 за прийняту зміну разом з усіма відмовами. Докази — у docs/proof."
pause 5
[ -z "${DEMO_NO_OPEN:-}" ] && xdg-open docs/proof/dashboard.html >/dev/null 2>&1 || true
