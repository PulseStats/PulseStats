"""
PulseStats — real-time player statistics for Source engine servers.

The version lives here and nowhere else: the daemon reports it on `GET /api/health`, which is how the website's
footer knows what it is talking to. Bump this one string on a release.
"""

__version__ = "0.1.0"

# Where this code comes from. The footer links to it, so a fork that wants its own link changes this line.
REPOSITORY_URL = "https://github.com/Dolly132/PulseStats-Dev"

__all__ = ["__version__", "REPOSITORY_URL"]
