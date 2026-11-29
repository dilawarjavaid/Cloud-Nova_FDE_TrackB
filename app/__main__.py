"""`python -m app` runs the full pipeline and every eval suite (same as `python -m app.run_all`)."""

import sys

from app.run_all import main

if __name__ == "__main__":
    sys.exit(main())
