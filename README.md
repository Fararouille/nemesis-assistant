# NEMESIS 🤖⚡

[![Python](https://img.shields.io/badge/python-3.10%2B-blue?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Ollama](https://img.shields.io/badge/brain-Ollama-ffffff?logo=ollama&logoColor=black)](https://ollama.com/)

Your personal AI assistant that **listens for its name**, talks back, helps with
**commands and coding**, and **learns about you** over time. Fully local brain
(no cloud, no account) with a custom dark-futuristic violet interface.

---

## ✨ What it does

| Capability | How |
|---|---|
| 🎙 **Wake word** | Say **"Nemesis"** and it starts listening (or press `Ctrl+Alt+N`) |
| 🗣 **Speaks back** | High-quality neural voice (Edge) with automatic fallback |
| ⌨️ **Text chat** | Type instead of talking — a text box is always there |
| 💻 **Coding help** | Ask questions, get explanations and code — powered by a local AI model |
| 🧠 **It keeps up** | The brain sees the whole conversation, today's date/time and the app you're in — follow-ups like "and what about tomorrow?" just work |
| 🎵 **Music** | **Local music player** (ours!): "play music", "play <song>", "next", "pause", "stop" — plays your own files, offline |
| ⬇ **Media downloader** | **Download music (mp3) or videos (mp4)** from YouTube & 1000+ sites — standalone app or from the Apps hub |
| 🧩 **Apps hub** | The web UI has an **apps** section that launches your companion desktop apps (Music Player, Media Downloader) |
| 📂 **Open stuff** | "open chrome", "open settings", "open downloads"… 30+ apps |
| 🌐 **Web** | "search for …", "open youtube", "play <song> on youtube" |
| 🧠 **Learn mode** | "remember that I love dark chocolate" — it never forgets |
| ⏱ **Timers** | "set a timer for 5 minutes", "remind me in 20 minutes", pomodoro focus |
| 📝 **Notes** | "take a note: buy milk", "read my notes" |
| 📷 **Screenshot** | "take a screenshot" |
| 🌤 **Weather** | "what's the weather in Paris" |
| 🔋 **System** | time, date, volume, battery, lock screen, copy text, IP, shutdown |

…and everything else goes to the local AI brain for open-ended conversation.

---

## 🚀 Quick start (two clicks)

1. **Install dependencies** — double-click `install_deps.bat` (one-time).
2. **Run Nemesis** — double-click `run_nemesis.bat`.

> **Music player**: double-click `run_music_player.bat` for the standalone
> dark-violet player, or just say "play music" to Nemesis — it plays your own
> local files (Music/Downloads/Desktop/Documents) with no internet needed.

> **Media Downloader**: double-click `run_downloader.bat` for the standalone
> app — paste a YouTube (or any supported) link, pick **Music (mp3)** or
> **Video (mp4)**, and it saves to Nemesis/Media. Also launchable from the
> web UI's **apps** section.

> First run: the AI model (~5GB) downloads automatically in the background.
> Chat answers work as soon as it finishes — all commands work immediately.

### Requirements
- Windows 10/11
- Python 3.10+ (3.12 tested) — [python.org](https://www.python.org/downloads/)
- [Ollama](https://ollama.com/download) installed for the AI brain
- A microphone (optional — everything works by typing too)

---

## 🎙 Talking to Nemesis

- Say **"Nemesis"** (wake word), wait for the orb to turn cyan, then speak.
- Or press **`Ctrl+Alt+N`** anywhere.
- Or click the **🎤 mic button** to push-to-talk.
- Or just **type** in the box at the bottom.

### Try these out loud

```
Nemesis, what time is it?
Nemesis, open chrome
Nemesis, play music
Nemesis, play some lo-fi on youtube
Nemesis, search for best laptops 2026
Nemesis, set a timer for 5 minutes
Nemesis, what's the weather in London
Nemesis, take a note: call mom tomorrow
Nemesis, remember that I love dark chocolate
Nemesis, what do you know about me?
Nemesis, help me write a python script that renames files
```

---

## 🧩 Apps hub (in the browser)

When you launch Nemesis (it opens in Chrome), the page shows an **apps** bar
under the orb. Each tile launches a companion desktop app on your PC:

- **🎵 Music Player** — the local music player
- **⬇ Media Downloader** — download music/videos

Click a tile and the app opens as its own window.

---

## ⬇ Media Downloader

Paste a link, pick a format, download. Uses `yt-dlp` + a bundled ffmpeg
(pip-installed — nothing to set up manually), so it works with YouTube,
Spotify, Vimeo, Bandcamp, Twitter/X, and 1000+ other sites.

- **Music (mp3)** — best-quality audio, converted to MP3 192kbps
- **Video (mp4)** — up to 1080p, streams merged automatically
- Multiple links at once (one per line), queue, cancel, custom save folder

Saved files go to **`Nemesis/Media`** by default.

### Installing it
`yt-dlp` and `imageio-ffmpeg` are in `requirements.txt`. Run
`install_deps.bat` (or `pip install -r requirements.txt`) once, then
double-click `run_downloader.bat`, or click it in the Apps hub.

---

## 🧠 Learn mode

Nemesis remembers things you tell it and uses them in later conversations.

- **On by default.** Say:
  - `remember that I'm allergic to peanuts` → stored as a **health** fact
  - `don't forget my birthday is June 3rd`
  - `what do you know about me?` → recall everything
  - `forget that I love chocolate`
  - `forget everything` → wipe memory
- Facts are auto-categorized (preferences, food, health, family, work, hobbies…).
- Stored locally in `data/memory.json`. Turn learn mode off in **Settings** (the
  ⚙ gear) — the orb gets a red halo while it's on.

---

## ⚙️ Settings

Click the **⚙ gear** in the top-right corner:

- **Voice** — wake word on/off, voice (Aria/Guy/Jenny/David/Zira…), speed, speech output
- **Brain** — AI backend (Ollama local / any OpenAI-compatible API), model, API key
- **Learn** — learn mode toggle, wipe memory
- **General** — greeting, shutdown confirmation, chat history length

---

## 💻 The "brain" explained

- **Default: Ollama (local, free, private).** The app auto-starts Ollama and
  uses the `nemotron:3.5b-instruction-fast` model. Everything runs on YOUR computer — no
  data leaves it.
- Want a different model? `ollama pull qwen2.5:7b-instruct` (faster, smaller) or
  `ollama pull deepseek-coder-v2` (stronger coder), then pick it in Settings.
- Or pull Nemotron: `ollama pull nemotron:3.5b-instruction-fast`, then select it in Settings.
- **big Pickle brain**: `ollama pull big-pickle`, then select **big-pickle** in
  Settings → Brain → Model (it's also in the "Quick model" dropdown).
- **Any OpenAI-compatible API** also works: paste a base URL + key in Settings
  (OpenAI, Groq, OpenRouter, DeepSeek, LM Studio…).
- **No brain needed** for any of the command table above — those run locally
  and instantly.

---

## 🗂 Project layout

```
Nemesis/
├── main.py                  # entry point + orchestration
├── music_player.py          # standalone local music player app
├── downloader_app.py        # standalone media downloader app (music/video)
├── run_music_player.bat     # double-click to launch the music player
├── run_downloader.bat       # double-click to launch the media downloader
├── run_nemesis.bat          # double-click to launch
├── install_deps.bat         # one-time dependency install
├── requirements.txt
├── Media/                   # created by the downloader — your saved music/videos
├── assistant/
│   ├── config.py            # settings contract (config.json)
│   ├── util.py              # shared helpers
│   ├── selftest.py          # headless self-test
│   ├── downloader/          # media downloader engine (yt-dlp + ffmpeg)
│   ├── music/               # local music controller + player
│   ├── voice/               # wake word, speech-to-text, text-to-speech
│   ├── core/                # commands, learn-mode memory, AI brain
│   ├── server/              # FastAPI web backend (serves the Chrome UI + apps hub)
│   └── ui/                  # the dark violet interface (Tkinter)
└── data/                    # created on first run
    ├── config.json          # your settings
    ├── memory.json          # learn-mode facts
    ├── notes.txt            # your notes
    ├── screenshots/         # screenshots
    └── logs/nemesis.log     # what happened, if something's odd
```

---

## 🔧 Troubleshooting

| Problem | Fix |
|---|---|
| `pip install` fails | Make sure Python 3.10+ is installed and on PATH |
| Nemesis doesn't react to "Nemesis" | Check mic in Settings → Windows sound settings; check the status line under the orb; use `Ctrl+Alt+N` as fallback |
| Voice sounds robotic | In Settings pick **Edge** voice (needs internet) — falls back to Windows voices offline |
| Chat says "brain downloading" | The ~5GB model is still pulling — wait, or `ollama pull qwen2.5:7b-instruct` in a terminal |
| Chat says brain offline | Ollama isn't running — the app tries to start it; or open the Ollama app once |
| Something crashed | Check `data\logs\nemesis.log` and report the last lines |
| Everything breaks | Delete `data\config.json` to reset settings |

---

## 🗺 Ideas to grow (say the word and I'll build them)

- **Reminders & calendar** ("remind me tomorrow at 9am…")
- **Clipboard history** ("what did I copy an hour ago?")
- **System monitoring** ("how's my CPU doing?")
- **Email & messaging** ("send an email to…")
- **App-specific skills** (control Spotify playback directly, VS Code commands…)
- **Multi-language** wake word + responses
- **Custom wake word** training for a more personal name

---

Made with ⚡ by Sisyphus. Say hi — it answers.
