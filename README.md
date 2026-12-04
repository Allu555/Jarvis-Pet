# Desktop Pet & JARVIS AI Companion 🛸🐾

[![CI & Code Quality](https://github.com/Allu555/Jarvis-Pet/actions/workflows/ci.yml/badge.svg)](https://github.com/Allu555/Jarvis-Pet/actions/workflows/ci.yml)
[![Platform: Windows 10 / 11](https://img.shields.io/badge/Platform-Windows%2010%20%7C%2011-0078D6.svg)](https://microsoft.com/windows)
[![Python: 3.10 | 3.11](https://img.shields.io/badge/Python-3.10%20%7C%203.11-3776AB.svg)](https://python.org)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

An ultra-lightweight, high-performance desktop companion for Windows featuring **autonomous pixel pets**, an interactive **Dynamic Origin Island**, and **JARVIS** — an intelligent voice, vision, and system automation agent.

Designed with an ultra-lightweight architecture: **~60 MB RAM**, **< 1% idle CPU**, and a **100% in-memory zero-disk lyrics engine**.

---

![Desktop Pet Preview](docs/images/desktop_pet_preview.png)

---

## ⚡ Highlights & Features

### 🐾 1. Autonomous Desktop Pets
- **21 Animated Retro Pets**: Tanjiro, Spider-Bot, Robot, Gwen, Inosuke, Zenitsu, Nezuko, Goku, and more.
- **16 Autonomous Behaviors & State Machine**:
  - `walk_left` & `walk_right`: Fluid 8-phase articulated walking along screen edges.
  - `work`: Typing and researching on a holographic cyber-tablet.
  - `idea`: Deep thinking followed by an animated eureka lightbulb.
  - `sleep` & `wake`: Resting after inactivity with animated Zzz and natural wake-up.
  - `happy`, `shrug`, `sit`, `jump`, `roar`, `cry`, `blink`, and more.
- **Interactive Controls**: Click to play, double-click for eureka reactions, and right-click for the context menu.
- **Care & Level-Ups**: Every pet has fullness 🍖, energy ⚡ and happiness 💖 that drift over time. Feed it (🍎 🍙 🍰), play, or tuck it in for a nap from **Right-click → Care**. Pets earn XP while keeping you company and celebrate each level-up; their mood changes how they behave. They never die, and stats stay gentle while the app is closed.
- **Throw Physics**: Flick a pet and it flies, bounces off screen edges and the floor, and gets dizzy after a hard slam. Works across multiple monitors.
- **Climb on Windows**: Pets hop onto the top edges of your open windows, walk along them, ride along when you drag the window, and tumble off when it closes, minimizes or gets covered. Throw a pet onto a window and it lands there (toggle in the right-click menu).
- **Pets Meet Each Other**: Spawn several pets and they greet, high-five, gossip, spar or nap together when they cross paths — with special scenes for pairs like Tanjiro & Nezuko, Rengoku vs Akaza, and Spider-Man vs Venom (toggle in the right-click menu).
- **Smart Reactions**: The pet notices low battery, charging, a maxed-out CPU, late-night sessions, and an hour without a break (toggle in the right-click menu).
- **Dance to the Beat 🎶**: While music plays, pets bounce in time with the beat. Beats are picked up from your system audio level (toggle in the right-click menu).
- **Reacts to the Island**:
  - When a Focus session starts, pets go quiet: no chatter, care nags or meetups.
  - When a session ends, they celebrate and your pet earns XP.
  - They also cheer finished to-dos, hop when a download completes, and remind you just before a calendar event.
- **Pet Packs**: Add your own pets without touching any code. Create `assets/sprites/<name>/` (lowercase letters, digits, `_` or `-`) containing:
  - an `idle.png` sprite strip: square frames side by side;
  - a `pet.json` file such as `{"name": "Pixel Frog", "emoji": "🐸"}`.

  Your pet then appears in the Spawn and Switch menus. Any animation you leave out (walking, sleeping, …) uses the shared default sprite. **Right-click → Spawn Another Pet → Add Pet Packs…** opens the folder.
- **Always-on-Top Click-Through Overlay**: Native Windows Desktop Window Manager (`DWM`) integration with hardware composited alpha transparency.

---

### 🏝️ 2. Dynamic Origin Island
Floating interactive top-notch overlay inspired by modern mobile dynamic islands:

<p align="center">
  <img src="docs/images/origin_island_top_notch.png" width="100%" alt="Origin Island Flush Notch">
</p>

#### 🎛️ Multi-Feature Island Suite

| 🎵 Expanded Music Player & Waveform EQ | 🌤️ Live Weather & Clock HUD |
| :---: | :---: |
| ![Origin Island Player](docs/images/origin_island_player.png) | ![Origin Island Weather](docs/images/origin_island_weather.png) |
| **⚙️ Control Center & Quick Toggles** | **📁 Smart Shelf (File & Tool Stash)** |
| ![Origin Island Controls](docs/images/origin_island_controls.png) | ![Origin Island Smart Shelf](docs/images/origin_island_shelf.png) |

<p align="center">
  <b>⚡ Live Hardware Telemetry & Quick Tools</b><br>
  <img src="docs/images/origin_island_telemetry.png" width="48%" alt="Origin Island Telemetry">
</p>

- **Fluid Motion & Light**: Springy Dynamic-Island morphs with a gentle settle bounce, a light sheen that sweeps across each card as it opens, and a soft spotlight that follows your cursor over expanded cards.
- **Real-Time Media Detection**: Windows SMTC integration for Spotify, YouTube, and media players.
- **Live WASAPI Audio Visualizer**: 60 FPS real-time audio loopback frequency spectrum with adaptive theme colors.
- **100% In-Memory Karaoke Lyrics Engine**: Real-time synchronized lyrics via LRCLIB with zero disk writes, keeping the repository clean and lightweight.
- **Live Download Activity**: Browser downloads (Chrome, Edge, Brave, Opera, Firefox) pop a live card in the Island with file name, size and speed, a progress shimmer rides along the bottom of the compact pill, and a "Download complete" card offers 1-click **Open ↗** and **Show in folder 📁**. No browser extension needed.
- **Today Tab ✅**: One card for your day:
  - **Focus**: start a 25 or 50 minute session. It turns on Do Not Disturb, so notification and download cards wait until you finish. A countdown ring sits in the compact notch, and you get a summary when the session ends.
  - **Screen time**: shows the apps you used most today. Time only counts while you're active.
  - **To-do list**: shared with JARVIS ("add call mum to my to-do list", "tick off call mum").
- **Calendar Events 📅**: Paste your calendar's private iCal (.ics) link from Google, Outlook or Apple by clicking the pill in the Calendar tab.
  - The pill counts down to the next event, and days with events get a dot.
  - Five minutes before an event, a card pops up with a 1-click **Join** for Meet, Zoom or Teams.
  - The link is stored only in `%APPDATA%\PixelPet\calendar.json`.
- **Pet Status in the Notch**: The idle notch shows your pet's level and three small need meters (food, energy, joy). The notch eyes get sleepy when your pet is tired.
- **Windows Notification Hub**: Native WinRT `UserNotificationListener` integration intercepting live toast alerts (WhatsApp, Discord, Telegram, Google Calendar, Outlook) with animated pill expansions in the Island top-notch, glowing brand accents, and 1-click Quick Open `[ ↗ ]` & Dismiss `[ ✕ ]` actions.
- **Phone Link Wireless Trackpad & Presentation Remote**: Multi-touch smartphone trackpad with cursor tracking, tap-to-click, 2-finger scroll, tactile click pads, and slide presentation clicker (Next `▶`, Prev `◀`, Start `F5`, Blackout `B`, Exit `Esc`).
- **Control Center & HUD**: Live battery percentage, weather updates, pomodoro focus timer, and quick tool shortcuts.

---

### 🤖 3. JARVIS Voice & Vision Agent

<p align="center">
  <img src="docs/images/jarvis_hud.png" width="450" alt="JARVIS HUD">
</p>

- **Agent Brain**: Powered by NVIDIA NIM (`nvidia/nemotron-3.5-bolt-e4b`) for low-latency tool orchestration and reasoning.
- **Vision Grounding**: Set-of-Marks visual perception (`nvidia/nemotron-3.5-super-vl-120b-a12b`) for precise UI element localization.
- **Direct App Control**: Native window management (`user32.dll`), full-screen window maximization, PWA launch, and intelligent Spotify search & playback.
- **Pet as JARVIS's Body**: While JARVIS runs, the primary pet listens, thinks, works and speaks the replies in its speech bubble (local UDP bridge on port `47651`, override with `PET_BRIDGE_PORT`).
- **Reminders That Stick ⏰**: Say "remind me to call mum tomorrow at 5pm", "remind me every weekday at 9 to stand up" or "remind me in 20 minutes to check the oven".
  - Reminders survive restarts. One missed while your PC was off fires once when JARVIS starts again.
  - When a reminder fires, JARVIS speaks it and shows it on the Island, even during Focus.
  - "What are my reminders?" and "cancel my reminder to call mum" also work.
- **Routines**: "Run my morning routine" plays a named list of commands (weather → to-do list → reminders by default).
  - Ask JARVIS to create new routines, optionally at a set time on weekdays or every day.
  - Routines are stored in `%APPDATA%\PixelPet\routines.json`.
- **Approve / Deny on the Island 🛡️**: Before a risky action, such as deleting a document or running a dangerous shell command, JARVIS asks out loud and shows an **Approve / Deny** card on the Island.
  - You can tap the card or answer by voice, and whichever comes first counts.
  - No answer within 25 seconds means no.
- **Summarize the Screen**: "Summarize this page" reads the text in the active window with Windows' built-in OCR and gives a short spoken summary using your configured model. When the window has mostly pictures or video, JARVIS describes the screen instead.
- **Hands-Free Speech Engine**:
  - **Wake Word**: `openWakeWord` (`hey_jarvis_v0.1` ONNX) operating at < 0.5% CPU.
  - **Speech-to-Text (STT)**: `faster-whisper` (`small.en`) with custom prompt biasing.
  - **Speech Synthesis (TTS)**: Microsoft Neural voice streaming (`edge-tts`) with offline Windows SAPI5 fallback.

---

### 🎬 4. Live Wallpaper
Videos, GIFs or animated scenes play **behind your desktop icons**. Open it from **Right-click a pet → Live Wallpaper 🎬** or the tray menu.

- **Your videos and GIFs**: mp4, webm, mkv, mov, avi, wmv, m4v and gif.
  - Pick a file, or drop videos into the wallpaper folder (**My Videos → Open Wallpaper Folder…**, which is `%APPDATA%\PixelPet\live_wallpapers`) and choose them from the menu.
  - The other videos in the same folder form a playlist: **Next ⏭**, **Shuffle**, and **Change Wallpaper Every** 5–60 minutes.
- **Six built-in animated scenes** that need no files: Aurora Night, Nebula Clouds, Synthwave Sunset, Bokeh Lights, Starfield and Ocean Waves. They are drawn on the GPU.
- **Light on your PC**:
  - It pauses by itself while a maximized or full-screen window covers the desktop (per monitor), and while a laptop runs on battery.
  - The frame rate can be 15, 24, 30 or 60 fps.
- **Options**: fill / fit / stretch, video speed (0.5×–2×), sound on/off with volume, all monitors or the main one only.
- **Use Current Frame as Wallpaper 📸** sets the frame on screen as your normal Windows wallpaper.
- **Ask JARVIS**: "set my wallpaper to the synthwave scene", "play D:\Clips as my live wallpaper", "next wallpaper", "pause the live wallpaper", "turn off the live wallpaper".
- Works with the new Windows 11 24H2 desktop and older builds, and comes back on its own if Explorer restarts. Settings live in `%APPDATA%\PixelPet\live_wallpaper.json`.

### ⏱️ 5. Island Live Activities & Game Mode
- **Pomodoro 🍅**: on the Island's Today card press 🍅 (or tray → **Pomodoro**). You get 25 minutes of focus with Do Not Disturb, then a 5-minute break, four times over, with a 15-minute break at the end.
  - The countdown shows on the Island pill: amber while you focus, green ☕ on a break.
  - Your pets cheer at the end of every round.
  - **Skip** jumps to the next phase, and **+5m** adds time.
  - Plain 25- and 50-minute focus sessions are still there.
- **Notifications in the Island 🔔**: Windows notifications (WhatsApp, Discord, Teams…) pop up briefly in the Island.
  - Choose **All Apps**, **Chat Apps Only** or **Off** from the tray or **Right-click a pet → OriginOS Dynamic Island**.
  - They are held back while you focus.
- **Copy progress 📁**: when File Explorer copies or moves files, the Island shows the percentage and the time left, plus a thin violet bar on the pill until it's done.
  - **↗** brings Explorer's copy window to the front.
  - Browser downloads show here as before.
- **Clipboard history 📋**: press **Win+Alt+V** (or click **ALL ▾** on the Island's clipboard tab) and your last 30 copied texts drop down from the Island.
  - Type to search. **Enter** or a click pastes the item into the app you were in. **Ctrl+Enter** or a right-click only copies it. **Del** forgets it.
  - History is kept in memory only, and anything that looks like a password is skipped.
- **Game Mode 🎮**: while a full-screen game is in front, the pets, the Island and the desktop widgets hide, and the live wallpaper pauses. Everything comes back when you leave the game.
  - Browsers and video players don't count as games.
  - Turn it off, or force it on, from **Game Mode 🎮** in the tray or the pet menu.

- **Ad Blocker 🛡️**: a switch in the tray menu (**Ad Blocker 🛡️ → Block Ads and Trackers**) that blocks about 230 well-known ad and tracker servers for the whole PC, in every browser and app.
  - It adds a marked block to the Windows hosts file, so Windows asks for admin permission once each time you switch it on or off. A backup is saved as `hosts.pixelpet.bak` before the first change, and switching off removes only PixelPet's block.
  - It blocks servers by exact name, so it stops many ads but not all of them. **YouTube video ads and ads served from a site's own address are not blocked.** Restart your browser after switching. **Update Block List…** in the same menu downloads the newest public list of ad servers (about 3,500 more names; filtered first so it won't block YouTube, Microsoft or the sites PixelPet itself uses) and applies it if the blocker is on.
---

### 🗂️ 6. Desktop Sections
Sort a messy desktop into tidy boxes, like folders on an Android home screen. Turn it on from **Desktop Sections 🗂️ → Organize Desktop into Sections** in the tray or the pet menu.

- **Automatic**: files and shortcuts are sorted into **Apps**, **Folders**, **Documents**, **Pictures**, **Videos**, **Music**, **Archives** and **Other**.
  - Recycle Bin and This PC sit at the start of Apps.
  - Pictures show thumbnails.
- **Your own way**: drag a file into another section and it stays there.
  - Dropping it between two files puts it in that spot.
  - **New Section** makes your own box, which you can rename or delete. A deleted section's files go back to their automatic place.
- **Boxes**:
  - Drag the title to move a box; drag the corner to resize it.
  - Double-click the title to roll it up (hover to peek inside).
  - Scroll when it's full.
  - **Arrange Sections** tidies them all.
- **Works like the desktop**:
  - Double-click opens a file.
  - Drag files out to Explorer, an app or the Recycle Bin, or drop files from Explorer onto a box to put them on the desktop there.
  - Right-click a file: Open, Open File Location, Move to Section, Rename (F2), Delete (Del, to the Recycle Bin), Properties.
  - Right-click a title: rename, sort (name, type, date, size, your order), new folder, new section.
- **Search**: press **Win+Alt+F** (or **Ctrl+Alt+Shift+F** if another app has it), click the 🔍 in a box's title, press **Ctrl+F**, or just start typing on a box.
  - A glass search bar drops in and lists the best matches with the matching letters lit up, plus each file's type, size, age and section. With nothing typed, it shows your most recently changed files.
  - On the desktop, matching files glow and the rest fade. A rolled-up box that holds a match opens until you close the search.
  - **↑↓** shows the file in its box, **Enter** opens it, **Ctrl+Enter** shows it in File Explorer, **Tab** narrows to one section, right-click gives the file menu, and **Esc** closes.
- **Looks**:
  - Each box is real frosted glass on Windows 11 (an acrylic blur of your wallpaper) with its own accent colour and icon badge. Pick another colour from **Color** in the right-click menu.
  - **Theme** (right-click a title, or the Desktop Sections menu): **Frosted Glass**, **Dark**, or **AMOLED Black** (pure black for OLED screens). The search bar follows it.
  - **Color for All Boxes** gives every box and the search bar one accent colour, or keeps each box's own.
  - Icons lift and glow on hover, clicks ripple, opened files bounce, and the list scrolls smoothly with soft fading edges.
  - Roll-up is animated, and a box glows while you drag files over it.
- Windows' own icons are hidden while sections are on. Your files never move, and the icons come back when you turn sections off or quit PixelPet.
- The boxes stay behind your windows and come up with **Show Desktop (Win+D)**.
- Settings live in `%APPDATA%\PixelPet\desktop_sections.json`.

---

## 📊 System Telemetry & Model Architecture

The entire suite is engineered for zero system lag and minimal resource consumption:

![System Resource Dashboard](docs/images/system_resource_dashboard.png)

| Subsystem | Model / Technology | Execution | Memory Footprint |
| :--- | :--- | :--- | :--- |
| **Agent Brain** | `nvidia/nemotron-3.5-bolt-e4b` | Cloud API (NVIDIA NIM) | **0 MB** |
| **Vision Grounding** | `nvidia/nemotron-3.5-super-vl-120b-a12b` | Cloud API (NVIDIA NIM) | **0 MB** |
| **Local Screen OCR** | `Windows.Media.Ocr` (WinRT) | Hardware Accelerated | **~20 MB** (on-demand) |
| **Speech-to-Text (STT)**| `faster-whisper` (`small.en`) | Local CTranslate2 | **~180 - 320 MB** (on-demand) |
| **Wake Word Engine** | `openWakeWord` (`hey_jarvis_v0.1` ONNX) | Local ONNX Runtime | **~22 MB** (< 0.5% CPU) |
| **Speech Synthesis (TTS)**| `edge-tts` (`en-GB-RyanNeural`) | Cloud WebSockets | **0 MB** |
| **Karaoke Lyrics** | `LRCLIB` Synced Engine | In-Memory LRU Cache | **< 0.1 MB** (0 Disk Files) |
| **GUI & Overlay** | `PySide6` (Qt 6) | DWM Hardware Composited | **~42 MB** |

---

## 🚀 Getting Started

### Prerequisites
- Windows 10 or Windows 11 (64-bit)
- Python 3.10 or 3.11

### Installation

1. **Clone the repository**:
   ```bash
   git clone https://github.com/Allu555/Jarvis-Pet.git
   cd Jarvis-Pet
   ```

2. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure API Keys (Optional for Cloud Agent)**:
   Create a `.env` file in the project root:
   ```env
   NVIDIA_API_KEY=your_nvidia_nim_api_key
   ```

4. **Launch Application**:
   ```bash
   python main.py
   ```
   Or double-click `start_everything.vbs` to start silently in the background without any command prompt windows.

---

## 🎮 Controls & Shortcuts

| Action | Control |
| :--- | :--- |
| **Pet Reaction** | Left-Click on pet |
| **Eureka / Hologram Work** | Double-Click on pet |
| **Context Menu & Pet Switcher**| Right-Click on pet |
| **Expand Dynamic Island** | Hover or click top notch |
| **Phone Link Remote** | Click Phone icon on Island shelf |
| **Settings Dialog** | Right-click pet → Settings ⚙️ |
| **Throw Pet** | Drag and flick, then release mid-motion |
| **Find My Pets** | Click the PixelPet tray icon. It brings every pet to the front and rescues any stranded on an unplugged monitor. |
| **Tray Menu** | Right-click the tray icon: Pause all pets, Spawn a pet, Show Island, Focus 25 min, Pomodoro, Notifications, Game Mode, Ad Blocker, Clipboard History, Settings, Quit |
| **Clipboard History** | Win+Alt+V anywhere |

---

## 👤 Author & Creator

<div align="center">
  <a href="https://github.com/Allu555">
    <img src="https://github.com/Allu555.png" width="100px;" style="border-radius: 50%;" alt="Alameen Najeeb"/><br /><br />
    <b>Alameen Najeeb (@Allu555)</b><br />
    <sub>Creator & Lead Architect</sub>
  </a>
</div>

---

## 🛡️ License

This project is licensed under the MIT License.
