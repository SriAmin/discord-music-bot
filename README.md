# Discord Music Bot

A small, self-hosted Discord bot that plays audio from YouTube in a voice channel, with a shared queue. Everything is done with slash commands.

It's built to run for **one Discord server** at a time.

## Commands

| Command | What it does | Who can use it |
| --- | --- | --- |
| `/play <query>` | Play a YouTube link or the top search result. Adds to the queue if something is already playing. | Anyone in a voice channel |
| `/skip` | Skip the current track and start the next one. | Listeners |
| `/next` | Same as `/skip`. | Listeners |
| `/pause` | Pause playback. | Listeners |
| `/resume` | Resume paused playback. | Listeners |
| `/clear` | Remove all upcoming tracks. The current track keeps playing. | Listeners |
| `/stop` | Stop playing, clear the queue and leave the voice channel. | Listeners |
| `/queue` | Show the current and upcoming tracks. | Anyone |
| `/nowplaying` | Show details about the current track. | Anyone |

**Listeners** are people in the same voice channel as the bot.

### Playing music

Join a voice channel, then use either a link or search text:

```
/play query: https://www.youtube.com/watch?v=VIDEO_ID
/play query: lofi hip hop mix
```

The bot joins your channel and starts playing. If it's already playing, the track is added to the end of the queue and you're told its position. If the bot is busy in another voice channel, it won't move until that queue is finished.

### Browsing the queue

`/queue` shows 10 upcoming tracks per page, with the current track at the top. The footer shows the page number, the number of upcoming tracks and their total length.

When there's more than one page, **Previous** and **Next** buttons appear. Anyone can click them. They stop working after 3 minutes without a click; run `/queue` again to get new ones.

### Limits

- The queue holds up to 50 upcoming tracks.
- Tracks can be up to 1 hour long.
- Only YouTube is supported. Livestreams aren't.
- Playlists aren't supported. A video link that belongs to a playlist adds only that video.
- The queue is kept in memory, so it's lost when the bot restarts.

The bot leaves the voice channel after 5 minutes with nothing playing, or after 1 minute alone in the channel.

## Installation

### 1. Install the requirements

You need:

- **Python 3.10 or newer**
- **FFmpeg**, available on your `PATH`
- **Opus**, the audio codec library
- **Git**

macOS (with [Homebrew](https://brew.sh)):

```bash
brew install python ffmpeg opus
```

Debian or Ubuntu:

```bash
sudo apt install python3 python3-venv ffmpeg libopus0 git
```

Windows: install [Python](https://www.python.org/downloads/) and [FFmpeg](https://ffmpeg.org/download.html), and add FFmpeg to your `PATH`. discord.py includes Opus on Windows.

### 2. Clone the repository

```bash
git clone https://github.com/SriAmin/discord-music-bot.git
cd discord-music-bot
```

### 3. Set up a virtual environment

macOS or Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 4. Configure the bot

Find someone in the server and ask them to get the tokens below, then replace the `.env` with the contents below:

```
DISCORD_TOKEN=[YOUR_DISCORD_TOKEN]
GUILD_ID=[YOUR_GUILD_ID]
```

### 5. Run it

With the virtual environment active:

```bash
python main.py
```

When the log shows `Logged in as ...`, type `/` in your server to see the commands. The bot only works while this process is running; press `Ctrl+C` to stop it.

## Troubleshooting

| Problem | What to try |
| --- | --- |
| Slash commands don't appear | Check that `GUILD_ID` matches your server and the bot was invited with the link above, then restart the bot and Discord. |
| "YouTube lookup failed" | The video may be private or age-restricted. Otherwise update yt-dlp with `pip install -U yt-dlp` and restart. YouTube changes often. |
| Lookups still fail after updating | Recent yt-dlp versions may need a JavaScript runtime. Install [Deno](https://deno.com), run `pip install -U "yt-dlp[default]"` and restart. |
| "Couldn't play ... (is ffmpeg installed?)" | Run `ffmpeg -version` to confirm FFmpeg is on your `PATH`. |
| "I couldn't join your voice channel" | Give the bot **Connect** and **Speak** permissions in that channel. |
| The bot joins but there's no sound | Make sure Opus is installed and the packages match `requirements.txt`. In particular, don't upgrade `davey` on its own. |

## Project layout

| File | Contents |
| --- | --- |
| `main.py` | Startup, logging and command registration |
| `music.py` | Slash commands and the queue page buttons |
| `player.py` | Queue, playback loop and auto-leave timers |
| `ytdl.py` | YouTube lookup through yt-dlp |
