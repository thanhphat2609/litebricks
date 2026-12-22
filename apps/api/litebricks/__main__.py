from __future__ import annotations

import argparse
import ipaddress
import sys
from pathlib import Path

from . import __version__


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _worker(args) -> int:
    import logging
    import signal
    import threading

    from .config import load_settings
    from .engine.sql.query import clean_spill
    from .jobs.worker import Worker
    from .notebooks.host import NotebookHost
    from .notebooks.service import QUEUE
    from .runtime import Runtime
    from .sandbox.docker import prepare

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("azure").setLevel(logging.WARNING)  # otherwise it logs every blob request
    settings = load_settings(args.home, execution="queue")
    allowed = [*settings.queues, QUEUE]
    queues = args.queue or allowed
    unknown = [q for q in queues if q not in allowed]
    if unknown or args.concurrency < 1:
        print(
            f"Unknown queue: {', '.join(unknown)} (known: {', '.join(allowed)})"
            if unknown
            else "--concurrency must be 1 or more",
            file=sys.stderr,
        )
        return 2
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    rt = Runtime(settings)
    tasks = [q for q in queues if q != QUEUE]
    workers = [Worker(rt, tasks, args.concurrency)] if tasks else []
    if QUEUE in queues:
        workers.append(NotebookHost(rt, args.concurrency))
    for w in workers:
        w.start()
    prepare(rt)
    clean_spill(settings.home)
    print(
        f"LiteBricks worker {workers[0].id}: queues {', '.join(queues)}, {args.concurrency} task(s) at a time",
        flush=True,
    )
    while not stop.wait(1):
        pass
    print("Stopping: running tasks go back to the queue", flush=True)
    for w in workers:
        w.stop()
    rt.close()
    return 0


def _backup(args) -> int:
    from . import backup
    from .config import load_settings
    from .errors import LiteBricksError

    settings = load_settings(args.home, create=args.command == "backup")
    try:
        if args.command == "backup":
            if args.keep is not None and args.keep < 1:
                print("--keep must be 1 or more", file=sys.stderr)
                return 2
            print(f"Wrote {backup.create(settings, Path(args.folder), args.keep)}")
            print("It contains the key for saved passwords and the admin token: keep it as safe as a password")
            uri = settings.storage_uri
        else:
            uri = backup.restore(Path(args.file), settings)["storage_uri"]
            print(f"Restored to {settings.home}")
        if uri:
            print(f"Tables, notebooks and logs are in {uri} and not in this file")
    except LiteBricksError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="litebricks", description="LiteBricks lakehouse")
    parser.add_argument("--version", action="version", version=f"litebricks {__version__}")
    parser.add_argument("--home", help="data directory (default: $LITEBRICKS_HOME or ./lb_data)")
    sub = parser.add_subparsers(dest="command")

    s = sub.add_parser("serve", help="run the API + UI server")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument(
        "--no-auth", action="store_true", help="skip login and act as admin (only allowed on a loopback host)"
    )
    s.add_argument("--no-scheduler", action="store_true", help="do not fire cron schedules")

    w = sub.add_parser("worker", help="run queued tasks (use with LITEBRICKS_EXECUTION=queue on the server)")
    w.add_argument(
        "--queue", action="append", metavar="NAME", help="queue to take tasks from; repeat for several (default: all)"
    )
    w.add_argument("--concurrency", type=int, default=1, help="tasks at the same time (default 1)")

    t = sub.add_parser("token", help="mint a personal access token (needs access to the data directory)")
    t.add_argument("--user", default="admin")
    t.add_argument("--create-user", action="store_true", help="create the user first if missing")
    t.add_argument("--comment", default="cli")

    b = sub.add_parser("backup", help="write the data folder to one file, also while the server runs")
    b.add_argument("folder", help="where to write it; outside the data folder")
    b.add_argument("--keep", type=int, metavar="N", help="then remove all but the N newest backups in that folder")

    r = sub.add_parser("restore", help="put a backup into an empty data folder")
    r.add_argument("file")

    sub.add_parser("init", help="create the data directory, default catalog and admin user")

    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0

    from .config import load_settings
    from .runtime import Runtime

    if args.command in ("backup", "restore"):
        return _backup(args)

    if args.command == "init":
        rt = Runtime(load_settings(args.home))
        print(f"Initialised LiteBricks home at {rt.settings.home}")
        rt.close()
        return 0

    if args.command == "token":
        rt = Runtime(load_settings(args.home))
        try:
            if args.create_user:
                rt.catalog.create_user(args.user, exist_ok=True)
            print(rt.catalog.create_token(rt.principal("admin"), args.user, args.comment))
        finally:
            rt.close()
        return 0

    if args.command == "worker":
        return _worker(args)

    if args.command == "serve":
        if args.no_auth and not _is_loopback(args.host):
            print("Refusing --no-auth on a non-loopback host: anyone who can reach it would be admin.", file=sys.stderr)
            return 2
        import uvicorn

        from .api.app import ADMIN_TOKEN_FILE, create_app

        rt = Runtime(load_settings(args.home, host=args.host, port=args.port, auth_disabled=args.no_auth))
        app = create_app(rt, run_scheduler=not args.no_scheduler)
        print(f"LiteBricks {__version__}  home={rt.settings.home}")
        print(f"  UI/API : http://{args.host}:{args.port}   (API docs: /api/docs)")
        if args.no_auth:
            print("  auth   : DISABLED (acting as admin)")
        elif rt.settings.auth_mode == "email":
            print(
                f"  auth   : EMAIL SIGN-IN (demo, unverified: anyone typing {rt.settings.admin_email} becomes admin;"
                f" allowed domains: {', '.join(rt.settings.allowed_email_domains)})."
                f" Tokens also work: {rt.settings.home / ADMIN_TOKEN_FILE}"
            )
        elif rt.settings.auth_mode == "google":
            who = [*rt.settings.allowed_emails, *(f"*@{d}" for d in rt.settings.allowed_email_domains)]
            print(f"  auth   : Google Sign-In for {', '.join(who)}; admin: {rt.settings.admin_email}")
            if rt.settings.sandbox == "process":
                print("  WARNING: Python cells can read every file of this server. Set LITEBRICKS_SANDBOX=docker")
        else:
            print(f"  auth   : bearer token; admin token is in {rt.settings.home / ADMIN_TOKEN_FILE}")
        uvicorn.run(app, host=args.host, port=args.port, log_level="info")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
