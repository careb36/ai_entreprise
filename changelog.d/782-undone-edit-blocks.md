Fixed

* **After an undone delivery, the Developer is no longer told to rewrite every file whole.** The instruction asked for every file "in full", which contradicted the advice to change existing files with edit blocks and invited the whole-file rewrites that lose tests and code. It now asks for new files in full and edit blocks for existing ones (#782).
