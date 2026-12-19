# transfork

## Project structure

- `.scratch/offresume-mvp/spec.md` — MVP product spec (problem, stories, decisions, testing)
- `.scratch/offresume-mvp/issues/` — one ticket per file, numbered from `01`
- `docs/product/requirements.md` — baseline product requirements
- `GLOSSARY.md` — domain terms (read before naming anything)
- `docs/adr/` — architectural decision records
- `backend/app/main.py` — FastAPI application (all routes and models in one file)
- `frontend/src/` — Vue 3 app (views, stores, domain modules)
- `frontend/e2e/` — Playwright tests (browser-level only)
- `docker-compose.yml` — MySQL 8.0 for local development

## Agent skills

### Issue tracker

Issues live as markdown files under `.scratch/<feature>/` in this repo. See `docs/agents/issue-tracker.md`.

### Triage labels

Five canonical roles: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` + `docs/adr/` at the repo root. See `docs/agents/domain.md`.

## Commands

- `npm run build` — typecheck + Vite production build
- `npm run lint` — ESLint on `frontend/src`
- `npm run test:e2e` — Playwright browser tests
- `ruff check backend/` — Python lint (requires Python 3.x installed)
