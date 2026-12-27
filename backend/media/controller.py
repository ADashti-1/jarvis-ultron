"""Universal Windows Media Controller using Windows 11 GSMTC + optional Spotify Web API.

Features:
- Detects all active Windows media sessions via GlobalSystemMediaTransportControls (GSMTC):
  Spotify Desktop, Spotify Web Player, YouTube Music, YouTube in Chrome/Edge, VLC, etc.
- Extracts track title, artist, album, app name, playback status, timeline progress,
  shuffle/repeat state, and album artwork thumbnail (base64).
- Supports multi-session selection, play/pause, next/previous, seek, shuffle, repeat, and volume.
- Optional Spotify Web API integration (credentials stored encrypted in CredentialVault)
  for playlist search, playback, and adding tracks to favourites, with graceful fallback.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
import urllib.parse
from typing import Any, Optional

import httpx

from backend.security.vault import vault

VAULT_SPOTIFY_CONFIG = "spotify_api_config"


def _friendly_app_name(aumid: str) -> str:
    low = (aumid or "").lower()
    if "spotify" in low:
        return "Spotify"
    if "chrome" in low:
        return "Chrome"
    if "msedge" in low or "edge" in low:
        return "Edge"
    if "firefox" in low:
        return "Firefox"
    if "vlc" in low:
        return "VLC"
    if "zune" in low or "mediaplayer" in low:
        return "Media Player"
    if "applemusic" in low or "itunes" in low:
        return "Apple Music"
    if "tidal" in low:
        return "TIDAL"
    clean = (aumid or "Media").split("!")[0].split("\\")[-1].replace(".exe", "")
    return clean[:24] or "Media"


GSMTC_QUERY_PS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType=WindowsRuntime]
$null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties, Windows.Media.Control, ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.IRandomAccessStreamWithContentType, Windows.Storage.Streams, ContentType=WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($WinRtTask, $ResultType) {
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

$mgr = Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
$current = $mgr.GetCurrentSession()
$currentId = if ($current) { $current.SourceAppUserModelId } else { "" }
$sessions = $mgr.GetSessions()
$out = @()

foreach ($s in $sessions) {
    $aumid = $s.SourceAppUserModelId
    $pb = $s.GetPlaybackInfo()
    $tl = $s.GetTimelineProperties()
    $title = ""
    $artist = ""
    $album = ""
    $thumbB64 = $null
    try {
        $props = Await ($s.TryGetMediaPropertiesAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties])
        if ($props) {
            $title = [string]$props.Title
            $artist = [string]$props.Artist
            $album = [string]$props.AlbumTitle
            if ($props.Thumbnail -and $env:ULTRON_INCLUDE_THUMB -eq '1') {
                try {
                    $stream = Await ($props.Thumbnail.OpenReadAsync()) ([Windows.Storage.Streams.IRandomAccessStreamWithContentType])
                    $netStream = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($stream)
                    $ms = New-Object System.IO.MemoryStream
                    $netStream.CopyTo($ms)
                    $bytes = $ms.ToArray()
                    if ($bytes.Length -gt 0 -and $bytes.Length -lt 500000) {
                        $thumbB64 = [System.Convert]::ToBase64String($bytes)
                    }
                    $ms.Dispose()
                    $netStream.Dispose()
                } catch {}
            }
        }
    } catch {}

    $status = if ($pb) { [string]$pb.PlaybackStatus } else { "Closed" }
    $controls = if ($pb) { $pb.Controls } else { $null }
    $shuffle = if ($pb -and $null -ne $pb.IsShuffleActive) { [bool]$pb.IsShuffleActive } else { $false }
    $repeat = if ($pb -and $null -ne $pb.AutoRepeatMode) { [string]$pb.AutoRepeatMode } else { "None" }

    $posSec = if ($tl) { [math]::Round($tl.Position.TotalSeconds, 1) } else { 0 }
    $durSec = if ($tl) { [math]::Round($tl.EndTime.TotalSeconds, 1) } else { 0 }

    $out += @{
        session_id = $aumid
        is_system_current = ($aumid -eq $currentId)
        title = $title
        artist = $artist
        album = $album
        playback_status = $status
        position_sec = $posSec
        duration_sec = $durSec
        is_shuffle = $shuffle
        repeat_mode = $repeat
        can_play_pause = if ($controls) { [bool]$controls.IsPlayPauseToggleEnabled } else { $true }
        can_next = if ($controls) { [bool]$controls.IsNextEnabled } else { $true }
        can_previous = if ($controls) { [bool]$controls.IsPreviousEnabled } else { $true }
        can_seek = if ($controls) { [bool]$controls.IsPlaybackPositionEnabled } else { $false }
        thumbnail_b64 = $thumbB64
    }
}
@{ ok = $true; sessions = $out } | ConvertTo-Json -Depth 4 -Compress
"""

