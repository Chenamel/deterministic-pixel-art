#!/usr/bin/env python3
"""Direct executable entrypoint for the zero-MCP-SDK-dependency DPA stdio MCP server."""

import sys

if __name__ == '__main__':
    sys.dont_write_bytecode = True

from pixelart.mcp_server import main

if __name__ == '__main__':
    raise SystemExit(main())
