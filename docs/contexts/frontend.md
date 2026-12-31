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
  on every input, a key handler on a clickable element. It also reads the `.ts`
  modules of `services/`, `store/`, `hooks/` and `lib/` for whole sentences,
  which belong in the translations too. Its allowlist,
  `src/test/uiRulesBaseline.json`, only shrinks.
- `src/i18n/locales.test.ts` and `src/i18n/coverage.test.ts`: both files have
  the same keys, and every `t('…')` key exists in both.
  `locales.test.ts` also holds the Spanish to one voice: "tú", never "vos" or
  "usted", and one word per idea (empresa, ejecución, retrabajo, computadora, costo).
  "La fábrica" is only the platform itself, never a person's company.

On a first visit the interface takes the first of the browser's languages it
has, else English (`browserLanguage`); a stored choice comes before it.

The worker's live-view messages carry a `message_key` the Glassroom translates
(`lib/agentEvents.ts`); stored records keep the English text.

What the platform stores for a person to read (a hold's reason, the gates' and
the system's notes, a gate's message, a handoff, the retrospective, a sprint's
pause reason in `pause_message`) carries a code too, `message_key` with
`message_params` (`services/contracts/text_codes.py`), worded under
`serverText`. `components/ServerText.tsx` (`lib/serverText.ts` where only a
string fits) shows it: the words in the interface language, then
`message_quote`, what the sentence quotes, as written and set apart (worded
too when it is a sentence of the platform, `message_quote_code`). The evidence
page shows a check's observation the same way, and the specification and
architecture pages their check's findings (`components/Findings.tsx`). A text
with no code (an agent's, a person's, an older record's) or with one this build
does not know shows as stored: never translate or paraphrase it. A code with no
words in either file fails `backend/tests/test_agent_language.py` and
`src/i18n/serverText.test.ts`. Plurals are i18next's (`_one`, `_other`, by
Unicode CLDR), on `count`.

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
  The session ends only when the server says so: the refresh answers 401, or
  403 for a CSRF value that a fresh one does not solve. Any other failure of
  the refresh is a temporary error with the session kept.
- **Only a safe request is sent again.** After a time-out, a network error or a
  5xx, `fetchApi` resends reads (`GET`) and never a write, which the server may
  have done. A write opts in with `once: false`, and only where its endpoint
  gives the same result twice; today `markNotificationRead` and
  `previewRunWindow`. A read that should have one try passes `once: true`.
