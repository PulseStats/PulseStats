"""
What every test shares, imported before any of them.

A password is hashed hundreds of times by the suite (each web test creates an administrator and signs in), and the
production cost makes that slow on purpose. The tests hash with fewer rounds; nothing else changes.
"""
from pulsestats.api.web import security

PRODUCTION_ITERATIONS = security.ITERATIONS
_TEST_ITERATIONS = 2000

security.hash_password.__defaults__ = (_TEST_ITERATIONS,)        # the default was read when the function was made
security._DUMMY_HASH = security._DUMMY_HASH.replace(f"${PRODUCTION_ITERATIONS}$", f"${_TEST_ITERATIONS}$")
security.ITERATIONS = _TEST_ITERATIONS