GSMTC_ACTION_PS = r"""
$ErrorActionPreference = 'Stop'
$Action = $env:ULTRON_MEDIA_ACTION
$TargetId = $env:ULTRON_MEDIA_SESSION
$SeekSec = $env:ULTRON_MEDIA_SEEK

Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType=WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($WinRtTask, $ResultType) {
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

$mgr = Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
$sessions = $mgr.GetSessions()
$target = $null
if ($TargetId) {
    foreach ($s in $sessions) {
        if ($s.SourceAppUserModelId -eq $TargetId -or $s.SourceAppUserModelId.ToLower().Contains($TargetId.ToLower())) {
            $target = $s
            break
        }
    }
}
if (-not $target) { $target = $mgr.GetCurrentSession() }
if (-not $target -and $sessions.Count -gt 0) { $target = $sessions[0] }
if (-not $target) {
    @{ ok = $false; error = "No active Windows media session found." } | ConvertTo-Json -Compress
    exit 0
}

$res = $false
switch ($Action) {
    'play_pause' { $res = Await ($target.TryTogglePlayPauseAsync()) ([bool]) }
    'play'       { $res = Await ($target.TryPlayAsync()) ([bool]) }
    'pause'      { $res = Await ($target.TryPauseAsync()) ([bool]) }
    'next'       { $res = Await ($target.TrySkipNextAsync()) ([bool]) }
    'previous'   { $res = Await ($target.TrySkipPreviousAsync()) ([bool]) }
    'seek' {
        $ticks = [int64]([double]$SeekSec * 10000000)
        $res = Await ($target.TryChangePlaybackPositionAsync($ticks)) ([bool])
    }
    'toggle_shuffle' {
        $pb = $target.GetPlaybackInfo()
        $cur = if ($pb -and $null -ne $pb.IsShuffleActive) { [bool]$pb.IsShuffleActive } else { $false }
        $res = Await ($target.TryChangeShuffleActiveAsync(-not $cur)) ([bool])
    }
    'cycle_repeat' {
        $pb = $target.GetPlaybackInfo()
        $cur = if ($pb -and $null -ne $pb.AutoRepeatMode) { [string]$pb.AutoRepeatMode } else { "None" }
        $nextMode = [Windows.Media.MediaPlaybackAutoRepeatMode]::None
        if ($cur -eq 'None') { $nextMode = [Windows.Media.MediaPlaybackAutoRepeatMode]::List }
        elseif ($cur -eq 'List') { $nextMode = [Windows.Media.MediaPlaybackAutoRepeatMode]::Track }
        $res = Await ($target.TryChangeAutoRepeatModeAsync($nextMode)) ([bool])
    }
}
@{ ok = $true; applied = $res; action = $Action; session_id = $target.SourceAppUserModelId } | ConvertTo-Json -Compress
"""


