"""The handlers every backend process installs, whatever its roles.

They listen to the database sessions and the in-process events of the process
they run in (``services/platform/hooks.py``), so the API and the workers each
need them: a delivery recorded by one and not by the other would be lost.
"""

from services.integrations import (
    anchoring,
    chat_approvals,
    chat_regressions,
    person_notices,
    webhooks,
)
from services.release import audit_tag, integration_jobs


def install() -> None:
    """Install every handler; installing them again does nothing."""
    # A delivery for the company's webhook joins every change it reports.
    webhooks.install()
    # A risk hold posts its approval to the company's Slack or Teams (issue #512).
    chat_approvals.install()
    # A regression the factory observed is posted there too, information only (issue #682).
    chat_regressions.install()
    # A risk hold or an integration waiting for a person notifies the people
    # who may act on it, one row each (issue #683).
    person_notices.install()
    # A closed sprint or a release anchors the audit chain's head (issue #542).
    anchoring.install()
    # A closed sprint's integration starts from the loop's sprint.closed event (issue #314).
    integration_jobs.install()
    # ... and its git_tag audit anchor, signed in the customer's repository (issue #830).
    audit_tag.install()
