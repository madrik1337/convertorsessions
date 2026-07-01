"""The neutral, client-independent representation of a logged-in session.

Every reader produces a :class:`TelegramSession`; every writer consumes one.
The only fields that are strictly required to reconstruct a working session in
another client are ``dc_id``, ``auth_key`` and ``user_id`` (the rest is
metadata that improves fidelity).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

# Production datacenter endpoints (Pyrogram storage tables PROD/TEST).
PROD_DCS = {
    1: ("149.154.175.53", 443),
    2: ("149.154.167.51", 443),
    3: ("149.154.175.100", 443),
    4: ("149.154.167.91", 443),
    5: ("91.108.56.130", 443),
    203: ("91.105.192.100", 443),
}
TEST_DCS = {
    1: ("149.154.175.10", 80),
    2: ("149.154.167.40", 80),
    3: ("149.154.175.117", 80),
}


@dataclass
class TelegramSession:
    dc_id: int
    auth_key: bytes
    user_id: Optional[int] = None
    test_mode: bool = False
    api_id: Optional[int] = None
    is_bot: bool = False

    def __post_init__(self):
        if not isinstance(self.auth_key, (bytes, bytearray)):
            raise TypeError("auth_key must be bytes")
        self.auth_key = bytes(self.auth_key)
        if len(self.auth_key) != 256:
            raise ValueError(
                "auth_key must be exactly 256 bytes, got %d" % len(self.auth_key)
            )
        if self.dc_id not in (1, 2, 3, 4, 5, 203):
            raise ValueError("dc_id out of range: %r" % (self.dc_id,))

    def server_address(self):
        table = TEST_DCS if self.test_mode else PROD_DCS
        return table.get(self.dc_id, table[2])

    def summary(self) -> str:
        return (
            "dc_id=%s user_id=%s test_mode=%s is_bot=%s api_id=%s auth_key=%s…"
            % (
                self.dc_id,
                self.user_id,
                self.test_mode,
                self.is_bot,
                self.api_id,
                self.auth_key[:8].hex(),
            )
        )
