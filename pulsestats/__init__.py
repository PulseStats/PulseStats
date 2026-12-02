"""
PulseStats — real-time player statistics for Source engine servers.

The version of PulseStats - the daemon, the web API, the website and the plugins share it. Change it with
`python tools/version.py X.Y.Z` (it updates every copy; tests/test_version.py checks they agree), then tag `vX.Y.Z`:
.github/workflows/release.yml publishes the release the website's Settings page offers to install.
"""

__version__ = "1.0.18"

# Where this code comes from. The footer links to it, so a fork that wants its own link changes this line.
REPOSITORY_URL = "https://github.com/PulseStats/PulseStats"

__all__ = ["__version__", "REPOSITORY_URL"]
