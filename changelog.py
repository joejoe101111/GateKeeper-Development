
import discord
from discord import app_commands
from discord.ext import commands


# ==================================================
# GATEKEEPER CHANGELOG
# ==================================================

# Add new releases at the TOP of this list.
# Edit this section whenever GateKeeper gets an update.

CHANGELOG = [
    {
        "version": "0.5.0",
        "date": "31 December 2026",
        "changes": [
            ("New Features", [
                "Added moderation commands.",
                "Added automatic moderation logging.",
                "Added live bot status monitoring.",
                "Added SQLite database storage.",
            ]),
            ("Improvements", [
                "Introduced multi-server configuration.",
                "Improved moderation permission checks.",
            ]),
            ("Bug Fixes", [
                "Improved moderation error handling.",
            ]),
        ],
    },

    
    {
        "version": "0.4.0",
        "date": "26 December 2026",
        "changes": [
            ("New Features", [
                "Initial GateKeeper development release.",
            ]),
        ],
    },
]


# ==================================================
# CHANGELOG COG
# ==================================================

class Changelog(commands.Cog):

    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(
        name="changelog",
        description="View the latest GateKeeper updates."
    )
    @app_commands.guild_only()
    async def changelog(self, interaction: discord.Interaction):

        if not CHANGELOG:
            await interaction.response.send_message(
                "There are currently no changelog entries.",
                ephemeral=True
            )
            return

        embed = discord.Embed(
            title="GateKeeper Changelog",
            description=(
                "Here are the latest updates and improvements "
                "made to GateKeeper."
            ),
            colour=discord.Colour.blue()
        )

        # Display the three most recent releases.
        for release in CHANGELOG[:3]:

            release_text = []

            for category, items in release["changes"]:

                release_text.append(f"**{category}**")

                for item in items:
                    release_text.append(f"• {item}")

                release_text.append("")

            value = "\n".join(release_text).strip()

            # Discord field values have a 1024-character limit.
            if len(value) > 1024:
                value = value[:1000] + "\n...More updates available."

            embed.add_field(
                name=(
                    f"Version {release['version']} "
                    f"— {release['date']}"
                ),
                value=value or "No changes listed.",
                inline=False
            )

        embed.set_footer(
            text="GateKeeper • Official Update History"
        )

        await interaction.response.send_message(
            embed=embed
        )


# ==================================================
# LOAD COG
# ==================================================

async def setup(bot):
    await bot.add_cog(Changelog(bot))
