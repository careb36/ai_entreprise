"""The English fixed strings of the COBIT 2019 control matrix (``cobit_matrix``,
issue #695): our own wording. COBIT's objectives appear by identifier and
short name only (``cobit_matrix.OBJECTIVES``, names kept as data, not here);
no description, practice, activity or output text of COBIT is reproduced.
The same keys and placeholders as ``texts_cobit_es``."""

TEXTS: dict[str, str] = {
    "title.cobit_matrix": "COBIT 2019 control matrix",
    "index.cobit": "- COBIT 2019 (ISACA): the control matrix names its governance and management objectives by identifier and short name only and maps the factory's controls to them in our own reading; no description, practice, activity or output text of COBIT is reproduced, and no capability level is rated.",
    "cobit.framework": "Maps the factory's controls to the COBIT 2019 objectives they evidence, by identifier and short name only (ISACA); the mapping and the wording are La Fabrique's own.",
    "cobit.intro": "Which COBIT 2019 objectives this project's records evidence, through the factory controls of the control matrix that bear on each. An objective's status is computed from those controls' statuses; an objective no factory control bears on is a person's to state.",
    "cobit.header": "| Objective | Factory controls (status) | Person sections | Status | Sources |",
    "cobit.all_controls": "every control of the control matrix: {evidenced} evidenced, {exceptions} with exceptions, {none} with no record",
    "cobit.filled": "a person's statement, a claim",
    "cobit.template": "not filled",
    "cobit.status.evidenced": "evidenced",
    "cobit.status.partial": "partly evidenced",
    "cobit.status.no record": "no record",
    "cobit.status.person": "a person's",
    "cobit.summary": "{evidenced} objectives evidenced, {partial} partly evidenced, {none} with no record, {person} a person's to state.",
    "cobit.statuses": "Evidenced: every factory control mapped to the objective is evidenced by this project's records. Partly evidenced: some are, or their records show exceptions. No record: none has a record yet. A person's: no factory control bears on it; a filled person section is that person's attestation, a claim, never evidence.",
    "cobit.no_capability": "No capability level is computed or shown. The statuses are evidence for an assessment; the rating belongs to a qualified, independent assessor.",
    "person.cobit_targets": "Objectives targeted and the capability aimed at",
    "person.cobit_targets_what": "Which COBIT 2019 objectives the organisation targets for this project (from its design factors), the capability level it aims at for each, and who will assess it.",
}
