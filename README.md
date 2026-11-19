<p align="center"><img src="jarvis/ui/icons/icon-256.png" width="128" alt="JARVIS"></p>

<h1 align="center">JARVIS</h1>
<p align="center"><b>Your PC's personal AI operator.</b> Private by default. Acts instead of just chatting. Always asks before anything risky.</p>

---

JARVIS lives on your Windows PC. You talk to it ("Hey JARVIS…") or type, and it **does things**: it opens and controls apps, types, manages files, runs commands, researches the web, remembers what matters to you, and sets reminders. It has a hybrid brain: a **local model** handles private, quick requests and a **cloud model** handles multi-step work. Common commands skip AI entirely and run instantly.

## Contents
1. [Quick start](#1-quick-start)
2. [How JARVIS runs on your PC: power-on to "Hey JARVIS"](#2-how-jarvis-runs-on-your-pc)
3. [Using it](#3-using-it)
4. [Architecture](#4-architecture)
5. [How a request flows](#5-how-a-request-flows)
6. [Security model](#6-security-model)
7. [Memory and data: what's stored, where, and what leaves the PC](#7-memory-and-data)
8. [Project layout](#8-project-layout)
9. [Configuration](#9-configuration)
10. [Shipping it as an .exe](#10-shipping-it-as-an-exe)
11. [Troubleshooting](#11-troubleshooting)

---

## 1. Quick start

```bat
setup.bat
```
One time. This creates the Python environment, installs dependencies, pulls the local model, renders the icons, adds **JARVIS** to the Start Menu and the Desktop, and turns on launch at login.

Then put your cloud key in `.env` (`CLOUD_API_KEY=…`; a free key comes from https://console.groq.com/keys) and open **JARVIS** from the Start Menu.

| Command | What it does |
|---|---|
| `.venv\Scripts\python -m jarvis` | Open JARVIS (window + tray) |
| `.venv\Scripts\python -m jarvis --tray` | Start hidden in the tray (what login uses) |
| `.venv\Scripts\python -m jarvis --install` | (Re)create shortcuts and launch at login |
| `.venv\Scripts\python -m jarvis --uninstall` | Remove shortcuts and launch at login (your memory is kept) |
| `.venv\Scripts\python -m jarvis --server` | Backend only, for development (open http://127.0.0.1:8765) |

## 2. How JARVIS runs on your PC

**JARVIS is a background app, like Siri or Alexa.** A small program has to be running for it to hear "Hey JARVIS" or the hotkey. You never start it by hand: Windows starts it every time you sign in.

```mermaid
sequenceDiagram
    autonumber
    participant PC as Your PC
    participant Win as Windows
    participant Boot as Startup-folder script
    participant J as JARVIS (pythonw, no console)
    participant You

    PC->>Win: power on → you sign in
    Win->>Boot: runs everything in your Startup folder
    Boot->>J: start "python -m jarvis --tray" (hidden)
    J->>J: start local server (127.0.0.1:8765, new secret token)
    J->>J: start Ollama if it isn't running
    J->>J: open microphone stream + wake word (on-device)
    J->>J: register hotkeys, tray icon, reminders
    Note over J: ~10–20 s after sign-in: ready, sitting in the tray
    You->>J: "Hey JARVIS, open Notepad"
    J-->>You: window appears, Notepad opens, spoken reply
```

| Situation | What happens |
|---|---|
| You restart or shut down and turn the PC on | After you **sign in**, JARVIS starts by itself in the tray. Before sign-in (lock screen) it isn't running; it's per-user, like most apps. |
| You click the window's **close** button | It hides to the tray and keeps listening. **Quit** is in the tray menu. |
| You open JARVIS while it's already running | The running copy comes forward; it never starts twice. |
| You quit it from the tray | It's off until you open it again (Start Menu or Desktop) or sign in next time. |
| You don't want it at login | Workspace → System → *Launch at login*, or `python -m jarvis --uninstall`. |

## 3. Using it

| Do this | What happens |
|---|---|
| Say **"Hey JARVIS"** (alone) | It answers "Yes?" and listens |
| Say **"Hey JARVIS, open Notepad and type hello"** | One breath works; the command isn't cut off |
| **Ctrl+Alt+J** anywhere | Talk, even with JARVIS hidden |
| **Ctrl+Alt+Shift+J** | Show / hide the window |
| **Ctrl+K** | Command palette: modes, presence, recent commands, suggestions |
| **Ctrl+[ / Ctrl+]** | Conversation / Workspace drawers |
| **Y / N** | Allow / deny an approval |
| **Esc** or the **Stop** button | Stop everything at once: listening, thinking, a running tool or command, and speech |
| Say **"Hey JARVIS"** while it's talking | Interrupts it and listens to you (Ctrl+Alt+J and the mic button interrupt too) |
| Keep talking after a reply | Conversation mode: it listens again for 7 s, no wake word needed. "That's all" ends it |
| **"click Save"**, "what does this error say?", "fill the search box with…" | Screen understanding: JARVIS reads the window you're using and operates it |

**Voice.** JARVIS *talks* to you instead of reading its screen text aloud. Every reply opens with what it
would actually say, in its own words. That spoken line becomes the big headline, and the exact figures, lists
and links appear below it, never read out. For example, you hear *"Good news, the EMI comes to about 15,900 a
month"*, and the screen shows ₹15,899.87, the total and the interest. Each spoken line also carries a mood
(cheerful, calm, serious, sympathetic, apologetic, excited, playful), which nudges the voice's pace and pitch.
Instant answers get the same treatment: you hear *"It's 360."*, and the screen shows `15% of 2,400 = 360`.
Speech still streams: it starts as soon as the spoken line is written, about 2-3 s after you ask.
Under the hood the model wraps the spoken line in `<say mood="…">…</say>`. Only that part goes to the voice,
and the tags never appear on screen.

**Screen understanding.** JARVIS reads any app window through Windows UI Automation (the accessibility
interface screen readers use): exact button, menu and field names, on this PC. Simple clicks ("click File")
run instantly without AI; anything more ("put my address into this form") is planned by the AI using
`look_at_screen`, `click_on` and `fill_in`.

**Live pipeline.** Open **http://127.0.0.1:8765/pipeline** while JARVIS is running, or pick *Open live
pipeline* in the Ctrl+K palette. Every request appears there as a turn flowing through a node graph:

> Trigger → Wake check → Voice activity → Speech to text → Reflex → Skills → Brain router → LLM ⇄ Guard rails ⇄ Tools → Spoken line → Voice synthesis → You hear it, with the Second Brain on the side

Nodes light up live, and edges carry the key numbers (transcript time, first token, tool calls, first audio).
- **The side panel** shows the latency from *you go quiet* to *you hear JARVIS* against a 3 s target, split
  into end of turn, speech to text, thinking, voice synthesis and playback. It also shows the spoken reply and
  its mood, and a plain-English **cause analysis**: slowest stage, rate-limit waits, a slow tool, approval
  waits, rejected wake words, errors.
- **Turn Timings** has a waterfall per turn (LLM steps, rate-limit waits, every tool call) and latency history
  across turns.
- **Replay** plays a past turn back through the graph.

Finished turns are kept in `data/trace.jsonl`, so you can still analyse a slow turn after a restart.

**Everyday tools.** These answer instantly, with no AI involved:
- maths: *"what's 15% of 2,400"*, *"1200 + 18%"*, *"sqrt 144"*
- conversions: *"convert 5 km to miles"*, *"100 F in C"*
- dates: *"how many days until Christmas"*
- weather: *"weather in Hubli"*
- Notepad: *"write milk, eggs and bread in notepad"*

Anything bigger goes to the AI, which must use the calculator for every number it states, so it never does
mental maths. Examples: *"what's the EMI on 5 lakh at 9% for 3 years"*, *"write a haiku in notepad"*,
*"read my shopping list note"*. Notes are plain `.txt` files in `Documents\JARVIS Notes` (`NOTES_DIR`). They are
never overwritten without asking. A *question* such as *"search the web: what's the latest Python?"* is
researched and answered with sources, while *"google X"* opens a browser search.

**Skills.** A skill is a short Markdown playbook that JARVIS follows for a kind of job, like Claude's SKILL.md
files. When you say one of its trigger phrases, its steps and tools load for that request. Seven are built in:

| Skill | Say something like |
|---|---|
| Morning Briefing | "good morning", "plan my day" |
| Notepad Writer | "write a cover letter in notepad" |
| Quick Maths | "split the bill", "EMI", "GST", "convert" |
| Web Research | "research…", "compare…", "pros and cons" |
| Continue Work | "where did we leave off?" (reads the Second Brain) |
| Save Session | "save progress", "wrap up" (writes the Second Brain) |
| Fix Error | "I'm getting this error…" |

Add your own as `.md` files in the vault's `skills/` folder (format in `skills/README.md` there), or say
*"learn a skill: whenever I say X, do Y"*. JARVIS drafts the skill and asks you to approve it. Only you can add
skills: the AI's own writes can't reach that folder, so a web page can never plant one.

The screen: the **orb** (centre) shows state and reacts to voices. The **headline** is the reply's first sentence, with the full answer formatted beneath it. The words light up as JARVIS speaks. The **Dynamic Island** (top) shows what's running right now. **Conversation** (left) holds the full history, including past days. **Workspace** (right) holds activity, tasks, reminders, memory, and system settings.

Try: *"Give me my briefing"* · *"Remind me in 20 minutes to stretch"* · *"Preview how you'd organize my Downloads"* · *"Research X and summarize with sources"* · *"Remember my portfolio is at D:\code\portfolio"* → later *"open my portfolio in VS Code and run it"*.

## 4. Architecture

```mermaid
flowchart LR
    subgraph IN["You"]
        V["🎙 Voice<br/>'Hey JARVIS'"]
        K["⌨ Hotkeys / typing"]
    end

    subgraph APP["JARVIS process (python -m jarvis)"]
        direction TB
        subgraph SHELL["Desktop shell"]
            WIN["Native window<br/>(WebView2 · pywebview)"]
            TRAY["Tray icon · hotkeys<br/>launch at login"]
        end
        subgraph UI["UI (HTML/CSS/JS)"]
            ORB["WebGL orb · Dynamic Island<br/>drawers · approvals · palette"]
        end
        subgraph SRV["Local server · FastAPI on 127.0.0.1"]
            GUARD["Security gate<br/>Host + Origin + session token"]
            HUB["Hub<br/>events · voice · services"]
        end
        subgraph VOICE["Voice"]
            MIC["Shared mic stream"] --> WAKE["Wake word<br/>openWakeWord (on-device)"]
            MIC --> STT["Speech → text<br/>Groq Whisper · local fallback"]
            TTS["Text → speech<br/>neural voice · offline SAPI"]
        end
        subgraph BRAIN["Agent"]
            REFLEX["⚡ Reflex layer<br/>instant commands + confidence"]
            ROUTER["Router<br/>auto · private · cloud"]
            LOOP["Agent loop<br/>plan → act → observe → adapt"]
            SEC["Guard rails<br/>approvals · taint · secrets · SSRF"]
        end
        TOOLS["Tools (35)<br/>desktop · files · dev · web · personal"]
        MEM[("Memory<br/>SQLite: data/jarvis.db")]
        SVC["Services<br/>reminders · telemetry · model warm-up"]
    end

    subgraph AI["Models"]
        LOCAL["Ollama · qwen2.5:3b<br/>(on this PC)"]
        CLOUD["Groq · gpt-oss-120b<br/>(any OpenAI-compatible API)"]
    end
    OS["Windows: apps · windows · files · shell · browser"]
    WEB["Internet"]

    V --> MIC
    K --> TRAY
    TRAY --> HUB
    WIN --- UI
    UI <-->|WebSocket + token| GUARD --> HUB
    WAKE --> HUB
    STT --> HUB
    HUB --> TTS
    HUB --> REFLEX
    REFLEX -- "confident" --> SEC
    REFLEX -- "unsure" --> ROUTER --> LOOP
    LOOP <--> LOCAL
    LOOP <--> CLOUD
    LOOP --> SEC --> TOOLS
    TOOLS --> OS
    TOOLS --> WEB
    LOOP <--> MEM
    SVC --> HUB
    SVC <--> MEM
```

| Layer | What it does | Key files |
|---|---|---|
| **Desktop shell** | Native window, tray, global hotkeys, launch at login, taskbar identity, single instance | `jarvis/__main__.py`, `jarvis/presence.py` |
| **UI** | Monochrome interface: orb, Dynamic Island, reply headline, drawers, approvals, palette | `jarvis/ui/` (`index.html`, `style.css`, `app.js`, `orb.js`) |
| **Server and hub** | Security gate, event bus between UI and agent, voice orchestration, background services | `jarvis/server.py` |
| **Voice** | One shared mic stream, then wake word, recorder, transcription; speech out to the UI or straight to Windows when hidden | `jarvis/voice/` |
| **Reflex layer** | Recognises everyday commands with a confidence score and runs them in milliseconds, no model | `jarvis/agent/reflex.py` |
| **Router** | Chooses local or cloud per request, health checks, automatic fallback | `jarvis/llm/router.py` |
| **Agent loop** | Streams the model, runs tool calls, asks approval, observes results, retries, waits out rate limits | `jarvis/agent/core.py` |
| **Guard rails** | Risk rules, prompt-injection taint, secret files, private-network block | `jarvis/security.py` |
| **Tools** | Plain Python functions with a JSON schema and a risk level | `jarvis/tools/` |
| **Memory** | Conversations, facts, notes, tasks, reminders, activity log | `jarvis/memory/store.py` → `data/jarvis.db` |

## 5. How a request flows

```mermaid
sequenceDiagram
    autonumber
    actor You
    participant W as Wake word + mic
    participant S as Speech to text
    participant A as Agent
    participant R as Reflex
    participant M as Model (local/cloud)
    participant T as Tools
    participant UI as Screen + voice

    You->>W: "Hey JARVIS, organize my Downloads"
    W->>S: audio from just before the wake word to the pause
    S->>A: "organize my Downloads"
    A->>R: is this an everyday command?
    R-->>A: no (not confident) → use a model
    A->>M: request + memory + only the relevant tools
    M-->>A: call organize_folder(dry_run=true)
    A->>T: run (read-only → no approval needed)
    T-->>A: plan: 12 images, 4 PDFs…
    M-->>A: call organize_folder(dry_run=false)
    A->>UI: ⚠ approval sheet: "Allow Organize folder?"
    You->>UI: Y
    A->>T: run → files moved
    M-->>A: final answer
    A->>UI: headline + full answer + steps in Conversation
    UI-->>You: spoken reply; words light up as they're said
```

**Choosing a brain:**

```mermaid
flowchart TD
    Q["Request"] --> RF{"Reflex confident?<br/>(≥ 78%)"}
    RF -- yes --> NOW["Run instantly · no AI"]
    RF -- no --> MODE{"Routing mode"}
    MODE -- Private --> L["Local model only<br/>nothing leaves the PC"]
    MODE -- Cloud --> C["Cloud model"]
    MODE -- Auto --> K{"Action words or<br/>long request?"}
    K -- yes --> C
    K -- no --> L
    C -. unavailable .-> L
    L -. unavailable .-> C
```

The local model on this PC runs on the CPU (the GPU is disabled), so it handles chat. Multi-step actions go to the cloud. The local model is kept loaded with its prompt cached, and it isn't allowed to claim an action it didn't actually perform.

## 6. Security model

The user is trusted. **Content is not**: web pages, files and search results can carry hidden instructions ("ignore previous instructions and…").

| Protection | What it stops |
|---|---|
| Server answers only `127.0.0.1` / `localhost`, checks the page origin, and requires a **per-launch secret token** | A website you visit controlling JARVIS or approving its own actions; DNS-rebinding |
| **Approval required** for: deleting (Recycle Bin), moving, overwriting, closing windows, non-read-only shell commands, shells and interpreters, executable files, the Startup folder, system folders, JARVIS's own files, dangerous key combos (Win+R, Alt+F4…) | Accidents and malicious instructions |
| **Tainted requests**: once web content enters a request, *every* action in it that changes something needs approval | Prompt injection from pages |
| Secrets (`.env`, keys, SSH, browser password stores) are never readable by the AI | API-key theft and exfiltration |
| Web reading blocks localhost and private-network addresses, including via redirects | Probing your router or local services |
| Declined actions are never retried; everything is logged in Workspace → Activity | Silent persistence |
| Screen tools never read or act on **JARVIS's own window** | A web page making JARVIS press its own "Allow" button |
| Screen tools never read or type into **password fields**, and refuse password managers, UAC and Windows Security prompts | Secrets reaching the AI |
| Clicking Delete / Send / Pay / Buy / Submit / Yes / OK / Allow…, and filling card, OTP or PIN fields, asks first | Irreversible actions by mistake |
| Text read from a browser or mail window marks the request untrusted (later actions need approval) | Prompt injection from what's on screen |
| While JARVIS is speaking, the wake word ignores replies that mention its own name | JARVIS waking itself |

## 7. Memory and data

Everything JARVIS remembers lives **on this PC** in one file:

| What | Where |
|---|---|
| Conversations, long-term facts, notes, tasks, reminders, activity log | `data/jarvis.db` (SQLite; open with any SQLite viewer, delete to reset) |
| Log when running in the tray | `data/jarvis.log` |
| Your API key and settings | `.env` (the AI can't read it; git-ignored) |
| Local AI model | `%USERPROFILE%\.ollama\models` |
| Wake-word model / local speech model | inside `.venv` / `%USERPROFILE%\.cache\huggingface` |

**What leaves the PC:**
- **Requests routed to the cloud brain.** Private mode stops this.
- **Your voice audio**, when `STT_ENGINE=groq`. Set `local` to keep it on the PC.
- **Reply text**, sent to Microsoft's neural voice when `TTS_ENGINE=edge`. Set `sapi` for a fully offline voice.

The wake word itself always runs on the PC: nothing is recorded until you say it.

### The Second Brain (Obsidian)

JARVIS also keeps a **Second Brain**: an [Obsidian](https://obsidian.md) vault (`BRAIN_DIR`, default `E:\Obsidian Vaults\Second Brain`) that follows Andrej Karpathy's [LLM Wiki](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f) pattern. Every page is a node and every `[[wikilink]]` an edge, so Obsidian's graph view shows the whole project as a connected, colour-coded map.

| Layer | Folder | Who writes it |
|---|---|---|
| Raw sources: snapshots, articles, transcripts | `raw/` | You. Immutable: the AI only reads it |
| The wiki: projects, components, decisions, concepts, tools, lessons, sessions | `wiki/` | The AI, kept linked and current |
| Where any AI picks up the work | `handoff/Continue Here.md` | Rewritten at the end of each session |
| JARVIS's memory, tasks and daily chat logs, mirrored from `data/jarvis.db` | `jarvis/` | JARVIS, automatically |
| The schema: how *any* model should read and maintain the vault | `AGENTS.md` (+ `CLAUDE.md`) | You and the AI together |
| Catalogue and timeline | `index.md` · `log.md` | Regenerated / appended on every write |

JARVIS has three tools for it: `brain_search`, `brain_read` (both read-only) and `brain_write`. Writes stay inside `wiki/`, `handoff/` and `jarvis/`. Anything that looks like a key or password is refused, and replacing a whole page needs your approval. Because the context lives in plain Markdown rather than inside one chat app, a new model (GPT, Claude or anything else) can open `handoff/Continue Here.md` and carry on where the last one stopped. The vault is its own local git repo and is **not** part of this repository.

## 8. Project layout

```
jarvis/
  __main__.py        launcher: window, tray, hotkeys, single instance, --install
  presence.py        tray, hotkeys, launch at login, shortcuts, window icon
  server.py          FastAPI server, security gate, hub, voice, background services
  security.py        guard rails shared by tools and agent
  config.py          settings from .env
  brain.py           Second Brain: Obsidian vault search/read/write, index, log, lint, memory mirror
  trace.py           live pipeline tracing: every request as stages with timings (feeds /pipeline)
  agent/core.py      agent loop, approvals, tool scoping, rate-limit handling
  agent/reflex.py    instant-command layer with confidence scores
  llm/router.py      local/cloud routing, health, warm-up
  memory/store.py    SQLite memory
  skills.py          skill loader: trigger matching, catalogue, user skills from the vault
  skills/            built-in skills (Markdown playbooks)
  tools/             desktop.py · files.py · dev.py · web.py · personal.py · screen.py · utility.py ·
                     brain_tools.py · skill_tools.py · registry.py
  voice/             mic.py (shared stream) · wake.py · stt.py · tts.py
  ui/                index.html · style.css · app.js · orb.js · logo.svg · icons/
                     pipeline.html · pipeline.css · pipeline.js (the live pipeline page)
scripts/make_icons.py  renders the app icon (PNG + .ico)
tests/                 unit tests (stdlib unittest, offline): .venv\Scripts\python -m unittest discover -s tests
data/                  your memory (git-ignored)
```

**Adding a tool:** write a function in `jarvis/tools/`, decorate it, and the model sees it automatically.
```python
@registry.tool("say_hi", "Greets someone.", {"name": S("Who")}, ["name"], risk="safe", category="fun")
def say_hi(name: str) -> str:
    return f"Hello {name}"
```

## 9. Configuration

All in `.env` (see `.env.example`). The main settings:

| Setting | Default | Notes |
|---|---|---|
| `CLOUD_BASE_URL` / `CLOUD_API_KEY` / `CLOUD_MODEL` | Groq · `openai/gpt-oss-120b` | Any OpenAI-compatible API (Moonshot/Kimi, OpenRouter…) |
| `LOCAL_MODEL` | `qwen2.5:3b` | Any Ollama model; bigger is better if you have a GPU |
| `BRAIN_MODE` | `auto` | `auto` · `local` (private) · `cloud` |
| `STT_ENGINE` | `local` (yours: `groq`) | `groq` = faster and more accurate; `local` keeps your voice on the PC |
| `TTS_ENGINE` / `TTS_VOICE` | `edge` · `en-GB-RyanNeural` | `sapi` for fully offline |
| `WAKE_WORD` / `WAKE_THRESHOLD` | `on` · `0.6` | Lower the threshold if it misses you; raise it if it fires by itself |
| `HOTKEY_TALK` / `HOTKEY_TOGGLE` | `ctrl+alt+j` · `ctrl+alt+shift+j` | |
| `BRAIN_DIR` | `E:\Obsidian Vaults\Second Brain` | The Obsidian Second Brain vault; brain tools switch off if it doesn't exist |
| `HOME_CITY` | *(empty)* | Default city for weather and the morning briefing, e.g. `Hubli, India` |
| `NOTES_DIR` | `Documents\JARVIS Notes` | Where Notepad notes are saved as `.txt` |

## 10. Shipping it as an .exe

**For your own PC you don't need one.** The Start Menu and Desktop shortcuts and launch at login already make JARVIS behave like an installed app. The shortcuts run the project's Python (`pythonw -m jarvis`) with the JARVIS icon.

**To give or sell it to other people, you do need one.** The path:
1. **PyInstaller** bundles Python and all libraries into a `JARVIS.exe` folder. Expect about 600 MB to 1 GB because of the speech and AI libraries.
2. **Inno Setup** turns that into a `JARVIS-Setup.exe` that installs the app, shortcuts and launch at login.
3. **Code signing** (a paid certificate) stops Windows SmartScreen from warning "unknown publisher".
4. **First-run setup** inside the app: paste an API key, download the local model, mic check.

## 11. Troubleshooting

| Symptom | Fix |
|---|---|
| "Hey JARVIS" does nothing | Is the tray icon there? If not, open JARVIS. Check Workspace → System → *Listen for "Hey JARVIS"*. Lower `WAKE_THRESHOLD` to 0.5. |
| Hotkey does nothing | Another app may own Ctrl+Alt+J: change `HOTKEY_TALK`. |
| Local model shows offline | JARVIS starts Ollama itself; if it still fails, open the Ollama app once. |
| Something went wrong while hidden | Read `data/jarvis.log`. |
| Start fresh | Quit from the tray, delete `data/jarvis.db`, open JARVIS. |
