# The base image by tag and digest (CIS Docker Benchmark 4.2, NIST SP 800-190
# §4.1): Dependabot's docker ecosystem moves both together (issue #842).
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

WORKDIR /app

RUN apt-get update && apt-get install -y libpq-dev gcc && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir psycopg2-binary python-dotenv

COPY backend/janitor/main.py backend/janitor/retention.py backend/janitor/heartbeat.py ./

# A fixed, unprivileged user (issue #842, CIS Docker Benchmark 4.1): the
# janitor only reads its code and talks to Postgres.
RUN groupadd --system --gid 10001 fabrique \
    && useradd --system --uid 10001 --gid 10001 --no-create-home \
        --shell /usr/sbin/nologin fabrique
USER 10001:10001

CMD ["python", "main.py"]
