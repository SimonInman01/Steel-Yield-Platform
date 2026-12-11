"""Steel Yield for Windows: the entry point the .exe is built from.

Starts the app on https://localhost:8780 (or the next free port), opens the
browser on it, and keeps quotes in Documents\\Steel Yield Quotes. Closing the
console window stops it.
"""

import multiprocessing
import sys


def main() -> int:
    multiprocessing.freeze_support()          # the batch converter uses worker processes
    from quoting.server import main as run
    return run(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
