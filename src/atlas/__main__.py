"""Allow running Atlas via `python -m atlas`."""

from atlas.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
