"""Today's date in the agents' prompts, as the platform's clock reads it.

A model does not know the date: it guesses from its training data, and that
guess ends up in a changelog entry, an ADR's date, the "latest" version of a
library or the year of a copyright line. The prompt now says it, read from
the backend's clock (an observation, never the model's claim) as a UTC date
without the time: the line changes once a day, so it disturbs the providers'
prefix cache once a day at most.

The idea is DeepSeek Harness's ``packages/context/latest-reminder`` and
``time-context`` (MIT; no code taken), which add the date (and, in
``time-context``, the time) to each request. Here it is one line, placed
after the parts of the prompt that hold across tasks and before the task:
in the Developer's prompt between the lessons and the task (``execute``),
at the end of the Architect's consultation and of QA's review.
"""

from __future__ import annotations

from datetime import UTC, datetime

from services.loop.worker.prompt_budget import Section

SECTION_NAME = "current_date"
PRIORITY = 1  # A line: cut last.
# Not ``strftime("%A")``, which follows the process's locale.
WEEKDAYS = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)


def line(now: datetime | None = None) -> str:
    """``\\n\\nToday's date (UTC, from La Fabrique's clock): YYYY-MM-DD (Weekday).``"""
    day = (now or datetime.now(UTC)).astimezone(UTC).date()
    return (
        f"\n\nToday's date (UTC, from La Fabrique's clock): {day.isoformat()} "
        f"({WEEKDAYS[day.weekday()]}). Use it for the dates you write and to "
        "judge what is current, rather than a date from your training."
    )


def section(now: datetime | None = None) -> Section:
    return Section(SECTION_NAME, line(now), PRIORITY)
