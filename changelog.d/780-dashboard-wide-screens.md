Changed

* **The dashboard grows with the screen (issue #780).** On a 24-inch screen and wider the sprint overview was cramped into the same five KPI cards wrapped onto two rows and the same three-column grid as a laptop. The KPI strip now keeps every figure in one row from 1536px (Tailwind `2xl:grid-cols-5`, one track per KPI), and the main grid goes from three columns at `lg` to four at `2xl`. The overview keeps its order (KPI strip, alert banner, main grid, quick launch) and its strings are unchanged. Frontend only; no new dependency, no new network call.
