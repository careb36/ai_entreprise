Fixed

* **A second save no longer replaces another person's in silence (issue #1038).** When someone saves a draft specification or architecture while another person has its form open, the second save is refused and the page says who saved. The form keeps what the person wrote, takes the other's changes to the parts they left alone, and shows the other's text of the parts both changed before anything is replaced. `PUT /v1/specifications/{id}` and `PUT /v1/architectures/{id}` accept `made_from`, the `edit_tag` the document was read with; without it the last save wins, as before.
