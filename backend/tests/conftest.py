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
