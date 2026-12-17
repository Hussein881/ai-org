# Consulting demo page

Vite, React, TypeScript, Tailwind and shadcn/ui. Content plan: [BRIEF.md](BRIEF.md).

**Status: never installed or run.** npm was denied to the worker that wrote this. There is no
`package-lock.json`, and lint, typecheck, build, Vitest, Playwright, axe and Lighthouse have not run.
`@lhci/cli` 0.15.1 is the only version not copied from `web/package-lock.json`; confirm it on install.

## Design system

- Tokens (color for both themes, type, spacing, motion): [src/index.css](src/index.css).
- Font: Geist (OFL-1.1). Icons: lucide (ISC).
- Navigation and page sections come from [src/sections.ts](src/sections.ts). The demos and case studies are written ([src/demos](src/demos), [src/case-studies](src/case-studies)); the other section bodies are not.
- Smooth scroll applies only without a reduced-motion preference.

## First run (needs npm registry access)

```sh
npm install                       # creates package-lock.json; commit it
npx playwright install chromium   # browser for Playwright
npm run lint && npm run typecheck && npm test && npm run e2e
CHROME_PATH=/path/to/chromium npm run lighthouse
```

- Dev server: http://127.0.0.1:5183
- Preview server: http://127.0.0.1:4183
- Lighthouse reports stay local in `.lighthouseci/`; nothing is uploaded.
