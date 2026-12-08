"""Provide a signing secret for the local and CI test suites."""

import os
import secrets

os.environ.setdefault("REFRESH_JWT_SECRET", secrets.token_hex(32))
