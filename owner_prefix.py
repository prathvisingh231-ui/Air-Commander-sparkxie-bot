# ============================================================
# AIR COMMANDER — OWNER PREFIXLESS SYSTEM
# File: owner_prefix.py
# ============================================================

import json
import logging
from pathlib import Path

import discord
from discord.ext import commands

log = logging.getLogger("aircommander.owner_prefix")
PRIMARY_OWNER_ID = 1504354088538869892

# Only these three Discord user IDs can invoke prefix commands without ",".
# No environment-variable or Discord application-owner IDs are added.
OWNER_IDS = {
    880350253239373855,
    1549994657944043663,
    1562438516187734027,
}


def is_bot_owner_id(user_id: int) -> bool:
    """Return whether the ID is one of the fixed Air Commander bot owners."""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False
    return uid == PRIMARY_OWNER_ID or uid in OWNER_IDS


def _get_owner_ids() -> set[int]:
    return set(OWNER_IDS) | {PRIMARY_OWNER_ID}


def setup_owner_prefixless(bot: commands.Bot):
    """Let only the configured IDs run existing prefix commands without the comma.

    This does not register duplicate commands or bypass the permissions checks
    already attached to each command. Everyone else must keep using the normal
    comma prefix.
    """
    if getattr(bot, "_air_owner_prefixless_loaded", False):
        log.info("Owner prefixless system is already loaded.")
        return

    bot._air_owner_prefixless_loaded = True

    @bot.listen("on_message")
    async def owner_prefixless_listener(message: discord.Message):
        if message.author.bot or not message.guild:
            return

        if message.author.id not in _get_owner_ids():
            return

        text = (message.content or "").strip()
        if not text:
            return

        # Normal prefixed messages are handled by discord.py as usual.
        prefix = await bot.get_prefix(message)
        prefixes = prefix if isinstance(prefix, (list, tuple)) else [prefix]
        if any(text.startswith(p) for p in prefixes if p):
            return

        # Resolve any existing prefix command, including groups/subcommands.
        command_name = text.split(maxsplit=1)[0].lower()
        command = bot.get_command(command_name)
        if command is None:
            return

        # Reuse the existing command and its permission checks; do not duplicate it.
        ctx = await bot.get_context(message)
        if ctx.command is not None:
            return

        from discord.ext.commands.view import StringView

        ctx.command = command
        ctx.invoked_with = command_name
        ctx.prefix = ""
        ctx.view = StringView(text)
        ctx.view.skip_string(command_name)
        ctx.view.skip_ws()

        await bot.invoke(ctx)

    log.info(
        "Owner prefixless system loaded for %s configured owner IDs.",
        len(_get_owner_ids()),
    )
