"""Integrations that put the gate in front of real agent stacks.

The core never imports from here; adapters import the core. The MCP proxy
additionally needs the ``mcp`` extra (``pip install gatehouse-ai[mcp]``).
"""

from gatehouse.adapters.decorator import ActionDeniedError, gated

__all__ = ["ActionDeniedError", "gated"]
