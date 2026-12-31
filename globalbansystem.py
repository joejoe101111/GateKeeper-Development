
import os
import re
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands


# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "gatekeeper.db"


def load_id_set(environment_name):
    raw_value = os.getenv(environment_name, "")
    return {
        int(item.strip())
        for item in raw_value.split(",")
        if item.strip().isdigit()
    }


GLOBAL_STAFF_IDS = load_id_set("GLOBAL_STAFF_IDS")
GLOBAL_PROTECTED_USER_IDS = load_id_set(
    "GLOBAL_PROTECTED_USER_IDS"
)

try:
    GLOBAL_STAFF_LOG_CHANNEL_ID = int(
        os.getenv("GLOBAL_STAFF_LOG_CHANNEL_ID", "0") or "0"
    )
except ValueError:
    GLOBAL_STAFF_LOG_CHANNEL_ID = 0


def current_time():
    return datetime.now(timezone.utc).isoformat()


def parse_discord_user_id(value):
    """Accept numeric Discord IDs and Discord mention formats."""

    value = str(value).strip()

    match = re.fullmatch(r"<@!?(\d+)>", value)

    if match:
        value = match.group(1)

    if not value.isdigit():
        return None

    try:
        user_id = int(value)
    except ValueError:
        return None

    if user_id <= 0 or user_id > 9223372036854775807:
        return None

    return user_id


# --------------------------------------------------
# GLOBAL BAN SYSTEM
# --------------------------------------------------

