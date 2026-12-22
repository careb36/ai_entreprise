Changed

* **The board, the agents page and the new-company flow lead with what a person came for (issue #990).** The board has one toolbar row (`frontend/src/components/board/BoardToolbar.tsx`): the search, a Filters panel whose button counts what applies, and a View panel. Columns without tasks are narrow strips that still take a dropped card, and a card starts with its title. The agents page starts with the agents and names their roles as the other pages do. The new-company flow says "company" throughout and keeps technical names in help text.

Fixed

* **The agents page shows the work each agent did (issue #990).** `backend/app/services/loop/company_service.py` filtered the audit log on an action name nothing writes, so every agent read as never having worked. It now reads the worker's own turns and counts the tasks they belong to.
* **Dragging a card with the keyboard stops at every column (issue #990).** `frontend/src/components/board/keyboardDrag.ts` moves it one column per arrow press, narrow ones included.
