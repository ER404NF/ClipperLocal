# ClipperLocal

A Windows desktop app where a small **local AI crew** runs a GTA 6 clipping operation: it finds streams, clips and
edits shorts, and posts them to your TikTok, Instagram and YouTube accounts. One local model (Qwen via Ollama) plays
every role. Video work, the AI and the accounts all stay on your own PC.

## Download

<p align="center">
  <a href="https://github.com/ER404NF/ClipperLocal/releases/latest/download/ClipperLocal-Setup.exe"><b>⬇ Download ClipperLocal for Windows</b></a><br>
  <sub>ClipperLocal-Setup.exe · Windows 10/11 · <a href="https://github.com/ER404NF/ClipperLocal/releases/latest">all downloads and checksums</a></sub>
</p>

1. **Download** `ClipperLocal-Setup.exe` (link above) and **double-click** it.
2. If Windows says *"Windows protected your PC"*, click **More info → Run anyway**. The installer isn't code-signed yet;
   that is the only reason for the warning.
3. Click through. The installer sets up everything by itself: Python, video tools (ffmpeg), phone tools (adb), the
   Ollama AI engine, WebView2 and an AI model. No Rust, no C++ tools, no winget, no command windows.
   Windows asks once for permission (firewall rule for the phone + Tailscale). Saying *No* is fine.
4. Open **ClipperLocal** from the Desktop icon.

**You need:** about 25 GB free disk (most of it is the AI model) and ideally an NVIDIA GPU with 8 GB+ of memory.
The first install takes 30-90 minutes, mostly downloading the AI model. **If it stops** (internet drop, PC restart),
run the installer again: it skips what's done and resumes downloads.

**Already have an Ollama model?** The installer keeps it and uses it instead of downloading another one. You can
change the model any time on the **AI models** page. A bigger model controls the browser and phone better if your GPU
can hold it.

**Updating or repairing:** run the newest `ClipperLocal-Setup.exe` again (or Start menu → *Repair or update
ClipperLocal*). Your clips, logins, settings and the team's brain are kept. Everything lives in
`%LOCALAPPDATA%\ClipperLocal`.

**If the app disappears after installing:** Windows Defender or an antivirus can quarantine an unsigned installer.
Open *Windows Security → Virus & threat protection → Protection history*, restore the item if it's listed, and run the
installer again. You can compare the download with `SHA256SUMS.txt` from the release page:

```powershell
Get-FileHash .\ClipperLocal-Setup.exe -Algorithm SHA256
```

