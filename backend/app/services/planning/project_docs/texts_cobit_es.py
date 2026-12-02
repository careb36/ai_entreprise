"""Los textos fijos en español de la matriz de control COBIT 2019
(``cobit_matrix``, issue #695): redacción propia. Los objetivos de COBIT
aparecen solo por identificador y nombre corto (``cobit_matrix.OBJECTIVES``,
nombres como datos, no aquí); no se reproduce texto de COBIT. Las mismas
claves y marcadores que ``texts_cobit_en``."""

TEXTS: dict[str, str] = {
    "title.cobit_matrix": "Matriz de control COBIT 2019",
    "index.cobit": "- COBIT 2019 (ISACA): la matriz de control nombra sus objetivos de gobierno y de gestión solo por identificador y nombre corto y les asigna los controles de la fábrica según nuestra propia lectura; no se reproduce ninguna descripción, práctica, actividad ni producto de COBIT, y no se califica ningún nivel de capacidad.",
    "cobit.framework": "Asigna los controles de la fábrica a los objetivos de COBIT 2019 que evidencian, solo por identificador y nombre corto (ISACA); la asignación y la redacción son de La Fabrique.",
    "cobit.intro": "Qué objetivos de COBIT 2019 evidencian los registros de este proyecto, a través de los controles de la fábrica de la matriz de controles que inciden en cada uno. El estado de un objetivo se calcula a partir del estado de esos controles; un objetivo en el que no incide ningún control de la fábrica lo declara una persona.",
    "cobit.header": "| Objetivo | Controles de la fábrica (estado) | Secciones de una persona | Estado | Fuentes |",
    "cobit.all_controls": "todos los controles de la matriz de controles: {evidenced} con evidencia, {exceptions} con excepciones, {none} sin registro",
    "cobit.filled": "declaración de una persona, una afirmación",
    "cobit.template": "sin completar",
    "cobit.status.evidenced": "con evidencia",
    "cobit.status.partial": "con evidencia parcial",
    "cobit.status.no record": "sin registro",
    "cobit.status.person": "de una persona",
    "cobit.summary": "{evidenced} objetivos con evidencia, {partial} con evidencia parcial, {none} sin registro, {person} a declarar por una persona.",
    "cobit.statuses": "Con evidencia: los registros de este proyecto evidencian cada control de la fábrica asignado al objetivo. Con evidencia parcial: algunos lo están, o sus registros muestran excepciones. Sin registro: ninguno tiene registro todavía. De una persona: no incide en él ningún control de la fábrica; una sección completada es la declaración de esa persona, una afirmación, nunca evidencia.",
    "cobit.no_capability": "No se calcula ni se muestra ningún nivel de capacidad. Los estados son evidencia para una evaluación; la calificación corresponde a un evaluador cualificado e independiente.",
    "person.cobit_targets": "Objetivos elegidos y capacidad buscada",
    "person.cobit_targets_what": "Qué objetivos de COBIT 2019 elige la organización para este proyecto (según sus factores de diseño), el nivel de capacidad que busca en cada uno y quién lo evaluará.",
}
