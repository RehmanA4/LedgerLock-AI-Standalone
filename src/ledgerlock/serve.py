"""Production process entry point for the isolated LedgerLock application."""

import argparse
import logging
import os
from pathlib import Path

EPHEMERAL_DB = Path("/home/ledgerlock/demo-data/investigations.sqlite")


def _prepare_volume() -> None:
    container = os.environ.get("LEDGERLOCK_CONTAINER_BOOTSTRAP") == "1"
    directory = Path("/var/data/ledgerlock")
    if container:
        mounts = Path("/proc/self/mountinfo").read_text().splitlines()
        if not any(entry.split()[4] == str(directory.parent) for entry in mounts):
            raise RuntimeError("Mount a persistent volume at /var/data before starting LedgerLock")
        if Path(os.environ.get("LEDGERLOCK_DB", "")).parent != directory:
            raise RuntimeError("The container database must live under /var/data/ledgerlock")
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    if not container:
        raise RuntimeError("Run LedgerLock as a non-root user or use the dedicated container volume")
    directory.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fchown(fd, 10001, 10001)
        os.fchmod(fd, 0o700)
    finally:
        os.close(fd)
    os.setgroups([])
    os.setgid(10001)
    os.setuid(10001)


def _prepare_ephemeral(*platform_hosts: str) -> None:
    if os.environ.get("LEDGERLOCK_ENABLE_PUBLIC_DEMO") == "1":
        raise RuntimeError("Public Live AI requires persistent storage for its daily request budget")
    if not hasattr(os, "geteuid") or os.geteuid() != 1000 or os.environ.get("LEDGERLOCK_CONTAINER_BOOTSTRAP") == "1":
        raise RuntimeError("Ephemeral demo mode requires a non-root demo image")
    os.environ["LEDGERLOCK_DB"] = str(EPHEMERAL_DB)
    if not os.environ.get("LEDGERLOCK_ALLOWED_HOSTS"):
        os.environ["LEDGERLOCK_ALLOWED_HOSTS"] = next(
            (os.environ[name] for name in platform_hosts if os.environ.get(name)), ""
        )
    # Hosted demos use dedicated secrets and never pick up unrelated provider credentials.
    for name in ("OPENAI_COMPAT_API_KEY", "OPENAI_COMPAT_BASE_URL", "OPENAI_COMPAT_MODEL"):
        os.environ.pop(name, None)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the isolated LedgerLock service")
    parser.add_argument("--render-free-demo", action="store_true")
    args = parser.parse_args()
    if args.render_free_demo:
        _prepare_ephemeral("RENDER_EXTERNAL_HOSTNAME")
    else:
        _prepare_volume()
    os.umask(0o077)
    os.environ.pop("OPENAI_LOG", None)
    for logger in ("openai", "httpx", "httpcore"):
        logging.getLogger(logger).setLevel(logging.WARNING)
    import uvicorn

    os.environ["LEDGERLOCK_PRODUCTION"] = "1"
    uvicorn.run("ledgerlock.api:create_app", factory=True, host="0.0.0.0",
                port=int(os.environ.get("PORT", "10000")),
                workers=1, ws="none", proxy_headers=False,
                access_log=False, server_header=False, limit_concurrency=128, timeout_keep_alive=5,
                timeout_graceful_shutdown=20, http="h11", h11_max_incomplete_event_size=16384)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
