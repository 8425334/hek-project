"""HEK v2 Core API stdio entry point."""

from __future__ import annotations

import argparse
import sys

from .server import serve_stdio


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hek.api", description="HEK v2 Core API over stdio")
    parser.add_argument("--stdio", action="store_true", help="run newline-delimited JSON-RPC over stdio")
    args = parser.parse_args(argv)
    if not args.stdio:
        parser.print_help(sys.stderr)
        return 2
    return serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
