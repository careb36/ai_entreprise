// The notes written on a task when a person unblocks it. Not translated: the
// backend recognises the send-back marker (services/tasks/board.py
// SEND_BACK_MARKER) and restarts the rework budgets after it; the reason after
// the colon is the agent's rework feedback (services/tasks/board.py
// send_back_reason). Shared by the Review inbox and the task page's header.
export const SEND_BACK_PREFIX = 'Sent back to work by a person: '
/** The note written when a person accepts an approved high-risk delivery. */
export const ACCEPT_COMMENT = 'High-risk delivery accepted by a person.'
/** The longest reason the inbox and the task page accept. */
export const SEND_BACK_REASON_MAX = 1500
