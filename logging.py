
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

import discord
from discord.ext import commands


# ==================================================
# DATABASE
# ==================================================

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATABASE_PATH = DATA_DIR / "gatekeeper.db"


def get_database():
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    db = sqlite3.connect(DATABASE_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    return db


def initialise_database():
    """Ensure moderation settings exist."""

    with get_database() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS moderation_settings (
                guild_id INTEGER PRIMARY KEY,
                modlog_channel_id INTEGER
            )
        """)
        db.commit()


# ==================================================
# AUTOMATIC LOGGING COG
# ==================================================

class Logging(commands.Cog):

    def __init__(self, bot):
        self.bot = bot
        initialise_database()

    # --------------------------------------------------
    # GET CONFIGURED LOG CHANNEL
    # --------------------------------------------------

    def get_log_channel(self, guild):

        with get_database() as db:
            row = db.execute(
                """
                SELECT modlog_channel_id
                FROM moderation_settings
                WHERE guild_id = ?
                """,
                (guild.id,)
            ).fetchone()

        if row is None or row["modlog_channel_id"] is None:
            return None

        return guild.get_channel(row["modlog_channel_id"])

    # --------------------------------------------------
    # FIND AUDIT LOG ACTOR
    # --------------------------------------------------

    async def find_audit_actor(
        self,
        guild,
        target_id,
        action,
        max_age=15
    ):
        """
        Find the moderator responsible for an audit log entry.

        Returns None if no matching entry can be found.
        """

        try:
            async for entry in guild.audit_logs(
                limit=10,
                action=action
            ):
                if entry.target is None:
                    continue

                if getattr(entry.target, "id", None) != target_id:
                    continue

                age = (
                    datetime.now(timezone.utc) - entry.created_at
                ).total_seconds()

                if 0 <= age <= max_age:
                    return entry

        except discord.Forbidden:
            print(
                f"[AUTOLOG] Missing View Audit Log permission "
                f"in {guild.name}."
            )

        except discord.HTTPException as error:
            print(f"[AUTOLOG] Audit log error: {error}")

        return None

    # --------------------------------------------------
    # SEND AUTOMATIC LOG
    # --------------------------------------------------

    async def send_log(
        self,
        guild,
        title,
        description,
        target=None,
        actor=None
    ):

        channel = self.get_log_channel(guild)

        if channel is None:
            return

        embed = discord.Embed(
            title=title,
            description=description,
            colour=discord.Colour.orange(),
            timestamp=datetime.now(timezone.utc)
        )

        if target:
            embed.add_field(
                name="Target",
                value=f"{target} (`{target.id}`)",
                inline=False
            )

        if actor:
            embed.add_field(
                name="Moderator",
                value=f"{actor} (`{actor.id}`)",
                inline=False
            )
        else:
            embed.add_field(
                name="Moderator",
                value="Unknown — audit log entry unavailable",
                inline=False
            )

        try:
            await channel.send(embed=embed)

        except discord.Forbidden:
            print(
                f"[AUTOLOG] Missing permissions in channel {channel.id}."
            )

        except discord.HTTPException as error:
            print(f"[AUTOLOG] Could not send log: {error}")

    # --------------------------------------------------
    # BAN DETECTION
    # --------------------------------------------------

    @commands.Cog.listener()
    async def on_member_ban(self, guild, user):

        entry = await self.find_audit_actor(
            guild,
            user.id,
            discord.AuditLogAction.ban
        )

        actor = entry.user if entry else None

        # GateKeeper's moderation cog already logs its own bans.
        if actor and actor.id == self.bot.user.id:
            return

        await self.send_log(
            guild,
            "Member Banned",
            "A member was banned from this server.",
            user,
            actor
        )

    # --------------------------------------------------
    # UNBAN DETECTION
    # --------------------------------------------------

    @commands.Cog.listener()
    async def on_member_unban(self, guild, user):

        entry = await self.find_audit_actor(
            guild,
            user.id,
            discord.AuditLogAction.unban
        )

        actor = entry.user if entry else None

        if actor and actor.id == self.bot.user.id:
            return

        await self.send_log(
            guild,
            "Member Unbanned",
            "A member's ban was removed.",
            user,
            actor
        )

    # --------------------------------------------------
    # KICK DETECTION
    # --------------------------------------------------

    @commands.Cog.listener()
    async def on_member_remove(self, member):

        entry = await self.find_audit_actor(
            member.guild,
            member.id,
            discord.AuditLogAction.kick
        )

        # A member leaving voluntarily does not create a kick log.
        if entry is None:
            return

        actor = entry.user

        if actor and actor.id == self.bot.user.id:
            return

        reason = entry.reason or "No reason provided"

        await self.send_log(
            member.guild,
            "Member Kicked",
            f"A member was kicked from this server.\n\n"
            f"**Reason:** {reason}",
            member,
            actor
        )

    # --------------------------------------------------
    # TIMEOUT DETECTION
    # --------------------------------------------------

    @commands.Cog.listener()
    async def on_member_update(self, before, after):

        # Only continue if the timeout status changed.
        if before.timed_out_until == after.timed_out_until:
            return

        entry = await self.find_audit_actor(
            after.guild,
            after.id,
            discord.AuditLogAction.member_update
        )

        actor = entry.user if entry else None

        if actor and actor.id == self.bot.user.id:
            return

        if after.timed_out_until is not None:
            title = "Member Timed Out"
            description = (
                "A member was given a timeout.\n\n"
                f"**Timeout until:** "
                f"{discord.utils.format_dt(after.timed_out_until, style='F')}"
            )
        else:
            title = "Timeout Removed"
            description = "A member's timeout was removed."

        if entry and entry.reason:
            description += f"\n**Reason:** {entry.reason}"

        await self.send_log(
            after.guild,
            title,
            description,
            after,
            actor
        )


# ==================================================
# LOAD COG
# ==================================================

async def setup(bot):
    await bot.add_cog(Logging(bot))
