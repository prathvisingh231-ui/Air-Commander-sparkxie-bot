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
EXTRA_OWNERS_FILE = Path("data/extra_owners.json")

# Only these three Discord user IDs can invoke prefix commands without ",".
# No environment-variable or Discord application-owner IDs are added.
OWNER_IDS = {
    880350253239373855,
    1549994657944043663,
    1562438516187734027,
}


def _load_extra_owner_ids() -> set[int]:
    try:
        raw = json.loads(EXTRA_OWNERS_FILE.read_text(encoding="utf-8"))
        values = raw.get("extra_owners", []) if isinstance(raw, dict) else []
        return {int(value) for value in values if str(value).isdigit() and int(value) > 0}
    except (OSError, ValueError, TypeError):
        return set()

def _save_extra_owner_ids(values: set[int]) -> None:
    EXTRA_OWNERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    temp = EXTRA_OWNERS_FILE.with_suffix(".json.tmp")
    temp.write_text(json.dumps({"extra_owners": sorted(values)}, indent=2), encoding="utf-8")
    temp.replace(EXTRA_OWNERS_FILE)

def _get_extra_owner_ids() -> set[int]:
    return _load_extra_owner_ids()

def is_bot_owner_id(user_id: int) -> bool:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False
    return uid == PRIMARY_OWNER_ID or uid in _get_extra_owner_ids()

def _get_owner_ids() -> set[int]:
    return set(OWNER_IDS) | _get_extra_owner_ids()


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

    @bot.group(name="extraowner", aliases=["eo"], invoke_without_command=True)
    @commands.guild_only()
    async def extraowner_group(ctx: commands.Context):
        if ctx.author.id != PRIMARY_OWNER_ID:
            return await ctx.send("Only the primary Air Commander owner can manage extra owners.")
        await ctx.send("Use `,extraowner add @user`, `,extraowner remove @user`, or `,extraowner list`.")

    @extraowner_group.command(name="add")
    @commands.guild_only()
    async def extraowner_add(ctx: commands.Context, member: discord.Member):
        if ctx.author.id != PRIMARY_OWNER_ID:
            return await ctx.send("Only the primary Air Commander owner can add extra owners.")
        if member.bot:
            return await ctx.send("Bot accounts cannot be added as extra owners.")
        values = _get_extra_owner_ids()
        if member.id == PRIMARY_OWNER_ID or member.id in OWNER_IDS:
            return await ctx.send("That user already has a configured owner/prefixless role.")
        if member.id in values:
            return await ctx.send(f"{member.mention} is already an extra owner.")
        values.add(member.id)
        try:
            _save_extra_owner_ids(values)
        except OSError as exc:
            log.exception("Could not save extra-owner list: %s", exc)
            return await ctx.send("Could not save extra owners. Check the host's file permissions.")
        await ctx.send(f"Added {member.mention} as an extra bot owner. Restart is not required.")

    @extraowner_group.command(name="remove")
    @commands.guild_only()
    async def extraowner_remove(ctx: commands.Context, member: discord.Member):
        if ctx.author.id != PRIMARY_OWNER_ID:
            return await ctx.send("Only the primary Air Commander owner can remove extra owners.")
        values = _get_extra_owner_ids()
        if member.id not in values:
            return await ctx.send(f"{member.mention} is not an extra owner.")
        values.remove(member.id)
        try:
            _save_extra_owner_ids(values)
        except OSError as exc:
            log.exception("Could not save extra-owner list: %s", exc)
            return await ctx.send("Could not save extra owners. Check the host's file permissions.")
        await ctx.send(f"Removed {member.mention} from extra owners.")

    @extraowner_group.command(name="list")
    @commands.guild_only()
    async def extraowner_list(ctx: commands.Context):
        if ctx.author.id != PRIMARY_OWNER_ID:
            return await ctx.send("Only the primary Air Commander owner can view the extra-owner list.")
        values = sorted(_get_extra_owner_ids())
        lines = [f"- <@{uid}> (`{uid}`)" for uid in values]
        await ctx.send("\n".join(lines) if lines else "No extra owners configured.")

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
