"""
app/core/identity.py
--------------------
Who is acting. There is no sign-in yet, so every human action (Auto-Fix steps, annotations)
is credited to one fixed user. When authentication is added, resolve the user here.
"""

CURRENT_USER = "user 1"

# Steps the backend takes on its own, e.g. Route A uploading a winning candidate automatically.
SYSTEM_ACTOR = "system"
