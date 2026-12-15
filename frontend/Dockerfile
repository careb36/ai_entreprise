# The base image by tag and digest (CIS Docker Benchmark 4.2, NIST SP 800-190
# §4.1): Dependabot's docker ecosystem moves both together (issue #842).
FROM node:26-alpine@sha256:86e5f875d14818ce8131f24a3e8936c20694140045b8f03b645e60534852424e

WORKDIR /app

# Disable Electron download during build
ENV ELECTRON_SKIP_BINARY_DOWNLOAD=1

# The base image's unprivileged `node` user, by its fixed UID (issue #842, CIS
# Docker Benchmark 4.1). It owns /app: npm writes node_modules and the
# lockfile, and the dev server writes its cache under node_modules/.vite.
RUN chown 1000:1000 /app
USER 1000:1000

COPY --chown=1000:1000 package*.json ./
RUN npm install

COPY --chown=1000:1000 . .

EXPOSE 5173

CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]
