"""aiorgctl: stop | resume | status | import-slices. Works without the dashboard."""

import argparse
import sys
from pathlib import Path

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core import control
from app.db.models import WorkerStatus
from app.db.session import engine
from app.engineering import importer

ACTOR = "aiorgctl"
DEFAULT_TASKS = Path(__file__).resolve().parents[1] / "docs" / "TASKS.md"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="aiorgctl")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("stop", help="emergency stop").add_argument("--reason", default="aiorgctl stop")
    sub.add_parser("resume", help="allow work again")
    sub.add_parser("status", help="show stop flag and worker heartbeat")
    imp = sub.add_parser("import-slices", help="open slices in docs/TASKS.md -> ai-org tasks")
    imp.add_argument("--file", type=Path, default=DEFAULT_TASKS)
    imp.add_argument("--ready", action="store_true", help="queue them now (default: drafts)")
    args = ap.parse_args(argv)
    with Session(engine()) as db:
        if args.cmd == "import-slices":
            try:
                rep = importer.import_file(db, args.file, actor=ACTOR, ready=args.ready)
            except (OSError, LookupError) as e:
                print(f"import failed: {e}")
                return 1
            as_ = "ready" if args.ready else "draft"
            print(f"created {len(rep.created)} ({as_}): {' '.join(rep.created) or '-'}")
            print(f"already imported: {' '.join(rep.skipped) or '-'}")
            print("dependencies: " + (" ".join(f"{a}<-{b}" for a, b in rep.dependencies) or "-"))
            if rep.held:
                held = ", ".join(f"{a} (waits for {b})" for a, b in rep.held)
                print(f"held as draft: {held}; ready them once those slices are done")
        elif args.cmd == "stop":
            try:
                n = control.request_stop(db, ACTOR, args.reason)
            except OperationalError:  # the database is busy; same rule as POST /api/admin/stop
                db.rollback()
                if not control.get(db).stopped:
                    print("could not stop yet: the database is busy. Try again.")
                    return 1
                print("stopped; the worker finishes cancelling running tasks")
                return 0
            print(f"stopped; {n} running task(s) cancelled")
        elif args.cmd == "resume":
            control.resume(db, ACTOR)
            print("resumed")
        else:
            state = control.get(db)
            beat = db.get(WorkerStatus, 1)
            print(f"stopped={state.stopped} reason={state.reason if state.stopped else '-'}")
            print(f"worker_heartbeat={beat.heartbeat_at if beat else None}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
