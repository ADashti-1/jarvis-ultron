# JARVIS / ULTRON — Autonomous Windows AI Assistant

A modular, local-first personal AI operating assistant (**JARVIS**) with a futuristic Three.js 3D holographic interface (**ULTRON**), engineered and verified for the **Samsung Galaxy Book5 Pro 16"** (Intel Core Ultra 7 258V, 32GB RAM, Intel Arc 140V GPU, Intel AI Boost NPU, Windows 11).

## Quick Launch (Standalone Windows 11 Desktop App)

ULTRON runs as a **standalone native Windows desktop application** (`ULTRON.exe`) with an always-on-top **Dynamic Island** overlay, System Tray integration, and global keyboard shortcuts — no browser tab required.

- **Windows Start Menu:** Search for **`ULTRON`** in the Windows Start Menu.
- **Or double-click:** **`start_jarvis.bat`** / run from PowerShell:

```powershell
cd C:\Users\aryan\jarvis
.\scripts\start_jarvis.ps1
```

### Global Windows Keyboard Shortcuts
- **`Ctrl + Alt + U`** — Toggle **Full ULTRON** holographic window
- **`Ctrl + Alt + I`** — Toggle **Dynamic Island** floating overlay
- **`Ctrl + Alt + H`** — Switch to **Hidden Background Mode** (JARVIS keeps running in tray)
- **`Ctrl + Alt + Space`** — Global Voice **Push-to-Talk** from any Windows app

### Building the Windows Installer (`ULTRON-Setup-1.0.0.exe`)
```powershell
.\scripts\build_desktop.ps1
```

---

## Core Architecture

```
jarvis/
├── backend/
│   ├── main.py                  # FastAPI server, WebSocket hub, telemetry loop, static UI
│   ├── config.py                # Pydantic settings & workspace paths
│   ├── api/
│   │   ├── routes.py            # REST API for all subsystems
│   │   └── ws.py                # Real-time WebSocket state/telemetry/waveform hub
│   ├── hardware/
│   │   ├── openvino_engine.py   # Real Intel OpenVINO NPU/GPU/CPU device manager & benchmark
│   │   └── diagnostics.py       # CPU, RAM, GPU, Intel NPU, battery & network telemetry
│   ├── models/
│   │   ├── base.py              # Provider-independent LLM interface
│   │   ├── ollama_provider.py   # Local Ollama quantised model client
│   │   ├── openvino_provider.py # Local OpenVINO GenAI / IR inference provider
│   │   ├── gemini_provider.py   # Independent Gemini API (uses user's own encrypted key)
│   │   └── router.py            # Local-first task-aware model router
│   ├── computer/
│   │   ├── screen.py            # Real desktop screenshot capture & Windows UI Automation tree
│   │   ├── control.py           # Real UI Automation + PyAutoGUI mouse/keyboard/window control
│   │   ├── launcher.py          # Dynamic Start Menu, Store apps, Settings URIs, folders & URLs
│   │   └── browser.py           # Real Playwright Chromium/Edge browser automation
│   ├── files/
│   │   └── manager.py           # File search, downloads, move/copy/delete, ZIP, organise, PDF, duplicates
│   ├── email_client/
│   │   ├── gmail.py             # Official Gmail API OAuth 2.0 client
│   │   ├── outlook.py           # Official Microsoft Graph API OAuth 2.0 (MSAL) client
│   │   └── service.py           # Multi-account orchestrator with draft-and-approval safety
│   ├── voice/
│   │   └── engine.py            # Local Faster-Whisper STT, RMS VAD, "Hey Jarvis" wake-word, SAPI5 TTS
│   ├── memory/
│   │   └── store.py             # SQLite persistent memory + local cosine semantic search + audit log
│   ├── security/
│   │   ├── vault.py             # Fernet encrypted credential vault backed by Windows Credential Manager
│   │   └── permissions.py       # Permission categories, confirmation queue, command/path validation
│   ├── tools/
│   │   ├── registry.py          # Typed tool registry with permission & audit enforcement
│   │   └── builtin_tools.py     # Registers all 33 built-in Windows/AI/file/email/browser tools
│   └── agent/
│       └── planner.py           # Deterministic fast-path + multi-step autonomous task planner
├── frontend/                    # ULTRON React + TypeScript + Three.js 3D Holographic UI & Dynamic Island
├── desktop/                     # Standalone Electron Windows desktop shell, Tray, Global Shortcuts & NSIS build
│   ├── main.cjs                 # Window manager (Full ULTRON + Dynamic Island + Hidden), Backend supervisor
│   ├── preload.cjs              # Secure IPC bridge (window.ultronDesktop)
│   └── assets/                  # Native ULTRON .ico and tray icons
├── config/default.env           # Configuration template
├── scripts/
│   ├── setup.ps1                # Automated Windows setup
│   ├── start_jarvis.ps1         # Launches standalone ULTRON desktop app
│   ├── build_desktop.ps1        # Builds standalone ULTRON.exe + Windows NSIS installer
│   └── install_start_menu.ps1   # Registers ULTRON in Windows Start Menu
├── start_jarvis.bat             # Double-click Windows launcher
└── tests/test_jarvis_core.py    # Automated pytest suite
```

