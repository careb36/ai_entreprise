Fixed

* **A sprint's Analytics tab counts its tasks (issue #1026).** It showed 0 completed tasks for every sprint because it read names `GET /v1/analytics/summary` does not answer. It now reads `tasks_status`, through the typed `AnalyticsSummary`, and shows blocked tasks in place of "failed". The "Tokens by agent" and "Executive summary" panels, which could never render, are gone.
