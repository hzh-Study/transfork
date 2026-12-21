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

## Standards

- `CODING_STANDARDS.md` — review-time judgement rules and navigation pointers; read when reviewing a diff, not while implementing.

## Commands

- `npm run build` — typecheck + Vite production build
- `npm run lint` — ESLint on `frontend/src`
- `npm run test:e2e:isolated` — 真后端 Playwright（隔离库+端口清理；本地日常用这条）
- `npm run test:e2e:mock` — Playwright + Mock API（无 Python/Docker）
- 裸 `npm run test:e2e` 会清空本地开发库——本地只用上面两条
- `pytest -q` — backend API/acceptance tests (needs MySQL; see `backend/tests/`)
- `ruff check backend/` + `ruff format --check backend/` — Python lint/format（与 CI/pre-push 同门禁）
- `python scripts/check-glossary-avoid.py` — GLOSSARY Avoid 词条检查（pre-push/CI 强制）
- E2E 运维（互斥锁、断言预算族、端口/库约定）→ `docs/e2e.md`
