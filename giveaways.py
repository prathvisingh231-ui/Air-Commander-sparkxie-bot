# ============================================================
# AIR COMMANDER — ADVANCED DATABASE-BACKED GIVEAWAYS
# ============================================================
# Requires:
#   - discord.py 2.5+
#   - existing db.py with init_db(), create_giveaway(),
#     join_giveaway(), get_giveaway_entries(), end_giveaway(),
#     db_fetch(), db_fetchrow(), db_execute()
#
# Prefix:
#   ,giveaway create "Nitro 1 Month" 24 1
#   ,giveaway list
#   ,giveaway end 12
#   ,giveaway reroll 12
#   ,giveaway cancel 12
#   ,giveaway entrants 12
#
# Slash:
#   /giveaway create
#   /giveaway list
#   /giveaway end
#   /giveaway reroll
#   /giveaway cancel
#   /giveaway entrants
#
# Important:
#   Giveaway state and entries are stored in PostgreSQL using the
#   existing db.py schema. No JSON files are used by this module.
# ============================================================

from __future__ import annotations

import json
import random
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

import db
import leveling

log = logging.getLogger("aircommander.giveaways")

BRAND = "Air Commander • Giveaway System"
PURPLE = discord.Color.from_rgb(88, 101, 242)
GREEN = discord.Color.green()
RED = discord.Color.red()
GOLD = discord.Color.gold()


