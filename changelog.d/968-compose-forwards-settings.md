Fixed
* **Six settings of `.env.example` reach the backend under Docker Compose
  (issue #968).** `docker-compose.yml` now forwards `REVIEWER_AGENT_ENABLED`,
  `MCP_MAX_TOOL_ROUNDS`, `MCP_TOOL_TIMEOUT_SECONDS`, `MCP_RESULT_MAX_CHARS`,
  `MODELS_CATALOG_REFRESH_HOURS` and `STACK_IMAGE_BUILD_TIMEOUT_SECONDS`;
  before, changing them did nothing. `scripts/check_config.py` fails when a
  setting the existing `.env.example` sets is missing from the backend's
  environment there.
