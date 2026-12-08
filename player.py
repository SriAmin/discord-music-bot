"""The single global player: queue, playback loop and the leave timers."""
import asyncio
import logging
from collections import deque

import discord

import ytdl
from ytdl import Track

# --- Limits / timers ----------------------------------------------------------
MAX_QUEUE_SIZE = 50
IDLE_TIMEOUT_SECONDS = 5 * 60   # leave after this long with nothing playing
ALONE_TIMEOUT_SECONDS = 60      # leave after this long alone in the channel

FFMPEG_BEFORE_OPTIONS = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5"
FFMPEG_OPTIONS = "-vn"

log = logging.getLogger(__name__)


def format_duration(seconds: int) -> str:
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def track_embed(track: Track, heading: str) -> discord.Embed:
    embed = discord.Embed(title=track.title, url=track.webpage_url,
                          color=discord.Color.blurple())
    embed.set_author(name=heading)
    embed.add_field(name="Channel", value=track.uploader)
    embed.add_field(name="Duration", value=format_duration(track.duration))
    embed.add_field(name="Requested by", value=track.requested_by or "?")
    if track.thumbnail:
        embed.set_thumbnail(url=track.thumbnail)
    return embed


class Player:
    def __init__(self) -> None:
        self.queue: deque[Track] = deque()
        self.current: Track | None = None
        self.voice: discord.VoiceClient | None = None
        self.text_channel: discord.abc.Messageable | None = None
        self._wake = asyncio.Event()
        self._finished = asyncio.Event()
        self._loop_task: asyncio.Task | None = None
        self._idle_task: asyncio.Task | None = None
        self._alone_task: asyncio.Task | None = None

    # --- state ---------------------------------------------------------------
    @property
    def connected(self) -> bool:
        return self.voice is not None and self.voice.is_connected()

    @property
    def busy(self) -> bool:
        return self.current is not None or bool(self.queue)

    @property
    def full(self) -> bool:
        return len(self.queue) >= MAX_QUEUE_SIZE

    @property
    def queued_duration(self) -> int:
        """Total seconds of the upcoming tracks (not the current one)."""
        return sum(t.duration for t in self.queue)

    # --- connection ----------------------------------------------------------
    async def connect(self, channel: discord.VoiceChannel) -> None:
        existing = channel.guild.voice_client
        if existing and existing.is_connected():
            self.voice = existing
            if existing.channel.id != channel.id:
                await existing.move_to(channel)
        else:
            self.voice = await channel.connect()
            log.info("Joined voice channel %s", channel)
        if self._loop_task is None or self._loop_task.done():
            self._loop_task = asyncio.create_task(self._run())
        self.check_alone()

    async def leave(self) -> None:
        """Clear everything and disconnect. Safe to call when already gone."""
        if self.voice:
            log.info("Leaving voice channel (cleared %d queued)", len(self.queue))
        self.queue.clear()
        self.current = None
        for task in (self._loop_task, self._idle_task, self._alone_task):
            self._cancel(task)
        self._loop_task = self._idle_task = self._alone_task = None
        voice, self.voice = self.voice, None
        if voice and voice.is_connected():
            voice.stop()
            await voice.disconnect()

    # --- queue ---------------------------------------------------------------
    def add(self, track: Track, text_channel: discord.abc.Messageable) -> int:
        """Queue a track. Returns 0 if it starts right away, else its position."""
        self.text_channel = text_channel
        starts_now = not self.busy
        track.announced = starts_now
        self.queue.append(track)
        self._wake.set()
        return 0 if starts_now else len(self.queue)

    def skip(self) -> Track | None:
        skipped = self.current
        if skipped:
            skipped.skipped = True  # covers a track that is still loading
        if self.voice and (self.voice.is_playing() or self.voice.is_paused()):
            self.voice.stop()  # fires the after-callback -> loop moves on
        return skipped

    def clear(self) -> int:
        """Drop all upcoming tracks. Returns how many were removed."""
        count = len(self.queue)
        self.queue.clear()
        return count

    # --- playback loop ---------------------------------------------------------
    async def _run(self) -> None:
        while True:
            if not self.queue:
                self.current = None
                self._start_timer("_idle_task", IDLE_TIMEOUT_SECONDS,
                                  "💤 Leaving after 5 minutes of inactivity.")
                await self._wake.wait()
                self._wake.clear()
                continue

            self._cancel(self._idle_task)
            self._idle_task = None
            track = self.queue.popleft()
            self.current = track

            if not self.connected:
                await self.leave()
                return
            try:
                stream_url = await ytdl.get_stream_url(track.webpage_url)
                if track.skipped:
                    continue
                source = discord.FFmpegPCMAudio(
                    stream_url,
                    before_options=FFMPEG_BEFORE_OPTIONS,
                    options=FFMPEG_OPTIONS,
                )
                self._finished.clear()
                loop = asyncio.get_running_loop()

                def after(error: Exception | None) -> None:
                    if error:
                        log.error("Playback error on %r: %s", track.title, error)
                    loop.call_soon_threadsafe(self._finished.set)

                self.voice.play(source, after=after)
                log.info("Playing %r (requested by %s, %d queued)",
                         track.title, track.requested_by, len(self.queue))
            except ytdl.YtdlError as e:
                log.warning("Couldn't play %r: %s", track.title, e)
                await self._say(f"⚠️ Couldn't play **{track.title}**: {e}")
                continue
            except Exception:
                log.exception("Failed to start %r", track.title)
                await self._say(f"⚠️ Couldn't play **{track.title}** (is ffmpeg installed?).")
                continue

            if not track.announced:
                await self._say(embed=track_embed(track, "▶️ Now playing"))
            await self._finished.wait()

    async def _say(self, content: str | None = None, **kwargs) -> None:
        if self.text_channel is None:
            return
        try:
            await self.text_channel.send(content, **kwargs)
        except discord.HTTPException:
            log.exception("Couldn't post to text channel")

    # --- timers --------------------------------------------------------------
    def check_alone(self) -> None:
        """Start/stop the 'alone in channel' timer. Call on voice state changes."""
        if not self.connected:
            self._cancel(self._alone_task)
            self._alone_task = None
            return
        humans = [m for m in self.voice.channel.members if not m.bot]
        if humans:
            self._cancel(self._alone_task)
            self._alone_task = None
        else:
            self._start_timer("_alone_task", ALONE_TIMEOUT_SECONDS,
                              "👋 Leaving because I'm alone in the voice channel.")

    def _start_timer(self, attr: str, delay: float, message: str) -> None:
        existing = getattr(self, attr)
        if existing and not existing.done():
            return

        async def timer() -> None:
            await asyncio.sleep(delay)
            await self._say(message)
            await self.leave()

        setattr(self, attr, asyncio.create_task(timer()))

    @staticmethod
    def _cancel(task: asyncio.Task | None) -> None:
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()
