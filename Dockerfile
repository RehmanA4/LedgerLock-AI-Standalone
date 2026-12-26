ARG LEDGERLOCK_BUILD_TARGET=production
FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app/src

WORKDIR /app
COPY deploy/ledgerlock-requirements.txt /app/requirements.txt
RUN python -m pip --disable-pip-version-check install --no-cache-dir --require-hashes --only-binary=:all: -r /app/requirements.txt

COPY LICENSE /app/LICENSE
COPY ATTRIBUTION.md /app/ATTRIBUTION.md
COPY src/ledgerlock /app/src/ledgerlock

FROM app AS ephemeral
RUN groupadd --gid 1000 ledgerlock && useradd --uid 1000 --gid 1000 --create-home ledgerlock \
    && install -d -m 0700 -o 1000 -g 1000 /home/ledgerlock/demo-data
ENV HOME=/home/ledgerlock LEDGERLOCK_ENABLE_LIVE=0
USER 1000:1000

FROM ephemeral AS render-free
EXPOSE 10000
CMD ["python", "-m", "ledgerlock.serve", "--render-free-demo"]

FROM app AS production
ENV LEDGERLOCK_CONTAINER_BOOTSTRAP=1 LEDGERLOCK_DB=/var/data/ledgerlock/investigations.sqlite
RUN groupadd --gid 10001 ledgerlock && useradd --uid 10001 --gid 10001 ledgerlock \
    && install -d -m 0700 -o 10001 -g 10001 /var/data/ledgerlock
EXPOSE 10000
# Initialize ownership inside a root-owned volume, then permanently drop to UID/GID 10001 before serving.
CMD ["python", "-m", "ledgerlock.serve"]

FROM ${LEDGERLOCK_BUILD_TARGET} AS default
