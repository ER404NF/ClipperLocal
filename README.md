# GTA Clipper

Finds GTA 6 streams, picks the best moments with a **local** AI, edits them into vertical
1080x1920 shorts (captions, hook text, credit), and posts them to TikTok / Instagram / YouTube
after you approve them. Nothing goes to the cloud except the uploads themselves.

```
Twitch API ──► yt-dlp download ──► Whisper (captions) ──► loudness + Qwen scoring
                                                                 │
        TikTok / IG / YouTube ◄── you approve ◄── ffmpeg vertical edit
```

## 1. Install (one time)

You need ~10 GB free disk space. A GPU (NVIDIA 8 GB+) or an Apple Silicon Mac makes it much faster but isn't required.

**Windows** — open PowerShell in this folder:
```powershell
powershell -ExecutionPolicy Bypass -File setup.ps1
```
(If it installs Python/ffmpeg/Ollama it asks you to reopen PowerShell and run it again.)

**Mac / Linux**
```bash
brew install ffmpeg ollama      # Mac. Linux: apt install ffmpeg + https://ollama.com/download
chmod +x setup.sh run.sh && ./setup.sh
```

The setup downloads the AI model (`qwen3:8b`, ~5 GB). The Whisper caption model downloads
by itself the first time you process a video.

## 2. Configure — `config.yaml`

1. **Twitch keys** (free): https://dev.twitch.tv/console/apps → *Register Your Application* →
   name anything, OAuth redirect `http://localhost`, category *Other* → copy **Client ID**, click
   **New Secret** → paste both into `config.yaml`.
2. **Streamers**: list the streamers whose clipping campaigns you joined (Whop Content Rewards,
   Vyro, their Discord). Put the campaign's required credit text in `credit`, and which platforms
   it allows in `allowed`. The app only processes listed streamers.
3. **Mode**:
   - `monetization_mode: false` → 20–60 s clips (campaigns pay per view at any length)
   - `monetization_mode: true` → 61–90 s clips (TikTok Creator Rewards only pays on 1 min+)
4. **Layout**: `blur` works on everything. `facecam` puts the streamer's camera on top — set
   `facecam: {x, y, w, h}` to where their cam is (fractions of the screen; top-left quarter is
   `{x: 0, y: 0, w: 0.25, h: 0.28}`). Different streamers have different cam spots, so `blur` is the safe default.

## 3. Run

Windows: double-click `run.bat`. Mac/Linux: `./run.sh`. The browser opens at http://127.0.0.1:8000.

1. **Find** — *Top GTA 6 clips (24h)* is the fastest win (viewers already picked the moments).
   *Live streams* records the next N minutes. *Recent VODs* lets you pick a time range of a past stream.
2. **Processing** — watch progress. A 1-hour VOD takes roughly 5–15 min on a GPU.
3. **Review & post** — watch each clip, fix the hook/title/caption or the start/end, **Approve**,
   then click a `→ platform:account` button or **Export file** (goes to `data/export/` with a
   caption `.txt`, for manual posting).
   Tick several clips → **Make countdown compilation** builds a "#5 … #1" video.

## 4. Posting accounts (optional — Export works without any of this)

Posting uses each platform's official API. Logging in with bots/browser automation gets
accounts banned, so this app doesn't do that.

**YouTube**
1. https://console.cloud.google.com → new project → enable **YouTube Data API v3**.
2. *OAuth consent screen* → External → add your Google account(s) as test users.
3. *Credentials* → *Create OAuth client ID* → **Desktop app** → download JSON → save as `secrets/youtube_client.json`.
4. Add the account under `accounts.youtube` in config. The first post opens a browser to log in (pick the right channel).
   Uploads from unverified projects may be forced private until Google audits the project.

**Instagram** (must be a Professional/Creator account)
Create a Meta developer app with Instagram API, give it `instagram_content_publish`, get a
long-lived access token and your IG user ID, and put them in config. Tokens expire after ~60 days.

**TikTok**
Create an app at https://developers.tiktok.com with *Content Posting API*, authorize your account,
put the user access token in config. Use `mode: inbox` — the video arrives in the TikTok app's
inbox, you add a trending sound and hit post (better reach anyway). `direct` mode only posts publicly after
TikTok audits your app.

## Making money: what actually pays

- **Clipping campaigns** (Whop Content Rewards, Vyro, streamer Discords): paid per 1,000 views,
  usually $1–5. Follow each campaign's rules (credit, allowed platforms) or clips get rejected.
  This is the main income and the reason the streamer whitelist exists.
- **Platform monetization** (TikTok Creator Rewards, YouTube Shorts revenue, Facebook/IG bonuses):
  only pays for videos that add something original. Raw re-uploads get flagged "unoriginal" and
  earn nothing. What helps:
  - countdown compilations ("Top 5 GTA 6 moments today") built from several streams
  - your own hook text, context and commentary — edit the AI's hook, don't post it blindly
  - 61 s+ for TikTok rewards (monetization mode)
  - a consistent format/series per account
- Clip only streamers who allow it. Unauthorized clips get copyright strikes, and 3 strikes deletes a YouTube channel.
- Start with **one account per platform**, find what works, then grow. Posting the same video to many
  look-alike accounts is what platforms treat as spam.

## Why ffmpeg and not Remotion?

Remotion (React video) makes beautiful animated captions and is free for individuals and teams
of up to 3. But it renders every frame through a headless Chrome, so it's several times slower than
ffmpeg and needs Node.js as well. For dozens of clips a day the
cutting/cropping/captioning stays in ffmpeg. Remotion can be added later as an optional "pro
captions" pass on clips you've already approved.

## Troubleshooting

| Problem | Fix |
|---|---|
| "AI" pill is red | Start Ollama (open the Ollama app, or run `ollama serve`) |
| Clips have no captions | Whisper failed. Check the console window; try `whisper.model: base` |
| Twitch download fails | `.venv` pip install -U yt-dlp (Twitch changes often) |
| Slow on CPU | `whisper.model: base`, `llm.model: qwen3:4b`, process shorter VOD ranges |
| Wrong facecam crop | Adjust `render.facecam` and hit Save on a clip with a changed hook to re-render |

Everything (videos, database) lives in `data/`. Delete it to start fresh.