class GlobalBanSystem(commands.Cog):

    def __init__(self, bot):
        self.bot = bot
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        self.create_tables()

    # --------------------------------------------------
    # DATABASE
    # --------------------------------------------------

    def connect(self):
        return sqlite3.connect(DB_PATH)

    def create_tables(self):
        with self.connect() as db:

            db.execute("""
                CREATE TABLE IF NOT EXISTS global_bans (
                    user_id INTEGER PRIMARY KEY,
                    reason TEXT NOT NULL,
                    moderator_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1
                )
            """)

            db.execute("""
                CREATE TABLE IF NOT EXISTS global_ban_servers (
                    guild_id INTEGER PRIMARY KEY,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    joined_at TEXT NOT NULL
                )
            """)

            db.execute("""
                CREATE TABLE IF NOT EXISTS global_ban_actions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    guild_id INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    status TEXT NOT NULL,
                    detail TEXT,
                    moderator_id INTEGER NOT NULL,
                    network_applied INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
            """)

            db.execute("""
                CREATE TABLE IF NOT EXISTS global_ban_appeals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    appeal_text TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    reviewed_by INTEGER,
                    review_note TEXT,
                    reviewed_at TEXT
                )
            """)

    # --------------------------------------------------
    # PERMISSIONS AND HELPERS
    # --------------------------------------------------

    def is_global_staff(self, user_id):
        return user_id in GLOBAL_STAFF_IDS

    def is_protected(self, user_id):
        if self.bot.user and user_id == self.bot.user.id:
            return True

        return user_id in GLOBAL_PROTECTED_USER_IDS

    def participating_guild_ids(self):
        with self.connect() as db:
            rows = db.execute("""
                SELECT guild_id
                FROM global_ban_servers
                WHERE enabled = 1
            """).fetchall()

        return [row[0] for row in rows]

    def record_action(
        self,
        user_id,
        guild_id,
        action,
        status,
        detail,
        moderator_id,
        network_applied=False,
    ):
        with self.connect() as db:
            db.execute("""
                INSERT INTO global_ban_actions (
                    user_id,
                    guild_id,
                    action,
                    status,
                    detail,
                    moderator_id,
                    network_applied,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                user_id,
                guild_id,
                action,
                status,
                detail,
                moderator_id,
                int(network_applied),
                current_time(),
            ))

    # --------------------------------------------------
    # GLOBAL BAN DM NOTIFICATION
    # --------------------------------------------------

    async def notify_global_ban_user(
        self,
        user_id,
        reason,
        moderator_id,
        successful_servers,
    ):
        """DM the user once when a global ban is successfully applied."""

        try:
            user = await self.bot.fetch_user(user_id)

            embed = discord.Embed(
                title="GateKeeper Global Ban Notice",
                description=(
                    "A global moderation action has been taken against "
                    "your account through the GateKeeper network."
                ),
                colour=discord.Colour.red(),
                timestamp=datetime.now(timezone.utc),
            )

            embed.add_field(
                name="Action",
                value="Global Ban",
                inline=True,
            )

            embed.add_field(
                name="Servers affected",
                value=str(successful_servers),
                inline=True,
            )

            embed.add_field(
                name="Reason",
                value=reason[:1024],
                inline=False,
            )

            embed.add_field(
                name="Global moderator ID",
                value=str(moderator_id),
                inline=False,
            )

            embed.add_field(
                name="Appeals",
                value=(
                    "You can submit an appeal using "
                    "`/globalbanappeal` in a server where GateKeeper "
                    "is available."
                ),
                inline=False,
            )

            embed.set_footer(
                text="GateKeeper Global Ban Network"
            )

            await user.send(embed=embed)

            print(
                f"[GLOBAL BAN DM] Notification sent to {user_id}."
            )

            return True

        except discord.Forbidden:
            print(
                f"[GLOBAL BAN DM] Could not DM {user_id}: "
                "their DMs are closed or GateKeeper is blocked."
            )
            return False

        except discord.HTTPException as error:
            print(
                f"[GLOBAL BAN DM] Failed to DM {user_id}: {error}"
            )
            return False

    # --------------------------------------------------
    # DEDICATED GLOBAL STAFF LOG
    # --------------------------------------------------

    async def send_staff_log(
        self,
        title,
        description,
        colour=discord.Colour.blue(),
        fields=None,
    ):
        if not GLOBAL_STAFF_LOG_CHANNEL_ID:
            print("[GLOBAL STAFF LOG] No channel ID configured.")
            return False

        channel = self.bot.get_channel(
            GLOBAL_STAFF_LOG_CHANNEL_ID
        )

        if channel is None:
            try:
                channel = await self.bot.fetch_channel(
                    GLOBAL_STAFF_LOG_CHANNEL_ID
                )
            except (
                discord.NotFound,
                discord.Forbidden,
                discord.HTTPException,
            ) as error:
                print(f"[GLOBAL STAFF LOG ERROR] {error}")
                return False

        embed = discord.Embed(
            title=title,
            description=description[:4000],
            colour=colour,
            timestamp=datetime.now(timezone.utc),
        )

        if fields:
            for name, value in fields:
                embed.add_field(
                    name=name,
                    value=str(value)[:1024],
                    inline=False,
                )

        embed.set_footer(
            text="GateKeeper • Global Ban Staff Logs"
        )

        try:
            await channel.send(embed=embed)
            return True

        except (
            discord.Forbidden,
            discord.HTTPException,
        ) as error:
            print(
                f"[GLOBAL STAFF LOG ERROR] Could not send: {error}"
            )
            return False

    # --------------------------------------------------
    # SERVER MODERATION LOGS
    # --------------------------------------------------

    async def send_guild_log(
        self,
        guild,
        user_id,
        action,
        status,
        detail,
        moderator_id,
    ):
        await self.send_staff_log(
            title=f"Global Ban {action.title()} — {status.title()}",
            description=(
                f"**Server:** {guild.name} (`{guild.id}`)\n"
                f"**Target user:** `{user_id}`\n"
                f"**Moderator:** `{moderator_id}`\n"
                f"**Details:** {detail}"
            ),
            colour=(
                discord.Colour.green()
                if status == "success"
                else discord.Colour.orange()
            ),
        )

        try:
            with self.connect() as db:
                row = db.execute("""
                    SELECT modlog_channel_id
                    FROM moderation_settings
                    WHERE guild_id = ?
                """, (guild.id,)).fetchone()

            if not row or not row[0]:
                return

            channel = guild.get_channel(row[0])

            if channel is None:
                channel = await self.bot.fetch_channel(row[0])

            embed = discord.Embed(
                title=f"Global Ban {action.title()} — {status.title()}",
                colour=(
                    discord.Colour.green()
                    if status == "success"
                    else discord.Colour.orange()
                ),
                timestamp=datetime.now(timezone.utc),
            )

            embed.add_field(
                name="User ID",
                value=str(user_id),
                inline=True,
            )

            embed.add_field(
                name="Moderator ID",
                value=str(moderator_id),
                inline=True,
            )

            embed.add_field(
                name="Details",
                value=detail[:1000],
                inline=False,
            )

            embed.set_footer(
                text="GateKeeper Global Ban Network"
            )

            await channel.send(embed=embed)

        except (
            discord.HTTPException,
            discord.Forbidden,
            discord.NotFound,
        ) as error:
            print(
                f"[GLOBAL BAN LOCAL LOG ERROR] {error}"
            )

    # --------------------------------------------------
    # APPLY GLOBAL BAN TO ONE SERVER
    # --------------------------------------------------

    async def apply_ban_to_guild(
        self,
        guild,
        user_id,
        reason,
        moderator_id,
    ):

        if self.is_protected(user_id):
            detail = "Skipped: user is on the protected account list."

            self.record_action(
                user_id, guild.id, "ban", "skipped",
                detail, moderator_id, False
            )

            await self.send_guild_log(
                guild, user_id, "ban", "skipped",
                detail, moderator_id
            )

            return "skipped"

        if guild.owner_id == user_id:
            detail = "Skipped: user owns this server."

            self.record_action(
                user_id, guild.id, "ban", "skipped",
                detail, moderator_id, False
            )

            await self.send_guild_log(
                guild, user_id, "ban", "skipped",
                detail, moderator_id
            )

            return "skipped"

        try:
            await guild.fetch_ban(
                discord.Object(id=user_id)
            )

            detail = (
                "User was already banned. "
                "GateKeeper did not apply this ban."
            )

            self.record_action(
                user_id, guild.id, "ban", "already_banned",
                detail, moderator_id, False
            )

            await self.send_guild_log(
                guild, user_id, "ban", "already_banned",
                detail, moderator_id
            )

            return "already_banned"

        except discord.NotFound:
            pass

        except (
            discord.Forbidden,
            discord.HTTPException,
        ) as error:
            detail = f"Could not check existing ban: {error}"

            self.record_action(
                user_id, guild.id, "ban", "failed",
                detail, moderator_id, False
            )

            await self.send_guild_log(
                guild, user_id, "ban", "failed",
                detail, moderator_id
            )

            return "failed"

        try:
            await guild.ban(
                discord.Object(id=user_id),
                reason=(
                    f"GateKeeper global ban: {reason} "
                    f"| Moderator: {moderator_id}"
                ),
            )

            detail = (
                "GateKeeper successfully applied the global ban."
            )

            self.record_action(
                user_id, guild.id, "ban", "success",
                detail, moderator_id, True
            )

            await self.send_guild_log(
                guild, user_id, "ban", "success",
                detail, moderator_id
            )

            return "success"

        except (
            discord.Forbidden,
            discord.HTTPException,
        ) as error:
            detail = f"Global ban failed: {error}"

            self.record_action(
                user_id, guild.id, "ban", "failed",
                detail, moderator_id, False
            )

            await self.send_guild_log(
                guild, user_id, "ban", "failed",
                detail, moderator_id
            )

            return "failed"

    # --------------------------------------------------
    # REMOVE GLOBAL BAN
    # --------------------------------------------------

    async def remove_global_ban(
        self,
        user_id,
        moderator_id,
        reason,
    ):
        with self.connect() as db:
            rows = db.execute("""
                SELECT guild_id
                FROM global_ban_actions
                WHERE user_id = ?
                  AND action = 'ban'
                  AND status = 'success'
                  AND network_applied = 1
            """, (user_id,)).fetchall()

        results = {
            "success": 0,
            "failed": 0,
            "skipped": 0,
        }

        guild_ids = list(
            dict.fromkeys(row[0] for row in rows)
        )

        for guild_id in guild_ids:
            guild = self.bot.get_guild(guild_id)

            if guild is None:
                detail = (
                    "GateKeeper is not currently connected "
                    "to this server."
                )

                self.record_action(
                    user_id, guild_id, "unban", "failed",
                    detail, moderator_id, False
                )

                results["failed"] += 1
                continue

            try:
                await guild.fetch_ban(
                    discord.Object(id=user_id)
                )

            except discord.NotFound:
                detail = "User was already unbanned."

                self.record_action(
                    user_id, guild.id, "unban", "skipped",
                    detail, moderator_id, False
                )

                await self.send_guild_log(
                    guild, user_id, "unban", "skipped",
                    detail, moderator_id
                )

                results["skipped"] += 1
                continue

            except (
                discord.Forbidden,
                discord.HTTPException,
            ) as error:
                detail = f"Could not check ban: {error}"

                self.record_action(
                    user_id, guild.id, "unban", "failed",
                    detail, moderator_id, False
                )

                await self.send_guild_log(
                    guild, user_id, "unban", "failed",
                    detail, moderator_id
                )

                results["failed"] += 1
                continue

            try:
                await guild.unban(
                    discord.Object(id=user_id),
                    reason=f"GateKeeper global unban: {reason}",
                )

                detail = (
                    "GateKeeper successfully removed its global ban."
                )

                self.record_action(
                    user_id, guild.id, "unban", "success",
                    detail, moderator_id, False
                )

                await self.send_guild_log(
                    guild, user_id, "unban", "success",
                    detail, moderator_id
                )

                results["success"] += 1

            except (
                discord.Forbidden,
                discord.HTTPException,
            ) as error:
                detail = f"Unban failed: {error}"

                self.record_action(
                    user_id, guild.id, "unban", "failed",
                    detail, moderator_id, False
                )

                await self.send_guild_log(
                    guild, user_id, "unban", "failed",
                    detail, moderator_id
                )

                results["failed"] += 1

        with self.connect() as db:
            db.execute("""
                UPDATE global_bans
                SET active = 0
                WHERE user_id = ?
            """, (user_id,))

        return results

    # --------------------------------------------------
    # GLOBAL BAN COMMAND
    # --------------------------------------------------

    @app_commands.command(
        name="globalban",
        description="Ban a user across participating GateKeeper servers.",
    )
    @app_commands.describe(
        user_id="Discord user ID or user mention.",
        reason="Required reason for the global ban.",
    )
    async def globalban(
        self,
        interaction: discord.Interaction,
        user_id: str,
        reason: str,
    ):
        if not self.is_global_staff(interaction.user.id):
            await interaction.response.send_message(
                "You are not authorised global staff.",
                ephemeral=True,
            )
            return

        target_id = parse_discord_user_id(user_id)

        if target_id is None:
            await interaction.response.send_message(
                "Invalid Discord user ID. Enter a numeric ID "
                "or a valid Discord user mention.",
                ephemeral=True,
            )
            return

        reason = reason.strip()

        if not reason:
            await interaction.response.send_message(
                "A reason is required.",
                ephemeral=True,
            )
            return

        if len(reason) > 500:
            await interaction.response.send_message(
                "The reason must be 500 characters or fewer.",
                ephemeral=True,
            )
            return

        if self.is_protected(target_id):
            await interaction.response.send_message(
                "That account is protected and cannot be globally banned.",
                ephemeral=True,
            )
            return

        guild_ids = self.participating_guild_ids()

        if not guild_ids:
            await interaction.response.send_message(
                "There are no participating servers.",
                ephemeral=True,
            )
            return

        with self.connect() as db:
            existing = db.execute("""
                SELECT active
                FROM global_bans
                WHERE user_id = ?
            """, (target_id,)).fetchone()

            if existing and existing[0] == 1:
                await interaction.response.send_message(
                    "That user already has an active global ban.",
                    ephemeral=True,
                )
                return

            db.execute("""
                INSERT INTO global_bans (
                    user_id, reason, moderator_id,
                    created_at, active
                )
                VALUES (?, ?, ?, ?, 1)
                ON CONFLICT(user_id) DO UPDATE SET
                    reason = excluded.reason,
                    moderator_id = excluded.moderator_id,
                    created_at = excluded.created_at,
                    active = 1
            """, (
                target_id,
                reason,
                interaction.user.id,
                current_time(),
            ))

        await interaction.response.defer(ephemeral=True)

        results = {
            "success": 0,
            "failed": 0,
            "skipped": 0,
        }

        for guild_id in guild_ids:
            guild = self.bot.get_guild(guild_id)

            if guild is None:
                detail = (
                    "GateKeeper is not connected to this server."
                )

                self.record_action(
                    target_id, guild_id, "ban", "failed",
                    detail, interaction.user.id, False
                )

                await self.send_staff_log(
                    title="Global Ban — Server Unavailable",
                    description=(
                        f"**Server ID:** `{guild_id}`\n"
                        f"**Target user:** `{target_id}`\n"
                        f"**Moderator:** `{interaction.user.id}`\n"
                        f"**Details:** {detail}"
                    ),
                    colour=discord.Colour.orange(),
                )

                results["failed"] += 1
                continue

            result = await self.apply_ban_to_guild(
                guild,
                target_id,
                reason,
                interaction.user.id,
            )

            if result == "success":
                results["success"] += 1
            elif result == "failed":
                results["failed"] += 1
            else:
                results["skipped"] += 1

        # --------------------------------------------------
        # DM USER ONCE AFTER SUCCESSFUL GLOBAL BAN
        # --------------------------------------------------

        dm_status = (
            "Not sent: no participating server successfully applied the ban."
        )

        if results["success"] > 0:
            dm_sent = await self.notify_global_ban_user(
                target_id,
                reason,
                interaction.user.id,
                results["success"],
            )

            dm_status = (
                "Successfully delivered."
                if dm_sent
                else (
                    "Could not be delivered; the user's DMs "
                    "may be closed or GateKeeper may be blocked."
                )
            )

        await self.send_staff_log(
            title="Global Ban DM Delivery",
            description=(
                f"**Target user:** `{target_id}`\n"
                f"**Delivery result:** {dm_status}"
            ),
            colour=(
                discord.Colour.green()
                if dm_status == "Successfully delivered."
                else discord.Colour.orange()
            ),
        )

        # --------------------------------------------------
        # GLOBAL BAN STAFF SUMMARY
        # --------------------------------------------------

        await self.send_staff_log(
            title="Global Ban Issued",
            description=(
                f"**Target user:** `{target_id}`\n"
                f"**Moderator:** {interaction.user} "
                f"(`{interaction.user.id}`)\n"
                f"**Reason:** {reason}"
            ),
            colour=discord.Colour.red(),
            fields=[
                ("Successful bans", results["success"]),
                ("Failed bans", results["failed"]),
                ("Skipped", results["skipped"]),
                ("Participating servers", len(guild_ids)),
                ("DM notification", dm_status),
            ],
        )

        await interaction.followup.send(
            f"**Global ban recorded for `{target_id}`.**\n"
            f"Moderator: {interaction.user.mention}\n"
            f"Reason: {reason}\n\n"
            f"Successful: **{results['success']}**\n"
            f"Failed: **{results['failed']}**\n"
            f"Skipped: **{results['skipped']}**\n"
            f"Servers checked: **{len(guild_ids)}**\n\n"
            f"DM notification: **{dm_status}**",
            ephemeral=True,
        )

    # --------------------------------------------------
    # GLOBAL UNBAN COMMAND
    # --------------------------------------------------

    @app_commands.command(
        name="globalunban",
        description="Remove an active GateKeeper global ban.",
    )
    async def globalunban(
        self,
        interaction: discord.Interaction,
        user_id: str,
        reason: str,
    ):
        if not self.is_global_staff(interaction.user.id):
            await interaction.response.send_message(
                "You are not authorised global staff.",
                ephemeral=True,
            )
            return

        target_id = parse_discord_user_id(user_id)
        reason = reason.strip()

        if target_id is None or not reason:
            await interaction.response.send_message(
                "Enter a valid Discord user ID or mention "
                "and an unban reason.",
                ephemeral=True,
            )
            return

        if len(reason) > 500:
            await interaction.response.send_message(
                "The reason must be 500 characters or fewer.",
                ephemeral=True,
            )
            return

        with self.connect() as db:
            row = db.execute("""
                SELECT active
                FROM global_bans
                WHERE user_id = ?
            """, (target_id,)).fetchone()

        if not row or not row[0]:
            await interaction.response.send_message(
                "That user has no active global ban.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        results = await self.remove_global_ban(
            target_id,
            interaction.user.id,
            reason,
        )

        await self.send_staff_log(
            title="Global Ban Removed",
            description=(
                f"**Target user:** `{target_id}`\n"
                f"**Moderator:** {interaction.user} "
                f"(`{interaction.user.id}`)\n"
                f"**Reason:** {reason}"
            ),
            colour=discord.Colour.green(),
            fields=[
                ("Successful unbans", results["success"]),
                ("Failed unbans", results["failed"]),
                ("Already unbanned", results["skipped"]),
            ],
        )

        await interaction.followup.send(
            f"Global ban removal processed for `{target_id}`.\n"
            f"Successful unbans: **{results['success']}**\n"
            f"Failed unbans: **{results['failed']}**\n"
            f"Already unbanned: **{results['skipped']}**",
            ephemeral=True,
        )

    # --------------------------------------------------
    # GLOBAL BAN CHECK
    # --------------------------------------------------

    @app_commands.command(
        name="globalbancheck",
        description="Check a user's global ban status.",
    )
    async def globalbancheck(
        self,
        interaction: discord.Interaction,
        user_id: str,
    ):
        target_id = parse_discord_user_id(user_id)

        if target_id is None:
            await interaction.response.send_message(
                "Enter a valid Discord user ID or user mention.",
                ephemeral=True,
            )
            return

        with self.connect() as db:
            row = db.execute("""
                SELECT reason, moderator_id, created_at, active
                FROM global_bans
                WHERE user_id = ?
            """, (target_id,)).fetchone()

        if not row:
            await interaction.response.send_message(
                "No global ban record was found.",
                ephemeral=True,
            )
            return

        reason, moderator_id, created_at, active = row

        embed = discord.Embed(
            title="Global Ban Record",
            colour=(
                discord.Colour.red()
                if active
                else discord.Colour.green()
            ),
        )

        embed.add_field(
            name="User ID",
            value=str(target_id),
            inline=True,
        )

        embed.add_field(
            name="Status",
            value="Active" if active else "Inactive",
            inline=True,
        )

        embed.add_field(
            name="Moderator ID",
            value=str(moderator_id),
        )

        embed.add_field(
            name="Reason",
            value=reason[:1000],
            inline=False,
        )

        embed.add_field(
            name="Created",
            value=created_at,
            inline=False,
        )

        await interaction.response.send_message(
            embed=embed,
            ephemeral=True,
        )

    # --------------------------------------------------
    # GLOBAL BAN LIST
    # --------------------------------------------------

    @app_commands.command(
        name="globalbanlist",
        description="View active global bans.",
    )
    async def globalbanlist(
        self,
        interaction: discord.Interaction,
    ):
        if not self.is_global_staff(interaction.user.id):
            await interaction.response.send_message(
                "You are not authorised global staff.",
                ephemeral=True,
            )
            return

        with self.connect() as db:
            rows = db.execute("""
                SELECT user_id, reason, moderator_id
                FROM global_bans
                WHERE active = 1
                ORDER BY created_at DESC
                LIMIT 20
            """).fetchall()

        if not rows:
            await interaction.response.send_message(
                "There are no active global bans.",
                ephemeral=True,
            )
            return

        lines = [
            f"**{user_id}** — {reason[:120]} "
            f"(Moderator: `{moderator_id}`)"
            for user_id, reason, moderator_id in rows
        ]

        await interaction.response.send_message(
            "**Active GateKeeper Global Bans**\n"
            + "\n".join(lines),
            ephemeral=True,
        )

    # --------------------------------------------------
    # SERVER OPT IN
    # --------------------------------------------------

    @app_commands.command(
        name="globalbanoptin",
        description="Join the GateKeeper Global Ban Network.",
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(administrator=True)
    async def globalbanoptin(
        self,
        interaction: discord.Interaction,
    ):
        guild = interaction.guild

        with self.connect() as db:
            db.execute("""
                INSERT INTO global_ban_servers (
                    guild_id, enabled, joined_at
                )
                VALUES (?, 1, ?)
                ON CONFLICT(guild_id) DO UPDATE SET
                    enabled = 1,
                    joined_at = excluded.joined_at
            """, (guild.id, current_time()))

        await interaction.response.defer(ephemeral=True)

        with self.connect() as db:
            active_bans = db.execute("""
                SELECT user_id, reason, moderator_id
                FROM global_bans
                WHERE active = 1
            """).fetchall()

        results = {
            "success": 0,
            "failed": 0,
            "skipped": 0,
        }

        for target_id, reason, moderator_id in active_bans:
            result = await self.apply_ban_to_guild(
                guild,
                target_id,
                reason,
                moderator_id,
            )

            if result == "success":
                results["success"] += 1
            elif result == "failed":
                results["failed"] += 1
            else:
                results["skipped"] += 1

        await self.send_staff_log(
            title="Server Joined Global Ban Network",
            description=(
                f"**Server:** {guild.name} (`{guild.id}`)\n"
                f"**Administrator:** {interaction.user} "
                f"(`{interaction.user.id}`)"
            ),
            colour=discord.Colour.green(),
            fields=[
                ("Existing bans applied", results["success"]),
                ("Failures", results["failed"]),
                ("Skipped", results["skipped"]),
            ],
        )

        await interaction.followup.send(
            "This server has joined the Global Ban Network.\n"
            f"Applied: **{results['success']}**\n"
            f"Failed: **{results['failed']}**\n"
            f"Skipped: **{results['skipped']}**",
            ephemeral=True,
        )

    # --------------------------------------------------
    # SERVER OPT OUT
    # --------------------------------------------------

    @app_commands.command(
        name="globalbanoptout",
        description="Leave the GateKeeper Global Ban Network.",
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(administrator=True)
    async def globalbanoptout(
        self,
        interaction: discord.Interaction,
    ):
        with self.connect() as db:
            db.execute("""
                UPDATE global_ban_servers
                SET enabled = 0
                WHERE guild_id = ?
            """, (interaction.guild.id,))

        await self.send_staff_log(
            title="Server Left Global Ban Network",
            description=(
                f"**Server:** {interaction.guild.name} "
                f"(`{interaction.guild.id}`)\n"
                f"**Administrator:** {interaction.user} "
                f"(`{interaction.user.id}`)"
            ),
            colour=discord.Colour.orange(),
        )

        await interaction.response.send_message(
            "This server has opted out. Future global bans will "
            "not be applied here. Existing bans are unchanged.",
            ephemeral=True,
        )

    # --------------------------------------------------
    # SUBMIT APPEAL
    # --------------------------------------------------

    @app_commands.command(
        name="globalbanappeal",
        description="Appeal your GateKeeper global ban.",
    )
    @app_commands.describe(
        appeal="Explain why your global ban should be reviewed."
    )
    async def globalbanappeal(
        self,
        interaction: discord.Interaction,
        appeal: str,
    ):
        appeal = appeal.strip()

        if not appeal:
            await interaction.response.send_message(
                "Please provide an explanation.",
                ephemeral=True,
            )
            return

        if len(appeal) > 1500:
            await interaction.response.send_message(
                "Your appeal must be 1,500 characters or fewer.",
                ephemeral=True,
            )
            return

        with self.connect() as db:
            ban = db.execute("""
                SELECT active
                FROM global_bans
                WHERE user_id = ?
            """, (interaction.user.id,)).fetchone()

            if not ban or not ban[0]:
                await interaction.response.send_message(
                    "You do not currently have an active global ban.",
                    ephemeral=True,
                )
                return

            pending = db.execute("""
                SELECT id
                FROM global_ban_appeals
                WHERE user_id = ?
                  AND status = 'pending'
            """, (interaction.user.id,)).fetchone()

            if pending:
                await interaction.response.send_message(
                    f"You already have a pending appeal: "
                    f"`#{pending[0]}`.",
                    ephemeral=True,
                )
                return

            cursor = db.execute("""
                INSERT INTO global_ban_appeals (
                    user_id, appeal_text, created_at
                )
                VALUES (?, ?, ?)
            """, (
                interaction.user.id,
                appeal,
                current_time(),
            ))

            appeal_id = cursor.lastrowid

        await self.send_staff_log(
            title="New Global Ban Appeal",
            description=(
                f"**Appeal ID:** `{appeal_id}`\n"
                f"**User:** {interaction.user} "
                f"(`{interaction.user.id}`)\n"
                f"**Appeal:**\n{appeal}"
            ),
            colour=discord.Colour.gold(),
        )

        await interaction.response.send_message(
            f"Your appeal has been submitted. "
            f"Reference: `#{appeal_id}`.",
            ephemeral=True,
        )

    # --------------------------------------------------
    # VIEW PENDING APPEALS
    # --------------------------------------------------

    @app_commands.command(
        name="globalbanappeals",
        description="View pending global ban appeals.",
    )
    async def globalbanappeals(
        self,
        interaction: discord.Interaction,
    ):
        if not self.is_global_staff(interaction.user.id):
            await interaction.response.send_message(
                "You are not authorised global staff.",
                ephemeral=True,
            )
            return

        with self.connect() as db:
            rows = db.execute("""
                SELECT id, user_id, appeal_text, created_at
                FROM global_ban_appeals
                WHERE status = 'pending'
                ORDER BY created_at ASC
                LIMIT 15
            """).fetchall()

        if not rows:
            await interaction.response.send_message(
                "There are no pending appeals.",
                ephemeral=True,
            )
            return

        lines = []

        for appeal_id, user_id, appeal_text, created_at in rows:
            lines.append(
                f"**Appeal #{appeal_id}** — User `{user_id}`\n"
                f"{appeal_text[:500]}\n"
                f"Submitted: {created_at}"
            )

        await interaction.response.send_message(
            "\n\n".join(lines),
            ephemeral=True,
        )

    # --------------------------------------------------
    # REVIEW APPEAL AND NOTIFY USER
    # --------------------------------------------------

    @app_commands.command(
        name="globalbanappealreview",
        description="Approve or reject a global ban appeal.",
    )
    @app_commands.choices(decision=[
        app_commands.Choice(
            name="Approve (remove global ban)",
            value="approve",
        ),
        app_commands.Choice(
            name="Reject",
            value="reject",
        ),
    ])
    async def globalbanappealreview(
        self,
        interaction: discord.Interaction,
        appeal_id: int,
        decision: app_commands.Choice[str],
        note: str,
    ):
        if not self.is_global_staff(interaction.user.id):
            await interaction.response.send_message(
                "You are not authorised global staff.",
                ephemeral=True,
            )
            return

        note = note.strip()

        if not note:
            await interaction.response.send_message(
                "Please provide a review note.",
                ephemeral=True,
            )
            return

        if len(note) > 1000:
            await interaction.response.send_message(
                "The review note must be 1,000 characters or fewer.",
                ephemeral=True,
            )
            return

        with self.connect() as db:
            appeal = db.execute("""
                SELECT user_id, status
                FROM global_ban_appeals
                WHERE id = ?
            """, (appeal_id,)).fetchone()

        if not appeal:
            await interaction.response.send_message(
                "That appeal was not found.",
                ephemeral=True,
            )
            return

        user_id, status = appeal

        if status != "pending":
            await interaction.response.send_message(
                "That appeal has already been reviewed.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        if decision.value == "approve":
            results = await self.remove_global_ban(
                user_id,
                interaction.user.id,
                f"Appeal #{appeal_id} approved: {note}",
            )

            new_status = "approved"

            result_text = (
                f"Successful unbans: {results['success']}\n"
                f"Failed unbans: {results['failed']}\n"
                f"Already unbanned: {results['skipped']}"
            )

        else:
            new_status = "rejected"
            result_text = "The appeal was rejected."

        with self.connect() as db:
            db.execute("""
                UPDATE global_ban_appeals
                SET status = ?,
                    reviewed_by = ?,
                    review_note = ?,
                    reviewed_at = ?
                WHERE id = ?
                  AND status = 'pending'
            """, (
                new_status,
                interaction.user.id,
                note,
                current_time(),
                appeal_id,
            ))

        await self.send_staff_log(
            title=f"Global Ban Appeal {new_status.title()}",
            description=(
                f"**Appeal ID:** `{appeal_id}`\n"
                f"**Appellant:** `{user_id}`\n"
                f"**Reviewer:** {interaction.user} "
                f"(`{interaction.user.id}`)\n"
                f"**Decision:** {new_status.title()}\n"
                f"**Staff note:** {note}\n\n"
                f"{result_text}"
            ),
            colour=(
                discord.Colour.green()
                if decision.value == "approve"
                else discord.Colour.red()
            ),
        )

        try:
            appellant = await self.bot.fetch_user(user_id)

            if decision.value == "approve":
                notification = (
                    "Your GateKeeper global ban appeal has been approved.\n\n"
                    "GateKeeper has marked your global ban as removed "
                    "and attempted to remove its bans from participating "
                    "servers.\n\n"
                    f"**Staff note:** {note}\n\n"
                    f"Appeal reference: #{appeal_id}"
                )
            else:
                notification = (
                    "Your GateKeeper global ban appeal has been rejected.\n\n"
                    f"**Staff note:** {note}\n\n"
                    f"Appeal reference: #{appeal_id}"
                )

            await appellant.send(notification)

            notification_status = "Successfully delivered by DM."

        except discord.Forbidden:
            notification_status = (
                "DM failed: the user has closed their DMs "
                "or blocked GateKeeper."
            )

        except discord.HTTPException as error:
            notification_status = f"DM delivery failed: {error}"

        await self.send_staff_log(
            title="Appeal Notification Delivery",
            description=(
                f"**Appeal:** `#{appeal_id}`\n"
                f"**User:** `{user_id}`\n"
                f"**Delivery result:** {notification_status}"
            ),
            colour=(
                discord.Colour.green()
                if notification_status.startswith("Successfully")
                else discord.Colour.orange()
            ),
        )

        await interaction.followup.send(
            f"Appeal #{appeal_id} {new_status}.\n\n"
            f"{result_text}\n\n"
            f"Appellant notification: {notification_status}",
            ephemeral=True,
        )


# --------------------------------------------------
# LOAD COG
# --------------------------------------------------

async def setup(bot):
    await bot.add_cog(GlobalBanSystem(bot))
