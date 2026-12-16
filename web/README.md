# web: the AI Org dashboard
React + TypeScript (strict) + Vite, shadcn/ui components, TanStack Router. Served by the API container in production.

- Dev: `npm install`, `npm run dev`.
- Checks: `npm run typecheck`, `npm run lint`, `npm test`.
- API types are generated from OpenAPI, never hand-written: `scripts/check-api-types.sh` (source `artifacts/openapi.json`, made by `scripts/gen-openapi.py`).
- End-to-end tests (Playwright, desktop and phone, light and dark, axe): `scripts/e2e-stack.sh up`, then `scripts/e2e-stack.sh test`, then `down`.
- UI quality gate: `docs/VALIDATION.md`.
