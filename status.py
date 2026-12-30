
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks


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
    with get_database() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS status_settings (
                guild_id INTEGER PRIMARY KEY,
                channel_id INTEGER NOT NULL,
                message_id INTEGER
            )
        """)
        db.commit()


# ==================================================
# STATUS COG
# ==================================================

class Status(commands.Cog):

    def __init__(self, bot):
        self.bot = bot
        initialise_database()
        self.status_updater.start()

    async def cog_unload(self):
        self.status_updater.cancel()

    # --------------------------------------------------
    # STATUS EMBED
    # --------------------------------------------------

    def create_status_embed(self):

        embed = discord.Embed(
            title="GateKeeper | Live Bot Status",
            description=(
                "GateKeeper is currently connected to Discord "
                "and running."
            ),
            colour=discord.Colour.green(),
            timestamp=datetime.now(timezone.utc)
        )

        embed.add_field(
            name="Status",
            value="🟢 Online",
            inline=True
        )

        embed.add_field(
            name="Servers Connected",
            value=str(len(self.bot.guilds)),
            inline=True
        )

        embed.add_field(
            name="Gateway Latency",
            value=f"{round(self.bot.latency * 1000)} ms",
            inline=True
        )

        embed.set_footer(
            text="GateKeeper Live Status • Updates every 60 seconds"
        )

        return embed

    # --------------------------------------------------
    # UPDATE STATUS MESSAGE
    # --------------------------------------------------

    async def update_status(self, guild_id, channel_id, message_id):

        guild = self.bot.get_guild(guild_id)

        if guild is None:
            return

        channel = guild.get_channel(channel_id)

        if channel is None:
            return

        embed = self.create_status_embed()

        try:
            if message_id:
                try:
                    message = await channel.fetch_message(message_id)
                    await message.edit(embed=embed)
                    return

                except discord.NotFound:
                    # The old status message was deleted.
                    pass

            # Create a new message if one does not exist.
            message = await channel.send(embed=embed)

            with get_database() as db:
                db.execute(
                    """
                    UPDATE status_settings
                    SET message_id = ?
                    WHERE guild_id = ?
                    """,
                    (message.id, guild_id)
                )
                db.commit()

        except discord.Forbidden:
            print(
                f"[STATUS] Missing permissions in channel {channel_id}."
            )

        except discord.HTTPException as error:
            print(f"[STATUS] Discord error: {error}")

    # --------------------------------------------------
    # AUTOMATIC STATUS UPDATER
    # --------------------------------------------------

    @tasks.loop(seconds=60)
    async def status_updater(self):

        with get_database() as db:
            settings = db.execute(
                """
                SELECT guild_id, channel_id, message_id
                FROM status_settings
                """
            ).fetchall()

        for setting in settings:
            await self.update_status(
                setting["guild_id"],
                setting["channel_id"],
                setting["message_id"]
            )

    @status_updater.before_loop
    async def before_status_updater(self):
        await self.bot.wait_until_ready()

    # --------------------------------------------------
    # CONFIGURE STATUS CHANNEL
    # --------------------------------------------------

    @app_commands.command(
        name="setstatuschannel",
        description="Set the channel for GateKeeper's live status."
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(administrator=True)
    async def setstatuschannel(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel
    ):

        bot_member = interaction.guild.get_member(self.bot.user.id)

        permissions = channel.permissions_for(bot_member)

        if not permissions.view_channel:
            await interaction.response.send_message(
                "I need permission to view that channel.",
                ephemeral=True
            )
            return

        if not permissions.send_messages or not permissions.embed_links:
            await interaction.response.send_message(
                "I need **Send Messages** and **Embed Links** "
                "permissions in that channel.",
                ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)

        try:
            message = await channel.send(
                embed=self.create_status_embed()
            )

        except discord.Forbidden:
            await interaction.followup.send(
                "I couldn't send a status message in that channel. "
                "Please check my permissions.",
                ephemeral=True
            )
            return

        except discord.HTTPException as error:
            print(f"[STATUS] Could not create status message: {error}")

            await interaction.followup.send(
                "Discord returned an error while creating the status message.",
                ephemeral=True
            )
            return

        with get_database() as db:
            db.execute(
                """
                INSERT INTO status_settings (
                    guild_id,
                    channel_id,
                    message_id
                )
                VALUES (?, ?, ?)
                ON CONFLICT(guild_id)
                DO UPDATE SET
                    channel_id = excluded.channel_id,
                    message_id = excluded.message_id
                """,
                (
                    interaction.guild.id,
                    channel.id,
                    message.id
                )
            )
            db.commit()

        await interaction.followup.send(
            f"GateKeeper's live status has been configured in {channel.mention}!",
            ephemeral=True
        )

    # --------------------------------------------------
    # CHECK STATUS CONFIGURATION
    # --------------------------------------------------

    @app_commands.command(
        name="statuschannel",
        description="Check the configured GateKeeper status channel."
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(administrator=True)
    async def statuschannel(
        self,
        interaction: discord.Interaction
    ):

        with get_database() as db:
            setting = db.execute(
                """
                SELECT channel_id
                FROM status_settings
                WHERE guild_id = ?
                """,
                (interaction.guild.id,)
            ).fetchone()

        if setting is None:
            message = (
                "No status channel has been configured. "
                "Use `/setstatuschannel` to set one."
            )
        else:
            channel = interaction.guild.get_channel(
                setting["channel_id"]
            )

            if channel is None:
                message = (
                    "The configured status channel no longer exists. "
                    "Please configure another using `/setstatuschannel`."
                )
            else:
                message = (
                    f"GateKeeper's live status channel is {channel.mention}."
                )

        await interaction.response.send_message(
            message,
            ephemeral=True
        )


# ==================================================
# LOAD COG
# ==================================================

async def setup(bot):
    await bot.add_cog(Status(bot))
