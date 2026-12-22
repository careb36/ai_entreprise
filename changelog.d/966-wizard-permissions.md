Removed

* **The New company wizard's Permissions step, description and time zone (issue #966).** Nothing enforced or read them. The wizard now describes what the autonomy level, the risk tier and the forge policy decide. `POST /v1/init_company` still accepts the fields: `description`, `timezone` and `governance` have no effect, as before, and `permissions` no longer writes placeholder credential rows, which the answer says under `skipped`. Rows already stored stay as they are.
