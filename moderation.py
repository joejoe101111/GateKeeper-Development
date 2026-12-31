
import sqlite3
from pathlib import Path
from datetime import datetime, timezone, timedelta

import discord
from discord import app_commands
from discord.ext import commands


# ==================================================
# DATABASE SETUP
# ==================================================

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATABASE_PATH = DATA_DIR / "gatekeeper.db"


def get_database():
    """Connect to the SQLite database."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DATABASE_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    return db


def initialise_database():
    """Create the required database tables."""
    with get_database() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS warnings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                moderator_id INTEGER NOT NULL,
                reason TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS moderation_settings (
                guild_id INTEGER PRIMARY KEY,
                modlog_channel_id INTEGER
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_warnings_guild_user
            ON warnings (guild_id, user_id)
        """)
        db.commit()


# ==================================================
# MODERATION COG
# ==================================================

class Moderation(commands.Cog):

    def __init__(self, bot):
        self.bot = bot
        initialise_database()

    # --------------------------------------------------
    # DIRECT MESSAGE NOTIFICATIONS
    # --------------------------------------------------

    async def notify_user(
        self,
        member,
        action,
        guild,
        moderator,
        reason,
        duration=None,
        warning_count=None,
    ):
        """DM a user about a successful moderation action."""

        embed = discord.Embed(
            title=f"Moderation Notice: {action}",
            description=(
                f"A moderation action has been taken against you "
                f"in **{guild.name}**."
            ),
            colour=discord.Colour.orange(),
            timestamp=datetime.now(timezone.utc),
        )

        embed.add_field(
            name="Action",
            value=action,
            inline=True,
        )

        if duration is not None:
            embed.add_field(
                name="Duration",
                value=duration,
                inline=True,
            )

        embed.add_field(
            name="Reason",
            value=reason[:1024],
            inline=False,
        )

        embed.add_field(
            name="Moderator",
            value=f"{moderator} (`{moderator.id}`)",
            inline=False,
        )

        if warning_count is not None:
            embed.add_field(
                name="Total warnings in this server",
                value=str(warning_count),
                inline=False,
            )

        embed.set_footer(text="GateKeeper Moderation")

        try:
            await member.send(embed=embed)
            print(
                f"[MODERATION DM] Sent {action} notification "
                f"to {member.id} in guild {guild.id}."
            )
            return True

        except discord.Forbidden:
            print(
                f"[MODERATION DM] Could not DM {member.id}: "
                "their DMs are closed or GateKeeper is blocked."
            )
            return False

        except discord.HTTPException as error:
            print(
                f"[MODERATION DM] Failed to DM {member.id}: {error}"
            )
            return False

    # --------------------------------------------------
    # PERMISSION AND HIERARCHY CHECKS
    # --------------------------------------------------

    def can_moderate(self, interaction, target):
        """Check whether the moderator and bot can moderate a target."""

        guild = interaction.guild
        moderator = interaction.user
        bot_member = guild.get_member(self.bot.user.id)

        if bot_member is None:
            return False, "I could not find my bot member in this server."

        if target.id == moderator.id:
            return False, "You cannot moderate yourself."

        if target.id == guild.owner_id:
            return False, "The server owner cannot be moderated."

        if target.id == bot_member.id:
            return False, "I cannot moderate myself."

        if moderator.id != guild.owner_id:
            if target.top_role >= moderator.top_role:
                return False, "You cannot moderate someone with an equal or higher role."

        if target.top_role >= bot_member.top_role:
            return False, (
                "My highest role must be above the target's highest role. "
                "Move my role higher in Server Settings > Roles."
            )

        return True, None

    async def send_modlog(
        self,
        guild,
        title,
        description,
        moderator=None,
        target=None
    ):
        """Send a moderation event to the server's configured log channel."""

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
            return

        channel = guild.get_channel(row["modlog_channel_id"])

        if channel is None:
            print(f"[MODLOG] Configured channel not found in server {guild.id}.")
            return

        embed = discord.Embed(
            title=title,
            description=description,
            colour=discord.Colour.orange(),
            timestamp=datetime.now(timezone.utc)
        )

        if moderator:
            embed.add_field(
                name="Moderator",
                value=f"{moderator.mention} (`{moderator.id}`)",
                inline=False
            )

        if target:
            embed.add_field(
                name="Target",
                value=f"{target.mention} (`{target.id}`)",
                inline=False
            )

        try:
            await channel.send(embed=embed)
        except discord.Forbidden:
            print(f"[MODLOG] Missing permissions in channel {channel.id}.")
        except discord.HTTPException as error:
            print(f"[MODLOG] Discord error: {error}")

    # --------------------------------------------------
    # BAN
    # --------------------------------------------------

    @app_commands.command(name="ban", description="Ban a member from this server.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(ban_members=True)
    async def ban(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: str = "No reason provided"
    ):
        allowed, error = self.can_moderate(interaction, member)
        if not allowed:
            await interaction.response.send_message(error, ephemeral=True)
            return

        try:
            await member.ban(reason=reason)
        except discord.Forbidden:
            await interaction.response.send_message(
                "I do not have permission to ban this member.",
                ephemeral=True
            )
            return
        except discord.HTTPException:
            await interaction.response.send_message(
                "Discord returned an error while trying to ban this member.",
                ephemeral=True
            )
            return

        dm_sent = await self.notify_user(
            member,
            "Banned",
            interaction.guild,
            interaction.user,
            reason,
        )

        await interaction.response.send_message(
            f"Successfully banned **{member}**.\n"
            f"Reason: {reason}\n"
            f"DM notification: {'sent' if dm_sent else 'could not be delivered'}."
        )

        await self.send_modlog(
            interaction.guild,
            "Member Banned",
            f"**Reason:** {reason}\n"
            f"**DM delivered:** {'Yes' if dm_sent else 'No'}",
            interaction.user,
            member
        )

    # --------------------------------------------------
    # KICK
    # --------------------------------------------------

    @app_commands.command(name="kick", description="Kick a member from this server.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(kick_members=True)
    async def kick(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: str = "No reason provided"
    ):
        allowed, error = self.can_moderate(interaction, member)
        if not allowed:
            await interaction.response.send_message(error, ephemeral=True)
            return

        try:
            await member.kick(reason=reason)
        except discord.Forbidden:
            await interaction.response.send_message(
                "I do not have permission to kick this member.",
                ephemeral=True
            )
            return
        except discord.HTTPException:
            await interaction.response.send_message(
                "Discord returned an error while trying to kick this member.",
                ephemeral=True
            )
            return

        dm_sent = await self.notify_user(
            member,
            "Kicked",
            interaction.guild,
            interaction.user,
            reason,
        )

        await interaction.response.send_message(
            f"Successfully kicked **{member}**.\n"
            f"Reason: {reason}\n"
            f"DM notification: {'sent' if dm_sent else 'could not be delivered'}."
        )

        await self.send_modlog(
            interaction.guild,
            "Member Kicked",
            f"**Reason:** {reason}\n"
            f"**DM delivered:** {'Yes' if dm_sent else 'No'}",
            interaction.user,
            member
        )

    # --------------------------------------------------
    # TIMEOUT
    # --------------------------------------------------

    @app_commands.command(name="timeout", description="Timeout a member.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(moderate_members=True)
    async def timeout(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        minutes: app_commands.Range[int, 1, 40320],
        reason: str = "No reason provided"
    ):
        allowed, error = self.can_moderate(interaction, member)
        if not allowed:
            await interaction.response.send_message(error, ephemeral=True)
            return

        try:
            await member.timeout(timedelta(minutes=minutes), reason=reason)
        except discord.Forbidden:
            await interaction.response.send_message(
                "I do not have permission to timeout this member.",
                ephemeral=True
            )
            return
        except discord.HTTPException:
            await interaction.response.send_message(
                "Discord returned an error while trying to timeout this member.",
                ephemeral=True
            )
            return

        dm_sent = await self.notify_user(
            member,
            "Timed Out",
            interaction.guild,
            interaction.user,
            reason,
            duration=f"{minutes} minutes",
        )

        await interaction.response.send_message(
            f"Successfully timed out **{member}** for **{minutes} minutes**.\n"
            f"Reason: {reason}\n"
            f"DM notification: {'sent' if dm_sent else 'could not be delivered'}."
        )

        await self.send_modlog(
            interaction.guild,
            "Member Timed Out",
            f"**Duration:** {minutes} minutes\n"
            f"**Reason:** {reason}\n"
            f"**DM delivered:** {'Yes' if dm_sent else 'No'}",
            interaction.user,
            member
        )

    # --------------------------------------------------
    # REMOVE TIMEOUT
    # --------------------------------------------------

    @app_commands.command(name="untimeout", description="Remove a member's timeout.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(moderate_members=True)
    async def untimeout(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: str = "No reason provided"
    ):
        allowed, error = self.can_moderate(interaction, member)
        if not allowed:
            await interaction.response.send_message(error, ephemeral=True)
            return

        try:
            await member.timeout(None, reason=reason)
        except discord.Forbidden:
            await interaction.response.send_message(
                "I do not have permission to remove this timeout.",
                ephemeral=True
            )
            return
        except discord.HTTPException:
            await interaction.response.send_message(
                "Discord returned an error while removing the timeout.",
                ephemeral=True
            )
            return

        await interaction.response.send_message(
            f"Successfully removed **{member}**'s timeout.\nReason: {reason}"
        )

        await self.send_modlog(
            interaction.guild,
            "Timeout Removed",
            f"**Reason:** {reason}",
            interaction.user,
            member
        )

    # --------------------------------------------------
    # WARN
    # --------------------------------------------------

    @app_commands.command(name="warn", description="Give a member a warning.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(moderate_members=True)
    async def warn(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: str
    ):
        allowed, error = self.can_moderate(interaction, member)
        if not allowed:
            await interaction.response.send_message(error, ephemeral=True)
            return

        created_at = datetime.now(timezone.utc).isoformat()

        with get_database() as db:
            db.execute(
                """
                INSERT INTO warnings (
                    guild_id, user_id, moderator_id, reason, created_at
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    interaction.guild.id,
                    member.id,
                    interaction.user.id,
                    reason,
                    created_at
                )
            )
            db.commit()

            count = db.execute(
                """
                SELECT COUNT(*) AS total
                FROM warnings
                WHERE guild_id = ? AND user_id = ?
                """,
                (interaction.guild.id, member.id)
            ).fetchone()["total"]

        dm_sent = await self.notify_user(
            member,
            "Warned",
            interaction.guild,
            interaction.user,
            reason,
            warning_count=count,
        )

        await interaction.response.send_message(
            f"Successfully warned **{member}**.\n"
            f"**Reason:** {reason}\n"
            f"**Total warnings in this server:** {count}\n"
            f"DM notification: {'sent' if dm_sent else 'could not be delivered'}."
        )

        await self.send_modlog(
            interaction.guild,
            "Member Warned",
            f"**Reason:** {reason}\n"
            f"**Total warnings:** {count}\n"
            f"**DM delivered:** {'Yes' if dm_sent else 'No'}",
            interaction.user,
            member
        )

    # --------------------------------------------------
    # VIEW WARNINGS
    # --------------------------------------------------

    @app_commands.command(
        name="warnings",
        description="View a member's warnings in this server."
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(moderate_members=True)
    async def warnings(
        self,
        interaction: discord.Interaction,
        member: discord.Member
    ):
        with get_database() as db:
            rows = db.execute(
                """
                SELECT moderator_id, reason, created_at
                FROM warnings
                WHERE guild_id = ? AND user_id = ?
                ORDER BY id DESC
                LIMIT 5
                """,
                (interaction.guild.id, member.id)
            ).fetchall()

            total = db.execute(
                """
                SELECT COUNT(*) AS total
                FROM warnings
                WHERE guild_id = ? AND user_id = ?
                """,
                (interaction.guild.id, member.id)
            ).fetchone()["total"]

        if total == 0:
            await interaction.response.send_message(
                f"**{member}** has no warnings in this server.",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title=f"Warnings for {member}",
            description=f"Total warnings: **{total}**",
            colour=discord.Colour.orange()
        )

        for index, row in enumerate(rows, start=1):
            try:
                date = datetime.fromisoformat(
                    row["created_at"]
                ).strftime("%d %b %Y, %H:%M UTC")
            except ValueError:
                date = "Unknown date"

            embed.add_field(
                name=f"Warning {index} — {date}",
                value=(
                    f"**Reason:** {row['reason'][:400]}\n"
                    f"**Moderator:** <@{row['moderator_id']}>"
                ),
                inline=False
            )

        if total > 5:
            embed.set_footer(
                text=f"Showing the 5 most recent warnings out of {total}."
            )

        await interaction.response.send_message(embed=embed, ephemeral=True)

    # --------------------------------------------------
    # CLEAR WARNINGS
    # --------------------------------------------------

    @app_commands.command(
        name="clearwarnings",
        description="Clear all warnings for a member in this server."
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(administrator=True)
    async def clearwarnings(
        self,
        interaction: discord.Interaction,
        member: discord.Member
    ):
        with get_database() as db:
            cursor = db.execute(
                """
                DELETE FROM warnings
                WHERE guild_id = ? AND user_id = ?
                """,
                (interaction.guild.id, member.id)
            )
            deleted = cursor.rowcount
            db.commit()

        await interaction.response.send_message(
            f"Cleared **{deleted}** warning(s) for **{member}**."
        )

        await self.send_modlog(
            interaction.guild,
            "Warnings Cleared",
            f"**Warnings removed:** {deleted}",
            interaction.user,
            member
        )

    # --------------------------------------------------
    # SET MODERATION LOG CHANNEL
    # --------------------------------------------------

    @app_commands.command(
        name="setmodlog",
        description="Choose the channel for moderation logs."
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(administrator=True)
    async def setmodlog(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel
    ):
        bot_member = interaction.guild.get_member(self.bot.user.id)
        permissions = channel.permissions_for(bot_member)

        if not permissions.send_messages or not permissions.embed_links:
            await interaction.response.send_message(
                "I need **Send Messages** and **Embed Links** "
                "permissions in that channel.",
                ephemeral=True
            )
            return

        with get_database() as db:
            db.execute(
                """
                INSERT INTO moderation_settings (guild_id, modlog_channel_id)
                VALUES (?, ?)
                ON CONFLICT(guild_id)
                DO UPDATE SET modlog_channel_id = excluded.modlog_channel_id
                """,
                (interaction.guild.id, channel.id)
            )
            db.commit()

        await interaction.response.send_message(
            f"Moderation logs will now be sent to {channel.mention}."
        )

        await self.send_modlog(
            interaction.guild,
            "Moderation Logging Enabled",
            f"Moderation logs are now configured for {channel.mention}.",
            interaction.user
        )

    # --------------------------------------------------
    # CHECK MODERATION LOG CHANNEL
    # --------------------------------------------------

    @app_commands.command(
        name="modlogstatus",
        description="Check this server's moderation log settings."
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(administrator=True)
    async def modlogstatus(self, interaction: discord.Interaction):
        with get_database() as db:
            row = db.execute(
                """
                SELECT modlog_channel_id
                FROM moderation_settings
                WHERE guild_id = ?
                """,
                (interaction.guild.id,)
            ).fetchone()

        if row is None or row["modlog_channel_id"] is None:
            message = "Moderation logging is currently disabled."
        else:
            channel = interaction.guild.get_channel(row["modlog_channel_id"])
            if channel is None:
                message = (
                    "The configured moderation log channel no longer exists. "
                    "Please run `/setmodlog` again."
                )
            else:
                message = (
                    f"Moderation logs are currently sent to {channel.mention}."
                )

        await interaction.response.send_message(message, ephemeral=True)

    # --------------------------------------------------
    # DISABLE MODERATION LOGGING
    # --------------------------------------------------

    @app_commands.command(
        name="disablemodlog",
        description="Disable moderation logging in this server."
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(administrator=True)
    async def disablemodlog(self, interaction: discord.Interaction):
        with get_database() as db:
            db.execute(
                """
                INSERT INTO moderation_settings (guild_id, modlog_channel_id)
                VALUES (?, NULL)
                ON CONFLICT(guild_id)
                DO UPDATE SET modlog_channel_id = NULL
                """,
                (interaction.guild.id,)
            )
            db.commit()

        await interaction.response.send_message(
            "Moderation logging has been disabled for this server."
        )

    # --------------------------------------------------
    # COMMAND ERROR HANDLING
    # --------------------------------------------------

    async def cog_app_command_error(
        self,
        interaction: discord.Interaction,
        error: app_commands.AppCommandError
    ):
        if isinstance(error, app_commands.MissingPermissions):
            message = "You do not have permission to use this command."
        elif isinstance(error, app_commands.BotMissingPermissions):
            message = "I am missing the permissions needed for this command."
        elif isinstance(error, app_commands.NoPrivateMessage):
            message = "This command can only be used inside a server."
        else:
            original = getattr(error, "original", error)
            print(f"[MODERATION ERROR] {type(original).__name__}: {original}")
            message = "Something went wrong while running this command."

        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException as send_error:
            print(f"[MODERATION ERROR] Could not send error message: {send_error}")


# ==================================================
# LOAD COG
# ==================================================

async def setup(bot):
    await bot.add_cog(Moderation(bot))
