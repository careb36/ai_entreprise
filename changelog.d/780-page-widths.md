### Pages pick one of three named widths (REQ-1, #780)

`frontend/src/styles/index.css` defines the page widths once, instead of each
page choosing its own `max-w-*`:

- `page-container-reading` — at most `56rem`, for forms and documents.
- `page-container` — at most `112rem`, for lists, tables and dashboards.
- `page-container-full` — no cap, for the sprint board and workspaces.

All three keep `mx-auto` and the existing horizontal padding. A page that
renders a page container uses exactly one of the three and no longer sets its
own `max-w-*` on it.

`frontend/src/pages/pageWidths.test.ts` holds the contract: it reads every
page module and fails on `page-container max-w-`, on a container with two
named widths, and on a container that still carries its own `max-w-*`
(REQ-1.1); it reads the CSS and checks the caps and the shared gutter
(REQ-1.2).
