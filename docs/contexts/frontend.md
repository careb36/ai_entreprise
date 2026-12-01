# The frontend

The React 18 application under `frontend/` (Vite, TypeScript, Tailwind). Not a
backend context: it has its own layers and its own dependency rule. A page or
panel is described with the backend service it shows; this document is the map.

## The i18n rule

Every string a person reads or hears is in both `frontend/src/i18n/en.json` and
`frontend/src/i18n/es.json`, read with the `useTranslation` hook from i18next.
Never hardcode English in JSX ([`CLAUDE.md`](../../CLAUDE.md), Frontend i18n).
Three checks hold it:

- `npm run lint`: `eslint-plugin-i18next` fails on literal text in JSX and in
  attributes read aloud (`title`, `alt`, `placeholder`, `aria-label`…).
- `src/uiRules.test.ts` (rules in `src/test/uiRules.ts`): what the lint cannot
  see (words in template literals, a disabled i18next rule) and the
  accessibility basics: `alt` on images, a name on icon-only controls, a label
  on every input, a key handler on a clickable element. Its allowlist,
  `src/test/uiRulesBaseline.json`, only shrinks.
- `src/i18n/locales.test.ts` and `src/i18n/coverage.test.ts`: both files have
  the same keys, and every `t('…')` key exists in both.

The worker's live-view messages carry a `message_key` the Glassroom translates
(`lib/agentEvents.ts`); stored records keep the English text.

## The dependency rule between layers

`frontend/src` is divided into layers, listed from the bottom up in
`docs/architecture/frontend.json` and checked by
`scripts/check_frontend_architecture.py` (a step of `frontend-build.yml`; tests
in `backend/tests/test_check_frontend_architecture.py`).

| Layer | Paths | What it holds |
|---|---|---|
| foundation | `i18n/`, `styles/`, `electron.d.ts`, `vite-env.d.ts` | Translations, styles, ambient types; imports nothing of the app |
| services | `services/` | The backend's client (`services/api.ts` over `services/api/`, one module per domain), the query keys, the service hooks |
| lib | `lib/` | Pure helpers and constants |
| state | `store/`, `hooks/` | The zustand stores and the React Query hooks |
| components | `components/` | Reusable views and the parts of larger ones |
| pages | `pages/` | One view per route, and its parts |
| app | `App.tsx`, `main.tsx`, `app/` | The router, the entry point, the routes and the layout |

- **A module imports only from its own layer or below.** A part two pages share
  is a component; a type services and a view share lives in services.
- **The network belongs to services.** Only `network.modules`
  (`services/api/client.ts`, `services/api/stream.ts`) may use `fetch`,
  `XMLHttpRequest`, `EventSource`, `WebSocket` or `axios`.
- **Tests are exempt** from both, but no shipped module may import a test or the
  test support.
- **Every source file is in exactly one layer**: a new folder under `src` is
  added to `frontend.json` in the same change.
- The allowlist is empty and only shrinks (`--update` drops stale entries,
  never adds one).

## Rules

- **The session holds no credential in JavaScript.** The tokens are HttpOnly
  cookies; `useAuthStore` keeps only `user`, `memberships` and `expiresAt`.
  `services/api/client.ts` sends `X-Fabrique-CSRF` on unsafe methods and
  refreshes once per tab on a 401 ([`SESSIONS.md`](../archive/design/SESSIONS.md)).
- **Observed and claimed never mix.** What the platform observed and what an
  agent or producer reported are separate groups with their own heading:
  observed solid under a shield, claimed dashed under a speech mark. A claim is
  never styled as an observation, and a suggestion is never filled into a form.
- **Every verdict is the server's.** The UI shows the backend's decisions and
  refusals; it does not compute them.
- **Agent output is untrusted.** Markdown from agents (`WikiMarkdown`,
  `PackMarkdown`) renders without raw HTML or images and keeps only safe links;
  Mermaid source is shown as text, never run.
- **Status is an icon and a word, never colour alone.** Focus stays visible,
  the keyboard reaches everything the mouse does, and every animation stops
  under reduced motion.
