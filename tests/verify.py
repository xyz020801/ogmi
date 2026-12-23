"""Run the entire offline suite and fail on uncaught Qt and worker-thread exceptions."""

import os
import sys
import threading
import unittest
from pathlib import Path


def main():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/ogmi"))
    exceptions = []

    def capture(kind, value, trace):
        exceptions.append(kind.__name__)
        sys.__excepthook__(kind, value, trace)

    sys.excepthook = capture
    threading.excepthook = lambda args: capture(args.exc_type, args.exc_value, args.exc_traceback)
    suite = unittest.defaultTestLoader.discover(str(Path(__file__).resolve().parent))
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    if exceptions:
        print("Unhandled Qt or worker exceptions:", exceptions, file=sys.stderr)
    return int(not result.wasSuccessful() or bool(exceptions))


if __name__ == "__main__":
    raise SystemExit(main())
