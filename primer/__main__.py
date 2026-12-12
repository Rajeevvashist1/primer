import sys

from .cli import main

if hasattr(sys.stdout, "reconfigure"):  # avoid Windows console encoding crashes
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

sys.exit(main())
