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
QUEUE_VIEW_TIMEOUT_SECONDS = 3 * 60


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


def _queue_page(player: Player, page: int) -> tuple[discord.Embed, int, int]:
    """Build one page of the live queue. Returns (embed, page, page count).

    Pages count from 0; an out-of-range page is clamped.
    """
    upcoming = list(player.queue)
    pages = max(1, -(-len(upcoming) // QUEUE_PAGE_SIZE))
    page = max(0, min(page, pages - 1))
    lines = []
    if player.current:
        t = player.current
        lines.append(f"**Now playing:** [{t.title}]({t.webpage_url}) "
                     f"`{format_duration(t.duration)}`")
    start = page * QUEUE_PAGE_SIZE
    for i, t in enumerate(upcoming[start:start + QUEUE_PAGE_SIZE], start=start + 1):
        lines.append(f"`{i}.` [{t.title}]({t.webpage_url}) "
                     f"`{format_duration(t.duration)}` — {t.requested_by}")
    embed = discord.Embed(title="Queue",
                          description="\n".join(lines) or "The queue is empty.",
                          color=discord.Color.blurple())
    noun = "track" if len(upcoming) == 1 else "tracks"
    embed.set_footer(text=f"Page {page + 1}/{pages} · {len(upcoming)} {noun} · "
                          f"{format_duration(player.queued_duration)} total")
    return embed, page, pages


class QueueView(discord.ui.View):
    """Previous/Next buttons under /queue. Anyone may click them."""

    def __init__(self, player: Player, interaction: discord.Interaction) -> None:
        super().__init__(timeout=QUEUE_VIEW_TIMEOUT_SECONDS)
        self.player = player
        self.page = 0
        # Latest interaction: its token is what lets us edit the message later.
        self.interaction = interaction

    def update_buttons(self, pages: int) -> None:
        self.previous_page.disabled = self.page <= 0
        self.next_page.disabled = self.page >= pages - 1

    async def _show(self, interaction: discord.Interaction, page: int) -> None:
        self.interaction = interaction
        embed, self.page, pages = _queue_page(self.player, page)
        if pages == 1:  # the queue shrank: buttons are no longer needed
            self.stop()
            await interaction.response.edit_message(embed=embed, view=None)
            return
        self.update_buttons(pages)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary)
    async def previous_page(self, interaction: discord.Interaction,
                            button: discord.ui.Button) -> None:
        await self._show(interaction, self.page - 1)

    @discord.ui.button(label="Next", style=discord.ButtonStyle.secondary)
    async def next_page(self, interaction: discord.Interaction,
                        button: discord.ui.Button) -> None:
        await self._show(interaction, self.page + 1)

    async def on_timeout(self) -> None:
        for item in self.children:
            item.disabled = True
        try:
            await self.interaction.edit_original_response(view=self)
        except discord.HTTPException:
            log.debug("Couldn't disable queue buttons", exc_info=True)


class Music(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.players: dict[int, Player] = {}  # one per server, keyed by guild ID

    # --- helpers -------------------------------------------------------------
    def _player(self, guild_id: int) -> Player:
        """This server's player, created on first use."""
        if guild_id not in self.players:
            self.players[guild_id] = Player()
        return self.players[guild_id]

    async def _require_same_channel(self, interaction: discord.Interaction) -> bool:
        """Controls only work from inside the bot's voice channel."""
        player = self._player(interaction.guild_id)
        if not player.connected:
            await interaction.response.send_message(
                "I'm not in a voice channel.", ephemeral=True)
            return False
        channel = _user_channel(interaction)
        if channel is None or channel.id != player.voice.channel.id:
            await interaction.response.send_message(
                "You need to be in my voice channel to do that.", ephemeral=True)
            return False
        return True

    async def _skip_current(self, interaction: discord.Interaction) -> None:
        """Shared by /skip and /next."""
        if not await self._require_same_channel(interaction):
            return
        player = self._player(interaction.guild_id)
        skipped = player.skip()
        if skipped is None:
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)
            return
        queue = player.queue
        then = f"now playing **{queue[0].title}**" if queue else "queue is empty"
        await interaction.response.send_message(
            f"⏭️ Skipped **{skipped.title}** — {then}")

    # --- commands ------------------------------------------------------------
    @app_commands.command(name="play", description="Play a YouTube URL or search text")
    @app_commands.describe(query="YouTube link or search text")
    async def play(self, interaction: discord.Interaction, query: str) -> None:
        channel = _user_channel(interaction)
        if channel is None:
            await interaction.response.send_message(
                "Join a voice channel first.", ephemeral=True)
            return
        p = self._player(interaction.guild_id)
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
        await self._skip_current(interaction)

    @app_commands.command(name="next", description="Go to the next track in the queue")
    async def next_track(self, interaction: discord.Interaction) -> None:
        await self._skip_current(interaction)

    @app_commands.command(name="clear", description="Remove all upcoming tracks")
    async def clear(self, interaction: discord.Interaction) -> None:
        if not await self._require_same_channel(interaction):
            return
        count = self._player(interaction.guild_id).clear()
        if not count:
            await interaction.response.send_message(
                "Queue is already empty.", ephemeral=True)
            return
        noun = "track" if count == 1 else "tracks"
        await interaction.response.send_message(f"🗑️ Cleared {count} {noun}")

    @app_commands.command(name="pause", description="Pause playback")
    async def pause(self, interaction: discord.Interaction) -> None:
        if not await self._require_same_channel(interaction):
            return
        voice = self._player(interaction.guild_id).voice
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
        voice = self._player(interaction.guild_id).voice
        if not voice.is_paused():
            await interaction.response.send_message("Nothing is paused.", ephemeral=True)
        else:
            voice.resume()
            await interaction.response.send_message("▶️ Resumed.")

    @app_commands.command(name="stop", description="Clear the queue and leave")
    async def stop(self, interaction: discord.Interaction) -> None:
        if not await self._require_same_channel(interaction):
            return
        await self._player(interaction.guild_id).leave()
        await interaction.response.send_message("⏹️ Stopped and cleared the queue.")

    @app_commands.command(name="queue", description="Show upcoming tracks")
    async def queue(self, interaction: discord.Interaction) -> None:
        p = self._player(interaction.guild_id)
        if not p.busy:
            await interaction.response.send_message("The queue is empty.", ephemeral=True)
            return
        embed, _, pages = _queue_page(p, 0)
        if pages == 1:
            await interaction.response.send_message(embed=embed)
            return
        view = QueueView(p, interaction)
        view.update_buttons(pages)
        await interaction.response.send_message(embed=embed, view=view)

    @app_commands.command(name="nowplaying", description="Show the current track")
    async def nowplaying(self, interaction: discord.Interaction) -> None:
        player = self._player(interaction.guild_id)
        if player.current is None:
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)
            return
        await interaction.response.send_message(
            embed=track_embed(player.current, "🎶 Now playing"))

    # --- events --------------------------------------------------------------
    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member,
                                    before: discord.VoiceState,
                                    after: discord.VoiceState) -> None:
        player = self.players.get(member.guild.id)
        if player is None:
            return
        if member.id == self.bot.user.id and after.channel is None:
            await player.leave()  # kicked / disconnected externally
            return
        player.check_alone()
