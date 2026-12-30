"""
app/auth/cli.py
---------------
Creates the main administrator, or sets a new email address and password for it. Use this when
the administrator forgot the password:

    uv run python -m app.auth.cli
"""

from __future__ import annotations

import getpass
import sys

from app.auth import bootstrap, database
from app.auth.errors import AuthError


def main() -> int:
    from app.core.config import AUTH_DATABASE_URL

    try:
        bootstrap.prepare(AUTH_DATABASE_URL)
        email = input("Administrator email address: ")
        password = getpass.getpass("New password: ")
        if getpass.getpass("New password again: ") != password:
            print("The two passwords are not the same. Nothing was changed.")
            return 1
        created = bootstrap.set_administrator(email, password)
    except AuthError as exc:
        print(f"{exc} Nothing was changed.")
        return 1
    finally:
        database.close()
    print("Administrator account created." if created else "Administrator account updated.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