- A secret or token is shown once, write-only, and never stored.
- Every source file stays at or under 600 lines (`scripts/check_file_sizes.py`).
  A view too large for one file keeps its entry file and puts its parts in a
  lower-camel-case folder beside it (`components/glassroom/`,
  `pages/companyNew/`, `pages/agentSettings/`); `hooks/useQueries.ts` and
  `services/api.ts` are barrels over one module per domain.

## Where views live

- **Shell:** `App.tsx` (the router's provider), `app/AppLayout.tsx` (the page
  around every route), `app/AppRoutes.tsx` (routes and legacy redirects),
  `components/shell/`: the app shell (issue #793, phase 3). `navItems.ts`
  holds every destination as data, in five groups (Work, Plan, Insight,
  Company, Settings) plus the personal pages, filtered by role and the
  backend's capabilities, and `activeItem` picks the one destination that
  carries `aria-current="page"` (longest path prefix). `Sidebar.tsx` (240px,
  56px collapsed to icons, a drawer below 768px; collapsed state and folded
  groups kept in `localStorage` under `fabrique-sidebar`, read and written in
  `try`/`catch`), `CompanySwitcher.tsx` at its top, `Topbar.tsx` (48px: where
  you are, search, language, the services' health as a dot, notifications,
  the support assistant, `UserMenu.tsx` with Log out), `CommandPalette.tsx`
  (⌘K / Ctrl+K: pages, sprints and tasks by name or `#number`; an ARIA
  combobox over a listbox), and `useMenuButton.ts` (the menu button pattern).
  A new page gets a line in `navItems.ts`, which puts it in the sidebar and
  the palette at once. Nothing floats over the page: the support assistant
  is a top-bar button whose panel drops under it.
- **Settings:** `pages/Settings.tsx` and `pages/settings/` (issue #793,
  phase 4), after Vercel's and GitHub's settings. `/settings/:section` is a
  sub-navigation beside one page per setting; each page has a `PageHeader`
  (title and one line on what it changes) and one form with one Save, or
  saves as a choice is made and says so. `components/shell/settingsSections.ts`
  lists the pages as data in five groups (Company, Agents and models,
  Delivery, Integrations, and the Danger zone last and alone, where deleting
  the company needs its name typed back); the sub-navigation, the sidebar's
  Settings group (one entry per group, current on any of its pages) and the
  command palette (every page) read it. Below 1024px the sub-navigation is a
  menu above the page. `LEGACY_SETTINGS_ROUTES` maps each former
  `/company/...` settings route to its page; `AppRoutes.tsx` redirects them
  with their query and fragment. A new setting is a page in
  `pages/settings/`, a line in `settingsSections.ts` and one in
  `AppRoutes.tsx`'s `SETTINGS_PAGES`.
- **Design system:** `components/ui/`: the base components `Button` and
  `ButtonLink` (primary, secondary, ghost, danger; sm 28px, md 32px, lg 40px;
  an icon, a busy state), `Badge` and `StatusLabel` (a stored status as an icon
  and a word from one map per vocabulary: task, priority, sprint, ticket),
  `Card` (dashed `claim` variant), `Table` (columns as data, numeric columns
  right-aligned, the empty state inside), `Field` with `Input`, `Select`,
  `Textarea` and `Checkbox` (label, hint and error wired by id), `Disclosure`
  (a form or a block of settings closed until wanted), `EmptyState` (its call
  to action inside), `PageHeader` (title, status line, actions), `DateInput`
  (a date written the reader's way, `dd/mm/aaaa` in Spanish, whatever the
  browser's language; the value stays ISO), `MachineName` (a check name, an
  audit action or an environment variable in words, the raw name beside it as
  code; labels under `machineNames` in en/es); and the
  earlier `Toolbar`, `SegmentedFilter`, `Panel`, `CountPill`, `StatusBadge`,
  `AccessNotice`, loading and error states, form foot and table classes. Its
  classes in `styles/index.css`; the tokens in `styles/tokens.css`, mapped in
  `tailwind.config.js` (below). Restyle a page with these; add a primitive
  only when a second page needs it.
- **The sprint board:** `components/KanbanBoard.tsx` and `components/board/`;
  saved views and filters in `SprintTaskViews`. A card's signals keep
  **Observed** and **Reported** apart; its status is its column, and its
  actions menu (`CardMenu`) moves it.
- **The sprint Overview:** `pages/Dashboard.tsx`. The health score is the
  backend's (`get_project_health`); its words come from the board's counts
  (`lib/sprintHealth.ts`), so a sprint with a blocked task is never called
  healthy, and the score's inputs are written beside it.
- **A task's conversation:** `components/Conversation.tsx` with `comments`:
  the board comments no message already says join the messages in time order
  (`lib/threadNotes.ts`); a person's comments stay in `TaskComments`, whose
  form stays closed until wanted.
- **A task's page:** `pages/TaskDetails.tsx`. A blocked task carries its one
  action in the header (`components/TaskUnblock.tsx`): Send back to work, with
  the reason the agent reads, or Accept for a high-risk delivery QA approved;
  under the header, why it waits, from the backend's reading of its record
  (`observed.hold`). The notes written are the Review inbox's
  (`lib/sendBack.ts`), so the backend reads both alike. A frozen task offers
  no action: the operator releases it.
- **A run's evidence:** `pages/EvidenceDetail.tsx` and `pages/evidenceDetail/`.
  The verdict first and large, with the checks it rests on counted; then the
  claim (dashed, `ClaimList`: text, paths as code, rows, never raw JSON; each
  field named under `machineNames.claimKey`) beside the observation (solid,
  `CheckList`: refuted first, each check named under `machineNames.check`
  with its raw name as code); the verification history read as a diff
  against the previous verification (`lib/verificationDiff.ts`); the human
  review with no preselected decision and the approver's name started from
  the session (still a typed claim); the cost and the audit signatures last.
- **The sprint planner:** `components/QuickLaunch.tsx` (the plan preview),
  with `PlannerFallback` (a plan made without the model) and `AlreadyDoneNote`
  (what the PO says is already done, labelled as its claim, beside the files
  the platform saw it read, a claimed path it did not read flagged "not read").
- **The live view:** `components/GlassRoom.tsx` and `components/glassroom/`,
  over SSE (`services/api/stream.ts`). From 1024px the Live tab fills `<main>`
  and stops there: the feed and the side columns scroll inside it, and
  following the newest message scrolls the feed only (`pinToBottom`). It uses
  the design system like every page (issue #793, phase 7): its top bar names
  the sprint by its name (the id only while the board loads), says whether the
  stream is connected in a word, and holds the filters as `Input` and
  `Select`; no second header repeats it. Every agent's avatar has the same
  neutral look (initials and name say who it is; no role borrows a status
  colour), the live figures are one list of labelled rows instead of a tile
  per figure, section headings are sentence case, and an absolute path in a
  message reads as its last two segments with the whole path on hover
  (`lib/shortPaths.ts`).
- **Agents, documentation, specifications, wiki, findings** (phase 7): an
  empty list carries its way to fill it inside the `EmptyState` (Compile from
  the records, New page, Write one yourself, the self-improvement settings);
  the Agents page lists one agent per role as one list and groups by role only
  once a role has two, says "task runs" (what its activity counts) and shows
  no cost the record does not keep; a specification or architecture that
  cannot be shown is still a page, with its trail, the reason and the way back.
- **The desktop app:** `frontend/electron/`, outside the layers. The packaged
  app serves `dist/` on `127.0.0.1` and forwards `/v1/*` to the backend, so the
  page and the API share an origin; the main window stays on that origin and
  other links open in the system browser.

## Design tokens

`styles/tokens.css` holds every colour, size, radius and shadow as a CSS
variable named the way Tailwind 4's `@theme` names it (issue #793), and
`tailwind.config.js` maps each utility to one. Dark is the default theme; the
light values are defined under `[data-theme='light']` and nothing switches to
them yet.

- **Colour roles** (after GitHub Primer): `canvas` (the page), `surface`,
  `surface-raised`, `surface-hover`; `border` (decorative) and `border-strong`
  (the edge of an input, select or secondary button); text `fg`, `fg-muted`,
  `fg-subtle`; `accent` (links, focus) and `accent-emphasis` (the primary
  fill); `success`, `warning`, `danger`, `info`, `neutral`, each with
  `-subtle` (a badge's background) and `-emphasis` (a solid fill). The older
  `surface-950` … `surface-600` read the same roles.
- **Type** (after IBM Carbon, with Linear's 13px step): `text-xs` 12/16,
  `text-sm` 13/20 (dense UI), `text-base` 14/20 (body), `text-md` 16/24,
  `text-lg` 20/28, `text-xl` 24/32. Nothing is smaller than 12px.
- **Spacing** is a multiple of `--spacing` (4px); radii `xs` 2, `sm` 4, `md` 6,
  `lg` 8, `xl` 12; shadows `sm`, `md`, `raised` (menus and dialogs only).
- **The lint holds it**: `eslint.config.mjs` refuses an arbitrary font size
  (`text-[11px]`), `text-gray-500`/`600`/`700` and any Tailwind palette
  colour (`text-red-300`, `bg-gray-800`, `border-brand-500/40`) in any string,
  and `src/uiRules.test.ts` refuses the first two in the stylesheets. The
  evidence and task pages left on the palette are listed in
  `PALETTE_PENDING`, which only shrinks. The `.btn` classes render the
  `Button` sizes (32px, `.btn-sm` 28px) for an element that cannot be one;
  labels are sentence case, never `uppercase`.

Contrast, dark theme (WCAG 2.2 AA: 4.5:1 for text, 3:1 for a control's edge
and the focus ring):

| Pair | Ratio |
|---|---|
| `fg` on `canvas` / `surface` / `surface-raised` | 15.84 / 14.75 / 13.60 |
| `fg-muted` on `canvas` / `surface` / `surface-raised` / `surface-hover` | 8.61 / 8.02 / 7.39 / 6.61 |
| `fg-subtle` on `canvas` / `surface` / `surface-raised` / `surface-hover` | 6.28 / 5.85 / 5.39 / 4.83 |
| `accent` (links) on `canvas` / `surface` | 7.16 / 6.67 |
| white on `accent-emphasis` / `danger-emphasis` | 6.29 / 5.02 |
| `border-strong` on `canvas` / `surface` / `surface-raised` | 4.08 / 3.80 / 3.50 |
| `focus-ring` on `canvas` / `surface` | 6.09 / 5.68 |
| status text on its `-subtle` background: success, warning, danger, info, neutral | 6.14, 6.22, 5.13, 5.08, 6.12 |

Light theme: `fg-subtle` 5.25 on white and 4.77 on `surface-hover`,
`border-strong` 3.45, status text on its subtle background 4.52 to 5.44.

## Statuses on the Live page and the board

Every status comes from a backend record; the event stream only animates it
(issue #766). `GET /v1/sprints/{id}/live_state` ([loop](loop.md#what-the-live-page-reads))
and the board's `observed.hold` ([tasks](tasks.md#what-holds-a-task-back)) are
the sources; the logic is in `components/glassroom/liveStatus.ts` and
`components/board/HoldBadge.tsx`.

**Live page** (`components/GlassRoom.tsx`, `components/glassroom/`):

| Status | Source | Definition |
|---|---|---|
| working (sidebar spinner, typing row, roster, "N working") | `live_state.working` | A run in flight for that agent now: an assignee's run of a claimed task or QA's review. Empty unless the sprint is `active` or `needs_split`. |
| a message group's badge | the group's messages | Its latest message that says a state: approved, rework requested, blocked, delivered, error, update; a start reads "working" only while the agent is in `working`, else "started". |
| Agents | the feed's authors | Each company role once (aliases folded: `Dev` is Developer, `Security` is SecOps); the system, the Verifier, the quality gate and a person are not agents. An unknown name shows as itself. |
| feed order | each event's `timestamp` | Events are placed by their own time; after `closed_at` a separator says "After the sprint closed". |
| sprint status | board `status`, `integration_state`, `pause_kind` | `SprintStatusBadge` (a completed sprint still integrating shows integrating); a paused one says why. |
| Agents with a run in flight | `tiles.active_agents` | Distinct roles in `working`. |
| Failed agent calls | `tiles.agent_failures` | The sprint's `review_failed` and `retried` task events. |
| Blocked tasks | `tiles.blocked_tasks` | Tasks whose status is `blocked`. |
| Tasks with an unanswered rework request | `tiles.open_reworks` | Tasks not done or discarded with a rework request no delivery answered. |
| Last event an agent recorded | `tiles.last_agent_event_at` | The newest task event whose actor is a role (not the system, a gate or a person). It is not a heartbeat. |
| Workspace daemon heartbeat | `tiles.daemon` | The daemon's liveness as the backend observed its heartbeats: online, late, offline or none seen, and how long ago. |
| Memory retrievals seen on this stream | the stream | `*.memory_retrieved` events received since the page opened, each once; no record keeps them. |
| Previous sprint (name) | `tiles.previous_sprint` | The company's latest completed sprint before this one: done of total. |

**Board** (`components/KanbanBoard.tsx`, `components/board/`, `SprintControls`):

| Status | Source | Definition |
|---|---|---|
| column, card actions menu | `status` | The task's status is its column; the card's actions menu (`board/CardMenu.tsx`) moves it to another column, never offering its own. |
| hold chip | `observed.hold.kind` | `person` waits for a person; `dependency` waits for the tasks listed (`#30`); `retry_pending` and `review_pending` the worker runs on its own; `frozen`; `risk_hold` waits for a person to accept the risk; `run_window` ready, held until the window opens. |
| Needs a person | `observed.waits_for_person` | Only a person releases the hold (person, risk hold, frozen); a dependency wait is not one. |
| left edge | `status` and the hold | Danger for blocked, warning for blocked by a dependency, info for a pending retry or review. |
| paused banner | `pause_kind`, `pause_reason` | The kind's title and what to do, then the reason as recorded. |
| `x / y done`, blocked, rework requests (Sprints list) | `GET /v1/sprints` | Done and total tasks, tasks blocked now, and every rework request made over the sprint. |

`reassigned_from` is not a record field: the planner writes the reassignment
into the task's description, which the task page shows.

## Routes and the page that serves each

The routes are in `app/AppRoutes.tsx`; every page is in `pages/` unless a
component is named.

| Route | Page |
|---|---|
| `/login`, `/register`, `/login/sso` | `Login`, `Register`, `SsoComplete` (frame: `pages/auth/AuthCard`) |
| `/` | redirects to `/evidence` |
| `/evidence[/:runId]` | `Evidence`, `EvidenceDetail` (a run, its verdict and checks) |
| `/sprints`, `/sprints/:id/:tab?` | `Sprints`, `SprintWorkspace` (its tabs; the Overview through `Dashboard`) |
| `/sprints/:sprintId/tasks/:taskId`, `/task/:taskId` | `TaskDetails` (run secrets, event log, edit task) |
| `/dashboard`, `/analytics`, `/workspace/…`, `/sprint-ops/:id` | redirect to the active sprint's tab |
| `/companies/new`, `/companies/select` | `CompanyNew` (the wizard, or start from an exported file), `CompanySelect` |
| `/invitations`, `/account`, `/notifications` | `Invitations`, `Account`, `MyNotifications` |
| `/company/members`, `/company/teams`, `/company/duties` | `CompanyMembers`, `CompanyTeams`, `CompanyDuties` |
| `/company/sso` | `CompanySso` |
| `/company/usage`, `/company/quotas` | `Usage`, `components/QuotaPanel` |
| `/settings` | redirects to `/settings/general` |
| `/settings/general`, `/settings/danger` | `settings/CompanySettingsPages` (the company's name; deleting it) |
| `/settings/project` | `ProjectSettings` (team selection, the stack profile, the Owner's company export) |
| `/settings/providers`, `/settings/models`, `/settings/routing`, `/settings/producers`, `/settings/autonomy` | `settings/ModelSettingsPages` (provider connections, models per role, the routing policy with the calibration report, console producers, the Manager policy) |
| `/settings/model-catalog`, `/settings/self-improvement` | `ModelCatalog`, `SelfImprovement` |
| `/settings/git`, `/settings/forge`, `/settings/run-window`, `/settings/limits`, `/settings/capabilities` | `settings/DeliverySettingsPages` |
| `/settings/sandbox`, `/settings/research` | `ExecutionSettings` (`SandboxSettings`, `ResearchSettings`) |
| `/settings/security-tests` | `SecurityTests` |
| `/settings/notifications`, `/settings/chat`, `/settings/github`, `/settings/mcp`, `/settings/api-tokens` | `Notifications` (the webhook), `ChatApprovals`, `GitHubIntegration`, `McpServers`, `ApiTokens` |
| `/company/models`, `/company/model-catalog`, `/company/project`, `/company/execution`, `/company/mcp`, `/company/self-improvement`, `/company/security-tests`, `/company/notifications`, `/company/chat`, `/company/github`, `/company/api-tokens` | redirect to their Settings page (`LEGACY_SETTINGS_ROUTES`), query and fragment kept |
| `/company/routines` | `Routines` (with `pages/routines/`): the company's scheduled tasks, run now with values, revisions and restore |
| `/company/owner-actions` | `OwnerActions` (with `pages/ownerActions/`): the Owner's catalogue of actions, the confirmation dialog with cost and effect (`ConfirmDialog`, which sends back the preview's digest), a run's live status, cancel, and the ids it recorded with a copy button (`RunPanel`). `land_branch`, `push_main` and `close_issue` use `RepoActionCard` (a branch or an issue picked from the backend's options, never typed) and `RepoConfirmDialog` (the commits, diffstat and protected paths, the password of a protected land, the PUBLIC warning of a push, the editable comment that is previewed again before Confirm, and the blockers that keep Confirm disabled); [design](../design/owner-actions.md) |
| `/company/audit-trail`, `/company/audit-anchors` | `AuditTrail`, `AuditAnchors` |
| `/company/procedures`, `/company/wiki`, `/company/documentation` | `Procedures`, `Wiki`, `Documentation` |
| `/company/specifications[/:id]` | `Specifications`, `SpecificationDetail` |
| `/company/specifications/:specId/architecture[s/:id]` | `ArchitectureDetail` |
| `/company/findings[/:id]` | `CompanyFindings`, `CompanyFindingDetail` |
| `/bench` | `Bench` ([models](models.md#the-benchs-scorecards-the-bench-page)) |
| `/agents`, `/governance` | `AgentSettings` (an open card shows the agent's change history, `agentSettings/ConfigHistory`, with rollback for a Manager), `components/GovernancePanel` (the Review page: inbox, intake queue, client requests, a link to the Manager policy in Settings) |
| `/support` | `HelpDesk` |
| `/lineage`, `/memory`, `/generate` | `Lineage`, `MemorySearch`, `Generate` |
| anything else | `NotFound` |

## See also

- The frontend's checks and the test commands: [testing](../TESTING.md).
- Views described with their service: the models settings in [models](models.md),
  the Review page and the Manager policy in [management](management.md), the
  sprint controls and reviews in [loop](loop.md), the integration in
  [release](release.md#a-persons-review-of-the-integration), Chat approvals in
  [integrations](integrations.md#approvals-in-slack-and-teams), teams, duties
  and roles in [platform](platform.md#auth-and-multi-tenancy), the Usage page in
  [models](models.md#who-used-what-the-usage-report).
- Running the dev server and the build: [`CLAUDE.md`](../../CLAUDE.md), Running the System.