def _json_object(value: Any) -> dict:
    """Normalize asyncpg JSON/JSONB output to a dict."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
            return decoded if isinstance(decoded, dict) else {}
        except (json.JSONDecodeError, TypeError):
            return {}
    return {}


def _json_list(value: Any) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
            return decoded if isinstance(decoded, list) else []
        except (json.JSONDecodeError, TypeError):
            return []
    return []


def _row_value(row: Any, key: str, default=None):
    try:
        value = row[key]
        return default if value is None else value
    except (KeyError, TypeError, IndexError):
        return default


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _timestamp(dt: Optional[datetime]) -> str:
    if not dt:
        return "Unknown"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return f"<t:{int(dt.timestamp())}:R>"


def _duration_text(ends_at: Optional[datetime]) -> str:
    if not ends_at:
        return "No end time"
    return _timestamp(ends_at)


def giveaway_embed(
    *,
    prize: str,
    host_id: int,
    winner_count: int,
    ends_at: Optional[datetime],
    entries: int = 0,
    requirements: Optional[dict] = None,
    status: str = "active",
    winners: Optional[list] = None,
    giveaway_id: Optional[int] = None,
    image_url: Optional[str] = None,
    thumbnail_url: Optional[str] = None,
) -> discord.Embed:
    requirements = requirements or {}
    winners = winners or []

    if status == "active":
        color = PURPLE
        title = f"🎁 {discord.utils.escape_markdown(str(prize))}"
        state = "🟢 **Status:** Active"
    elif status == "paused":
        color = discord.Color.orange()
        title = f"⏸️ {discord.utils.escape_markdown(str(prize))} — Paused"
        state = "🟠 **Status:** Paused by staff"
    elif status == "cancelled":
        color = RED
        title = f"🛑 {discord.utils.escape_markdown(str(prize))} — Cancelled"
        state = "🔴 **Status:** Cancelled"
    else:
        color = GOLD
        title = f"🏆 {discord.utils.escape_markdown(str(prize))} — Ended"
        state = "⚫ **Status:** Ended"

    description = (
        f"**Click 🎉 below to enter!**\n"
        f"🏆 **Winners:** {int(winner_count)}\n"
        f"👤 **Hosted by:** <@{int(host_id)}>\n"
        f"⏳ **Ends:** {_duration_text(ends_at)}"
    )
    if entries:
        description += f"\n👥 **Entries:** {int(entries)}"

    if requirements.get("required_role_id"):
        description += (
            f"\n🔒 **Required role:** "
            f"<@&{int(requirements['required_role_id'])}>"
        )
    if int(requirements.get("required_server_boosts", 0) or 0) > 0:
        description += "\n💎 **Server booster required:** Yes"
    if int(requirements.get("required_level", 0) or 0) > 0:
        description += f"\n📈 **Minimum level:** {int(requirements['required_level'])}"
    for key, label in (
        ("required_daily_messages", "messages in last 24h"),
        ("required_weekly_messages", "messages in last 7 days"),
        ("required_monthly_messages", "messages in last 30 days"),
        ("required_total_messages", "total messages"),
    ):
        amount = int(requirements.get(key, 0) or 0)
        if amount > 0:
            description += f"\n💬 **Minimum {label}:** {amount}"

    extra_entries = requirements.get("extra_entries", {})
    if requirements.get("bonus_role_id"):
        extra_entries = dict(extra_entries)
        extra_entries[str(requirements["bonus_role_id"])] = int(requirements.get("bonus_entries", 1))
    if extra_entries:
        lines = []
        for role_id, amount in list(extra_entries.items())[:8]:
            try:
                lines.append(f"<@&{int(role_id)}> • **{int(amount)}** extra entr{'y' if int(amount) == 1 else 'ies'}")
            except (TypeError, ValueError):
                continue
        if lines:
            description += "\n\n**✨ Extra Entries**\n" + "\n".join(lines)

    if winners:
        mentions = ", ".join(f"<@{int(uid)}>" for uid in winners)
        description += f"\n\n🎊 **Winner(s):** {mentions}"

    custom_color = requirements.get("active_color") if status in ("active", "paused") else requirements.get("end_color")
    if custom_color is not None:
        try:
            color = discord.Color(int(custom_color))
        except (TypeError, ValueError):
            pass
    if requirements.get("other_options"):
        description += f"\n\nℹ️ **Additional info:** {discord.utils.escape_markdown(str(requirements['other_options']))[:1000]}"
    for role_id in requirements.get("required_role_ids", []):
        if not requirements.get("required_role_id") or int(role_id) != int(requirements.get("required_role_id")):
            description += f"\n🔒 **Also required:** <@&{int(role_id)}>"
    embed = discord.Embed(title=title, description=description, color=color)
    embed.set_footer(
        text=f"{BRAND} • ID: {giveaway_id if giveaway_id is not None else 'pending'}"
    )
    if image_url:
        embed.set_image(url=image_url)
    if thumbnail_url:
        embed.set_thumbnail(url=thumbnail_url)
    embed.timestamp = _utcnow()
    return embed


class GiveawayJoinButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label="Enter Giveaway",
            emoji="🎉",
            style=discord.ButtonStyle.success,
            custom_id="aircommander:giveaway:enter:v1",
        )

    async def callback(self, interaction: discord.Interaction):
        cog: GiveawayCog = self.view.cog  # type: ignore[attr-defined]
        await cog.handle_entry(interaction)


class GiveawayEditModal(discord.ui.Modal, title="Edit Giveaway"):
    prize = discord.ui.TextInput(label="Prize", max_length=200)
    winners = discord.ui.TextInput(label="Number of winners (1–25)", max_length=2)
    duration_hours = discord.ui.TextInput(label="Remaining duration in hours (1–720)", max_length=3)

    def __init__(self, cog: "GiveawayCog", giveaway_id: int, row: Any):
        super().__init__(timeout=300)
        self.cog = cog
        self.giveaway_id = int(giveaway_id)
        self.prize.default = str(_row_value(row, "prize", "Giveaway"))[:200]
        self.winners.default = str(_row_value(row, "winner_count", 1))
        ends_at = _row_value(row, "ends_at")
        remaining = max(1, int(((ends_at or _utcnow()) - _utcnow()).total_seconds() // 3600) + 1)
        self.duration_hours.default = str(min(720, remaining))

    async def on_submit(self, interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Use this in the server.", ephemeral=True)
            return
        if not (interaction.user.guild_permissions.manage_guild or interaction.user.guild_permissions.manage_messages or interaction.user.guild_permissions.administrator):
            await interaction.response.send_message("You need Manage Server or Manage Messages.", ephemeral=True)
            return
        try:
            prize = str(self.prize.value).strip()
            winners = int(self.winners.value)
            hours = int(self.duration_hours.value)
            if not prize or not 1 <= winners <= 25 or not 1 <= hours <= 720:
                raise ValueError
        except ValueError:
            await interaction.response.send_message("Invalid values. Prize is required, winners 1–25, duration 1–720 hours.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        ok = await self.cog.update_giveaway(self.giveaway_id, prize=prize, winner_count=winners, ends_at=_utcnow() + timedelta(hours=hours), guild_id=interaction.guild.id)
        await interaction.followup.send("Giveaway updated." if ok else "Could not update this giveaway.", ephemeral=True)


class GiveawayManageButton(discord.ui.Button):
    def __init__(self, cog: "GiveawayCog", action: str):
        labels = {"edit": ("Edit", "✏️", discord.ButtonStyle.secondary), "pause": ("Pause / Resume", "⏯️", discord.ButtonStyle.primary), "end": ("End", "⏹️", discord.ButtonStyle.danger)}
        label, emoji, style = labels[action]
        super().__init__(label=label, emoji=emoji, style=style, custom_id=f"aircommander:giveaway:manage:{action}:v1")
        self.cog = cog
        self.action = action

    async def callback(self, interaction: discord.Interaction):
        await self.cog.handle_manage_button(interaction, self.action)


class GiveawayView(discord.ui.View):
    """Persistent participant entry and staff management controls."""

    def __init__(self, cog: "GiveawayCog", *, ended: bool = False):
        super().__init__(timeout=None)
        self.cog = cog
        if not ended:
            self.add_item(GiveawayJoinButton())
            self.add_item(GiveawayManageButton(cog, "edit"))
            self.add_item(GiveawayManageButton(cog, "pause"))
            self.add_item(GiveawayManageButton(cog, "end"))


class GiveawayCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._closing_ids: set[int] = set()
        self.expiry_worker.start()

    async def cog_load(self):
        # A persistent view has no per-message state; each click resolves
        # its giveaway from the message_id stored in PostgreSQL.
        self.bot.add_view(GiveawayView(self))

    def cog_unload(self):
        self.expiry_worker.cancel()

    async def _fetch_giveaway(self, giveaway_id: int):
        return await db.db_fetchrow(
            "SELECT * FROM giveaways WHERE id=$1",
            int(giveaway_id),
        )

    async def _fetch_by_message(self, message_id: int):
        return await db.db_fetchrow(
            "SELECT * FROM giveaways WHERE message_id=$1",
            int(message_id),
        )

    async def _send_winner_dm(self, row: Any, user_id: int, *, all_winners=None, reroll: bool = False):
        """Send the same clear winner notice to each newly selected winner."""
        giveaway_id = int(_row_value(row, "id", 0))
        guild_id = int(_row_value(row, "guild_id", 0))
        host_id = int(_row_value(row, "host_id", 0))
        prize = str(_row_value(row, "prize", "Giveaway"))
        guild = self.bot.get_guild(guild_id)
        if guild is None:
            try:
                guild = await self.bot.fetch_guild(guild_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                guild = None
        try:
            user = self.bot.get_user(int(user_id)) or await self.bot.fetch_user(int(user_id))
            winner_list = all_winners or [int(user_id)]
            requirements = _json_object(_row_value(row, "requirements", {}))
            custom_dm = str(requirements.get("winners_dm_message") or "").strip()
            custom_dm = custom_dm.replace("{prize}", prize).replace("{server}", guild.name if guild else "the server").replace("{giveaway_id}", str(giveaway_id))
            custom_section = f"\n\n**Host's message:**\n{discord.utils.escape_markdown(custom_dm[:1000])}" if custom_dm else ""
            embed = discord.Embed(
                title="🎉 You won a giveaway!",
                description=(
                    f"Congratulations <@{int(user_id)}>! You won **{discord.utils.escape_markdown(prize)}**.\n\n"
                    f"🎁 **Hosted by:** <@{host_id}>\n"
                    f"🌐 **Server:** {guild.name if guild else 'Discord server'}\n"
                    f"🆔 **Giveaway ID:** `{giveaway_id}`"
                    f"{custom_section}"
                ),
                color=GOLD,
            )
            embed.set_footer(text=f"{BRAND} • Giveaway ID: {giveaway_id}")
            await user.send(embed=embed)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            log.info("Could not DM giveaway winner %s for giveaway %s", user_id, giveaway_id)

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent):
        """Cancel a giveaway if its original giveaway panel is deleted."""
        try:
            row = await self._fetch_by_message(int(payload.message_id))
            if not row or str(_row_value(row, "status", "active")) not in ("active", "paused"):
                return
            giveaway_id = int(_row_value(row, "id", 0))
            await db.db_execute(
                "UPDATE giveaways SET status='cancelled' WHERE id=$1 AND status IN ('active','paused')",
                giveaway_id,
            )
            channel_id = int(_row_value(row, "channel_id", 0) or 0)
            channel = self.bot.get_channel(channel_id) if channel_id else None
            if channel is None and channel_id:
                try:
                    channel = await self.bot.fetch_channel(channel_id)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    channel = None
            if channel:
                await channel.send(
                    f"🛑 Giveaway **#{giveaway_id} — {discord.utils.escape_markdown(str(_row_value(row, 'prize', 'Giveaway')))}** was automatically cancelled because its giveaway panel was deleted."
                )
            log.info("Auto-cancelled giveaway %s after panel message %s was deleted", giveaway_id, payload.message_id)
        except Exception:
            log.exception("Failed to auto-cancel deleted giveaway panel message %s", payload.message_id)

    async def _fetch_active(self, guild_id: Optional[int] = None):
        if guild_id is None:
            return await db.db_fetch(
                "SELECT * FROM giveaways WHERE status='active' ORDER BY ends_at ASC NULLS LAST"
            )
        return await db.db_fetch(
            """SELECT * FROM giveaways
               WHERE guild_id=$1 AND status='active'
               ORDER BY ends_at ASC NULLS LAST""",
            int(guild_id),
        )

    async def _entry_count(self, giveaway_id: int) -> int:
        value = await db.db_fetchval(
            "SELECT COUNT(*) FROM giveaway_entries WHERE giveaway_id=$1",
            int(giveaway_id),
        )
        return int(value or 0)

    async def _edit_giveaway_message(self, row: Any, *, status: str, winners=None):
        channel_id = _row_value(row, "channel_id")
        message_id = _row_value(row, "message_id")
        if not channel_id or not message_id:
            return

        channel = self.bot.get_channel(int(channel_id))
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(int(channel_id))
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return

        try:
            message = await channel.fetch_message(int(message_id))
        except (AttributeError, discord.NotFound, discord.Forbidden, discord.HTTPException):
            return

        requirements = _json_object(_row_value(row, "requirements", {}))
        count = await self._entry_count(int(_row_value(row, "id", 0)))
        embed = giveaway_embed(
            prize=_row_value(row, "prize", "Giveaway"),
            host_id=int(_row_value(row, "host_id", self.bot.user.id if self.bot.user else 0)),
            winner_count=int(_row_value(row, "winner_count", 1)),
            ends_at=_row_value(row, "ends_at"),
            entries=count,
            requirements=requirements,
            status=status,
            winners=winners or [],
            giveaway_id=int(_row_value(row, "id", 0)),
            image_url=requirements.get("image_url"),
            thumbnail_url=requirements.get("thumbnail_url"),
        )
        view = GiveawayView(self) if status in ("active", "paused") else None
        try:
            await message.edit(embed=embed, view=view)
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            log.warning("Could not update giveaway message id=%s", message_id)

    async def handle_manage_button(self, interaction: discord.Interaction, action: str):
        if not interaction.guild or not interaction.message:
            await interaction.response.send_message("This control only works in a server.", ephemeral=True)
            return
        member = interaction.user
        if not isinstance(member, discord.Member) or not (member.guild_permissions.manage_guild or member.guild_permissions.manage_messages or member.guild_permissions.administrator):
            await interaction.response.send_message("Only staff with Manage Server or Manage Messages can use these controls.", ephemeral=True)
            return
        row = await self._fetch_by_message(interaction.message.id)
        if not row or int(_row_value(row, "guild_id", 0)) != interaction.guild.id:
            await interaction.response.send_message("Giveaway not found.", ephemeral=True)
            return
        gid = int(_row_value(row, "id", 0))
        status = str(_row_value(row, "status", "active"))
        if action == "edit":
            if status not in ("active", "paused"):
                await interaction.response.send_message("Only active or paused giveaways can be edited.", ephemeral=True)
                return
            await interaction.response.send_modal(GiveawayEditModal(self, gid, row))
        elif action == "end":
            if status not in ("active", "paused"):
                await interaction.response.send_message("This giveaway is not active.", ephemeral=True)
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            ok = await self.finish_giveaway(gid, force=True)
            await interaction.followup.send("Giveaway ended." if ok else "Could not end giveaway.", ephemeral=True)
        elif action == "pause":
            if status == "active":
                await db.db_execute("UPDATE giveaways SET status='paused' WHERE id=$1 AND status='active'", gid)
                updated = await self._fetch_giveaway(gid) or row
                await self._edit_giveaway_message(updated, status="paused")
                await interaction.response.send_message("Giveaway paused. Press Pause / Resume again to resume.", ephemeral=True)
            elif status == "paused":
                await db.db_execute("UPDATE giveaways SET status='active' WHERE id=$1 AND status='paused'", gid)
                updated = await self._fetch_giveaway(gid) or row
                await self._edit_giveaway_message(updated, status="active")
                await interaction.response.send_message("Giveaway resumed.", ephemeral=True)
            else:
                await interaction.response.send_message("This giveaway has already ended.", ephemeral=True)

    async def update_giveaway(self, giveaway_id: int, *, prize: str, winner_count: int, ends_at: datetime, guild_id: int) -> bool:
        row = await self._fetch_giveaway(giveaway_id)
        if not row or int(_row_value(row, "guild_id", 0)) != int(guild_id) or _row_value(row, "status", "active") not in ("active", "paused"):
            return False
        await db.db_execute("UPDATE giveaways SET prize=$2, winner_count=$3, ends_at=$4 WHERE id=$1", int(giveaway_id), prize, int(winner_count), ends_at)
        updated = await self._fetch_giveaway(giveaway_id) or row
        await self._edit_giveaway_message(updated, status=str(_row_value(updated, "status", "active")))
        return True

    async def _get_templates(self, guild_id: int) -> dict:
        value = await db.get_guild_data(int(guild_id), "giveaway_templates", {})
        return value if isinstance(value, dict) else {}

    async def handle_entry(self, interaction: discord.Interaction):
        if not interaction.guild or not interaction.user:
            await interaction.response.send_message(
                "Giveaways can only be entered inside a server.", ephemeral=True
            )
            return

        if not interaction.message:
            await interaction.response.send_message(
                "I couldn't identify this giveaway message.", ephemeral=True
            )
            return

        # Acknowledge immediately so DB/requirements checks cannot trigger
        # Discord's 3-second "This interaction failed" timeout.
        await interaction.response.defer(ephemeral=True, thinking=True)

        try:
            row = await self._fetch_by_message(interaction.message.id)
        except Exception:
            log.exception("Database error while loading giveaway for entry")
            await interaction.followup.send(
                "The giveaway database is temporarily unavailable. Please try again.",
                ephemeral=True,
            )
            return

        if not row:
            await interaction.followup.send(
                "This giveaway isn't registered in the database.", ephemeral=True
            )
            return

        giveaway_id = int(_row_value(row, "id", 0))
        if _row_value(row, "status", "active") != "active":
            await interaction.followup.send(
                "This giveaway has already ended or been cancelled.", ephemeral=True
            )
            return

        ends_at = _row_value(row, "ends_at")
        if ends_at and ends_at <= _utcnow():
            await interaction.followup.send(
                "This giveaway has ended. The winner draw is being processed.",
                ephemeral=True,
            )
            await self.finish_giveaway(giveaway_id)
            return

        if interaction.user.bot:
            await interaction.followup.send(
                "Bots cannot enter giveaways.", ephemeral=True
            )
            return

        requirements = _json_object(_row_value(row, "requirements", {}))
        member = interaction.user
        if not isinstance(member, discord.Member):
            try:
                member = await interaction.guild.fetch_member(interaction.user.id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                await interaction.followup.send("I couldn't verify your server membership. Please try again.", ephemeral=True)
                return

        member_role_ids = {role.id for role in member.roles}
        bypass_ids = {int(x) for x in requirements.get("requirement_bypass_role_ids", [])}
        bypass = bool(member_role_ids.intersection(bypass_ids) or member.guild_permissions.administrator)
        if not bypass:
            required_ids = {int(x) for x in requirements.get("required_role_ids", [])}
            if not required_ids and requirements.get("required_role_id"):
                required_ids.add(int(requirements["required_role_id"]))
            missing = required_ids - member_role_ids
            if missing:
                await interaction.followup.send(
                    "You need these role(s) to enter: " + ", ".join(f"<@&{rid}>" for rid in sorted(missing)),
                    ephemeral=True,
                )
                return
            min_boosts = int(requirements.get("required_server_boosts", 0) or 0)
            if min_boosts > 0 and member.premium_since is None:
                await interaction.followup.send("You must be a server booster to enter this giveaway.", ephemeral=True)
                return
            # Discord's supported bot API does not expose a reliable per-member server-tag status.
            # Keep this option saved, but do not block every entrant when it is enabled.
            try:
                level_keys = (
                    "required_level", "required_daily_messages", "required_weekly_messages",
                    "required_monthly_messages", "required_total_messages",
                )
                if not any(int(requirements.get(key, 0) or 0) > 0 for key in level_keys):
                    level_config = None
                else:
                    level_config = leveling.guild_config(interaction.guild.id)
                if level_config is not None:
                    level_user = leveling.user_data(level_config, member.id)
                    stats = leveling.get_message_stats(level_user)
                    current_level = leveling.calculate_level(int(level_user.get("xp", 0)))[0]
                    checks = (
                        ("required_level", current_level, "level"),
                        ("required_daily_messages", int(stats.get("today", 0)), "messages in the last 24 hours"),
                        ("required_weekly_messages", int(stats.get("week", 0)), "messages in the last 7 days"),
                        ("required_monthly_messages", int(stats.get("month", 0)), "messages in the last 30 days"),
                        ("required_total_messages", int(stats.get("all", level_user.get("messages", 0))), "total messages"),
                    )
                    for key, actual, label in checks:
                        required = int(requirements.get(key, 0) or 0)
                        if required > actual:
                            await interaction.followup.send(
                                f"You need at least **{required} {label}** to enter. Your current count is **{actual}**.",
                                ephemeral=True,
                            )
                            return
            except Exception:
                log.exception("Could not verify giveaway leveling/message requirements")
                await interaction.followup.send(
                    "I couldn't verify giveaway requirements right now. Please try again shortly.",
                    ephemeral=True,
                )
                return

        try:
            existing = await db.db_fetchval(
                """SELECT EXISTS(
                       SELECT 1 FROM giveaway_entries
                       WHERE giveaway_id=$1 AND user_id=$2
                   )""",
                giveaway_id,
                interaction.user.id,
            )
            if existing:
                await interaction.followup.send(
                    "You're already entered in this giveaway. Good luck! 🍀",
                    ephemeral=True,
                )
                return

            await db.join_giveaway(giveaway_id, interaction.user.id)
            count = await self._entry_count(giveaway_id)
            await interaction.followup.send(
                f"🎉 You're entered in **{discord.utils.escape_markdown(str(_row_value(row, 'prize', 'this giveaway')))}**! "
                f"Current entries: **{count}**.",
                ephemeral=True,
            )
            await self._edit_giveaway_message(row, status="active")
        except Exception:
            log.exception("Database error while registering giveaway entry")
            await interaction.followup.send(
                "I couldn't save your entry. Please try again in a moment.",
                ephemeral=True,
            )

    @tasks.loop(seconds=20)
    async def expiry_worker(self):
        try:
            rows = await self._fetch_active()
            now = _utcnow()
            for row in rows or []:
                ends_at = _row_value(row, "ends_at")
                if ends_at and ends_at <= now:
                    giveaway_id = int(_row_value(row, "id", 0))
                    if giveaway_id:
                        await self.finish_giveaway(giveaway_id)
        except Exception:
            # Database may still be initializing when the bot first comes online.
            log.exception("Giveaway expiry worker encountered an error")

    @expiry_worker.before_loop
    async def before_expiry_worker(self):
        await self.bot.wait_until_ready()

    async def _pick_winners(self, row: Any, *, exclude_ids=None) -> list[int]:
        giveaway_id = int(_row_value(row, "id", 0))
        guild_id = int(_row_value(row, "guild_id", 0))
        requirements = _json_object(_row_value(row, "requirements", {}))
        required_role_id = requirements.get("required_role_id")
        bonus_role_id = requirements.get("bonus_role_id")
        bonus_entries = max(1, min(100, int(requirements.get("bonus_entries", 1))))
        extra_entries_map = {int(k): max(1, min(100, int(v))) for k, v in requirements.get("extra_entries", {}).items()}
        excluded = {int(uid) for uid in (exclude_ids or [])}

        entries = await db.get_giveaway_entries(giveaway_id)
        guild = self.bot.get_guild(guild_id)
        if guild is None:
            try:
                guild = await self.bot.fetch_guild(guild_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return []

        weighted_pool: list[int] = []
        for entry in entries or []:
            user_id = int(_row_value(entry, "user_id", 0))
            if not user_id or user_id in excluded:
                continue

            member = guild.get_member(user_id)
            if member is None:
                try:
                    member = await guild.fetch_member(user_id)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    # Do not pick users who have left the server.
                    continue

            role_ids = {role.id for role in member.roles}
            required_role_ids = {int(x) for x in requirements.get("required_role_ids", [])}
            if not required_role_ids and required_role_id:
                required_role_ids.add(int(required_role_id))
            bypass_role_ids = {int(x) for x in requirements.get("requirement_bypass_role_ids", [])}
            has_bypass = bool(role_ids.intersection(bypass_role_ids) or member.guild_permissions.administrator)
            if not has_bypass and not required_role_ids.issubset(role_ids):
                continue
            if int(requirements.get("required_server_boosts", 0) or 0) > 0 and member.premium_since is None:
                continue
            role_weights = [weight for role_id, weight in extra_entries_map.items() if role_id in role_ids]
            if bonus_role_id and int(bonus_role_id) in role_ids:
                role_weights.append(bonus_entries)
            weight = max(role_weights) if role_weights else 1
            weighted_pool.extend([user_id] * weight)

        if not weighted_pool:
            return []

        winners: list[int] = []
        while weighted_pool and len(winners) < int(_row_value(row, "winner_count", 1)):
            winner_id = random.choice(weighted_pool)
            if winner_id not in winners:
                winners.append(winner_id)
                # Remove all tickets belonging to the selected winner so they
                # cannot win multiple slots in the same giveaway.
                weighted_pool = [uid for uid in weighted_pool if uid != winner_id]
        return winners

    async def finish_giveaway(self, giveaway_id: int, *, force: bool = False):
        giveaway_id = int(giveaway_id)
        if giveaway_id in self._closing_ids:
            return False
        self._closing_ids.add(giveaway_id)
        try:
            row = await self._fetch_giveaway(giveaway_id)
            if not row or _row_value(row, "status", "active") not in (("active", "paused") if force else ("active",)):
                return False
            ends_at = _row_value(row, "ends_at")
            if not force and ends_at and ends_at > _utcnow():
                return False

            winners = await self._pick_winners(row)
            requirements = _json_object(_row_value(row, "requirements", {}))
            guild_id = int(_row_value(row, "guild_id", 0))
            guild = self.bot.get_guild(guild_id)
            if guild is None:
                try:
                    guild = await self.bot.fetch_guild(guild_id)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    guild = None
            winner_role_ids = [int(x) for x in requirements.get("winner_role_ids", [])]
            if guild and winner_role_ids:
                roles = [guild.get_role(role_id) for role_id in winner_role_ids]
                roles = [role for role in roles if role is not None]
                for user_id in winners:
                    try:
                        member = guild.get_member(int(user_id)) or await guild.fetch_member(int(user_id))
                        if roles:
                            await member.add_roles(*roles, reason=f"Won giveaway #{giveaway_id}")
                    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                        log.warning("Could not grant giveaway winner roles for user %s", user_id)
            await db.end_giveaway(giveaway_id, winners)
            # Reload so the status/winner data is consistent with PostgreSQL.
            updated = await self._fetch_giveaway(giveaway_id) or row
            await self._edit_giveaway_message(updated, status="ended", winners=winners)

            channel_id = _row_value(updated, "channel_id")
            if channel_id:
                channel = self.bot.get_channel(int(channel_id))
                if channel is None:
                    try:
                        channel = await self.bot.fetch_channel(int(channel_id))
                    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                        channel = None
                if channel:
                    prize = str(_row_value(updated, "prize", "Giveaway prize"))
                    host_id = int(_row_value(updated, "host_id", 0) or 0)
                    claim_seconds = int(requirements.get("claim_time_seconds", 86400) or 86400)
                    claim_hours = max(1, claim_seconds // 3600)
                    result_embed = discord.Embed(
                        title="Congratulations!",
                        description=(
                            f"{', '.join(f'<@{int(uid)}>' for uid in winners)} won "
                            f"**{discord.utils.escape_markdown(prize)}**!"
                            if winners else
                            f"The giveaway for **{discord.utils.escape_markdown(prize)}** ended, "
                            "but no eligible entrants were found."
                        ),
                        color=GOLD,
                    )
                    result_embed.add_field(
                        name="Hosted by",
                        value=f"<@{host_id}>" if host_id else "Unknown",
                        inline=True,
                    )
                    if winners:
                        result_embed.add_field(name="Claim window", value=f"{claim_hours} hour(s)", inline=True)
                        result_embed.add_field(
                            name="Reroll Command",
                            value=f"/giveaway reroll • ID: {giveaway_id}",
                            inline=False,
                        )
                    result_embed.set_footer(text=f"{BRAND} • Giveaway ID: {giveaway_id}")
                    result_view = discord.ui.View(timeout=None)
                    source_message_id = _row_value(updated, "message_id")
                    if source_message_id:
                        result_view.add_item(discord.ui.Button(
                            label="Giveaway Message",
                            style=discord.ButtonStyle.link,
                            url=f"https://discord.com/channels/{guild_id}/{int(channel_id)}/{int(source_message_id)}",
                        ))
                    try:
                        await channel.send(embed=result_embed, view=result_view if result_view.children else None)
                    except (discord.Forbidden, discord.HTTPException):
                        log.warning("Could not announce winners for giveaway %s", giveaway_id)
                    if winners:
                        for user_id in winners:
                            await self._send_winner_dm(updated, int(user_id), all_winners=winners)
            return True
        except Exception:
            log.exception("Failed to finish giveaway id=%s", giveaway_id)
            return False
        finally:
            self._closing_ids.discard(giveaway_id)

    async def _require_manager(self, ctx: commands.Context) -> bool:
        if not ctx.guild:
            await ctx.send("This command can only be used in a server.")
            return False
        if not isinstance(ctx.author, discord.Member):
            await ctx.send("I couldn't verify your server permissions.")
            return False
        if not (
            ctx.author.guild_permissions.manage_guild
            or ctx.author.guild_permissions.manage_messages
            or ctx.author.guild_permissions.administrator
        ):
            await ctx.send("❌ You need **Manage Server** or **Manage Messages** to manage giveaways.")
            return False
        return True

    @commands.hybrid_group(name="giveaway", aliases=["giveaways", "gaw"], invoke_without_command=True)
    async def giveaway(self, ctx: commands.Context):
        embed = discord.Embed(
            title="✈️ Air Commander Giveaway System",
            description=(
                "**Available commands**\n"
                "`/giveaway create` — create a giveaway\n"
                "`/giveaway list` — list active giveaways\n"
                "`/giveaway end` — end one now\n"
                "`/giveaway reroll` — choose new winner(s)\n"
                "`/giveaway cancel` — cancel one\n"
                "`/giveaway entrants` — show entry count/list\n\n"
                "Prefix examples: `,giveaway list`, `,giveaway end 12`"
            ),
            color=PURPLE,
        )
        embed.set_footer(text=BRAND)
        await ctx.send(embed=embed)

    @giveaway.command(name="create", description="Create an advanced giveaway")
    @app_commands.describe(
        prize="Prize for the giveaway",
        duration="Duration: 1h, 2d, 12h or Discord timestamp <t:...:R>",
        winners="Number of winners (1–25)",
        required_roles="Role mentions or IDs, comma-separated; all are required",
        required_server_boosts="Require current boosting (0 disables; Discord cannot verify per-user boost count)",
        require_server_tag="Save a server-tag requirement flag; Discord bot API cannot verify this per member",
        required_level="Minimum Air Commander level required",
        required_daily_messages="Minimum messages today",
        required_weekly_messages="Minimum messages this week",
        required_monthly_messages="Minimum messages this month",
        required_total_messages="Minimum total messages",
        requirement_bypass_roles="Roles allowed to bypass all entry requirements",
        color="Active embed color as hex, e.g. #5865F2",
        end_color="Ended embed color as hex, e.g. #2ECC71",
        other_options="Optional extra notes/settings to show in the giveaway",
        use_template="Saved giveaway template name",
        channel="Channel where giveaway will be posted",
        host="Member shown as the giveaway host",
        extra_entries="Role bonus entries, e.g. @VIP:2, @Booster:3",
        giveaway_create_message="Message sent after the giveaway is created",
        giveaway_winner_roles="Role mentions or IDs granted to winners, comma-separated",
        claim_time="Claim window announced to winners, e.g. 24h or 2d; auto-reroll claim button is not implemented yet",
        giveaway_winners_dm_message="DM sent to winners (use {prize}, {server}, {giveaway_id})",
        image="Optional image URL (HTTPS)",
        thumbnail="Optional thumbnail URL (HTTPS)",
    )
    async def giveaway_create(
        self,
        ctx: commands.Context,
        prize: str = "Giveaway",
        duration: str = "24h",
        winners: app_commands.Range[int, 1, 25] = 1,
        required_roles: Optional[str] = None,
        required_server_boosts: app_commands.Range[int, 0, 1000] = 0,
        require_server_tag: bool = False,
        required_level: app_commands.Range[int, 0, 200] = 0,
        required_daily_messages: app_commands.Range[int, 0, 1000000] = 0,
        required_weekly_messages: app_commands.Range[int, 0, 1000000] = 0,
        required_monthly_messages: app_commands.Range[int, 0, 1000000] = 0,
        required_total_messages: app_commands.Range[int, 0, 100000000] = 0,
        requirement_bypass_roles: Optional[str] = None,
        color: str = "#5865F2",
        end_color: str = "#2ECC71",
        other_options: Optional[str] = None,
        use_template: Optional[str] = None,
        channel: Optional[discord.TextChannel] = None,
        host: Optional[discord.Member] = None,
        extra_entries: Optional[str] = None,
        giveaway_create_message: Optional[str] = None,
        giveaway_winner_roles: Optional[str] = None,
        claim_time: str = "24h",
        giveaway_winners_dm_message: Optional[str] = None,
        image: Optional[str] = None,
        thumbnail: Optional[str] = None,
    ):
        if not await self._require_manager(ctx):
            return
        template = use_template
        if template and ctx.guild:
            try:
                saved_templates = await self._get_templates(ctx.guild.id)
                saved = saved_templates.get(template.strip().lower())
            except Exception:
                saved = None
            if not saved:
                await ctx.send("Template not found. Use /template list.")
                return
            required_roles = required_roles or (f"<@&{saved['required_role_id']}>" if saved.get("required_role_id") else None)
            extra_entries = extra_entries or (f"<@&{saved['bonus_role_id']}>:{saved.get('bonus_entries', 2)}" if saved.get("bonus_role_id") else None)
            image = image or saved.get("image_url")
            thumbnail = thumbnail or saved.get("thumbnail_url")
            if prize == "Giveaway" and saved.get("prize"):
                prize = saved["prize"]
            if int(winners) == 1 and saved.get("winners"):
                winners = int(saved["winners"])
            if duration == "24h" and saved.get("duration_hours"):
                duration = f"{int(saved['duration_hours'])}h"

        prize = prize.strip()
        if not prize or len(prize) > 200:
            await ctx.send("Prize must be between 1 and 200 characters.")
            return
        if not ctx.guild:
            await ctx.send("Use this command in a server.")
            return
        try:
            def parse_duration(value):
                value = str(value).strip().lower()
                match = re.fullmatch(r"(\d+)(m|h|d|w)", value)
                if match:
                    amount, unit = int(match.group(1)), match.group(2)
                    seconds = amount * {"m": 60, "h": 3600, "d": 86400, "w": 604800}[unit]
                    if 60 <= seconds <= 30 * 86400:
                        return _utcnow() + timedelta(seconds=seconds)
                match = re.fullmatch(r"<t:(\d{9,12})(?::[tTdDfFR])?>", value)
                if match:
                    target = datetime.fromtimestamp(int(match.group(1)), timezone.utc)
                    if _utcnow() < target <= _utcnow() + timedelta(days=30):
                        return target
                raise ValueError("Duration must be 1m, 2h, 1d, 1w or a future Discord timestamp within 30 days.")
            ends_at = parse_duration(duration)
            claim_match = re.fullmatch(r"(\d+)(m|h|d)", str(claim_time).strip().lower())
            if not claim_match or not 1 <= int(claim_match.group(1)) <= 30:
                raise ValueError("Claim time must be 1m–30d, e.g. 24h.")
            claim_seconds = int(claim_match.group(1)) * {"m": 60, "h": 3600, "d": 86400}[claim_match.group(2)]

            def parse_ids(value):
                ids = []
                for token in re.findall(r"\d{15,22}", str(value or "")):
                    if int(token) not in ids:
                        ids.append(int(token))
                return ids

            required_role_ids = parse_ids(required_roles)
            bypass_role_ids = parse_ids(requirement_bypass_roles)
            winner_role_ids = parse_ids(giveaway_winner_roles)
            bonus_map = {}
            for item in re.split(r"[,;]", str(extra_entries or "")):
                if not item.strip():
                    continue
                bits = item.split(":", 1)
                role_ids = parse_ids(bits[0])
                if role_ids:
                    try:
                        bonus_map[str(role_ids[0])] = max(1, min(100, int(bits[1].strip()))) if len(bits) > 1 else 2
                    except ValueError:
                        raise ValueError("Extra entries format: @Role:2, @AnotherRole:3")

            def parse_color(value, fallback):
                raw = str(value or fallback).strip().lstrip("#")
                if not re.fullmatch(r"[0-9a-fA-F]{6}", raw):
                    raise ValueError("Colors must be six-digit hex values, e.g. #5865F2.")
                return int(raw, 16)

            active_color = parse_color(color, "#5865F2")
            ended_color = parse_color(end_color, "#2ECC71")
            final_image_url = str(image).strip() if image else None
            final_thumbnail_url = str(thumbnail).strip() if thumbnail else None
            for url in (final_image_url, final_thumbnail_url):
                if url and (not url.startswith("https://") or len(url) > 1000):
                    raise ValueError("Image and thumbnail must be HTTPS URLs.")
        except (ValueError, TypeError) as exc:
            await ctx.send(f"❌ {exc}")
            return

        host_member = host or ctx.author
        requirements = {
            "required_role_ids": required_role_ids,
            "required_role_id": required_role_ids[0] if required_role_ids else None,
            "required_server_boosts": int(required_server_boosts),
            "require_server_tag": bool(require_server_tag),
            "required_level": int(required_level),
            "required_daily_messages": int(required_daily_messages),
            "required_weekly_messages": int(required_weekly_messages),
            "required_monthly_messages": int(required_monthly_messages),
            "required_total_messages": int(required_total_messages),
            "requirement_bypass_role_ids": bypass_role_ids,
            "active_color": active_color,
            "end_color": ended_color,
            "other_options": str(other_options or "")[:1000],
            "extra_entries": bonus_map,
            "winner_role_ids": winner_role_ids,
            "claim_time_seconds": claim_seconds,
            "winners_dm_message": str(giveaway_winners_dm_message or "")[:1800],
            "create_message": str(giveaway_create_message or "")[:1800],
            "image_url": final_image_url,
            "thumbnail_url": final_thumbnail_url,
        }
        target_channel = channel or ctx.channel
        if not isinstance(target_channel, (discord.TextChannel, discord.Thread)):
            await ctx.send("Please select a text channel for the giveaway.")
            return

        # Send the visible message first to get its message_id, then persist
        # its identifiers and settings in PostgreSQL.
        preview = giveaway_embed(
            prize=prize,
            host_id=host_member.id,
            winner_count=int(winners),
            ends_at=ends_at,
            entries=0,
            requirements=requirements,
            status="active",
            giveaway_id=None,
            image_url=final_image_url,
            thumbnail_url=final_thumbnail_url,
        )
        message = await target_channel.send(embed=preview, view=GiveawayView(self))
        try:
            row = await db.create_giveaway(
                guild_id=ctx.guild.id,
                channel_id=target_channel.id,
                message_id=message.id,
                host_id=host_member.id,
                prize=prize,
                winner_count=int(winners),
                ends_at=ends_at,
                requirements=requirements,
            )
            if not row:
                raise RuntimeError("db.create_giveaway did not return a row")
            giveaway_id = int(_row_value(row, "id", 0))
            embed = giveaway_embed(
                prize=prize,
                host_id=host_member.id,
                winner_count=int(winners),
                ends_at=ends_at,
                entries=0,
                requirements=requirements,
                giveaway_id=giveaway_id,
                image_url=final_image_url,
                thumbnail_url=final_thumbnail_url,
            )
            await message.edit(embed=embed, view=GiveawayView(self))
            create_text = requirements.get("create_message") or "✅ Giveaway created! ID: `{giveaway_id}` • Ends {ends_at}"
            create_text = create_text.replace("{giveaway_id}", str(giveaway_id)).replace("{prize}", prize).replace("{ends_at}", _timestamp(ends_at))
            await ctx.send(create_text)
        except Exception:
            log.exception("Could not save new giveaway to PostgreSQL")
            try:
                await message.delete()
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass
            await ctx.send(
                "❌ I couldn't save the giveaway in PostgreSQL, so I removed its panel. "
                "Check the database connection and `db.init_db()` logs."
            )

    @commands.hybrid_group(name="template", invoke_without_command=True, description="Manage saved giveaway templates")
    async def giveaway_template(self, ctx: commands.Context):
        await ctx.send("Template commands: ,giveaway template create/list/edit/delete.")

    @giveaway_template.command(name="create", description="Save a reusable giveaway template")
    async def giveaway_template_create(self, ctx: commands.Context, name: str, prize: str,
        winners: app_commands.Range[int, 1, 25] = 1,
        duration_hours: app_commands.Range[int, 1, 720] = 24,
        required_role: Optional[discord.Role] = None,
        bonus_role: Optional[discord.Role] = None,
        bonus_entries: app_commands.Range[int, 1, 100] = 2,
        image_url: Optional[str] = None,
        thumbnail_url: Optional[str] = None):
        if not await self._require_manager(ctx):
            return
        key = name.strip().lower()
        prize = prize.strip()
        if not key or len(key) > 40 or not prize or len(prize) > 200:
            await ctx.send("Template name must be 1–40 chars and prize 1–200 chars.")
            return
        templates = await self._get_templates(ctx.guild.id)
        templates[key] = {"name": name.strip(), "prize": prize, "winners": int(winners),
            "duration_hours": int(duration_hours), "required_role_id": required_role.id if required_role else None,
            "bonus_role_id": bonus_role.id if bonus_role else None, "bonus_entries": int(bonus_entries),
            "image_url": image_url, "thumbnail_url": thumbnail_url}
        await db.save_guild_data(ctx.guild.id, "giveaway_templates", templates)
        await ctx.send(f"Saved template {name}. Use it in giveaway create with template={key}.")

    @giveaway_template.command(name="list", description="List saved giveaway templates")
    async def giveaway_template_list(self, ctx: commands.Context):
        if not ctx.guild:
            await ctx.send("Use this command in a server.")
            return
        templates = await self._get_templates(ctx.guild.id)
        if not templates:
            await ctx.send("No saved templates. Use ,giveaway template create.")
            return
        embed = discord.Embed(title="Saved Giveaway Templates", color=PURPLE)
        for key, val in list(templates.items())[:25]:
            embed.add_field(name=str(val.get("name", key)),
                value=f"Prize: {val.get('prize', 'Not set')}\nWinners: {val.get('winners', 1)} • Duration: {val.get('duration_hours', 24)}h\nUse template={key}",
                inline=False)
        await ctx.send(embed=embed)

    @giveaway_template.command(name="edit", description="Edit a saved giveaway template")
    async def giveaway_template_edit(self, ctx: commands.Context, name: str, prize: Optional[str] = None,
        winners: Optional[app_commands.Range[int, 1, 25]] = None,
        duration_hours: Optional[app_commands.Range[int, 1, 720]] = None):
        if not await self._require_manager(ctx):
            return
        templates = await self._get_templates(ctx.guild.id)
        key = name.strip().lower()
        if key not in templates:
            await ctx.send("Template not found.")
            return
        if prize is not None:
            if not prize.strip() or len(prize.strip()) > 200:
                await ctx.send("Prize must be 1–200 characters.")
                return
            templates[key]["prize"] = prize.strip()
        if winners is not None:
            templates[key]["winners"] = int(winners)
        if duration_hours is not None:
            templates[key]["duration_hours"] = int(duration_hours)
        await db.save_guild_data(ctx.guild.id, "giveaway_templates", templates)
        await ctx.send("Updated template " + str(templates[key].get("name", key)) + ".")

    @giveaway_template.command(name="delete", description="Delete a saved giveaway template")
    async def giveaway_template_delete(self, ctx: commands.Context, name: str):
        if not await self._require_manager(ctx):
            return
        templates = await self._get_templates(ctx.guild.id)
        key = name.strip().lower()
        if key not in templates:
            await ctx.send("Template not found.")
            return
        removed = templates.pop(key)
        await db.save_guild_data(ctx.guild.id, "giveaway_templates", templates)
        await ctx.send("Deleted template " + str(removed.get("name", key)) + ".")

    @giveaway.command(name="list", description="List active giveaways in this server")
    async def giveaway_list(self, ctx: commands.Context):
        if not ctx.guild:
            await ctx.send("This command can only be used in a server.")
            return
        try:
            rows = await self._fetch_active(ctx.guild.id)
        except Exception:
            log.exception("Could not list giveaways")
            await ctx.send("❌ The giveaway database is unavailable right now.")
            return
        if not rows:
            await ctx.send("There are no active giveaways in this server.")
            return
        embed = discord.Embed(title="🎉 Active Giveaways", color=PURPLE)
        for row in rows[:20]:
            embed.add_field(
                name=f"ID {int(_row_value(row, 'id', 0))} • {_row_value(row, 'prize', 'Giveaway')}",
                value=(
                    f"Channel: <#{int(_row_value(row, 'channel_id', 0))}>\n"
                    f"Entries: **{await self._entry_count(int(_row_value(row, 'id', 0)))}**\n"
                    f"Ends: {_timestamp(_row_value(row, 'ends_at'))}"
                ),
                inline=False,
            )
        embed.set_footer(text=BRAND)
        await ctx.send(embed=embed)

    @giveaway.command(name="end", description="End a giveaway and draw winners now")
    @app_commands.describe(giveaway_id="ID shown in the giveaway embed")
    async def giveaway_end(self, ctx: commands.Context, giveaway_id: int):
        if not await self._require_manager(ctx):
            return
        row = await self._fetch_giveaway(giveaway_id)
        if not row or int(_row_value(row, "guild_id", 0)) != ctx.guild.id:
            await ctx.send("❌ I couldn't find that giveaway in this server.")
            return
        if _row_value(row, "status", "active") != "active":
            await ctx.send("That giveaway is not active.")
            return
        success = await self.finish_giveaway(giveaway_id, force=True)
        await ctx.send("🏁 Giveaway ended." if success else "❌ Couldn't end the giveaway. Check the logs.")

    @giveaway.command(name="reroll", description="Reroll winner(s) for an ended giveaway")
    @app_commands.describe(giveaway_id="ID shown in the giveaway embed", winners="Number of replacement winners")
    async def giveaway_reroll(
        self,
        ctx: commands.Context,
        giveaway_id: int,
        winners: app_commands.Range[int, 1, 20] = 1,
    ):
        if not await self._require_manager(ctx):
            return
        try:
            await ctx.defer()
        except (discord.HTTPException, AttributeError):
            pass
        try:
            row = await self._fetch_giveaway(giveaway_id)
            if not row or int(_row_value(row, "guild_id", 0)) != ctx.guild.id:
                await ctx.send("❌ I couldn't find that giveaway in this server.")
                return
            if _row_value(row, "status", "active") != "ended":
                await ctx.send("You can only reroll an **ended** giveaway.")
                return
            old_winners = [int(uid) for uid in _json_list(_row_value(row, "winners", []))]
            original_count = int(_row_value(row, "winner_count", 1))
            # Respect requested reroll count, while never exceeding the original count.
            row_dict = dict(row)
            row_dict["winner_count"] = min(int(winners), original_count)
            new_winners = await self._pick_winners(row_dict, exclude_ids=old_winners)
            if not new_winners:
                await ctx.send("No additional eligible entrants are available for a reroll.")
                return
            all_winners = old_winners + new_winners
            await db.db_execute(
                "UPDATE giveaways SET winners=$2::jsonb WHERE id=$1",
                int(giveaway_id),
                json.dumps(all_winners),
            )
            updated = await self._fetch_giveaway(giveaway_id) or row
            await self._edit_giveaway_message(updated, status="ended", winners=all_winners)
    
            prize = str(_row_value(updated, "prize", "Giveaway"))
            host_id = int(_row_value(updated, "host_id", 0))
            new_mentions = ", ".join(f"<@{uid}>" for uid in new_winners)
            all_mentions = ", ".join(f"<@{uid}>" for uid in all_winners)
            reroll_embed = discord.Embed(
                title="🎉 New Giveaway Winner!",
                description=(
                    f"🎁 **{discord.utils.escape_markdown(prize)}**\n"
                    f"👤 **Hosted by:** <@{host_id}>\n"
                    f"🏆 **New winner(s):** {new_mentions}\n"
                    f"🎊 **All winner(s):** {all_mentions}\n"
                    f"🆔 **Giveaway ID:** {giveaway_id}"
                ),
                color=GOLD,
            )
            reroll_embed.set_footer(text=f"{BRAND} • ID: {giveaway_id}")
            # Always publish a fresh, visible message under the reroll command.
            # Do not edit the original giveaway post or make this announcement ephemeral.
            await ctx.send(embed=reroll_embed, ephemeral=False)
            # Only newly selected reroll winners receive a DM; previous winners
            # should not get duplicate winner notifications.
            for user_id in new_winners:
                await self._send_winner_dm(
                    updated,
                    int(user_id),
                    all_winners=all_winners,
                    reroll=True,
                )
        except Exception:
            log.exception("Giveaway reroll failed for ID %s", giveaway_id)
            try:
                await ctx.send("❌ Reroll failed. Please check the bot logs and try again.")
            except (discord.HTTPException, AttributeError):
                pass

    @giveaway.command(name="cancel", description="Cancel an active giveaway without drawing")
    @app_commands.describe(giveaway_id="ID shown in the giveaway embed")
    async def giveaway_cancel(self, ctx: commands.Context, giveaway_id: int):
        if not await self._require_manager(ctx):
            return
        row = await self._fetch_giveaway(giveaway_id)
        if not row or int(_row_value(row, "guild_id", 0)) != ctx.guild.id:
            await ctx.send("❌ I couldn't find that giveaway in this server.")
            return
        if _row_value(row, "status", "active") != "active":
            await ctx.send("That giveaway is not active.")
            return
        await db.db_execute(
            "UPDATE giveaways SET status='cancelled' WHERE id=$1 AND status='active'",
            int(giveaway_id),
        )
        updated = await self._fetch_giveaway(giveaway_id) or row
        await self._edit_giveaway_message(updated, status="cancelled")
        await ctx.send(f"🛑 Giveaway `{giveaway_id}` has been cancelled.")

    @giveaway.command(name="entrants", description="Show entrant count and optionally list entrants")
    @app_commands.describe(giveaway_id="ID shown in the giveaway embed")
    async def giveaway_entrants(self, ctx: commands.Context, giveaway_id: int):
        if not ctx.guild:
            await ctx.send("This command can only be used in a server.")
            return
        row = await self._fetch_giveaway(giveaway_id)
        if not row or int(_row_value(row, "guild_id", 0)) != ctx.guild.id:
            await ctx.send("❌ I couldn't find that giveaway in this server.")
            return
        entries = await db.get_giveaway_entries(giveaway_id)
        user_ids = [int(_row_value(entry, "user_id", 0)) for entry in (entries or [])]
        embed = discord.Embed(
            title=f"👥 Giveaway {giveaway_id} Entrants",
            description=f"**{len(user_ids)}** unique participant(s)",
            color=PURPLE,
        )
        if user_ids:
            # Keep the response below Discord's embed field limits.
            preview = user_ids[:50]
            embed.add_field(
                name="Participants (first 50)",
                value=", ".join(f"<@{uid}>" for uid in preview),
                inline=False,
            )
        embed.set_footer(text=BRAND)
        await ctx.send(embed=embed)


async def _giveaway_id_autocomplete(interaction: discord.Interaction, current: str):
    """Suggest giveaways belonging only to the current server."""
    if not interaction.guild:
        return []
    try:
        rows = await db.db_fetch(
            "SELECT id, prize, status FROM giveaways WHERE guild_id=$1 ORDER BY id DESC LIMIT 100",
            interaction.guild.id,
        )
        query = (current or "").strip().casefold()
        choices = []
        for row in rows or []:
            giveaway_id = int(_row_value(row, "id", 0))
            prize = str(_row_value(row, "prize", "Giveaway"))
            status = str(_row_value(row, "status", "active"))
            label = f"#{giveaway_id} • {prize} • {status}"
            if not query or query in str(giveaway_id) or query in prize.casefold() or query in status.casefold():
                choices.append(app_commands.Choice(name=label[:100], value=giveaway_id))
        return choices[:25]
    except Exception as exc:
        log.debug("Giveaway autocomplete unavailable: %s", type(exc).__name__)
        return []

# Hybrid commands expose their slash-command representation through app_command.
# Register the same guild-scoped ID picker for every action that takes a giveaway ID.
for _name in ("giveaway_end", "giveaway_reroll", "giveaway_cancel", "giveaway_entrants"):
    _hybrid = getattr(GiveawayCog, _name, None)
    _slash = getattr(_hybrid, "app_command", None)
    if _slash is not None:
        _slash.autocomplete("giveaway_id")(_giveaway_id_autocomplete)


async def _giveaway_template_autocomplete(interaction: discord.Interaction, current: str):
    if not interaction.guild:
        return []
    try:
        templates = await db.get_guild_data(int(interaction.guild.id), "giveaway_templates", {})
        if not isinstance(templates, dict):
            templates = {}
        query = (current or "").casefold()
        return [
            app_commands.Choice(name=str(name)[:100], value=str(name)[:100])
            for name in templates
            if query in str(name).casefold()
        ][:25]
    except Exception as exc:
        log.debug("Giveaway template autocomplete unavailable: %s", type(exc).__name__)
        return []

for _command_name, _option_name in (
    ("giveaway_create", "use_template"),
    ("giveaway_template_edit", "name"),
    ("giveaway_template_delete", "name"),
):
    _hybrid = getattr(GiveawayCog, _command_name, None)
    _slash = getattr(_hybrid, "app_command", None)
    if _slash is not None:
        try:
            _slash.autocomplete(_option_name)(_giveaway_template_autocomplete)
        except (TypeError, AttributeError) as exc:
            # Autocomplete is a convenience only; it must never prevent the bot
            # from starting if discord.py exposes a different parameter name.
            log.warning(
                "Skipping giveaway template autocomplete for %s.%s: %s",
                _command_name, _option_name, exc,
            )


async def setup(bot: commands.Bot):
    await bot.add_cog(GiveawayCog(bot))
