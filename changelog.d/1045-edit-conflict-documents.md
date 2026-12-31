Fixed

* **A wiki page, a person's section of the documentation and the document template say so when someone else saved while you were editing (issue #1045).** The save is refused and nothing is replaced: the form keeps what you wrote, takes the other person's changes to the parts you left alone, and shows the parts both changed. Withdrawing a statement, turning the template off and accepting a wiki proposal are held to the same rule. The write routes accept `made_from`, the `edit_tag` the text was read with; without it the last save wins, as before.
* **An open wiki form is no longer lost (issue #1045).** It closed, with what was written in it, when a new version of the page arrived.
* **Creating a wiki page with an identifier that is taken no longer empties the page that has it (issue #1045).**
