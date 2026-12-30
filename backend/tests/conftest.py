import socket
import sys
from pathlib import Path

import pytest

# Ensure backend root is on sys.path
backend_dir = Path(__file__).resolve().parent.parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


@pytest.fixture(autouse=True)
def _block_network(monkeypatch):
    """Tests run offline: an outbound connection (e.g. an unfaked Mistral call) fails the test."""
    real_connect = socket.socket.connect

    def guarded(self, address):
        host = str(address[0] if isinstance(address, tuple) and address else address).lower()
        if host not in _LOOPBACK and not host.startswith("127."):
            raise AssertionError(f"Test tried to reach the network ({address!r}); fake the client instead.")
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)


@pytest.fixture(autouse=True)
def _signed_in(request, monkeypatch):
    """
    Route tests call the API as an administrator. Mark a test `real_auth` to use real sign-in
    (tests/test_auth.py). Does nothing for tests that do not load the app.
    """
    main = sys.modules.get("app.main")
    if main is None or request.node.get_closest_marker("real_auth"):
        return
    from app.auth.dependencies import authenticate
    from app.auth.sessions import CurrentUser

    admin = CurrentUser(id="test", email="user 1", name="Test", role="admin", permissions=frozenset())
    monkeypatch.setitem(main.app.dependency_overrides, authenticate, lambda: admin)
