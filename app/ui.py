import io
import logging
import traceback

import discord

from app.access import Actor
from app.errors import UserError

log = logging.getLogger(__name__)


def actor(interaction):
    return Actor(
        interaction.guild_id or 0,
        interaction.user.id,
        frozenset(r.id for r in getattr(interaction.user, "roles", [])),
    )


async def reply(i, **kwargs):
    kwargs.setdefault("ephemeral", True)
    kwargs.setdefault("allowed_mentions", discord.AllowedMentions.none())
    if i.response.is_done():
        return await i.followup.send(**kwargs)
    return await i.response.send_message(**kwargs)


async def report_error(i, error, *, hint=None):
    if isinstance(error, UserError):
        message = str(error)
    elif isinstance(error, discord.Forbidden):
        message = "Discord denied access. Ask an administrator to check View Channel, Send Messages, Embed Links and Attach Files."
    elif hint is None:
        message = "The command failed. Use /help to check the options or contact a bot administrator."
    else:
        message = hint(error)
    # Do not log exception text, roster data, interaction tokens or HTTP payloads.
    log.warning("Interaction failure: %s", type(error).__name__)
    if not isinstance(error, (UserError, discord.HTTPException)):
        frames = traceback.extract_tb(error.__traceback__)
        log.error("Failure locations: %s", " > ".join(f"{f.name}:{f.lineno}" for f in frames))
    try:
        await reply(i, content=safe(message)[:1900])
    except discord.HTTPException:
        log.warning("Could not deliver error response; interaction expired or inaccessible")


def safe(text):
    return discord.utils.escape_markdown(discord.utils.escape_mentions(str(text)))


def text_file(name, text):
    return discord.File(io.BytesIO(text.encode("utf-8")), filename=name)
