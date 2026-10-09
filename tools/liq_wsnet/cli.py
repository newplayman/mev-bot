"""Compatibility import and command surface for bot.liq_wsnet.cli."""
from bot.liq_wsnet.cli import *  # noqa: F401,F403
from bot.liq_wsnet.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
