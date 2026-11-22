"""Slash commands."""
import asyncio
import logging

import discord
from discord import app_commands
from discord.ext import commands

import ytdl
from player import MAX_QUEUE_SIZE, Player, format_duration, track_embed

log = logging.getLogger(__name__)
QUEUE_PAGE_SIZE = 10


async def _fail_deferred(interaction: discord.Interaction, message: str) -> None:
    """Send an ephemeral error after a public defer.

    A public "thinking..." message can't be turned ephemeral, so remove it and
    send the error as a fresh ephemeral follow-up.
    """
    await interaction.delete_original_response()
    await interaction.followup.send(message, ephemeral=True)


def _user_channel(interaction: discord.Interaction) -> discord.VoiceChannel | None:
    voice = getattr(interaction.user, "voice", None)
    return voice.channel if voice else None


@app_commands.guild_only()
class Music(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.player = Player()

    # --- helpers -------------------------------------------------------------
    async def _require_same_channel(self, interaction: discord.Interaction) -> bool:
        """Controls only work from inside the bot's voice channel."""
        if not self.player.connected:
            await interaction.response.send_message(
                "I'm not in a voice channel.", ephemeral=True)
            return False
        channel = _user_channel(interaction)
        if channel is None or channel.id != self.player.voice.channel.id:
            await interaction.response.send_message(
                "You need to be in my voice channel to do that.", ephemeral=True)
            return False
        return True

    # --- commands ------------------------------------------------------------
    @app_commands.command(name="play", description="Play a YouTube URL or search text")
    @app_commands.describe(query="YouTube link or search text")
    async def play(self, interaction: discord.Interaction, query: str) -> None:
        channel = _user_channel(interaction)
        if channel is None:
            await interaction.response.send_message(
                "Join a voice channel first.", ephemeral=True)
            return
        p = self.player
        if p.connected and p.voice.channel.id != channel.id and p.busy:
            await interaction.response.send_message(
                f"I'm already playing in {p.voice.channel.mention}.", ephemeral=True)
            return
        if p.full:
            await interaction.response.send_message(
                f"The queue is full ({MAX_QUEUE_SIZE} tracks).", ephemeral=True)
            return

        await interaction.response.defer()  # yt-dlp can take >3s
        try:
            track = await ytdl.resolve(query)
        except ytdl.YtdlError as e:
            await _fail_deferred(interaction, str(e))
            return
        except Exception:
            log.exception("Unexpected lookup error")
            await _fail_deferred(interaction, "Something went wrong looking that up.")
            return

        # Re-check: state may have changed while we were resolving.
        if p.full:
            await _fail_deferred(interaction, f"The queue is full ({MAX_QUEUE_SIZE} tracks).")
            return
        if p.connected and p.voice.channel.id != channel.id and p.busy:
            await _fail_deferred(
                interaction, f"I'm already playing in {p.voice.channel.mention}.")
            return
        try:
            await p.connect(channel)
        except (discord.ClientException, discord.Forbidden, asyncio.TimeoutError):
            log.exception("Voice connect failed")
            await _fail_deferred(
                interaction, "I couldn't join your voice channel (check my permissions).")
            return

        track.requested_by = interaction.user.display_name
        log.info("/play by %s -> %r", track.requested_by, track.title)
        position = p.add(track, interaction.channel)
        heading = "▶️ Now playing" if position == 0 else f"➕ Queued — #{position}"
        await interaction.followup.send(embed=track_embed(track, heading))

    @app_commands.command(name="skip", description="Skip the current track")
    async def skip(self, interaction: discord.Interaction) -> None:
        if not await self._require_same_channel(interaction):
            return
        skipped = self.player.skip()
        if skipped is None:
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)
            return
        await interaction.response.send_message(f"⏭️ Skipped **{skipped.title}**")

    @app_commands.command(name="pause", description="Pause playback")
    async def pause(self, interaction: discord.Interaction) -> None:
        if not await self._require_same_channel(interaction):
            return
        voice = self.player.voice
        if voice.is_paused():
            await interaction.response.send_message("Already paused.", ephemeral=True)
        elif not voice.is_playing():
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)
        else:
            voice.pause()
            await interaction.response.send_message("⏸️ Paused.")

    @app_commands.command(name="resume", description="Resume playback")
    async def resume(self, interaction: discord.Interaction) -> None:
        if not await self._require_same_channel(interaction):
            return
        voice = self.player.voice
        if not voice.is_paused():
            await interaction.response.send_message("Nothing is paused.", ephemeral=True)
        else:
            voice.resume()
            await interaction.response.send_message("▶️ Resumed.")

    @app_commands.command(name="stop", description="Clear the queue and leave")
    async def stop(self, interaction: discord.Interaction) -> None:
        if not await self._require_same_channel(interaction):
            return
        await self.player.leave()
        await interaction.response.send_message("⏹️ Stopped and cleared the queue.")

    @app_commands.command(name="queue", description="Show upcoming tracks")
    async def queue(self, interaction: discord.Interaction) -> None:
        p = self.player
        if not p.busy:
            await interaction.response.send_message("The queue is empty.", ephemeral=True)
            return
        lines = []
        if p.current:
            lines.append(f"**Now playing:** [{p.current.title}]({p.current.webpage_url}) "
                         f"`{format_duration(p.current.duration)}`")
        upcoming = list(p.queue)
        for i, t in enumerate(upcoming[:QUEUE_PAGE_SIZE], start=1):
            lines.append(f"`{i}.` [{t.title}]({t.webpage_url}) "
                         f"`{format_duration(t.duration)}` — {t.requested_by}")
        if len(upcoming) > QUEUE_PAGE_SIZE:
            lines.append(f"…and {len(upcoming) - QUEUE_PAGE_SIZE} more")
        embed = discord.Embed(title="Queue", description="\n".join(lines),
                              color=discord.Color.blurple())
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="nowplaying", description="Show the current track")
    async def nowplaying(self, interaction: discord.Interaction) -> None:
        if self.player.current is None:
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)
            return
        await interaction.response.send_message(
            embed=track_embed(self.player.current, "🎶 Now playing"))

    # --- events --------------------------------------------------------------
    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member,
                                    before: discord.VoiceState,
                                    after: discord.VoiceState) -> None:
        if member.id == self.bot.user.id and after.channel is None:
            await self.player.leave()  # kicked / disconnected externally
            return
        self.player.check_alone()
