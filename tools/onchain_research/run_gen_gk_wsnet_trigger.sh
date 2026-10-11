#!/bin/sh
set -eu
export T2_NAME=gen
exec '/Library/Frameworks/Python.framework/Versions/3.13/bin/python3' '/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/gk_wsnet_trigger/installed-final/daily-launcher.py' "$@"
