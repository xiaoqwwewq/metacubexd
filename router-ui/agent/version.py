"""Single source of truth for the agent version.

``engine`` (health summary / data pack) and ``web`` (HTTP Server header) both
read this constant; ``pyproject.toml`` declares the same number for packaging.
Bump it here only.
"""

AGENT_VERSION = "0.3.0"