class MediaController:
    """Controls Windows GSMTC media sessions, system volume, and optional Spotify Web API."""

    def __init__(self) -> None:
        self._selected_session_id: Optional[str] = None
        self._last_state: dict[str, Any] = {"available": False, "sessions": [], "active": None}
        self._last_thumb_key: str = ""
        self._cached_thumb: Optional[str] = None
        self._last_poll_ts: float = 0.0

    def select_session(self, session_id: str) -> dict[str, Any]:
        self._selected_session_id = session_id
        return {"ok": True, "selected_session_id": session_id}

    def get_media_state_sync(self, force_thumb: bool = False) -> dict[str, Any]:
        """Query Windows GSMTC for all active media sessions."""
        env = os.environ.copy()
        env["ULTRON_INCLUDE_THUMB"] = "1"
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", GSMTC_QUERY_PS],
                capture_output=True,
                text=True,
                timeout=6,
                env=env,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                return {
                    "available": False,
                    "sessions": [],
                    "active": None,
                    "selected_session_id": self._selected_session_id,
                    "error": (proc.stderr or "GSMTC unavailable in current session").strip()[:220],
                }
            raw = json.loads(proc.stdout.strip())
            raw_sessions = raw.get("sessions", [])
            if isinstance(raw_sessions, dict):
                raw_sessions = [raw_sessions]

            sessions: list[dict[str, Any]] = []
            for s in raw_sessions:
                if not isinstance(s, dict):
                    continue
                sid = str(s.get("session_id", ""))
                app_name = _friendly_app_name(sid)
                title = str(s.get("title") or "").strip()
                artist = str(s.get("artist") or "").strip()
                # Detect YouTube / YouTube Music inside Chrome/Edge
                if app_name in ("Chrome", "Edge"):
                    if "youtube music" in (s.get("album") or "").lower():
                        app_name = "YouTube Music"
                    elif title:
                        app_name = f"{app_name} Media"

                dur = float(s.get("duration_sec") or 0)
                pos = float(s.get("position_sec") or 0)
                progress_pct = round(min(100.0, max(0.0, (pos / dur) * 100.0)), 1) if dur > 0 else 0.0

                sessions.append(
                    {
                        "session_id": sid,
                        "app_name": app_name,
                        "title": title or "Unknown Track",
                        "artist": artist,
                        "album": str(s.get("album") or ""),
                        "playback_status": str(s.get("playback_status") or "Stopped"),
                        "is_playing": str(s.get("playback_status") or "") == "Playing",
                        "position_sec": pos,
                        "duration_sec": dur,
                        "progress_pct": progress_pct,
                        "is_shuffle": bool(s.get("is_shuffle", False)),
                        "repeat_mode": str(s.get("repeat_mode") or "None"),
                        "can_play_pause": bool(s.get("can_play_pause", True)),
                        "can_next": bool(s.get("can_next", True)),
                        "can_previous": bool(s.get("can_previous", True)),
                        "can_seek": bool(s.get("can_seek", False)),
                        "thumbnail_b64": s.get("thumbnail_b64"),
                        "is_system_current": bool(s.get("is_system_current", False)),
                    }
                )

            # Choose active session: user-selected -> currently playing -> system current -> first
            active: Optional[dict[str, Any]] = None
            if self._selected_session_id:
                active = next((s for s in sessions if s["session_id"] == self._selected_session_id), None)
            if not active:
                active = next((s for s in sessions if s["is_playing"]), None)
            if not active:
                active = next((s for s in sessions if s["is_system_current"]), None)
            if not active and sessions:
                active = sessions[0]

            state = {
                "available": True,
                "sessions": sessions,
                "active": active,
                "selected_session_id": active["session_id"] if active else None,
                "spotify_api_configured": self.is_spotify_configured(),
                "updated_at": time.time(),
            }
            self._last_state = state
            self._last_poll_ts = time.time()
            return state
        except Exception as exc:
            return {
                "available": False,
                "sessions": [],
                "active": None,
                "selected_session_id": self._selected_session_id,
                "spotify_api_configured": self.is_spotify_configured(),
                "error": str(exc)[:220],
            }

    async def get_media_state(self) -> dict[str, Any]:
        return await asyncio.to_thread(self.get_media_state_sync)

    def control_sync(
        self,
        action: str,
        session_id: Optional[str] = None,
        seek_sec: Optional[float] = None,
    ) -> dict[str, Any]:
        """Execute a GSMTC playback action or Windows volume action."""
        act = action.strip().lower()
        if act in ("volume_up", "volume_down", "volume_mute"):
            return self._send_volume_key(act)

        valid_actions = {"play_pause", "play", "pause", "next", "previous", "seek", "toggle_shuffle", "cycle_repeat"}
        if act not in valid_actions:
            return {"ok": False, "error": f"Unsupported media action: {action}"}

        env = os.environ.copy()
        env["ULTRON_MEDIA_ACTION"] = act
        env["ULTRON_MEDIA_SESSION"] = session_id or self._selected_session_id or ""
        env["ULTRON_MEDIA_SEEK"] = str(seek_sec if seek_sec is not None else 0)
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", GSMTC_ACTION_PS],
                capture_output=True,
                text=True,
                timeout=6,
                env=env,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                return {"ok": False, "error": (proc.stderr or "GSMTC control failed").strip()[:220]}
            return json.loads(proc.stdout.strip())
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    async def control(
        self,
        action: str,
        session_id: Optional[str] = None,
        seek_sec: Optional[float] = None,
    ) -> dict[str, Any]:
        return await asyncio.to_thread(self.control_sync, action, session_id, seek_sec)

    def _send_volume_key(self, action: str) -> dict[str, Any]:
        """Send Windows hardware media volume virtual key via user32.keybd_event."""
        import ctypes

        vk_map = {"volume_mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF}
        vk = vk_map[action]
        repeats = 1 if action == "volume_mute" else 3
        for _ in range(repeats):
            ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
            ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
        return {"ok": True, "action": action}

    # --- Optional Spotify Web API Integration ---

    def is_spotify_configured(self) -> bool:
        cfg = vault.get_secret(VAULT_SPOTIFY_CONFIG, {}) or {}
        return bool(cfg.get("access_token") or (cfg.get("client_id") and cfg.get("refresh_token")))

    def save_spotify_config(
        self,
        client_id: str,
        client_secret: str = "",
        access_token: str = "",
        refresh_token: str = "",
    ) -> dict[str, Any]:
        vault.set_secret(
            VAULT_SPOTIFY_CONFIG,
            {
                "client_id": client_id.strip(),
                "client_secret": client_secret.strip(),
                "access_token": access_token.strip(),
                "refresh_token": refresh_token.strip(),
            },
        )
        return {"ok": True, "spotify_api_configured": self.is_spotify_configured()}

    def _spotify_headers(self) -> Optional[dict[str, str]]:
        cfg = vault.get_secret(VAULT_SPOTIFY_CONFIG, {}) or {}
        token = cfg.get("access_token")
        if not token:
            return None
        return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    async def search_and_play(
        self, query: str, service: str = "spotify", item_type: str = "track"
    ) -> dict[str, Any]:
        """Search and play music via Spotify Web API if configured, else open Spotify/YouTube Music URI."""
        svc = service.strip().lower()
        q = query.strip()
        if not q:
            return {"ok": False, "error": "Please specify a song, artist, or playlist."}

        if svc == "spotify":
            headers = self._spotify_headers()
            if headers:
                try:
                    async with httpx.AsyncClient(timeout=10.0) as client:
                        resp = await client.get(
                            "https://api.spotify.com/v1/search",
                            headers=headers,
                            params={"q": q, "type": item_type, "limit": 3},
                        )
                        if resp.status_code == 200:
                            data = resp.json()
                            key = f"{item_type}s"
                            items = data.get(key, {}).get("items", [])
                            if items:
                                uri = items[0]["uri"]
                                name = items[0].get("name", q)
                                play_body = {"uris": [uri]} if item_type == "track" else {"context_uri": uri}
                                play_resp = await client.put(
                                    "https://api.spotify.com/v1/me/player/play",
                                    headers=headers,
                                    json=play_body,
                                )
                                if play_resp.status_code in (200, 204):
                                    return {"ok": True, "via": "spotify_api", "playing": name, "uri": uri}
                except Exception:
                    pass

            # Fallback: launch Spotify desktop search URI
            uri = f"spotify:search:{urllib.parse.quote(q)}"
            try:
                os.startfile(uri)  # type: ignore[attr-defined]
                return {
                    "ok": True,
                    "via": "spotify_uri",
                    "query": q,
                    "note": f"Opened Spotify search for '{q}'. Connect Spotify Web API in Settings for direct one-click playback.",
                }
            except Exception:
                web_url = f"https://open.spotify.com/search/{urllib.parse.quote(q)}"
                os.startfile(web_url)  # type: ignore[attr-defined]
                return {"ok": True, "via": "spotify_web", "query": q, "url": web_url}

        # YouTube Music / YouTube fallback
        url = f"https://music.youtube.com/search?q={urllib.parse.quote(q)}"
        os.startfile(url)  # type: ignore[attr-defined]
        return {"ok": True, "via": "youtube_music", "query": q, "url": url}

    async def add_current_to_favourites(self) -> dict[str, Any]:
        """Save the currently playing Spotify track to Liked Songs via Spotify Web API."""
        headers = self._spotify_headers()
        if not headers:
            return {
                "ok": False,
                "error": "Spotify Web API token is not configured. Add your Spotify OAuth token in ULTRON Settings to save favourites.",
            }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                cur = await client.get("https://api.spotify.com/v1/me/player/currently-playing", headers=headers)
                if cur.status_code != 200 or not cur.json().get("item"):
                    return {"ok": False, "error": "No currently playing Spotify track detected via Spotify API."}
                track = cur.json()["item"]
                tid = track["id"]
                save = await client.put(
                    "https://api.spotify.com/v1/me/tracks", headers=headers, params={"ids": tid}
                )
                if save.status_code in (200, 204):
                    return {"ok": True, "saved_track": track.get("name", ""), "track_id": tid}
                return {"ok": False, "error": f"Spotify API returned {save.status_code}"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}


media_controller = MediaController()
