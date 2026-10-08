# T017 feed monitor

Stdlib-only, read-only JSONL monitor plus offline analyzer. See [RUN_CN.md](RUN_CN.md) for the SSH-stdin commands and boundaries.

Quick local verification: `python3 -m unittest -v` from this directory. Tests use mocks only; they do not contact a feed, node, or external network.
