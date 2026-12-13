from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock


def interaction(role=10, user=789, guild=123):
    return SimpleNamespace(
        guild_id=guild,
        channel_id=456,
        user=SimpleNamespace(id=user, roles=[SimpleNamespace(id=role)]),
        response=SimpleNamespace(
            defer=AsyncMock(),
            send_message=AsyncMock(),
            send_modal=AsyncMock(),
            is_done=Mock(return_value=True),
        ),
        followup=SimpleNamespace(send=AsyncMock()),
    )
