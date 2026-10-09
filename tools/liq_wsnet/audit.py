"""Compatibility import and command surface for bot.liq_wsnet.audit."""
from bot.liq_wsnet.audit import *  # noqa: F401,F403
from bot.liq_wsnet.audit import main

if __name__ == "__main__":
    raise SystemExit(main())
