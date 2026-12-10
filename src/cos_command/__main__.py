"""Run the unified COS command: ``python -m cos_command``."""
from __future__ import annotations


from .dispatcher import main

if __name__ == "__main__":
    raise SystemExit(main())
