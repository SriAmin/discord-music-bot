import logging
import os

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

from music import Music

load_dotenv()

# One handler for everything (ours and discord.py's). force=True replaces any
# handler a library installed, which also removes the duplicated log lines.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s %(message)s",
    force=True,
)
# discord.py's voice chatter is noisy at INFO; keep only warnings from it.
logging.getLogger("discord.voice_state").setLevel(logging.WARNING)
logging.getLogger("discord.player").setLevel(logging.WARNING)
TOKEN = os.environ["DISCORD_TOKEN"]

# discord.py needs libopus for voice; macOS/Homebrew isn't always auto-found.
if not discord.opus.is_loaded():
    for path in ("/opt/homebrew/lib/libopus.dylib", "/usr/local/lib/libopus.dylib"):
        try:
            discord.opus.load_opus(path)
            break
        except OSError:
            continue


class MusicBot(commands.Bot):
    def __init__(self) -> None:
        # No message-content intent needed: everything is slash commands.
        super().__init__(command_prefix=commands.when_mentioned,
                         intents=discord.Intents.default(),
                         # Slash commands work in servers only, never in DMs.
                         allowed_contexts=app_commands.AppCommandContext(guild=True))
        self._removed_server_commands = False

    async def setup_hook(self) -> None:
        await self.add_cog(Music(self))
        # Register globally, so the commands work in every server we're in.
        await self.tree.sync()

    async def on_ready(self) -> None:
        logging.getLogger("main").info("Logged in as %s", self.user)
        if not self._removed_server_commands:  # on_ready can fire again
            self._removed_server_commands = True
            await self._remove_server_commands()

    async def _remove_server_commands(self) -> None:
        """Delete old per-server registrations, which would show up twice."""
        for guild in self.guilds:
            try:
                if await self.tree.fetch_commands(guild=guild):
                    # Our local tree has nothing per-server, so this empties it.
                    await self.tree.sync(guild=guild)
            except discord.HTTPException:
                logging.getLogger("main").warning(
                    "Couldn't remove old commands in %s", guild, exc_info=True)


if __name__ == "__main__":
    MusicBot().run(TOKEN, log_handler=None)  # logging is configured above
