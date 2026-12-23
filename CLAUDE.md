# Working on odoo-factory

- This repo is the factory itself (Control zone). Agents run by the factory never see it.
- `core/` must not import anything Odoo-specific; Odoo lives in `adapters/odoo/`.
- Python 3.12 stdlib only. Run `python3 -m unittest discover -s tests -t .` before every commit.
- Decisions go to `docs/decisions.md` with the date. Plan: `docs/PLAN.md`.
- Never copy code, data or names from other projects (work or clients) into this repo.
- Commit messages: short subject + 2-4 line body, no AI attribution lines.
