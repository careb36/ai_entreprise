Added

* **Importing the same company file again returns the first company (issue #998).** `POST /v1/companies/import` accepts the `Idempotency-Key` header, as creating a company and starting a sprint do, and the interface sends it. The import is now one transaction: a failure while its routines are written leaves no company, where before it left one without them.
