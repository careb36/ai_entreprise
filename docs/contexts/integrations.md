# The integrations context

Telling the outside world: the notification webhook, chat approvals and
regressions, personal notifications and audit anchors. Read this before
changing `backend/app/services/integrations/`; each module's docstring has the
detail.

- **Folder:** `backend/app/services/integrations/`
- **May import:** [contracts](contracts.md), [platform](platform.md), [tasks](tasks.md), [evidence](evidence.md). Nothing imports it.
- **Interface:** none.
- **Modules:** `anchor_monitor`, `anchor_settings`, `anchoring`, `chat_approvals`, `chat_client`, `chat_connections`, `chat_links`, `chat_messages`, `chat_regression_messages`, `chat_regressions`, `chat_signatures`, `outbox_service`, `person_notices`, `tsa_client`, `webhook_client`, `webhooks`.
- **HTTP adapters:** `webhook_client`, `chat_client`, `tsa_client`. Only these import an HTTP library; they return data and raise named errors.

## How it works

A `before_flush` or `after_flush` listener sees a change on the record (a task
done or blocked, a sprint closed, a refuted verification, a risk hold) and adds
an `OutboxEvent` in the same transaction, so a rolled-back change sends
nothing. `outbox_service.py` delivers it later and retries with backoff. A
receiver that is down never holds up a sprint.

## Rules

- Every outbound message is built from the record at delivery time, never from
  what an agent claimed.
- Credentials (webhook secret, bot tokens, chat keys) are Fernet-encrypted and
  never returned; responses say `has_*`.
- A chat decision is held to the same role and segregation-of-duties checks as
  the web review.

## Components

### The notification webhook

`webhooks.py`, `webhook_client.py`: one webhook per company
(`/v1/companies/{id}/webhook`), https only and public hosts unless
`WEBHOOK_ALLOW_PRIVATE_HOSTS`. Bodies are signed
`X-Fabrique-Signature-256` (GitHub's shape).

A pinned workflow's `notify` step ([`WORKFLOWS.md`](../WORKFLOWS.md) §7.7,
issue #829) arrives here as a `notified` task event the task worker records;
the watcher queues a `workflow_notify` delivery (the task, the workflow's
pin, the step and the steps it follows) whenever the webhook is enabled,
whatever events it asked for: the Owner's activation of the workflow is the
subscription. The loop does not import this context, and a failed post is
the outbox's to retry; it never reaches the task.

### Approvals in Slack and Teams

- `chat_connections.py`, `chat_links.py`: one Slack or Teams connection per
  company, managed by a signed-in Owner. A chat user is linked by a one-time
  code, never by email.
- `chat_signatures.py`, `chat_client.py`: inbound requests checked by HMAC
  within 300 s; outbound calls to Slack's Web API or a Teams webhook.
- `chat_approvals.py`, `chat_messages.py`: a risk hold posted to chat and
  decided there through the same `run_review.submit_review` as the web, with
  the Manager role. A replayed interaction does nothing; only the record is
  shown. Design: [`CHAT_APPROVALS.md`](../archive/design/CHAT_APPROVALS.md).
- `chat_regressions.py`, `chat_regression_messages.py`: information only, for
  an integration whose tests now fail or a done task whose verification went
  from verified to refuted, and for an emergency change still waiting for
  its after-the-fact approval (issue #831), its reason escaped as every other
  value of the record is.

### Personal notifications

`person_notices.py`: `review_requested` and `integration_waiting` written to
the members who may act, plus an optional email that names the kind and
nothing else. The rows themselves: [platform](platform.md).

### Audit anchors

`anchoring.py`, `anchor_settings.py`, `tsa_client.py`: the audit chain's head
recorded outside the factory, as a signed webhook statement (kept as a claim)
or an RFC 3161 timestamp checked against the pinned certificate, one per
authority the Owner registered, with the quorum of distinct authorities a
head needs (issue #872). The signed
git tag at sprint close is [release](release.md)'s (`audit_tag.py`): it asks
the daemon, which this context does not reach. `anchor_monitor.py` (issue
#830), run by the cadence loop, keeps each company's coverage state
(`covered`, `stale`: rows uncovered past the cadence and 15 minutes,
`mismatch`, `empty`); leaving `covered` notifies the Owners (a security
notice, `audit_anchors_uncovered`) and, when anchors go to the webhook, posts
a signed `audit_anchor_coverage` event through the outbox. A tail the next
cadence anchor covers alerts nobody. Design:
[`AUDIT_ANCHORS.md`](../archive/design/AUDIT_ANCHORS.md).

### The outbox

`outbox_service.py`: stores `task.assign` and delivers every event above. A
NATS message carries its row's id (`Nats-Msg-Id`) and correlation id
(`X-Correlation-Id`). While NATS is disconnected its rows wait without
spending a try. Its queries run on a thread of its own, each bounded by a
lock and a statement timeout. Rows that failed:
[operations](../OPERATIONS.md#outbox-messages-that-failed).

## See also

- Settings (`WEBHOOK_ALLOW_PRIVATE_HOSTS`, `CHAT_APP_URL`, `CHAT_RATE_LIMIT`, `PUBLIC_API_URL`): [configuration](../CONFIGURATION.md).
- Setting up Slack or Teams and rotating secrets: [operations](../OPERATIONS.md#approvals-in-slack-and-teams).
- The intake requests sent from chat: [planning](planning.md#the-intake-queue).
