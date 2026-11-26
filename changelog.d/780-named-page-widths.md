Changed

* **A page picks one of three named widths (issue #780).** `frontend/src/styles/index.css` defines `page-container-reading` (at most 56rem, for a form or a document), `page-container` (at most 112rem, for a list, a table or a dashboard) and `page-container-full` (no cap, for the sprint board and workspaces), each keeping `mx-auto` and the current padding. `page-container` was capped at `max-w-7xl` (1280px); it now grows to 1792px so dashboards use the width of the screen. Pages move to the named class in their own tasks; no page sets its own `max-w-*` on its container.
