"""Your own middleware.

One class per module, mirroring `tools/`: adding middleware means adding a file
here and one line to this registry, never editing the built-in wiring.

    langctl add middleware --custom rate_limit

`langctl sync` regenerates the imports below from `middleware.custom` in
agent.yaml, so a class listed there is always importable from this package.
"""

from __future__ import annotations


__all__ = [
]