- **A creation carries a key, so the person can send it again.** `useInitCompany`,
  `useCompanyImport` and `useStartSprint` send an `Idempotency-Key`
  (`services/api/idempotency.ts`), and the server answers a repeat with the
  first result ([platform](platform.md#a-repeated-creation-idempotency-key)).
  The key is one per intention: the same while the same content is sent, a new
  one when the content changes or once it was created. It lives with the form,
  so leaving the page forgets it. The client still sends it once by itself;
  only for a write with a key does the text say to send it again unchanged.
- **A long request waits longer than the server may take.** The limits are in
  `services/api/timeLimits.ts`; the backend computes them from its settings
  (`routers/request_limits.py`) and publishes them as `request_limits` in
  `GET /v1/capabilities`. A write that got no answer (`isUnanswered`) says that
  it may have been done, never that it failed.
- **An error says the server's reason.** Show a failure with `errorDetail`: the
  words of its `code` (`apiErrors.refusal`, from the server's
  `services/contracts/refusals.py`), a 422's fields as one line with their
  labels (`apiErrors.field`, `apiErrors.invalid`), else the answer's `detail` as
  sent, else a translated sentence for the status
  (`services/api/errorText.ts`). Never `error.message` alone, and
  never a claim the client cannot know.
- **A 429 is waited out.** When the caller's request budget is spent
  (`scope: "api"`), `services/api/rateLimit.ts` answers every request in the
  page until `Retry-After` has passed, except signing in and out, and one toast
  says how long. A polled query sets `refetchInterval` with `pollEvery`, which
  stops after any other 4xx.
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
  under reduced motion (one global rule in `styles/index.css`; see
  [Accessibility](#accessibility)).
- **A form two people may have open says what it was made from.** `useSharedEdit`
  and `useMergedBody` (`hooks/useSharedEdit.ts`) hold it, `lib/sharedEdit.ts`
  merges by part, and `EditConflictNotice` shows the other person's text of the
  parts both changed (issue #1038). Specifications,
  architectures, wiki pages, a person's sections and the document template use
  it. A failed or newer read never replaces an open form.
- **An approval sends what the person read.** `useApprovalOfRead` and
  `ChangedSinceRead` say what changed when the draft is another one by then
  (issue #1041).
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
  holds every destination as data: the daily ones (Home, Review, Sprints,
  Evidence) and Settings as flat groups, always open and without a heading;
  Knowledge, Agents and process, Insight and Administration as foldable
  groups, the last two folded at first; plus the personal pages. They are
  filtered by role and the backend's capabilities, and `activeItem` picks the one destination that
  carries `aria-current="page"` (longest path prefix). `Sidebar.tsx` (240px,
  56px collapsed to icons, a drawer below 768px; collapsed state and folded
  groups kept in `localStorage` under `fabrique-sidebar`, read and written in
  `try`/`catch`), `CompanySwitcher.tsx` at its top, `Topbar.tsx` (48px: where
  you are, search, language, the services' health as a dot, notifications,
  the support assistant, `UserMenu.tsx` with Appearance and Log out), `CommandPalette.tsx`
  (⌘K / Ctrl+K: pages, sprints and tasks by name or `#number`; an ARIA
  combobox over a listbox), and `useMenuButton.ts` (the menu button pattern).
  A new page gets a line in `navItems.ts`, which puts it in the sidebar and
  the palette at once. Nothing floats over the page: the support assistant
  is a top-bar button whose panel drops under it. A page inside another
  passes `breadcrumbs` to `PageHeader`; `components/Breadcrumbs.tsx` draws
  the trail in the top bar in place of the section's name, so where you are
  is said once (on a phone, only the way back). A link into a section of
  another page (`/sprints#plan-sprint`) scrolls to it and focuses its heading
  (`RouteAnnouncer.tsx`).
- **Home (`/`):** `pages/Home.tsx`: what needs the person (the Review
  inbox: blocked tasks by name, then the rest counted), the open sprints and
  the last finished ones. It only reads what the backend serves; an inbox
  that did not load is an error, never "nothing waits". A company with no
  sprint sees the steps to its first one (`pages/home/FirstSteps.tsx`), where
  only a step the backend observed is ticked.
- **Settings:** `pages/Settings.tsx` and `pages/settings/` (issue #793,
  phase 4), after Vercel's and GitHub's settings. `/settings/:section` is a
  sub-navigation beside one page per setting; each page has a `PageHeader`
  (title and one line on what it changes) and one form with one Save, or
  saves as a choice is made and says so. `components/shell/settingsSections.ts`
  lists the pages as data in six groups (Company, Agents and models,
  Delivery, Integrations, Personal: what each member sets for themselves,
  whatever their role and with or without a company, today Appearance; and
  the Danger zone last and alone, where deleting the company needs its name
  typed back); the sub-navigation and the command
  palette (every page) read it; the sidebar has one Settings entry, current
  on all of them. Below 1024px the sub-navigation is a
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
  to action inside), `EmptyPanel` (a panel with nothing in it, as one line), `PageHeader` (title, status line, actions), `DateInput`
  (a date written the reader's way, `dd/mm/aaaa` in Spanish, whatever the
  browser's language; the value stays ISO), `MachineName` (a check name, an
  audit action or an environment variable in words, the raw name beside it as
  code; labels under `machineNames` in en/es); and the
  earlier `Toolbar`, `SegmentedFilter`, `Panel`, `CountPill`, `StatusBadge`,
  `AccessNotice`, loading and error states, form foot and table classes, and
  `useModalDialog` (a modal dialog's keyboard: focus in, Tab kept inside,
  Escape, focus back to the opener). Its
  classes in `styles/index.css`; the tokens in `styles/tokens.css`, mapped in
  `styles/theme.css` (below). Restyle a page with these; add a primitive
  only when a second page needs it.
- **The sprint board:** `components/KanbanBoard.tsx` and `components/board/`;
  saved views and filters in `SprintTaskViews`, which extends the board's one
  toolbar (`BoardToolbar`, `BoardExtension`): the search, a Filters panel whose
  button counts what applies, and a View panel (`ToolbarPanel`). The toolbar
  stays mounted while a list or a server-filtered result replaces the columns,
  and the search narrows that result too. A column with no card to show is a
  narrow strip: still a drop target, and one stop of a keyboard drag
  (`board/keyboardDrag.ts`). A card starts with its title; its signals keep
  **Observed** and **Reported** apart; its status is its column, and its
  actions menu (`CardMenu`) moves it.
- **A role's name** is `teamRoles` in en/es, read with `useRoleLabel`
  (`lib/sprintTeam.ts`): a new view uses it instead of labels of its own.
- **The Sprints list:** `pages/Sprints.tsx`. One compact row per sprint: name,
  status, goal, done of total, tasks blocked, the cost only when the backend
  priced it, and the start date written the reader's way (`lib/calendarDate.ts`).
  Running sprints come first, then those that wait for something
  (`lib/sprintOrder.ts`). Edit, Delete (with its confirmation) and Unarchive
  are in the row's menu (`components/SprintAdminActions.tsx`). The section
  `#plan-sprint` and its heading are always rendered: Home links to it.
- **The sprint Overview:** `pages/Dashboard.tsx`, in `pages/SprintWorkspace.tsx`,
  whose header says the sprint's name, status, size, start and goal. First what
  needs a person (`components/SprintNeedsPerson.tsx`: the tasks the backend
  marks `waits_for_person`, a failed integration), then the progress with each
  count once (`components/SprintHealthChart.tsx`), claimed against verified, and
  the integration; beside them the team, without the system, the Verifier or the
  gate, and the company's autonomy level. The cost, tokens, prompt weight and
  rework requests open on demand (`components/SprintCostPanel.tsx`), like the
  events, the workflow and the relations. The planner is not here: a sprint is
  planned on the Sprints page. The health score is the backend's
  (`get_project_health`); its words come from the board's counts
  (`lib/sprintHealth.ts`), so a sprint with a blocked task is never called
  healthy, and how the score is made is one click away.
- **A task's conversation:** `components/Conversation.tsx` with `comments`:
  the board comments no message already says join the messages in time order
  (`lib/threadNotes.ts`); a person's comments stay in `TaskComments`, whose
  form stays closed until wanted.
- **A task's page:** `pages/TaskDetails.tsx`. A blocked task carries its one
  action in the header (`components/TaskUnblock.tsx`): Send back to work, with
  the reason the agent reads, or Accept for a high-risk delivery QA approved;
  under the header, what the person can do and why it waits, from the
  backend's reading of its record (`observed.hold`: the kind is translated,
  the recorded reason keeps the language it was written in). Then the request,
  the result (Evidence) and the rest; an empty panel is one line
  (`EmptyPanel`), which opens the form that would fill it (issue #987). The notes written are the Review inbox's
  (`lib/sendBack.ts`), so the backend reads both alike. A frozen task offers
  no action: the operator releases it. Under the evidence, the Workflow panel
  (`components/TaskWorkflow.tsx`, `services/workflows.ts`; issue #829,
  [`WORKFLOWS.md`](../WORKFLOWS.md) slice 1) shows, when opened, the
  workflow that applies (the built-in while nothing is configured), each
  step's state with its runs, Verification and events, the budgets and the
  terminal guard's reasons, every one the backend's; what a step produces
  keeps claims dashed apart from observations.
- **A run's evidence:** `pages/EvidenceDetail.tsx` and `pages/evidenceDetail/`.
  Named by its task's title (`taskOfRun`), or by its reference when no task is
  recorded. The verdict first and large, with why: the checks that refuted it,
  what a verified one rests on, and what it did not check, the server's
  `not_checked` codes worded under `evidence.gap` (issue #997; a code with no
  words is shown as its code). A pass with something to read is named only when
  that list does not already name it. Then the observation (solid, `CheckList`) beside the claim (dashed,
  `ClaimList`: text, paths as code, rows, never raw JSON; each field named
  under `machineNames.claimKey`). `CheckList` opens whatever is not a pass,
  refuted first, then the passes that carry a finding, a hold or a part not
  checked or measured (`lib/checkGroups.ts` reads the check's recorded fields,
  never its sentence, and changes no outcome), and folds the plain passes
  behind their count, with the checks that had nothing to check
  (`nothing_to_check`) folded and counted apart; an older record without the
  field stays with the passes and the list says that it does not tell; each check is named under `machineNames.check` with its
  raw name as code. A check that starts recording something a person should
  read adds its field there (issue #987). The human review has no preselected
  decision and the approver's name started from the session (still a typed
  claim); it is closed until wanted on the company's own runs, which the
  review loop decides. The verification history reads as a diff against the
  previous verification (`lib/verificationDiff.ts`) and is left out when the
  company's own run has only one, which the verdict already says. The cost and
  the audit signatures come last, the rows closed unless one is invalid.
- **The evidence list:** `pages/Evidence.tsx`. A run by its task's title, the
  reference as small code, the version from the second on, the producer only
  when it is not the in-house worker. A title inside a producer's claims is
  never used as the run's name.
- **The sprint planner:** `components/QuickLaunch.tsx` (the plan preview),
  with `PlannerFallback` (a plan made without the model) and `AlreadyDoneNote`
  (what the PO says is already done, labelled as its claim, beside the files
  the platform saw it read, a claimed path it did not read flagged "not read").
- **A start that is refused:** `components/StartRefusal.tsx` reads the 409 of
  `services/loop/preconditions.py` and links each missing thing to the page
  that settles it (`/settings/folder`, `/settings/sandbox`); the planner, the
  sprint's banner and its controls use it (issue #966).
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
  The stream's events reach `store/agentStore.ts` in batches (issue #928,
  `store/streamBatch.ts`): they are queued and published together once per
  animation frame, or after 50 ms when no frame comes (a hidden tab), merged
  into the time-ordered feed in one pass, de-duplicated by event id as
  before. The history replayed after each (re)connection is one store change
  instead of two per event (2,000 replayed events: 4,000 notifications
  before, 1 after). A dropped connection or leaving the view publishes what
  is queued at once; a new connection drops what the previous one queued
  with the feed it clears. After DeepSeek Harness's "streaming publication
  is batched" (MIT).
- **Agents, documentation, specifications, wiki, findings** (phase 7): an
  empty list carries its way to fill it inside the `EmptyState` (Compile from
  the records, New page, Write one yourself, the self-improvement settings);
  the Agents page lists one agent per role as one list and groups by role only
  once a role has two, says how many tasks each agent worked on (from the
  worker's turns in the audit log) and shows no cost the record does not keep,
  with how a change takes effect in a `Disclosure` under the list; a specification or architecture that
  cannot be shown is still a page, with its trail, the reason and the way back.
- **The desktop app:** `frontend/electron/`, outside the layers. The packaged
  app serves `dist/` on `127.0.0.1` and forwards `/v1/*` to the backend, so the
  page and the API share an origin; the main window stays on that origin and
  other links open in the system browser.

## Design tokens

`styles/tokens.css` holds every colour, size, radius and shadow as a CSS
variable named the way Tailwind 4's `@theme` names it (issue #793), and
`styles/theme.css` maps each utility to one. It holds two themes, dark
(`:root, [data-theme='dark']`) and light (`[data-theme='light']`); see
[Themes](#themes) for how one is chosen.

**Tailwind CSS 4** (issue #843) is configured in CSS, with no JavaScript
config: `styles/index.css` imports `tailwindcss` (its files to scan named
with `@source`, as Tailwind 3's `content` named them), `tokens.css`,
`theme.css` and `compat.css`, and Vite builds it through `@tailwindcss/vite`.

- `theme.css` is an `@theme inline reference` block: every utility reads a
  token (`bg-surface-950` paints `var(--color-canvas)`) and Tailwind emits no
  variable of its own, so a theme stays a set of variables. Tailwind's own
  type scale is replaced (`--text-*: initial`), the breakpoints are Tailwind
  3's in pixels (`useIsPhone`'s 768px is `md`), a bare `rounded` is
  `rounded-sm`, and the typography plugin (`@plugin`) takes the token colours.
- `compat.css` keeps what Tailwind 4 draws differently from Tailwind 3 as
  Tailwind 3 drew it: `space-y-*` and `divide-*` on every child but the first
  (Tailwind 4 moved them to every child but the last, so a child's own margin
  changed the gap), the default border colour, the placeholder (fg-subtle),
  the pointer on buttons, and the preflight's padding, field background and
  date-field resets.
- The component classes stay plain CSS in `@layer components`, under every
  utility; Tailwind 4's `@apply` takes utilities only, so `.btn-primary`
  shares `.btn`'s rule through its selector instead of applying it.
- Renamed in Tailwind 4 and renamed in the markup: `outline-none` is
  `outline-hidden`, `backdrop-blur-sm`/`backdrop-blur` are
  `backdrop-blur-xs`/`backdrop-blur-sm`, `bg-gradient-to-*` is
  `bg-linear-to-*`, and an arbitrary grid template takes `_`, not `,`
  (`grid-cols-[auto_1fr]`). Our own `shadow-sm` and `rounded-sm` keep their
  names: they are tokens, not Tailwind's scale.
- Two utilities for one property on one element (`items-start` and a
  caller's `items-center`) resolve by the stylesheet's order, which
  Tailwind 4 changed: a component gives way to the caller's class instead of
  carrying both (`Checkbox`'s `alignment()`, like `width()`).

- **Colour roles** (after GitHub Primer): `canvas` (the page), `surface`,
  `surface-raised`, `surface-hover`; `border` (decorative) and `border-strong`
  (the edge of an input, select or secondary button); text `fg`, `fg-muted`,
  `fg-subtle`; `accent` (links, focus) and `accent-emphasis` (the primary
  fill); `success`, `warning`, `danger`, `info`, `neutral`, each with
  `-subtle` (a badge's background) and `-emphasis` (a solid fill); `chart-1`
  and `chart-2`, a chart's two series. The older `surface-950` …
  `surface-600` read the same roles.
- **Type** (after IBM Carbon, with Linear's 13px step): `text-xs` 12/16,
  `text-sm` 13/20 (dense UI), `text-base` 14/20 (body), `text-md` 16/24,
  `text-lg` 20/28, `text-xl` 24/32. Nothing is smaller than 12px.
- **Spacing** is a multiple of `--spacing` (4px); radii `xs` 2, `sm` 4, `md` 6,
  `lg` 8, `xl` 12; shadows `sm`, `md`, `raised` (menus and dialogs only).
- **The lint holds it**: `eslint.config.mjs` refuses an arbitrary font size
  (`text-[11px]`), `text-gray-500`/`600`/`700`, any Tailwind palette colour
  (`text-red-300`, `bg-gray-800`, `border-brand-500/40`, `text-white`) and an
  arbitrary one (`bg-[#818cf8]`) in any string, and a hex colour in an SVG
  `fill` or `stroke` (a chart takes `fill-chart-1`, `stroke-border`,
  `fill-fg-muted`); `src/uiRules.test.ts` refuses the first two in the
  stylesheets. No file is exempt. The `.btn` classes render the
  `Button` sizes (32px, `.btn-sm` 28px) for an element that cannot be one;
  labels are sentence case, never `uppercase`.

Contrast (WCAG 2.2 AA: 4.5:1 for text, 1.4.3; 3:1 for a control's edge, the
focus ring and a chart's marks, 1.4.11). `src/styles/tokens.contrast.test.ts`
reads both themes from `tokens.css` and checks every pair the interface draws
(`src/test/contrast.ts`, 86 per theme), compositing a translucent background
over its layer first; `CONTRAST_REPORT=/tmp/contrast.md npx vitest run
src/styles/tokens.contrast.test.ts` writes them all to that file. A token changes only
with its test passing.

| Pair | Dark | Light |
|---|---|---|
| `fg` on `canvas` / `surface` / `surface-raised` / `surface-hover` | 15.84 / 14.75 / 13.60 / 12.18 | 14.84 / 15.80 / 15.80 / 13.31 |
| `fg-muted` on the same | 8.61 / 8.02 / 7.39 / 6.61 | 6.59 / 7.01 / 7.01 / 5.90 |
| `fg-subtle` on the same | 6.28 / 5.85 / 5.39 / 4.83 | 5.31 / 5.65 / 5.65 / 4.76 |
| `accent` (links) on `canvas` / `surface` / `surface-hover` | 7.16 / 6.67 / 5.50 | 7.42 / 7.90 / 6.66 |
| white on `accent-emphasis` / `danger-emphasis` / `success-emphasis` / `warning-emphasis` / `info-emphasis` / `neutral-emphasis` | 6.29 / 5.02 / 4.63 / 4.65 / 5.03 / 6.68 | 6.29 / 5.36 / 5.08 / 4.87 / 5.19 / 6.11 |
| status text on its `-subtle` background over `surface`: success, warning, danger, info, neutral | 6.17, 6.25, 5.17, 5.10, 6.15 | 5.38, 5.40, 5.19, 5.58, 6.18 |
| the same over `surface-raised` (the lowest) | 5.60, 5.68, 4.72, 4.64, 5.58 | 5.38, 5.40, 5.19, 5.58, 6.18 |
| status text on any layer, the lowest (on `surface-hover`) | 5.23 (danger) | 4.90 (warning) |
| `border-strong` on `canvas` / `canvas-subtle` / `surface` / `surface-raised` | 4.08 / 3.96 / 3.80 / 3.50 | 3.97 / 3.79 / 4.22 / 4.22 |
| `focus-ring` on the same | 6.09 / 5.92 / 5.68 / 5.23 | 5.91 / 5.65 / 6.29 / 6.29 |
| `chart-1`, `chart-2` on `canvas` / `surface` | 5.34, 5.00 / 4.97, 4.66 | 4.62, 4.37 / 4.92, 4.65 |

## Accessibility

The target is WCAG 2.2 AA (issue #844). What holds it, besides the lint, the
UI rules and the contrast test above:

- **The axe test.** `src/a11y.test.tsx` runs axe-core 4.14 (a pinned
  devDependency, through `src/test/axe.ts`) over the signed-in shell, the
  sign-in page, the Sprints page with no sprint yet, a Settings page, the open menus and command palette, a
  confirmation dialog and the toasts, with every WCAG 2.0–2.2 A and AA rule and
  axe's best practices; any violation fails it. jsdom has no layout, so colour
  contrast and target size run only in a browser audit (Playwright and
  Chromium against `vite` with the API answered by fixtures, both themes).
- **Names say what is shown** (SC 2.5.3): a control whose name differs from
  its text starts with that text, `EN, switch to Spanish`, `AE, Ada Example:
  your account`; the company switcher is named by the company and the role it
  shows.
- **Landmarks and headings** (SC 1.3.1): one `main`, the sidebar an `aside`
  holding the main `nav`; the sidebar's and the Settings sub-navigation's
  groups are `role="group"`, not regions, so no landmark name repeats. A
  `Panel` with a title is a region. Headings do not skip a level: the sprint
  Overview's panels are `h3` under a visually hidden `h2`, and a part used on
  more than one page takes its level from the page (`Panel`'s and
  `QuickLaunch`'s `headingLevel`: the plan form is an `h2` on Sprints, an `h3`
  on the Overview; issue #867).
- **Language and title** (SC 3.1.1, 2.4.2): `i18n/documentLanguage.ts` keeps
  `<html lang>` on the interface's language, and `shell/useDocumentTitle.ts`
  titles the tab with the current destination ("Appearance · La Fabrique").
  Text a library reads aloud is translated too: the board's drag-and-drop
  instructions and announcements (`board/dndAccessibility.ts`).
- **Dialogs** (SC 2.1.1, 2.4.3): a modal dialog uses `useModalDialog`; the
  command palette keeps the same contract with its own combobox keys.
- **Announcements** (SC 4.1.3): status text is `role="status"` (or `alert`
  for an error that stops the task); the toasts sit in a polite live region
  that is always in the page; the support assistant's conversation is a
  `log`; the Live view's connection word is a status.
- **Route changes** (SC 2.4.3, 4.1.3; issue #858): `shell/RouteAnnouncer.tsx`,
  mounted once by `AppLayout` beside the frame, does what a page load would.
  When the path changes it moves focus to the new page's `<h1>` in `<main>`
  (`tabindex="-1"` only while it holds focus), or to `<main>` when no heading
  comes within a second, and says "Navigated to …" in a polite live region
  that is always in the page. Not on the first load or its redirects (before
  the person pressed or clicked anything), not when only the query or the
  hash changes (a filter, a hash link, the skip link), and not away from a
  tab (the sprint's tabs keep focus, as the Tabs pattern does) or a field the
  new page focused. The heading it focuses shows the focus ring when the
  route change came from the keyboard (or from no input, such as the
  browser's back button) and not when it came from a press, the
  `:focus-visible` rule for a focus moved by script; browsers apply that rule
  differently (Firefox showed no ring at all), so the announcer marks the
  heading with `data-route-focus` (`visible` or `hidden`) while it holds focus,
  and `styles/index.css` draws the ring from the focus tokens (issue #867).
- **Timing** (SC 2.2.1): a toast waits while pointed at or focused, and an
  error toast stays until dismissed.
- **Focus** (SC 2.4.7, 2.4.11): every control shows the focus ring (a field
  its focus border and ring); `<main>` and the board's columns keep a scroll
  padding so a focused element never sits under a sticky toolbar or column
  header.
- **Motion** (SC 2.3.3, 2.2.2): under `prefers-reduced-motion: reduce` one rule
  in `styles/index.css` ends every animation and transition and makes
  scrolling jump; JavaScript scrolls ask `lib/motion.ts`.

## Page widths

A page's root names one of three widths, defined once in
`src/styles/index.css` (issue #780): `page-container-reading` for forms and
documents (at most 56rem), `page-container` for lists, tables and dashboards
(at most 112rem) and `page-container-full` for the sprint board and the Live
view (no cap). All three share the gutter. A page never adds a `max-w-*` to
its container or to a wrapper around its content; `pages/pageWidths.test.ts`
reads every page's source to hold that. The sprint page picks the width per
tab (`SPRINT_TAB_WIDTH` in `pages/SprintWorkspace.tsx`). From Tailwind's `xl`
the task page puts relations, cost, run secrets and the event log in an
`<aside>` beside the main column; the app shell's `<main>` stays the only main
landmark.

## Themes

Two themes, dark and light, and each person's choice between System, Light
and Dark (issue #793, phase 8).

- **The standard and the sources.** Contrast is WCAG 2.2 AA (above). The
  roles are GitHub Primer's functional tokens and the light values start from
  Primer's light theme, darkened where Primer sat at the 4.5:1 floor (its
  status text on a subtle background measured 4.52 to 4.57). The two themes
  are paired role by role, the way Radix Colors pairs a light and a dark
  scale step by step: a role keeps its job and only its value changes. So the
  light canvas is a pale grey (`#f6f8fa`) under white panels, and an inset, a
  code block (`bg-surface-950`) or a table's header (`canvas-subtle`) still
  sits below the panel it is in, as in the dark theme. The chart series are
  the first two slots of the data-viz reference palette, stepped for each
  theme's surface and validated with its checker (CVD ΔE 26.8 dark, 25.3
  light; 3:1 against the surface); the C4 diagrams keep the C4 notation's own
  box colours in both themes, with their edges in the theme's tokens.
- **Choosing.** Settings → Appearance (`pages/settings/AppearanceSettings.tsx`,
  `/settings/appearance`, also in the user menu) offers System (the default),
  Light and Dark as radio cards, each with a miniature drawn in that theme's
  own tokens (an element with `data-theme` redefines them for its subtree).
  The choice shows at once and is kept in `localStorage` under
  `fabrique-theme`, by user id (`{"7": "light"}`), so two people on one
  browser keep their own; reads and writes are in `try`/`catch`, and when the
  browser refuses the page says the choice lasts until it is closed. System
  follows `prefers-color-scheme` as the operating system changes it; no
  preference reads as dark.
- **No flash.** `public/theme-init.js`, a classic script in `index.html`'s
  head before the stylesheet and the app, reads the signed-in person
  (`fabrique-auth-storage`) and their choice and sets `data-theme` and
  `color-scheme` on `<html>` before the first paint. It is a file of the
  page's own origin, which the desktop app's `script-src 'self'` allows where
  an inline script would not be. `lib/theme.ts` writes what it reads, and
  `lib/theme.test.ts` runs the script against it for every stored value.
- **In the app.** `store/useThemeStore.ts` holds the choice and the resolved
  theme and puts it on `<html>`; `hooks/useThemeSync.ts`, mounted once in
  `App`, loads the person's own choice when someone signs in or out and
  follows the system's changes. Markdown takes the theme's colours (the
  typography plugin's `--tw-prose-*` mapped to the tokens; no `prose-invert`),
  a select's chevron is `--select-chevron`, and a chart's marks, axes and
  labels are token classes (`fill-chart-1`, `stroke-border`, `fill-fg-muted`).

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
| custom column | `board_columns`, `placements` | A company's custom column (issue #829, slice 4) is a view over one status, after that status's own column (`lib/kanban.boardLanes`); a placed card sits in it. A drop within one status only places the card (`POST /v1/tasks/{id}/board_column`, no status change, no event); any other drop is the status move, then the placement (`lib/kanban.dropAction`). A Manager edits the columns from the toolbar's Columns (`board/ColumnsEditor.tsx`). With none, the board shows its six status columns. |
| hold chip | `observed.hold.kind` | `person` waits for a person; `dependency` waits for the tasks listed (`#30`); `retry_pending` and `review_pending` the worker runs on its own; `frozen`; `risk_hold` waits for a person to accept the risk; `run_window` ready, held until the window opens. |
| Needs a person | `observed.waits_for_person` | Only a person releases the hold (person, risk hold, frozen); a dependency wait is not one. |
| left edge | `status` and the hold | Danger for blocked, warning for blocked by a dependency, info for a pending retry or review. |
| paused banner | `pause_kind`, `pause_reason`, `pause_message` | The kind's title and what to do, then the recorded reason, worded from its code when it has one. |
| `x / y done`, blocked (Sprints list), rework requests (the Overview's cost panel) | `GET /v1/sprints` | Done and total tasks, tasks blocked now, and every rework request made over the sprint. |

`reassigned_from` is not a record field: the planner writes the reassignment
into the task's description, which the task page shows.

## Routes and the page that serves each

The routes are in `app/AppRoutes.tsx`; every page is in `pages/` unless a
component is named.

| Route | Page |
|---|---|
| `/login`, `/register`, `/login/sso` | `Login`, `Register`, `SsoComplete` (frame: `pages/auth/AuthCard`; who may register: `pages/auth/useRegistration`) |
| `/` | redirects to `/evidence` |
| `/evidence[/:runId]` | `Evidence`, `EvidenceDetail` (a run, its verdict and checks) |
| `/sprints`, `/sprints/:id/:tab?` | `Sprints`, `SprintWorkspace` (its tabs; the Overview through `Dashboard`) |
| `/sprints/:sprintId/tasks/:taskId`, `/task/:taskId` | `TaskDetails` (run secrets, event log, edit task) |
| `/dashboard`, `/analytics`, `/workspace/…`, `/sprint-ops/:id` | redirect to the active sprint's tab |
| `/companies/new`, `/companies/select` | `CompanyNew` (the wizard: project, company, autonomy, team, review; or start from an exported file), `CompanySelect` |
| `/invitations`, `/account`, `/notifications` | `Invitations`, `Account`, `MyNotifications` |
| `/company/members`, `/company/teams`, `/company/duties` | `CompanyMembers`, `CompanyTeams`, `CompanyDuties` |
| `/company/sso` | `CompanySso` |
| `/company/usage`, `/company/quotas` | `Usage`, `components/QuotaPanel` |
| `/settings` | redirects to `/settings/general` |
| `/settings/general`, `/settings/danger` | `settings/CompanySettingsPages` (the company's name; deleting it) |
| `/settings/folder` | `settings/ProjectFolderSettings` (where the agents write: view, check, change; Manager) |
| `/settings/project` | `ProjectSettings` (team selection, the stack profile, the Owner's company export) |
| `/settings/providers`, `/settings/models`, `/settings/routing`, `/settings/producers`, `/settings/autonomy` | `settings/ModelSettingsPages` (provider connections, models per role, the routing policy with the calibration report, console producers, the Manager policy) |
| `/settings/model-catalog`, `/settings/self-improvement` | `ModelCatalog`, `SelfImprovement` |
| `/settings/git`, `/settings/forge`, `/settings/run-window`, `/settings/limits`, `/settings/capabilities` | `settings/DeliverySettingsPages` |
| `/settings/sandbox`, `/settings/research` | `ExecutionSettings` (`SandboxSettings` with `components/AcknowledgementPanel`, where an Owner accepts, renews or withdraws a weaker guarantee; `ResearchSettings`) |
| `/settings/security-tests` | `SecurityTests` |
| `/settings/notifications`, `/settings/chat`, `/settings/github`, `/settings/mcp`, `/settings/api-tokens` | `Notifications` (the webhook), `ChatApprovals`, `GitHubIntegration`, `McpServers`, `ApiTokens` |
| `/settings/appearance` | `settings/AppearanceSettings` (the person's theme: System, Light or Dark) |
| `/company/models`, `/company/model-catalog`, `/company/project`, `/company/execution`, `/company/mcp`, `/company/self-improvement`, `/company/security-tests`, `/company/notifications`, `/company/chat`, `/company/github`, `/company/api-tokens` | redirect to their Settings page (`LEGACY_SETTINGS_ROUTES`), query and fragment kept |
| `/company/routines` | `Routines` (with `pages/routines/`): the company's scheduled tasks, run now with values, revisions and restore |
| `/company/owner-actions` | `OwnerActions` (with `pages/ownerActions/`): the Owner's catalogue of actions, the confirmation dialog with cost and effect (`ConfirmDialog`, which sends back the preview's digest), a run's live status, cancel, and the ids it recorded with a copy button (`RunPanel`). `land_branch`, `push_main` and `close_issue` use `RepoActionCard` (a branch or an issue picked from the backend's options, never typed) and `RepoConfirmDialog` (the commits, diffstat and protected paths, the password of a protected land, a push or a close, the PUBLIC warning of a push, the editable comment that is previewed again before Confirm, and the blockers that keep Confirm disabled); an action only the deployment's operator runs says so on its card; [design](../design/owner-actions.md) |
| `/company/audit-trail`, `/company/audit-anchors` | `AuditTrail`, `AuditAnchors` (with `auditAnchors/CheckpointsPanel`, the chain checkpoints, and `auditAnchors/AuthoritiesPanel`, the timestamping authorities and the quorum; issue #872) |
| `/company/procedures`, `/company/wiki`, `/company/documentation` | `Procedures`, `Wiki`, `Documentation` |
| `/company/workflows` | `Workflows` (with `pages/workflows/`; issue #829, [`WORKFLOWS.md`](../WORKFLOWS.md) slice 2): the company's stored versions with the server's status, validation and sha256, the built-ins to start from, a JSON editor for drafts and revisions, Validate for a Manager and Activate, Deactivate and Reject for an Owner only; the bindings (`pages/workflows/WorkflowBindings.tsx`, slice 5): which workflow each To do column runs, for a kind or any, bound and unbound by an Owner only |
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
