"""
app/auth
--------
Sign-in, sessions, roles and permissions.

  permissions.py   what a user can be allowed to do, and the first roles
  policy.py        which permission each API route needs
  models.py        tables: roles, users, sessions
  database.py      engine and transactions
  security.py      password rules, password hashing, session tokens
  login_limiter.py limit on failed sign-ins
  accounts.py      users and roles
  sessions.py      sign in, find the user of a request, sign out
  bootstrap.py     tables, first roles and the administrator, at startup
  dependencies.py  FastAPI dependencies that protect the routes
  cli.py           set the administrator's password from a terminal

The role and account model is adapted from the auth service of Knowledge Synthesis
(https://github.com/YASHGUPTA9063/Knowledge-Synthesis, MIT License); see LICENSE-knowledge-synthesis.
"""
