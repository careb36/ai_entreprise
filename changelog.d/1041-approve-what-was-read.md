Fixed

* **An approval holds for the text the person read (issue #1041).** Approving a specification or an architecture that changed after the page showed it, an answer included, is refused, and the page shows what changed and lets the person approve the current text. The Manager agent's approval is held to the same rule. `POST /v1/specifications/{id}/approve` and `POST /v1/architectures/{id}/approve` accept `read`, the `read_tag` the document was read with; without it they approve what the draft says, as before.
* **The form keeps what you wrote when the page cannot read the draft again (issue #1041).** After a save refused because someone else had saved, a failed read replaced the form with a load error.
