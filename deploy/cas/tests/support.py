"""Shared test helpers: put ``src/`` on the path and build a valid env."""

from __future__ import annotations

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def valid_env(**overrides: str) -> dict[str, str]:
    env = {
        "CAS_LOGIN_URL": "https://cas.example:10443/sso/login",
        "CAS_VALIDATE_URL": "http://cas2.example:27080/sso/p3/serviceValidate",
        "TURBO_EA_CAS_PUBLIC_URL": "https://ea.example",
        "TURBO_EA_CAS_ALLOWED_DOMAINS": "corp.local",
    }
    env.update(overrides)
    return env
