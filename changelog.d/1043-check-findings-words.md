Fixed

* **The check of a specification and of an architecture speaks the person's language (issue #1043).** What blocks an approval and what to look at were shown in English whatever the interface language was. Each finding of `GET /v1/specifications/{id}` and `GET /v1/architectures/{id}`, and of a refused approval, now also carries `message_key` and `message_params` (and `message_quote` for an unanswered question), and the page words it. `severity`, `where`, `code` and the English `message` are unchanged.
