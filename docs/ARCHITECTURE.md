# JARVIS / ULTRON Architecture Guide

## System Overview

JARVIS is structured as a modular, localhost-only Python FastAPI service (`127.0.0.1:8765`) serving a React + TypeScript + Three.js holographic frontend (**ULTRON**) and a real-time WebSocket bus (`/ws`).

## Subsystem Boundaries

0. **Standalone Windows Desktop Shell & Dynamic Island (`desktop/` & `frontend/src/island/`)**
   - `desktop/main.cjs`: Standalone Electron Windows 11 host (`ULTRON.exe` + NSIS installer `ULTRON-Setup-1.0.0.exe`). Manages three native modes (`full`, `island`, `hidden`), supervises the localhost JARVIS FastAPI backend, integrates with the Windows System Tray, registers global Windows shortcuts (`Ctrl+Alt+U`, `Ctrl+Alt+I`, `Ctrl+Alt+H`, `Ctrl+Alt+Space`), handles multi-monitor DPI-aware placement (`screen.getAllDisplays()`), sends native Windows 11 toast notifications, and auto-hides the Dynamic Island when Win32 `SHQueryUserNotificationState` reports a fullscreen app/game/presentation.
   - `desktop/preload.cjs`: Context-isolated IPC bridge (`window.ultronDesktop`).
   - `frontend/src/island/DynamicIsland.tsx`: Smoked-glass floating pill with spring-like morphing transitions, compact Three.js `UltronOrb` (battery-throttled when idle, paused when hidden), click-through transparent margins (`setIgnoreMouseEvents`), zero focus stealing when compact (`focusable: false`), live backend activity indicators, inline security approval controls, active task stop button, and direct voice/text interaction.
   - `frontend/src/dashboard/DesktopSettingsPanel.tsx`: Dedicated settings panel persisted in SQLite (`/api/desktop/settings`) and synchronized across both windows in real time.

1. **ULTRON Frontend (`frontend/`)**
   - `hologram/UltronOrb.tsx`: Three.js 3D reactive orb (icosahedron wireframe core, plasma inner sphere, counter-rotating rings, 420-particle halo) that shifts color, rotation speed, and scale based on live `state` (`idle`, `listening`, `processing`, `speaking`, `executing`, `error`) and microphone `audioLevel`.
   - `components/AudioWaveform.tsx`: Real-time canvas waveform visualiser.
   - `dashboard/HardwarePanel.tsx`: Live Intel NPU / Arc GPU / CPU diagnostics, device selector, and OpenVINO inference probe.
   - `dashboard/DesktopPanel.tsx`: Natural-language Windows app launcher, live desktop screenshot capture, and active window list.
   - `dashboard/FilesEmailPanel.tsx`: Local file search, Gmail/Outlook OAuth 2.0 setup, inbox search, and Draft-and-Approval queue.
   - `dashboard/MemorySecurityPanel.tsx`: Persistent SQLite memory manager, independent Gemini API vault configuration, tool permission toggles, autonomous task monitor, and real-time audit log.

2. **Hardware & Intel NPU Engine (`backend/hardware/`)**
   - Uses `openvino.Core()` to enumerate real compute devices (`NPU`, `GPU`, `CPU`) without ever faking acceleration.
   - Queries `compiled_model.get_property("EXECUTION_DEVICES")` to report the true execution target and whether fallback occurred.
   - Battery-aware WebSocket telemetry loop reduces polling frequency when running on battery below 40% or when Battery Saver mode is enabled.

3. **Local-First AI Brain (`backend/models/`)**
   - **OllamaProvider**: Connects to `http://127.0.0.1:11434` for quantised local LLMs (e.g., `qwen2.5:7b-instruct-q4_K_M`).
   - **OpenVINOProvider**: Supports `openvino-genai` IR models under `models/openvino/` running on NPU/GPU/CPU.
   - **GeminiProvider**: Calls Google's public Gemini API via `google-genai` using **only** the user's own independently configured API key stored encrypted in `CredentialVault` — never Antigravity CLI credentials or credits.
   - **ModelRouter**: Defaults to local inference for basic commands, file ops, routine automation, and sensitive prompts; routes complex reasoning to Gemini only when `cloud_ai_enabled=True`.

4. **Windows Control & Browser (`backend/computer/`)**
   - **ScreenInspector**: Real desktop screenshots via `mss` + foreground window & UI element tree via Windows UI Automation (`uiautomation`).
   - **WindowsController**: Primary control via Windows UI Automation, fallback mouse/keyboard control via `pyautogui` (with failsafe enabled).
   - **AppLauncher**: Dynamically discovers Start Menu `.lnk` shortcuts, Microsoft Store apps (`Get-StartApps`), built-in Windows Settings URIs (`ms-settings:*`), executables on `PATH`, folders, and URLs, ranking results by SQLite launch frequency.
   - **BrowserAutomation**: Real Playwright Chromium/Edge automation (reuses installed Edge/Chrome channels where available).

5. **Security & Trust Boundaries (`backend/security/`)**
   - **CredentialVault**: Fernet symmetric encryption (`data/vault.enc`) with master key stored in Windows Credential Manager via `keyring`.
   - **PermissionManager**: Enforces 5 permission categories (`read_only`, `app_control`, `file_modify`, `communications`, `admin`), blocks dangerous PowerShell/shell patterns, restricts file writes to user directories, pauses destructive operations for explicit modal confirmation, and wraps all external data (emails, web pages, PDFs) in `<UNTRUSTED_EXTERNAL_DATA>` delimiters.