**Second laptop (optional, for the "Italy box"):** download `ItalyBox-Setup.exe` from the
[releases page](https://github.com/ER404NF/ClipperLocal/releases/latest) and follow [`italy-box/README.md`](italy-box/README.md).

## How the crew works

```
                    You (manager) ⇄ Agent
                          │ hands off
                    Production crew
                 Clipper A ⇄ Clipper B
                hunt · cross-review · edit
                          │
              shared brain (Obsidian-style notes in brain/)
                          │
   Account tabs (one signed-in browser per account) · Android phone (Edits)
                          │
                 Italy box (traffic exits through the owner's country)
```

| Who | Job | Refuses |
|---|---|---|
| **Agent** | Talks to you, runs the day, the autopilot plan, reports | editing and posting (hands those off) |
| **Clipper A / B** | Hunt streams in parallel, review each other's clips, edit one clip each at the same time, post via tabs or the phone, research trends | changing the app itself |

Everyone reads the shared **brain** (open `brain/` in Obsidian to see it). Each crew can only write its own part.
The Agent can find your streamers' live streams, clips and past streams on Twitch and YouTube (on Kick: who is live) and queue them for cutting (they show on the Pipeline page like videos you add yourself). For reviewing, editing or posting it hands the request to the production crew.

**Who owns what:** every account, campaign payout and monetization program is in the **owner's** name. The person
running the PC is the **manager**: they approve plans, give feedback and can stop anything at any time.

## First-time setup in the app
Open ClipperLocal and go to **Setup check** (it opens by itself when something required is missing). A red or amber
flag in the sidebar shows how many things still need setting up. Every item is green (ready) or red (missing) and says
what's wrong in plain words:

- **The app can fix it itself:** the AI engine, the AI model, video tools, captions model, phone tools, Tailscale and
  WebView2. Press **Fix automatically**, read the list of what will be downloaded, and press **Yes, proceed**. You see
  live progress. If a step fails it says why and what to do, and **Try again** continues where it stopped.
- **You type something in:** the Twitch keys and the Italy box address (both are tested before they're saved).
- **You have to do it:** plug in the phone and allow USB debugging, install Edits, log in to the accounts. The page
  gives the exact steps and a **Check again** button.
- **A bigger model:** if you already have Ollama models, pick one from the list ("Use this model") instead of
  downloading anything.
- **Updates:** when a newer version is released, the Setup check offers it. It downloads the installer, checks its
  checksum and runs it; your data is kept.

The same steps by hand, if you prefer:

1. **Settings → Italy box**: paste the address that `ItalyBox-Setup.exe` showed on the second laptop and press *Check*.
2. **Channels**: add each account (e.g. `tiktok:main`, `youtube:gta`). Pick a route for each one:
   *italy* (recommended), *direct*, or a custom proxy.
3. **Browser**: open each account's tab once and **log in yourself**. Each tab keeps its own cookies, like a separate
   browser profile, so the logins stay saved.
4. **Phone**: plug in the Android phone, turn on *Developer options → USB debugging*, accept the prompt, install
   **Edits** and Instagram and log in. Then set up the phone's Tailscale exit node (see the Italy box README).
5. **Twitch keys (optional)**: searching your own streamers, pasting links, downloading and clipping all work without
   them. Keys add the search over *everyone* who plays the game, and make searches faster. Paste a Client ID and secret
   (free, at dev.twitch.tv/console/apps) on **Setup check**. They are saved per PC.
6. **Find videos**: add the **streamers** whose clipping campaigns you joined, with each campaign's credit line. The
   crew only clips listed streamers. Type a Twitch name, or paste a Twitch, YouTube or Kick channel link. The same page
   shows their live streams, clips and past streams, and takes pasted links.
7. **AI models**: check that the model is installed.

### Fury browser (where accounts are posted from)
The installer also installs [Fury](https://github.com/furyteamtop/fury-antidetect-browser), a separate open-source
anti-detect browser (version 0.9.3, checked against its published checksum; its Windows installer is not code-signed).
Once on each PC: open Fury, sign in to your team server if you have one, turn on **Settings > Data > Local API**, and for
shared profiles allow them on Fury's AI assistants screen. Then on ClipperLocal's **Browser** page choose a profile for
each account (a profile named exactly like the account, such as `tiktok:main`, is picked automatically). Posting from an
account only happens in its Fury profile. Set each profile's proxy in Fury.

**Updates:** when a newer version is published, a bar appears at the top of the app. **Update and restart** downloads it,
installs it over the current one and reopens the app.

**Stop:** while the Agent or the crew is working, the send arrow in their chat turns into a **square**. Press it (or
Esc), then send your correction. Text you have typed but not sent is kept while the app is open.

**Chats:** on the Agent page, **New chat** starts a fresh one. Old chats stay in the list on the left until you delete
them with their **✕**.

**Long streams:** from a past stream over 45 minutes the app listens to the whole sound and cuts from the liveliest 30
minutes (where the campaign's game was on, when Twitch says so). To choose the part yourself, paste the link with its time
or fill in the start under Browse. The first half minute of a live recording is usually Twitch's ad screen; clips are never
cut from it.

**Streamer's camera:** for the facecam and bubble layouts the app finds the camera in each clip by itself. Clips without a
visible camera get the blurred layout.

**When a site changes:** downloads use yt-dlp. If one fails in a way an old version would, the app gets the newest yt-dlp
and tries once more by itself. If YouTube asks to "confirm you're not a bot", it is limiting your internet connection:
wait a few hours.

**Graphics card:** on cards under 12 GB the agents take turns thinking. Two at once don't fit there, and every answer
becomes many times slower. Change it under **AI models > Agents thinking at once**.

## Finding campaigns and getting paid
The **Agent** has its own browser and looks for clipping campaigns by itself (once a day, or press **Find campaigns now**
on the **Campaigns** page). It reads web search results and any pages you list in the search settings, and tells you in
the chat: *"Today I found this campaign on this site. Here is how to apply."*

- **Nothing is invented.** Every pay rate and quote shown was checked against the page text. If a number isn't on the
  page it is dropped, and anything the pages don't say is listed as "not stated" instead of guessed.
- **You apply, the Agent never does.** It never joins, logs in, accepts terms, buys anything or types personal or payment
  details. It shows you the steps and the link.
- **Tell it where you are.** Say (or press) *"I'm interested"*, *"I applied"*, *"I was accepted"*, *"I submitted clips"*, *"I got
  paid"*. On *"I applied"* the Agent reads the campaign's rules, FAQ and payout pages and explains in the chat how to clip,
  where to post, how to submit your clips, and how and when you get paid. It saves that as a playbook in the brain and
  briefs the production crew, which starts clipping that streamer. Nothing is posted until you approve it.
- **The streamer is unlocked automatically** from the moment you apply, with the campaign's credit line and allowed
  platforms. You no longer need to edit `config.yaml`.
- **Pages that need your login:** open the Agent's tab (*research*) in the **Browser** window and log in there yourself.
- Paid campaigns are added to the **Monetization** page.

## A normal day
- **Evening**: the Agent proposes tomorrow's plan on **Autopilot**: which clips, which account, what time, how.
  You can change items, drop them, or approve the whole plan.
- **After approval**: wherever it can, the crew uses the platforms' own scheduler (TikTok Studio / YouTube Studio), so
  those posts go out even if the PC is off. For everything else it posts at the planned time through the account tab
  or the phone. The PC has to be on for those.
- **Any time**: open **Production crew** to see what they're doing, give feedback on a clip ("hook too slow"), press
  **Pause all**, or take over a tab yourself.
- **22:15**: a **Report** shows what was posted, what failed and how the numbers moved.
- **Monetization** tracks campaign views and platform progress (TikTok 10K followers / 100K views in 30d;
  YouTube 1,000 subs + 10M Shorts views in 90d).

## Posting, proof and practice runs
- **Links and proof.** After every post the crew reads the post's link and keeps a screenshot as proof (in `data/proofs/`).
  The link shows on the Autopilot page. If a site doesn't show the link (for example Instagram's Edits app), the Agent
  asks you to copy it from the post.
- **Campaign reminder.** When a clip for one of your campaigns goes live, the Agent posts the link in the chat with the
  campaign's own submit steps. The **Campaigns** page lists "Posted clips" with **Copy link** and **I submitted this**.
- **When something fails** you get the reason and what to do, in plain words ("Open the tiktok:main tab, finish the post by
  hand, then press Mark posted"). Browser and phone posts that fail for a temporary reason are tried once more.
- **Practice mode (dry run)** in Settings → Autopilot: the crew does everything except press the final Post / Share /
  Publish button and stops there, so you can watch a real run without publishing anything.
- **Animated edits (optional).** The built-in ffmpeg edits do layouts, captions, hooks and credits. **Setup check → Animated
  edits (Remotion)** can also install Node.js, Remotion and its browser (about 600 MB) for animated hooks, pop-in word
  captions and a progress bar; switch it on in Settings → Video engine. If Remotion fails, the edit is made with ffmpeg instead.
  It is slower than ffmpeg: about one minute per 6-8 second version on a laptop, and each clip has three versions (TikTok, Reels,
  Shorts), so ffmpeg stays the default.
  Remotion is free for individuals and teams up to 3 people; larger companies need a license (remotion.dev/license).

## Safety rules built in
- No posting if the Italy box is offline or the traffic isn't coming out in the expected country.
- Limits on posts per account per day and minutes between posts. Posting only happens inside the window.
- Tabs and the phone only go to the platform sites they need. The agents work with a goal and page hints, not by
  scrolling around.
- The engine only listens on `127.0.0.1` and refuses commands coming from websites (only the app's own screens can
  control it). The phone share server only serves single files behind a random token.

## Honest status
- **Tested**: the engine, the crew hand-offs and job refusals, the brain, video rendering (all layouts + platform safe
  areas), the browser agent uploading and scheduling on mock upload pages, and every UI page.
- **Run for real on a Windows PC with an 8 GB graphics card**: searching without Twitch keys, a part of a 4-hour Twitch
  stream and a live Twitch recording from download to finished clips, and qwen3.5:9b finding and queueing a stream,
  scoring moments and editing a clip for all three apps.
- **Needs a real run on a Windows PC**:
  - the Setup check's real downloads (ffmpeg, adb, Ollama, models, Tailscale). The progress, failure and retry
    handling is tested with stand-in downloads; the downloads themselves are the installer's original code, now shared.
  - long YouTube streams and Kick downloads (short YouTube videos were downloaded for real)
  - the in-app tab control (WebView2)
  - campaign scouting on the real web: the page reading and the AI's extraction were tested on sample pages with a local
    8B model (correct, and every quote verified), but real campaign sites (e.g. Whop) may need their listing address
    added in the search settings, and reading ten pages takes several minutes on a laptop GPU
  - the Remotion engine on real stream footage: it was installed by the app's own step and rendered for all five layouts on a
    generated test video (hook, word-highlight captions, credit, progress bar and audio all checked)
  - reading post links and the dry-run stop on the real TikTok, YouTube and Instagram/Edits screens
  - the real TikTok, YouTube and Instagram/Edits screens. These sites change, so expect to tune `app/playbooks.py`.
  - the Italy box
- Expect a first week of supervision: watch the crew post a few times before trusting autopilot.

## Rules of the game
Only clip streamers whose campaigns you joined and follow each campaign's rules (credit lines, allowed platforms).
Re-uploaded clips can be flagged as *unoriginal* for monetization, so the edits (hooks, captions, split-screen,
commentary) are what make them count. Keep each account consistent: same country, same device, human pace.

## For developers
- Layout: `app/` Python engine (FastAPI) · `desktop/ui/` the screens · `desktop/src-tauri/` the Rust/Tauri shell ·
  `installer/` NSIS installer + setup steps · `italy-box/` the relay for the second laptop.
- Run from source (Mac/Linux): `./setup.sh`, then `./run.sh`.
- Tests: `pip install -r requirements.txt pytest && pytest -q tests`.
- **Releases are built by GitHub Actions** (`.github/workflows/release.yml`). To publish a new version: bump `version` in
  `desktop/src-tauri/tauri.conf.json` and `desktop/src-tauri/Cargo.toml`, commit, then
  `git tag v0.5.0 && git push origin v0.5.0`. The two installers and checksums appear under *Releases*, and the
  Download link above always serves the newest one. To test a build without publishing, run the workflow by hand from
  the *Actions* tab.
- To build the installers yourself: `installer/build_installer.sh` (needs Rust, NSIS and `installer/uv.exe`).
