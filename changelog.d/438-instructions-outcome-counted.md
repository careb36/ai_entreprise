Fixed
* **The project instructions are no longer counted as left out when a prompt carried them (issue #438).** `backend/app/services/models/prompt_weight.py` counted an outcome as included only by its `status`; the project instructions record `{"included": true}`, so every prompt that carried them was counted as omitted for an unknown reason. Either shape now counts as included.
