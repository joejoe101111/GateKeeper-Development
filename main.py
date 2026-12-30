import discord
from discord.ext import commands
from dotenv import load_dotenv
from pathlib import Path
import os

# Load .env
env_path = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=env_path)

TOKEN = os.getenv("DISCORD_TOKEN")

if not TOKEN:
    raise ValueError("Discord bot token is missing from .env!")

# Bot intents
intents = discord.Intents.default()
intents.members = True
intents.message_content = True

# Create bot
class GateKeeper(commands.Bot):

    def __init__(self):
        super().__init__(
            command_prefix="!",
            intents=intents
        )

    async def setup_hook(self):
        # Load all bot systems
        extensions = [
            "cogs.moderation",
            "cogs.security",
            "cogs.verification",
            "cogs.logging",
            "cogs.welcome"
        ]

        for extension in extensions:
            try:
                await self.load_extension(extension)
                print(f"[LOADED] {extension}")
            except Exception as error:
                print(f"[ERROR] {extension}: {error}")

        await self.tree.sync()
        print("[SYNCED] Slash commands")

    async def on_ready(self):
        print("--------------------------------")
        print(f"GateKeeper ONLINE: {self.user}")
        print(f"Connected to {len(self.guilds)} servers")
        print("--------------------------------")


bot = GateKeeper()

bot.run(TOKEN)

