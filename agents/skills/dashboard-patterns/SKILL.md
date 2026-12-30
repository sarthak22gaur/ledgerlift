---
name: dashboard-patterns
description: Conventions for the ledgerlift Next.js dashboard — data layer, query exclusions, filter handling, and double-count avoidance. Use before modifying anything under apps/dashboard.
---

# Dashboard Patterns

Conventions specific to `apps/dashboard/` (Next.js 16, React 19). For repo-wide orientation see `ledgerlift-ground-truth`.

## Data Layer

- The dashboard has no server of its own and never opens the database. Pages load JSON from the Python app through `DataPage` (`src/components/layout/data-page.tsx`) and the SWR hooks in `src/lib/api.ts`. `DataPage` handles loading, load failure, and an empty ledger, so a failure is never shown as missing data.
- SQL is built in `src/ledgerlift/services/queries.py` and run by `reads.py`. Routes are in `src/ledgerlift/server/app.py`.
- Response types live in `src/server/data/types.ts`. When a service returns a new field, add it there.
- After a write, refetch with `refetchAll`. The app imports and re-enriches in the background and `/api/status` reports it; `RefreshStatus` refetches when a job or an update finishes.
- Two ledgers can be open: the user's and the made-up sample (`useIsSample`). Every answer names its ledger in `X-Ledger`, and `request` sends that back with changes, so use `request` or `postJson` for all of them, and `DownloadButton` for files made from the ledger. After a page itself replaces the ledger, call `forgetLedger` or load the page anew.
- Pages are built once and shipped to everyone. Nothing may read the environment or a database at build time, or load from another host at run time.

## Cashflow and spending attribution

These predicates are in `src/ledgerlift/services/queries.py`.
- Total cashflow (overview, series, calendar) uses `NOT_INTERNAL_FLOW` to exclude matched pairs and internal sweeps. Preserve unpaired external flows, including unpaired card-payment debits. Orphan card-payment credits do not count as income.
- Inbound reimbursements offset expenses. Outbound reimbursements count as expenses.
- Category and merchant spending breakdowns use `NOT_DOUBLE_COUNTED`, which also excludes the Transfers and Credit Card Payment categories. Reuse the predicate that matches the metric.
- A scope is applied as `account_id IN (...)` on top of these. A pair with one side outside the scope is a household transfer (`household_transfer`): neither income nor spending, and reported as `householdReceived` and `householdSent`. Whether it is one depends on the scope only, never on a filter.
- What people's views show has to add up to Everyone. `tests/test_household.py` checks it on random households.
- Transfer review uses candidate flags. Check both candidate and paired views when changing transfer review behavior.

## Filters

Filters live in URL search params. `src/lib/filters.ts` parses them for the page, and `src/ledgerlift/services/filters.py` for the API. New filterable dimensions go through both, not per-component state.

An account's filter value is its ID, as in `accounts=3,7`. Answers describe an account as `NamedAccount`, with the name to show. Where only the ID is known, use `accountName` (`src/lib/display-names.ts`).

## People

`src/lib/people.ts` has everyone (`usePeople`) and groups things by owner (`groupByOwner`). With one person, only Settings → People may mention people. An owner of `null` means shared, so test for `undefined` where nobody was chosen.

The address says whose numbers a page shows (`src/lib/view.ts`), separately from the filters. Load what depends on it with `useViewApi` or `DataPage`, which never keep one person's numbers on screen while another's load. Link with `ViewLink` and wrap other addresses in `viewHref`, or the choice gets lost; ESLint refuses `next/link`. `src/__tests__/view-ui.test.tsx` checks the links and requests of every page, so add new ones there. Settings are for the whole household (`DataPage household`), except the export.

## Routes & Components

- Routes: `src/app/` — `/`, `/transactions`, `/categories`, `/merchants`, `/accounts`, `/statements`, `/rules`, `/settings`, `/settings/people`, `/settings/backup`, `/settings/about`, `/calendar`, `/monthly`, `/review/unresolved`, `/review/transfers`, `/review/categorization`.
- `src/lib/navigation.ts` groups the routes into the six sections of the sidebar and their tabs. Add a new page there.
- Everything has to be doable in the app. Text on a page never tells people to run a command, except when the app isn't running (`tests/test_ui_text.py`).
- Static export: no API routes, middleware, or server-side `searchParams`.
- The Statements page (`src/components/statements/`) shows files waiting in the inbox and saved ones. The app decides what each file needs; the page shows its `state` and sends back answers (`src/lib/statements.ts`).
- Charts use ECharts (`echarts-for-react`); UI uses shadcn/ui + Tailwind 4.

## Conventions

- TypeScript strict. Validate external/query input with zod (`src/lib/schemas.ts`).
- `npm run dev` runs on port 4005 and passes `/api` to a running `ledgerlift app` (see `CONTRIBUTING.md`); tests via `vitest run`; lint via `eslint`.
