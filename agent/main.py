#!/usr/bin/env python3
"""
Local Telegram-controlled volume agent for macOS.

This service:
- polls the Telegram Bot API for inline button presses;
- exposes a local HTTP endpoint for the Telegram Mini App;
- starts a quick Cloudflare tunnel to reach that local endpoint.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import errno
import re
import signal
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


DEFAULT_WEB_APP_BASE_URL = "https://mchuguyev.github.io/volume-remote-public/"
DEFAULT_CONFIG_PATH = Path("~/.config/volume-remote/config.json").expanduser()
DEFAULT_TUNNEL_RESTART_DELAY_SECONDS = 5
DEFAULT_HEALTH_LOG_MIN_DURATION_SECONDS = 900
DEFAULT_HEALTH_LOG_DAILY_LIMIT = 1
WEB_APP_VERSION = "4"
TUNNEL_URL_RE = re.compile(r"(https://[a-zA-Z0-9-]+\.trycloudflare\.com)")
VALID_ACTIONS = {"up", "down", "mute", "get", "playpause", "next", "prev"}
TUNNEL_PROCESS_NAME = "Volume Remote Tunnel"
TUNNEL_BUNDLE_ID = "com.mchuguyev.volume-remote.tunnel.helper"
TUNNEL_ICON_SOURCE = Path(
    "/System/Library/CoreServices/CoreTypes.bundle/Contents/Resources/GenericNetworkIcon.icns"
)
LSREGISTER = Path(
    "/System/Library/Frameworks/CoreServices.framework/Frameworks/"
    "LaunchServices.framework/Support/lsregister"
)


def format_duration(seconds: float) -> str:
    total_seconds = max(0, int(seconds))
    minutes, secs = divmod(total_seconds, 60)
    hours, mins = divmod(minutes, 60)
    if hours:
        return f"{hours}h {mins:02d}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def normalize_origin(origin: str) -> str:
    parts = urllib.parse.urlsplit(origin.strip())
    if parts.path not in {"", "/"} or parts.query or parts.fragment:
        raise ValueError(f"Origin must not include path, query, or fragment: {origin}")
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise ValueError(f"Invalid origin: {origin}")
    return f"{parts.scheme}://{parts.netloc}"


def resolve_executable(command: str) -> Path | None:
    expanded = Path(command).expanduser()
    if os.sep in command or (os.altsep and os.altsep in command):
        return expanded.resolve() if expanded.is_file() and os.access(expanded, os.X_OK) else None

    resolved = shutil.which(command)
    return Path(resolved).resolve() if resolved else None


def prepare_branded_tunnel_command(
    command: str,
    *,
    applications_dir: Path | None = None,
    logger: logging.Logger | None = None,
) -> str:
    source = resolve_executable(command)
    if not source:
        return command

    app_bundle = (applications_dir or (Path.home() / "Applications")) / f"{TUNNEL_PROCESS_NAME}.app"
    contents_dir = app_bundle / "Contents"
    macos_dir = contents_dir / "MacOS"
    resources_dir = contents_dir / "Resources"
    helper_path = macos_dir / TUNNEL_PROCESS_NAME

    try:
        macos_dir.mkdir(parents=True, exist_ok=True)
        resources_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, helper_path)
        helper_path.chmod(0o755)

        if TUNNEL_ICON_SOURCE.is_file():
            shutil.copyfile(TUNNEL_ICON_SOURCE, resources_dir / "AppIcon.icns")

        (contents_dir / "Info.plist").write_text(
            f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
  <dict>
    <key>CFBundleName</key>
    <string>{TUNNEL_PROCESS_NAME}</string>
    <key>CFBundleDisplayName</key>
    <string>{TUNNEL_PROCESS_NAME}</string>
    <key>CFBundleIdentifier</key>
    <string>{TUNNEL_BUNDLE_ID}</string>
    <key>CFBundleVersion</key>
    <string>1</string>
    <key>CFBundleShortVersionString</key>
    <string>1.0</string>
    <key>CFBundleExecutable</key>
    <string>{TUNNEL_PROCESS_NAME}</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleIconFile</key>
    <string>AppIcon</string>
    <key>LSUIElement</key>
    <true/>
    <key>NSHighResolutionCapable</key>
    <true/>
  </dict>
</plist>
""",
            encoding="utf-8",
        )

        os.utime(app_bundle, None)
        if LSREGISTER.is_file():
            subprocess.run(
                [str(LSREGISTER), "-f", str(app_bundle)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        return str(helper_path)
    except Exception as error:
        if logger:
            logger.warning("⚠️ Could not prepare branded tunnel helper: %s", error)
        return command


@dataclass
class FailureState:
    active: bool = False
    signature: str = ""
    since: float = 0.0
    suppressed: int = 0
    logged: bool = False
    last_log_day: str = ""
    logs_today: int = 0


@dataclass(frozen=True)
class HealthLogPolicy:
    min_duration_seconds: int = 0
    daily_limit: int = 0
    recovery_only_if_logged: bool = False


class HealthLogger:
    def __init__(self, logger: logging.Logger) -> None:
        self.logger = logger
        self._states: dict[str, FailureState] = {}
        self._lock = threading.Lock()

    def degraded(
        self,
        name: str,
        signature: str,
        message: str,
        policy: HealthLogPolicy | None = None,
    ) -> None:
        policy = policy or HealthLogPolicy()
        with self._lock:
            state = self._states.setdefault(name, FailureState())
            if state.active and state.signature == signature:
                state.suppressed += 1
                self._maybe_log_degraded(name, message, state, policy)
                return

            if state.active:
                self._maybe_log_degraded(name, message, state, policy)
                state.suppressed += 1
                return

            state.active = True
            state.signature = signature
            state.since = time.time()
            state.suppressed = 0
            state.logged = False
            self._maybe_log_degraded(name, message, state, policy)

    def _maybe_log_degraded(
        self,
        name: str,
        message: str,
        state: FailureState,
        policy: HealthLogPolicy,
    ) -> None:
        if state.logged:
            return
        if time.time() - state.since < policy.min_duration_seconds:
            return
        if not self._daily_log_allowed(state, policy):
            return

        suffix = ""
        if state.suppressed:
            suffix = f" (suppressed {state.suppressed} similar events)"

        self.logger.warning("⚠️ %s degraded: %s%s", name, message, suffix)
        state.logged = True

    def _daily_log_allowed(self, state: FailureState, policy: HealthLogPolicy) -> bool:
        if policy.daily_limit <= 0:
            return True

        today = time.strftime("%Y-%m-%d")
        if state.last_log_day != today:
            state.last_log_day = today
            state.logs_today = 0
        if state.logs_today >= policy.daily_limit:
            return False

        state.logs_today += 1
        return True

    def recovered(self, name: str, policy: HealthLogPolicy | None = None) -> None:
        policy = policy or HealthLogPolicy()
        with self._lock:
            state = self._states.get(name)
            if not state or not state.active:
                return
            should_log = state.logged or not policy.recovery_only_if_logged

            suffix = ""
            if state.suppressed:
                suffix = f"; suppressed {state.suppressed} similar events"

            if should_log:
                self.logger.info(
                    "✅ %s recovered after %s%s",
                    name,
                    format_duration(time.time() - state.since),
                    suffix,
                )
            state.active = False
            state.signature = ""
            state.since = 0.0
            state.suppressed = 0
            state.logged = False


@dataclass
class AppConfig:
    bot_token: str
    chat_id: str
    telegram_user_id: str
    step: int
    http_port: int
    web_app_base_url: str
    allowed_origins: list[str]
    max_webapp_auth_age_seconds: int
    cloudflared_path: str
    tunnel_restart_delay_seconds: int
    health_log_min_duration_seconds: int
    health_log_daily_limit: int
    config_path: Path

    @classmethod
    def load(cls) -> "AppConfig":
        legacy_path = Path(__file__).with_name("config.json")
        env_config_path = os.environ.get("VOLUME_REMOTE_CONFIG")
        if env_config_path:
            config_path = Path(env_config_path).expanduser()
        elif DEFAULT_CONFIG_PATH.exists():
            config_path = DEFAULT_CONFIG_PATH
        else:
            config_path = legacy_path

        if not config_path.exists():
            raise SystemExit(
                f"Missing config file: {config_path}\n"
                "Copy agent/config.example.json to ~/.config/volume-remote/config.json "
                "or set VOLUME_REMOTE_CONFIG to a custom path."
            )

        raw = json.loads(config_path.read_text(encoding="utf-8"))

        def require_str(key: str) -> str:
            value = str(raw.get(key, "")).strip()
            if not value:
                raise SystemExit(f"Config key '{key}' is required in {config_path}")
            return value

        web_app_base_url = str(raw.get("web_app_base_url", DEFAULT_WEB_APP_BASE_URL)).strip()
        parsed_url = urllib.parse.urlsplit(web_app_base_url)
        if not parsed_url.scheme or not parsed_url.netloc:
            raise SystemExit(f"Invalid web_app_base_url in {config_path}: {web_app_base_url}")

        raw_allowed_origins = raw.get("allowed_origins") or [
            f"{parsed_url.scheme}://{parsed_url.netloc}"
        ]
        if isinstance(raw_allowed_origins, str):
            raw_allowed_origins = [raw_allowed_origins]

        allowed_origins = []
        for origin in raw_allowed_origins:
            value = str(origin).strip()
            if not value:
                continue
            try:
                allowed_origins.append(normalize_origin(value))
            except ValueError as error:
                raise SystemExit(f"Invalid allowed_origins entry in {config_path}: {error}") from error

        chat_id = require_str("chat_id")
        telegram_user_id = str(raw.get("telegram_user_id", chat_id)).strip() or chat_id

        return cls(
            bot_token=require_str("bot_token"),
            chat_id=chat_id,
            telegram_user_id=telegram_user_id,
            step=int(raw.get("step", 6)),
            http_port=int(raw.get("http_port", 8880)),
            web_app_base_url=web_app_base_url,
            allowed_origins=allowed_origins,
            max_webapp_auth_age_seconds=int(raw.get("max_webapp_auth_age_seconds", 43200)),
            cloudflared_path=str(raw.get("cloudflared_path", "cloudflared")).strip() or "cloudflared",
            tunnel_restart_delay_seconds=int(
                raw.get("tunnel_restart_delay_seconds", DEFAULT_TUNNEL_RESTART_DELAY_SECONDS)
            ),
            health_log_min_duration_seconds=int(
                raw.get("health_log_min_duration_seconds", DEFAULT_HEALTH_LOG_MIN_DURATION_SECONDS)
            ),
            health_log_daily_limit=int(
                raw.get("health_log_daily_limit", DEFAULT_HEALTH_LOG_DAILY_LIMIT)
            ),
            config_path=config_path,
        )


class VolumeRemoteApp:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.api_base = f"https://api.telegram.org/bot{self.config.bot_token}"
        self.logger = logging.getLogger("volume_remote")
        self.health = HealthLogger(self.logger)
        self.telegram_poll_health_policy = HealthLogPolicy(
            min_duration_seconds=max(0, self.config.health_log_min_duration_seconds),
            daily_limit=max(0, self.config.health_log_daily_limit),
            recovery_only_if_logged=True,
        )
        self.action_lock = threading.Lock()
        self.tunnel_lock = threading.RLock()
        self.stop_event = threading.Event()
        self._compat_validation_logged = False

        self.http_server: ThreadingHTTPServer | None = None
        self.tunnel_process: subprocess.Popen[str] | None = None
        self.tunnel_url: str | None = None
        self.panel_message_id: int | None = None
        self.mute_saved_volume: int | None = None

    def run(self) -> None:
        self.logger.info("🎛️ Loaded config from %s", self.config.config_path)
        self.start_http_server()
        time.sleep(0.3)

        if not self.start_tunnel():
            self.logger.warning("⚠️ Tunnel did not start during boot; inline buttons still work.")

        offset = self.discard_stale_updates()
        self.send_panel(self.config.chat_id)
        self.logger.info("🚀 Volume Remote started")
        self.poll_updates(offset)

    def stop(self) -> None:
        if self.stop_event.is_set():
            return

        self.stop_event.set()

        if self.http_server:
            self.http_server.shutdown()
            self.http_server.server_close()
            self.http_server = None

        self.stop_tunnel()

    def telegram_request(
        self,
        method: str,
        data: dict | None = None,
        *,
        timeout: int = 35,
        ignore_http_400: bool = False,
    ) -> dict:
        payload = None
        headers = {}
        if data is not None:
            payload = json.dumps(data).encode("utf-8")
            headers["Content-Type"] = "application/json"

        request = urllib.request.Request(f"{self.api_base}/{method}", data=payload, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            body = error.read().decode("utf-8", errors="replace")
            if ignore_http_400 and error.code == 400:
                return {}
            raise RuntimeError(f"HTTP {error.code}: {body}") from error
        except Exception as error:
            raise RuntimeError(str(error)) from error

    def get_volume(self) -> int:
        result = subprocess.run(
            ["osascript", "-e", "output volume of (get volume settings)"],
            capture_output=True,
            check=True,
            text=True,
        )
        return int(result.stdout.strip())

    def set_volume(self, volume: int) -> int:
        clamped = max(0, min(100, volume))
        subprocess.run(
            ["osascript", "-e", f"set volume output volume {clamped}"],
            check=True,
        )
        return clamped

    def media_key(self, action: str) -> None:
        scripts = {
            "playpause": 'tell application "Music" to playpause',
            "next": 'tell application "Music" to next track',
            "prev": 'tell application "Music" to back track',
        }
        if action in scripts:
            subprocess.run(["osascript", "-e", scripts[action]], check=True)

    def handle_action(self, action: str) -> dict:
        with self.action_lock:
            volume = self.get_volume()

            if action == "up":
                volume = self.set_volume(volume + self.config.step)
            elif action == "down":
                volume = self.set_volume(volume - self.config.step)
            elif action == "mute":
                if volume > 0:
                    self.mute_saved_volume = volume
                    volume = self.set_volume(0)
                else:
                    volume = self.set_volume(self.mute_saved_volume or 30)
                    self.mute_saved_volume = None
            elif action in {"playpause", "next", "prev"}:
                self.media_key(action)

            return {"status": "ok", "volume": self.get_volume()}

    def panel_text(self, volume: int) -> str:
        bars = 100 // self.config.step // 2
        full_blocks = volume // (self.config.step * 2)
        half_block = (volume // self.config.step) % 2
        bar = "■" * full_blocks
        if half_block:
            bar += "▩"
        bar += "□" * (bars - full_blocks - half_block)
        return f"🎵 Apple Music Remote 🎵\n{bar} {volume}%"

    def build_web_app_url(self) -> str | None:
        if not self.tunnel_url:
            return None

        parts = urllib.parse.urlsplit(self.config.web_app_base_url)
        query_pairs = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        query_pairs = [(key, value) for key, value in query_pairs if key not in {"api", "v"}]
        query_pairs.extend([("api", self.tunnel_url), ("v", WEB_APP_VERSION)])
        new_query = urllib.parse.urlencode(query_pairs)
        return urllib.parse.urlunsplit(
            (parts.scheme, parts.netloc, parts.path, new_query, parts.fragment)
        )

    def make_inline_keyboard(self) -> dict:
        keyboard: list[list[dict]] = []
        web_app_url = self.build_web_app_url()
        if web_app_url:
            keyboard.append([{"text": "🎛️ Открыть пульт", "web_app": {"url": web_app_url}}])

        keyboard.extend(
            [
                [
                    {"text": "🔉 ↓", "callback_data": "down"},
                    {"text": "🔇 Mute", "callback_data": "mute"},
                    {"text": "🔊 ↑", "callback_data": "up"},
                ],
                [
                    {"text": "⏮", "callback_data": "prev"},
                    {"text": "⏯", "callback_data": "playpause"},
                    {"text": "⏭", "callback_data": "next"},
                ],
                [
                    {"text": "📊 ?", "callback_data": "get"},
                    {"text": "🔧 Починить", "callback_data": "fix"},
                ],
            ]
        )

        return {"inline_keyboard": keyboard}

    def send_panel(self, chat_id: str) -> None:
        try:
            result = self.telegram_request(
                "sendMessage",
                {
                    "chat_id": chat_id,
                    "text": self.panel_text(self.get_volume()),
                    "reply_markup": self.make_inline_keyboard(),
                },
            )
        except Exception as error:
            self.logger.warning("⚠️ Could not send panel: %s", error)
            return

        panel = result.get("result") or {}
        message_id = panel.get("message_id")
        if isinstance(message_id, int):
            self.panel_message_id = message_id

    def update_panel(self, volume: int) -> None:
        if not self.panel_message_id:
            return

        try:
            self.telegram_request(
                "editMessageText",
                {
                    "chat_id": self.config.chat_id,
                    "message_id": self.panel_message_id,
                    "text": self.panel_text(volume),
                    "reply_markup": self.make_inline_keyboard(),
                },
                ignore_http_400=True,
            )
        except Exception as error:
            self.logger.warning("⚠️ Could not update panel: %s", error)

    def answer_callback(self, callback_id: str, text: str) -> None:
        try:
            self.telegram_request(
                "answerCallbackQuery",
                {"callback_query_id": callback_id, "text": text},
                ignore_http_400=True,
            )
        except Exception as error:
            self.logger.warning("⚠️ Could not answer callback: %s", error)

    def delete_message(self, message_id: int) -> None:
        try:
            self.telegram_request(
                "deleteMessage",
                {"chat_id": self.config.chat_id, "message_id": message_id},
                ignore_http_400=True,
            )
        except Exception as error:
            self.logger.warning("⚠️ Could not delete old panel: %s", error)

    def discard_stale_updates(self) -> int:
        offset = 0
        while True:
            try:
                response = self.telegram_request(
                    "getUpdates",
                    {"offset": offset, "timeout": 0},
                    timeout=10,
                )
            except Exception as error:
                self.logger.warning("⚠️ Could not drain stale updates at startup: %s", error)
                return offset

            updates = response.get("result", [])
            if not updates:
                return offset

            for update in updates:
                offset = update["update_id"] + 1
            self.logger.info("🧹 Skipped %s stale update(s) during startup", len(updates))

    def poll_updates(self, offset: int) -> None:
        backoff_seconds = 2
        while not self.stop_event.is_set():
            try:
                response = self.telegram_request(
                    "getUpdates",
                    {"offset": offset, "timeout": 30},
                    timeout=35,
                )
                self.health.recovered("telegram_poll", self.telegram_poll_health_policy)
                backoff_seconds = 2
            except Exception as error:
                message = str(error)
                self.health.degraded(
                    "telegram_poll",
                    message,
                    message,
                    self.telegram_poll_health_policy,
                )
                self.stop_event.wait(backoff_seconds)
                backoff_seconds = min(30, backoff_seconds * 2)
                continue

            for update in response.get("result", []):
                offset = update["update_id"] + 1
                self.process_update(update)

    def process_update(self, update: dict) -> None:
        if update.get("message"):
            return

        callback = update.get("callback_query")
        sender_id = str((callback.get("from") or {}).get("id", "")) if callback else ""
        if not callback or sender_id != self.config.telegram_user_id:
            return

        action = callback.get("data", "")
        if action == "fix":
            reply = self.do_fix()
            self.answer_callback(callback["id"], reply)
            return

        if action not in VALID_ACTIONS:
            self.answer_callback(callback["id"], "Неизвестная команда")
            return

        try:
            result = self.handle_action(action)
        except Exception as error:
            self.logger.exception("🔴 Could not process update %s", update.get("update_id"))
            self.answer_callback(callback["id"], "Ошибка команды")
            self.logger.warning("⚠️ Action %s failed: %s", action, error)
            return

        self.answer_callback(callback["id"], f"{result['volume']}%")
        self.update_panel(result["volume"])

    def do_fix(self) -> str:
        old_panel = self.panel_message_id
        if not self.start_tunnel():
            return "❌ Не удалось запустить туннель"

        self.send_panel(self.config.chat_id)
        if old_panel:
            self.delete_message(old_panel)
        return "✅ Туннель обновлён"

    def start_http_server(self) -> None:
        VolumeRemoteHandler.app = self
        try:
            self.http_server = ThreadingHTTPServer(
                ("127.0.0.1", self.config.http_port),
                VolumeRemoteHandler,
            )
        except OSError as error:
            if error.errno == errno.EADDRINUSE:
                raise SystemExit(
                    f"Port 127.0.0.1:{self.config.http_port} is already in use. "
                    "Stop the old volume-remote process or change http_port in your config file."
                ) from error
            if error.errno in {errno.EPERM, errno.EACCES}:
                raise SystemExit(
                    f"Cannot bind to 127.0.0.1:{self.config.http_port} ({error}). "
                    "If you are running inside a restricted sandbox, launch it from your normal macOS Terminal."
                ) from error
            raise SystemExit(
                f"Could not start HTTP server on 127.0.0.1:{self.config.http_port}: {error}"
            ) from error

        threading.Thread(
            target=self.http_server.serve_forever,
            name="volume-remote-http",
            daemon=True,
        ).start()
        self.logger.info("🛰️ HTTP server listening on http://127.0.0.1:%s", self.config.http_port)

    def stop_tunnel(self) -> None:
        with self.tunnel_lock:
            process = self.tunnel_process
            self.tunnel_process = None
            self.tunnel_url = None

        if not process:
            return

        try:
            process.terminate()
            process.wait(timeout=5)
        except Exception:
            try:
                process.kill()
                process.wait(timeout=5)
            except Exception:
                pass

    def schedule_tunnel_restart(self) -> None:
        delay = max(0, self.config.tunnel_restart_delay_seconds)

        def restart() -> None:
            if self.stop_event.wait(delay):
                return

            self.logger.info("🌐 Restarting cloudflared quick tunnel")
            if not self.start_tunnel():
                return

            try:
                self.update_panel(self.get_volume())
            except Exception as error:
                self.logger.warning("⚠️ Could not refresh panel after tunnel restart: %s", error)

        threading.Thread(
            target=restart,
            name="cloudflared-restart",
            daemon=True,
        ).start()

    def start_tunnel(self) -> bool:
        self.stop_tunnel()
        self.logger.info("🌐 Starting cloudflared quick tunnel")
        tunnel_command = prepare_branded_tunnel_command(
            self.config.cloudflared_path,
            logger=self.logger,
        )

        try:
            process = subprocess.Popen(
                [
                    tunnel_command,
                    "tunnel",
                    "--url",
                    f"http://127.0.0.1:{self.config.http_port}",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
        except FileNotFoundError:
            message = f"{self.config.cloudflared_path} not found in PATH"
            self.health.degraded("tunnel", message, message)
            self.logger.error("🔴 %s", message)
            return False
        except Exception as error:
            message = f"failed to start cloudflared: {error}"
            self.health.degraded("tunnel", message, message)
            self.logger.error("🔴 %s", message)
            return False

        ready_event = threading.Event()
        with self.tunnel_lock:
            self.tunnel_process = process
            self.tunnel_url = None

        def read_cloudflared_output() -> None:
            if process.stdout:
                for raw_line in process.stdout:
                    line = raw_line.rstrip()
                    match = TUNNEL_URL_RE.search(line)
                    if not match:
                        continue

                    with self.tunnel_lock:
                        if self.tunnel_process is not process:
                            continue
                        self.tunnel_url = match.group(1)

                    self.health.recovered("tunnel")
                    self.logger.info("🌐 Tunnel ready: %s", self.tunnel_url)
                    ready_event.set()

            return_code = process.wait()
            with self.tunnel_lock:
                should_restart = self.tunnel_process is process and not self.stop_event.is_set()
                if should_restart:
                    self.tunnel_process = None
                    self.tunnel_url = None

            if should_restart:
                message = f"cloudflared exited with code {return_code}"
                self.health.degraded("tunnel", f"exit:{return_code}", message)
                self.schedule_tunnel_restart()

        threading.Thread(
            target=read_cloudflared_output,
            name="cloudflared-output",
            daemon=True,
        ).start()

        deadline = time.time() + 30
        while time.time() < deadline and not self.stop_event.is_set():
            if ready_event.wait(timeout=0.5):
                return True
            if process.poll() is not None:
                break

        message = "did not obtain a trycloudflare URL within 30s"
        self.stop_tunnel()
        self.health.degraded("tunnel", message, message)
        self.logger.warning("⚠️ %s", message)
        return False

    def is_origin_allowed(self, origin: str) -> bool:
        if not origin:
            return True
        try:
            normalized_origin = normalize_origin(origin)
        except ValueError:
            return False
        return normalized_origin in self.config.allowed_origins

    def validate_webapp_init_data(self, init_data: str) -> tuple[bool, str]:
        if not init_data:
            return False, "missing Telegram initData"

        try:
            pairs = urllib.parse.parse_qsl(init_data, keep_blank_values=True, strict_parsing=True)
            payload = dict(pairs)
            received_hash = payload.pop("hash", "")
            if not received_hash:
                return False, "missing Telegram hash"

            official_secret_key = hmac.new(
                b"WebAppData",
                self.config.bot_token.encode("utf-8"),
                hashlib.sha256,
            ).digest()
            compat_secret_key = hmac.new(
                self.config.bot_token.encode("utf-8"),
                b"WebAppData",
                hashlib.sha256,
            ).digest()

            payload_variants = [
                ("official-with-signature", payload),
                (
                    "official-without-signature",
                    {key: value for key, value in payload.items() if key != "signature"},
                ),
            ]

            matched_variant = None
            for variant_name, variant_payload in payload_variants:
                data_check_string = "\n".join(
                    f"{key}={value}" for key, value in sorted(variant_payload.items())
                )
                official_hash = hmac.new(
                    official_secret_key,
                    data_check_string.encode("utf-8"),
                    hashlib.sha256,
                ).hexdigest()
                compat_hash = hmac.new(
                    compat_secret_key,
                    data_check_string.encode("utf-8"),
                    hashlib.sha256,
                ).hexdigest()

                if hmac.compare_digest(official_hash, received_hash):
                    matched_variant = variant_name
                    break
                if hmac.compare_digest(compat_hash, received_hash):
                    matched_variant = f"{variant_name}-compat"
                    break

            if not matched_variant:
                return False, "invalid Telegram signature"

            if matched_variant != "official-with-signature" and not self._compat_validation_logged:
                self.logger.warning(
                    "⚠️ Accepted Telegram initData via fallback hash path (%s)",
                    matched_variant,
                )
                self._compat_validation_logged = True

            auth_date = int(payload.get("auth_date", "0"))
            if not auth_date:
                return False, "missing auth_date"
            if time.time() - auth_date > self.config.max_webapp_auth_age_seconds:
                return False, "expired Telegram session"

            user = json.loads(payload.get("user", "{}"))
            user_id = str(user.get("id", "")).strip()
            if user_id != self.config.telegram_user_id:
                return False, "unexpected Telegram user"

            return True, "ok"
        except Exception:
            return False, "invalid Telegram auth payload"


class VolumeRemoteHandler(BaseHTTPRequestHandler):
    app: VolumeRemoteApp

    def do_GET(self) -> None:  # noqa: N802
        if self.path != "/health":
            self._json(404, {"error": "not found"})
            return

        self._json(200, {"status": "ok"})

    def do_OPTIONS(self) -> None:  # noqa: N802
        if self.path != "/cmd":
            self._json(404, {"error": "not found"})
            return
        if not self._origin_allowed():
            self._json(403, {"error": "origin not allowed"})
            return

        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/cmd":
            self._json(404, {"error": "not found"})
            return
        if not self._origin_allowed():
            self.app.logger.warning(
                "⚠️ Rejected /cmd request: disallowed origin %s",
                self.headers.get("Origin", "").strip() or "<empty>",
            )
            self._json(403, {"error": "origin not allowed"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._json(400, {"error": "invalid content length"})
            return

        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self._json(400, {"error": "invalid json"})
            return

        action = str(body.get("action", "")).strip()
        if action not in VALID_ACTIONS:
            self._json(400, {"error": "unknown action"})
            return

        allowed, reason = self.app.validate_webapp_init_data(str(body.get("initData", "")))
        if not allowed:
            self.app.logger.warning("⚠️ Rejected /cmd request: %s", reason)
            self._json(401, {"error": reason})
            return

        try:
            result = self.app.handle_action(action)
        except Exception as error:
            self.app.logger.exception("🔴 Web command %s failed", action)
            self._json(500, {"error": f"command failed: {error}"})
            return

        self._json(200, result)

    def _origin_allowed(self) -> bool:
        return self.app.is_origin_allowed(self.headers.get("Origin", "").strip())

    def _cors(self) -> None:
        origin = self.headers.get("Origin", "").strip()
        if origin and self._origin_allowed():
            self.send_header("Access-Control-Allow-Origin", normalize_origin(origin))
            self.send_header("Vary", "Origin")
        elif not origin:
            self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _json(self, code: int, data: dict) -> None:
        payload = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format_str: str, *args: object) -> None:
        return


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter(fmt="%(asctime)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.setLevel(logging.INFO)
    root_logger.addHandler(handler)


def main() -> None:
    configure_logging()
    app = VolumeRemoteApp(AppConfig.load())

    def handle_signal(signum: int, _frame: object) -> None:
        app.logger.info("👋 Received signal %s, shutting down", signum)
        app.stop()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    try:
        app.run()
    finally:
        app.stop()


if __name__ == "__main__":
    main()
