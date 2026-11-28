"""Local, air-gapped MCP server for the chip-verification assistant.

This package never calls Claude, Deepseek, or any cloud model. Harnesses
that attach it should send packed context to a locally deployed qwen3.8-27b.
"""

__version__ = "0.4.0"
