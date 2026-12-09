#!/usr/bin/env python3
"""Menu-bar status app for the launchd-managed Volume Remote agent."""

from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

import rumps

from main import AppConfig, DEFAULT_CONFIG_PATH


AGENT_LABEL = "com.mchuguyev.volume-remote"
MENUBAR_LABEL = "com.mchuguyev.volume-remote.menubar"
LOG_DIR = Path.home() / "Library" / "Logs" / "VolumeRemote"
LOG_PATH = LOG_DIR / "agent.log"
LAUNCH_AGENTS_DIR = Path.home() / "Library" / "LaunchAgents"
AGENT_PLIST = LAUNCH_AGENTS_DIR / f"{AGENT_LABEL}.plist"
MENUBAR_PLIST = LAUNCH_AGENTS_DIR / f"{MENUBAR_LABEL}.plist"
TUNNEL_URL_RE = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")


class VolumeRemoteMenuBar(rumps.App):
    def __init__(self) -> None:
        self.status_item = rumps.MenuItem("Status: checking...")
        self.tunnel_item = rumps.MenuItem("Tunnel: checking...")
        super().__init__(
            "Volume Remote",
            title="🔊",
            icon=None,
            menu=[
                rumps.MenuItem("Volume Remote", callback=None),
                self.status_item,
                self.tunnel_item,
                None,
                rumps.MenuItem("Restart Agent", callback=self.restart_agent),
                rumps.MenuItem("Open Logs Folder", callback=self.open_logs_folder),
                rumps.MenuItem("Open Config", callback=self.open_config),
                None,
                rumps.MenuItem("Quit Volume Remote", callback=self.quit_app),
            ],
            quit_button=None,
        )
        self.ensure_related_services()
        self.timer = rumps.Timer(self.refresh, 5)
        self.timer.start()
        self.refresh(None)

    def refresh(self, _sender) -> None:
        try:
            config = AppConfig.load()
        except SystemExit as error:
            self.title = "⚠️"
            self.status_item.title = f"Status: config error ({error})"
            self.tunnel_item.title = "Tunnel: unavailable"
            self.set_tooltip("Volume Remote\nConfig error")
            return
        except Exception as error:
            self.title = "⚠️"
            self.status_item.title = f"Status: error ({error})"
            self.tunnel_item.title = "Tunnel: unavailable"
            self.set_tooltip("Volume Remote\nError")
            return

        healthy = self.is_healthy(config.http_port)
        if not healthy:
            self.ensure_launchd_label(AGENT_LABEL, AGENT_PLIST)
            healthy = self.is_healthy(config.http_port)
        tunnel_url = self.latest_tunnel_url()
        self.title = "🔊" if healthy else "🔇"
        self.status_item.title = (
            f"Status: running on 127.0.0.1:{config.http_port}"
            if healthy
            else f"Status: not responding on 127.0.0.1:{config.http_port}"
        )
        self.tunnel_item.title = f"Tunnel: {tunnel_url or 'not found in logs'}"
        self.set_tooltip(
            "Volume Remote\n"
            + ("Agent is running" if healthy else "Agent is not responding")
            + (f"\n{tunnel_url}" if tunnel_url else "")
        )

    def is_healthy(self, port: int) -> bool:
        request = urllib.request.Request(f"http://127.0.0.1:{port}/health")
        try:
            with urllib.request.urlopen(request, timeout=2) as response:
                payload = json.loads(response.read().decode("utf-8"))
            return payload.get("status") == "ok"
        except (OSError, urllib.error.URLError, json.JSONDecodeError):
            return False

    def latest_tunnel_url(self) -> str:
        try:
            matches = TUNNEL_URL_RE.findall(LOG_PATH.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            return ""
        return matches[-1] if matches else ""

    def restart_agent(self, _sender) -> None:
        self.ensure_launchd_label(AGENT_LABEL, AGENT_PLIST)
        subprocess.run(
            ["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{AGENT_LABEL}"],
            check=False,
        )
        self.refresh(None)

    def ensure_related_services(self) -> None:
        self.ensure_launchd_label(AGENT_LABEL, AGENT_PLIST)
        self.ensure_launchd_label(MENUBAR_LABEL, MENUBAR_PLIST)

    def ensure_launchd_label(self, label: str, plist_path: Path) -> None:
        service_name = f"gui/{os.getuid()}/{label}"
        loaded = subprocess.run(
            ["launchctl", "print", service_name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode == 0
        if loaded or not plist_path.is_file():
            return

        subprocess.run(
            ["launchctl", "bootstrap", f"gui/{os.getuid()}", str(plist_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        subprocess.run(
            ["launchctl", "kickstart", "-k", service_name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )

    def open_logs_folder(self, _sender) -> None:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        subprocess.run(["open", str(LOG_DIR)], check=False)

    def open_config(self, _sender) -> None:
        try:
            config_path = AppConfig.load().config_path
        except Exception:
            config_path = DEFAULT_CONFIG_PATH
        config_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["open", "-R", str(config_path)], check=False)

    def quit_app(self, _sender) -> None:
        self.stop_launchd_label(AGENT_LABEL)
        self.stop_launchd_label(MENUBAR_LABEL)
        rumps.quit_application()

    def stop_launchd_label(self, label: str) -> None:
        subprocess.run(
            ["launchctl", "bootout", f"gui/{os.getuid()}/{label}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )

    def set_tooltip(self, text: str) -> None:
        try:
            self._status_item.button().setToolTip_(text)
        except Exception:
            pass


if __name__ == "__main__":
    VolumeRemoteMenuBar().run()
