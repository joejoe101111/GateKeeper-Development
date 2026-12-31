
import discord
from discord.ext import commands
from dotenv import load_dotenv
from pathlib import Path
import os


# ==================================================
# LOAD ENVIRONMENT VARIABLES
# ==================================================

BASE_DIR = Path(__file__).resolve().parent

load_dotenv(BASE_DIR / ".env")

TOKEN = os.getenv("DISCORD_TOKEN")

if not TOKEN:
    raise RuntimeError(
        "DISCORD_TOKEN was not found. Check your .env file."
    )


# ==================================================
# BOT INTENTS
# ==================================================

intents = discord.Intents.default()

intents.members = True
intents.message_content = True


# ==================================================
# GATEKEEPER BOT
# ==================================================

class GateKeeper(commands.Bot):

    def __init__(self):

        super().__init__(
            command_prefix="!",
            intents=intents
        )

    async def setup_hook(self):

        initial_extensions = [
            "cogs.moderation",
            "cogs.security",
            "cogs.verification",
            "cogs.logging",
            "cogs.welcome",
            "cogs.status",
            "cogs.changelog"
        ]

        # Load all extensions.
        for extension in initial_extensions:

            try:
                await self.load_extension(extension)

                print(f"[LOADED] {extension}")

            except Exception as error:

                print(
                    f"[ERROR] Could not load {extension}: "
                    f"{type(error).__name__}: {error}"
                )

        # Synchronise slash commands.
        try:
            await self.tree.sync()

            print("[SYNCED] Slash commands")

        except discord.HTTPException as error:

            print(f"[ERROR] Slash command sync failed: {error}")


    async def on_ready(self):

        print("----------------------------------")
        print(f"GateKeeper ONLINE: {self.user}")
        print(f"Connected to {len(self.guilds)} servers")
        print("----------------------------------")


# ==================================================
# START BOT
# ==================================================

bot = GateKeeper()

bot.run(TOKEN)
