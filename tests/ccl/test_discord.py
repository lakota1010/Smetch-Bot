import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from app.bot import Bot
from app.errors import UserError
from app.modules.ccl.commands import Players, Pods
from app.modules.ccl.presentation import assignment_payload
from app.modules.ccl.ui import Actions, SessionView, TextModal, show_session
from app.ui import safe
from tests.ccl.conftest import ROSTER
from tests.ccl.test_workflows import ready
from tests.helpers import interaction


async def test_commands_serialize_without_credentials(cfg, monkeypatch):
    monkeypatch.setenv("CCL_ENABLED", "true")
    monkeypatch.setenv("DISCORD_PODS_CHANNEL_ID", str(cfg.channel_id))
    monkeypatch.setenv("SPREADSHEET_URL", "https://offline.invalid/history.xlsx")
    monkeypatch.setenv("DATABASE_PATH", str(cfg.database))
    monkeypatch.setenv("CCL_SEED_PATH", str(cfg.seed))
    bot = Bot(cfg)
    bot.tree.sync = AsyncMock()
    try:
        await bot.setup_hook()
        guild = discord.Object(id=cfg.guild_id)
        bot.tree.sync.assert_awaited_once_with(guild=guild)
        assert not bot.tree.get_commands()
        commands = bot.tree.get_commands(guild=guild)
        assert all(cmd.guild_only for cmd in commands)
        payload = {cmd.name: cmd.to_dict(bot.tree) for cmd in commands}
        assert {"pods", "players", "help"} <= set(payload)
        assert all(item["contexts"] == [0] for item in payload.values())
        assert {c["name"] for c in payload["pods"]["options"]} == {
            "generate",
            "help",
            "status",
            "cancel",
            "history",
            "last",
            "stats",
            "reconcile",
            "release",
        }
        assert {c["name"] for c in payload["players"]["options"]} == {
            "lookup",
            "map",
            "pending",
            "remove",
            "export",
            "stats",
            "audit",
        }
        assert payload["help"]["options"][0]["autocomplete"]
        assert len(json.dumps([payload["pods"], payload["players"]])) < 15000
        assert not bot.intents.members and not bot.intents.message_content
    finally:
        await bot.close()


async def test_view_and_group_permissions(svc):
    view = Actions(svc, owner=789)
    assert await view.interaction_check(interaction())
    assert not await view.interaction_check(interaction(role=0))
    assert not await view.interaction_check(interaction(user=111))
    assert await view.interaction_check(interaction(role=20, user=111))
    assert not await view.interaction_check(interaction(guild=9))
    admin = Players(svc)
    with pytest.raises(UserError):
        await admin.interaction_check(interaction())
    assert await admin.interaction_check(interaction(role=20))


async def test_generate_modal_and_attachment_precheck(svc):
    group = Pods(svc)
    i = interaction()
    await group.generate.callback(group, i, week=6, trials=50, roster=None)
    modal = i.response.send_modal.call_args.args[0]
    assert isinstance(modal, TextModal)
    assert modal.field.max_length == 4000
    attachment = SimpleNamespace(filename="bad.exe", size=1, read=AsyncMock())
    with pytest.raises(UserError):
        await group.generate.callback(group, interaction(), week=6, trials=50, roster=attachment)
    attachment.read.assert_not_awaited()


async def test_resolution_pagination_search_and_stale_controls(svc, actor):
    s = await svc.start(actor, 456, 6, 50, ROSTER)
    s["data"]["historical_names"] = [f"Historical {i}" for i in range(101)]
    v = SessionView(svc, s, page=4)
    select = next(item for item in v.children if isinstance(item, discord.ui.Select))
    assert len(select.options) == 1
    assert len(v.names) == 101
    assert all(len(item.options) <= 25 for item in v.children if isinstance(item, discord.ui.Select))
    search = SessionView(svc, s, query="Historical 100")
    assert len(search.names) == 1
    await svc.resolve(actor, s["id"], s["version"], "Member    15", None)
    with pytest.raises(UserError, match="outdated"):
        await v.fresh(interaction())


async def test_draft_controls_export_and_mentions(svc, actor):
    s = await ready(svc, actor)
    s = await svc.generate(actor, s["id"], s["version"])
    i = interaction()
    await show_session(i, svc, s)
    kwargs = i.followup.send.call_args.kwargs
    assert kwargs["ephemeral"] is True
    assert not kwargs["allowed_mentions"].everyone
    assert {x.label for x in kwargs["view"].children} == {
        "Publish Pods",
        "Regenerate",
        "View Statistics",
        "Export Results",
        "Cancel",
    }
    assert "@everyone" not in safe("@everyone")
    assert len(kwargs["embed"]) < 6000


async def test_regeneration_requires_confirmation(svc, actor):
    s = await ready(svc, actor)
    s = await svc.generate(actor, s["id"], s["version"])
    view = SessionView(svc, s)
    i = interaction()
    await view.regenerate(i)
    assert "already exists" in i.followup.send.call_args.kwargs["content"]
    assert svc.repo.get(s["id"])["data"]["attempt"] == 1
    assert i.followup.send.call_args.kwargs["view"].children[0].label == "Confirm Regeneration"


def test_large_output_falls_back_to_attachment():
    names = [f"{i} " + ("*" * 75) for i in range(100)]
    s = {
        "id": "a" * 32,
        "week": 6,
        "data": {
            "roster": names,
            "resolved": {},
            "attempt": 1,
            "draft": {"pods": [names[i : i + 4] for i in range(0, 100, 4)]},
        },
    }
    payload = assignment_payload(s)
    assert len(payload["embed"]) < 6000
    assert len(payload["embed"].description) < 4096
    assert "attached" in payload["embed"].description
    assert len(payload["file"].fp.read()) > 7000


async def test_old_modal_cannot_resolve_after_cancel(svc, actor):
    s = await svc.start(actor, 456, 6, 50, ROSTER)
    view = SessionView(svc, s)
    i = interaction()
    await view.search(i)
    modal = i.response.send_modal.call_args.args[0]
    await svc.cancel(actor, s["id"], s["version"])
    with pytest.raises(UserError):
        await modal.callback(interaction(), "test")


async def test_admin_export_ephemeral(svc):
    group = Players(svc)
    i = interaction(role=20)
    assert await group.interaction_check(i)
    await group.export.callback(group, i)
    kwargs = i.followup.send.call_args.kwargs
    assert kwargs["ephemeral"] is True
    assert kwargs["file"].filename == "player-mappings.csv"


async def test_member_history_filters_unpublished(svc, actor):
    await ready(svc, actor)
    group = Pods(svc)
    i = interaction(role=0)
    await group.history.callback(group, i, week=None)
    assert i.followup.send.call_args.kwargs["content"] == "No matching history."