---

## Hardware Acceleration (Intel Core Ultra 7 258V / AI Boost NPU)

- **Verified OpenVINO devices on this machine:**
  - `CPU`: Intel(R) Core(TM) Ultra 7 258V
  - `GPU`: Intel(R) Arc(TM) 140V GPU (16GB) (iGPU)
  - `NPU`: Intel(R) AI Boost
- Open **ULTRON → NPU / HW** to inspect detected devices, choose your preferred inference target (`AUTO`, `NPU`, `GPU`, `CPU`), and run a **real OpenVINO inference probe** that reports the actual execution device returned by OpenVINO's runtime (never faked).

## Local AI & Independent Gemini Setup

1. **Local AI (Default — works offline):**
   - Install [Ollama for Windows](https://ollama.com/download) and pull a quantised model suited to 32GB RAM:
     ```powershell
     ollama pull qwen2.5:7b-instruct-q4_K_M
     ```
   - Or place OpenVINO IR models in `jarvis\models\openvino\<model_name>\`.
2. **Independent Gemini API (Optional Cloud Reasoning):**
   - Completely independent of Antigravity CLI (never uses Antigravity credentials or credits).
   - Open **ULTRON → Brain/Sec**, paste your own Gemini API key (stored encrypted in `data/vault.enc`), and toggle **Enable Cloud AI**. Disable anytime for strict local-only operation.

## Gmail & Outlook OAuth 2.0 Setup

- **Gmail:** Create a Desktop OAuth 2.0 Client in Google Cloud Console, configure it via `/api/email/gmail/config`, then click **Connect Gmail OAuth** in **ULTRON → Files/Mail**.
- **Outlook:** Register an app in Microsoft Entra ID (Azure) with `Mail.ReadWrite`, `Mail.Send`, `User.Read` delegated permissions, enter your Client ID in **ULTRON → Files/Mail**, and click **Connect Outlook OAuth**.
- **Safety:** All outgoing emails default to **Draft-and-Approval mode** — JARVIS will never send emails automatically without your explicit approval.

## Voice Controls

- **Push-to-Talk:** Press **`Ctrl + Space`** anywhere in ULTRON or click **PTT**.
- **Wake Word:** Toggle **Wake ON** in the top HUD bar to listen locally for **"Hey Jarvis"** using Faster-Whisper (INT8 CPU, no cloud required).
- **Interrupt:** Click the red mute button or trigger Push-to-Talk to immediately stop JARVIS mid-sentence.

## Running Tests

```powershell
C:\Users\aryan\jarvis\.venv\Scripts\pytest.exe C:\Users\aryan\jarvis\tests -v
```
