# GTA Clipper

A desktop app (Rust/Tauri) with a **local AI agent** you can talk to. It finds GTA 6 streams,
clips the best moments, edits them into vertical shorts and publishes them to your
TikTok / Instagram / YouTube accounts. The AI (Qwen via Ollama) and all video work run on
your own computer.

```
 You ⇄ Agent chat (Qwen, local)
          │ tools
          ▼
 1 Finding ─► 2 Clipping ─► 3 Editing ─► 4 Publishing
 Twitch API   Whisper +      ffmpeg       API (auto, after you confirm)
 yt-dlp       loudness +     9:16,        or account browser window (you post)
 → assets/    Qwen scoring   captions     or 📱 phone QR → Edits app → Instagram
```

## 1. Install (one time)

Needs ~15 GB free disk. An NVIDIA GPU (8 GB+) or Apple Silicon Mac makes it much faster.

**Windows:** right-click `setup.ps1` → *Run with PowerShell*.
It installs Python, ffmpeg, Ollama, Rust and the C++ build tools, then asks you to reopen it
and run it again. Second run: Python packages, AI model download, app build (~5 min).

**Mac:** `xcode-select --install`, `brew install python ffmpeg ollama`, then `./setup.sh`.

**Linux:** `sudo apt install ffmpeg libwebkit2gtk-4.1-dev libgtk-3-dev libayatana-appindicator3-dev librsvg2-dev build-essential`, install Ollama, then `./setup.sh`.

> Don't want to compile? Push the repo to GitHub → *Actions* → **Build desktop app** →
> Run workflow → download the file and put it in this folder. You still need the setup for Python + Ollama.

## 2. Configure `config.yaml`

1. **Twitch keys** (free): https://dev.twitch.tv/console/apps → *Register Your Application* →
   any name, OAuth redirect `http://localhost`, category *Other* → copy **Client ID**, click
   **New Secret** → paste both into `config.yaml`.
2. **Streamers:** list only the streamers whose clipping campaigns you joined (Whop Content Rewards,
   Vyro, their Discord), with the credit line the campaign requires and which platforms it pays for.
   The agent refuses to clip anyone not on the list.
3. Optional: `llm.model` (`qwen3:14b` if you have 16 GB VRAM), `whisper.model`, facecam position.

## 3. Use it

Start: **double-click `GTA Clipper.exe`** (Windows), or `./run.sh` (Mac/Linux). It opens in about a second
and starts the engine in the background. Make sure the Ollama app is running.

**Agent:** just talk to it:
- "What's live right now from my streamers?"
- "Find today's top GTA 6 clips and process the best 5"
- "Process minutes 30 to 90 of kaicenat's last stream"
- "Change the hook on clip 12 to 'HE STOLE A JET'"
- "Make a top 5 compilation from the approved clips"
- "Post clips 12 and 15 to tiktok:main and youtube:gta"

It asks when something's unclear, and **publishing always shows a Confirm button**. Nothing goes out until you click it.
The tool steps it takes are shown under each message (click 🔧 to see the raw result).

**Pipeline:** live board: Finding → Clipping → Editing → Publishing. Click a clip to jump to it.

**Clips:** watch, fix hook/title/caption/cut points, approve, publish, export, 📱 send to phone.

**Channels:** connect accounts:
- **Browser login:** each account gets its own window with its own saved login (cookies are kept
  separate per account, so several Gmail/Instagram/TikTok accounts don't mix). When you publish to it, the app
  opens that account's upload page and shows the file; you drag it in, paste the caption
  (copy button), post, and click *Posted*. The app doesn't click "post" for you, because automated clicking gets accounts banned.
  If Google refuses to log in inside the window ("browser not secure"), use *System browser* or the API instead.
  On Mac, separate logins need macOS 14+.
- **Official API:** posts automatically after you confirm. Setup below.

**Instagram + Edits:** Edits is a phone-only app (no web version, no API). Use **📱 Send to phone**:
scan the QR with your phone on the same Wi-Fi → download → open in Edits → add music → share to
Instagram. Instagram has said Edits videos currently get a small, temporary reach boost, and that they
check for people who only pass content through Edits. So actually add music or an edit in Edits.

All videos are in `assets/` (`downloads/`, `clips/`, `export/`). Database, logs and logins are in `data/`.

## 4. API setup (optional, for automatic posting)

**YouTube:** Google Cloud Console → new project → enable *YouTube Data API v3* → OAuth consent
screen (External, add your Gmail accounts as test users) → Credentials → *OAuth client ID* →
**Desktop app** → download JSON → save as `secrets/youtube_client.json`. Add a channel with
method *Official API* in the app. The first post opens a Google login (pick the channel).
Unverified projects may force uploads to private until Google reviews the project.

**Instagram:** Professional/Creator account + Meta developer app with Instagram API and
`instagram_content_publish`. Put the IG user ID + long-lived token (expires ~60 days) in the channel.

**TikTok:** developers.tiktok.com app with *Content Posting API*; put the user access token in the channel.
`inbox` mode (default) sends the video to the TikTok app's drafts, where you add a trending sound and post.
`direct` mode only posts publicly after TikTok audits your app.

## Making money

- **Campaigns** (Whop Content Rewards, Vyro, streamer Discords): pay per 1,000 views from day one,
  no follower minimum. This is the main income at the start. Follow each campaign's credit/platform rules.
- **Platform monetization** turns on once accounts are big: TikTok Creator Rewards (10k followers,
  100k views in 30 days, 1 min+ original videos) and YouTube Shorts (YPP thresholds, doubling Feb 2027).
  Platforms don't pay for raw reposts. Use *Monetization mode* (Settings, 61–90s clips), countdown
  compilations, and your own hooks.
- Start with one account per platform. Dozens of look-alike accounts posting the same clips get treated as spam.

## Troubleshooting

| Problem | Fix |
|---|---|
| "Starting engine…" forever | Run the setup script; check `data/engine.log` |
| AI dot red / agent says it can't reach AI | Open the Ollama app |
| Agent picks wrong tools / weird answers | Use `qwen3:14b` if your GPU can, and be specific |
| Clips without captions | Whisper failed; see `data/engine.log`; try `whisper.model: base` |
| Twitch download fails | `.venv` → `pip install -U yt-dlp` |
| Phone QR doesn't load | Same Wi-Fi? Allow port 8766 in the firewall |
| Build fails on Windows | Make sure the C++ Build Tools finished installing, reboot, rerun setup |

The engine also works without the desktop app: `python -m app.server` opens the same UI in your browser.
