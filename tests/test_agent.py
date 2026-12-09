import hashlib
import hmac
import json
import os
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch

from agent import main


def write_config(path: Path, **overrides: object) -> None:
    config = {
        "bot_token": "123456:test-token",
        "chat_id": "111",
        "step": 6,
        "http_port": 8880,
        "web_app_base_url": "https://example.github.io/volume-remote/?keep=1",
        "allowed_origins": ["https://example.github.io"],
        "max_webapp_auth_age_seconds": 43200,
        "cloudflared_path": "cloudflared",
    }
    config.update(overrides)
    path.write_text(json.dumps(config), encoding="utf-8")


def make_app_config(**overrides: object) -> main.AppConfig:
    config = {
        "bot_token": "123456:test-token",
        "chat_id": "111",
        "telegram_user_id": "222",
        "step": 6,
        "http_port": 8880,
        "web_app_base_url": "https://example.github.io/volume-remote/?keep=1",
        "allowed_origins": ["https://example.github.io"],
        "max_webapp_auth_age_seconds": 43200,
        "cloudflared_path": "cloudflared",
        "tunnel_restart_delay_seconds": 5,
        "health_log_min_duration_seconds": 900,
        "health_log_daily_limit": 1,
        "config_path": Path("/tmp/config.json"),
    }
    config.update(overrides)
    return main.AppConfig(**config)


def signed_init_data(
    token: str,
    fields: dict[str, str],
    *,
    include_signature: bool = True,
    sign_without_signature: bool = False,
    compat_secret: bool = False,
) -> str:
    payload = dict(fields)
    if include_signature:
        payload["signature"] = "telegram-ed25519-signature"

    signing_payload = dict(payload)
    if sign_without_signature:
        signing_payload.pop("signature", None)

    if compat_secret:
        secret_key = hmac.new(token.encode("utf-8"), b"WebAppData", hashlib.sha256).digest()
    else:
        secret_key = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()

    data_check_string = "\n".join(
        f"{key}={value}" for key, value in sorted(signing_payload.items())
    )
    payload["hash"] = hmac.new(
        secret_key,
        data_check_string.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return urllib.parse.urlencode(payload)


class RecordingLogger:
    def __init__(self) -> None:
        self.warnings: list[tuple[str, tuple[object, ...]]] = []
        self.infos: list[tuple[str, tuple[object, ...]]] = []

    def warning(self, message: str, *args: object) -> None:
        self.warnings.append((message, args))

    def info(self, message: str, *args: object) -> None:
        self.infos.append((message, args))


class PackagingTests(unittest.TestCase):
    def test_launchd_runner_uses_branded_app_bundle(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        run_agent = (repo_root / "scripts" / "run-agent.sh").read_text(encoding="utf-8")

        self.assertIn('PROCESS_NAME="Volume Remote Agent"', run_agent)
        self.assertIn('APP_BUNDLE="$HOME/Applications/$PROCESS_NAME.app"', run_agent)
        self.assertIn('APP_HELPER="$APP_HELPERS_DIR/$PROCESS_NAME"', run_agent)
        self.assertIn('APP_PID_FILE="$APP_CONTENTS_DIR/helper.pid"', run_agent)
        self.assertIn('cp -f "$python_real_bin" "$APP_HELPER"', run_agent)
        self.assertIn("CFBundleDisplayName", run_agent)
        self.assertIn("CFBundleIconFile", run_agent)
        self.assertIn("GenericSpeaker.icns", run_agent)
        self.assertIn("lsregister", run_agent)
        self.assertIn('touch "$APP_BUNDLE"', run_agent)
        self.assertIn("pyvenv.cfg", run_agent)
        self.assertIn('ln -sfn "$python_prefix/lib" "$APP_CONTENTS_DIR/lib"', run_agent)
        self.assertIn("exec -a %q %q %q", run_agent)
        self.assertIn("stop_app_bundle_process", run_agent)
        self.assertIn("wait_for_app_bundle_process", run_agent)
        self.assertIn('echo "$$" > %q', run_agent)
        self.assertIn('kill -0 "$pid"', run_agent)
        self.assertIn('/usr/bin/open -n -g -j "$APP_BUNDLE"', run_agent)

    def test_install_script_installs_menu_bar_status_app(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        install_script = (repo_root / "scripts" / "install-launchd.sh").read_text(
            encoding="utf-8"
        )
        uninstall_script = (repo_root / "scripts" / "uninstall-launchd.sh").read_text(
            encoding="utf-8"
        )
        menubar_source = (repo_root / "agent" / "menubar_status.py").read_text(
            encoding="utf-8"
        )

        self.assertIn('MENUBAR_PROCESS_NAME="Volume Remote"', install_script)
        self.assertIn("com.mchuguyev.volume-remote.menubar", install_script)
        self.assertIn("agent/menubar_status.py", install_script)
        self.assertIn("CFBundleDisplayName", install_script)
        self.assertIn("CFBundleIconFile", install_script)
        self.assertIn("GenericSpeaker.icns", install_script)
        self.assertIn("/usr/bin/open", install_script)
        self.assertIn("<string>-g</string>", install_script)
        self.assertIn("<string>-j</string>", install_script)
        self.assertIn("lsregister", install_script)
        self.assertIn("rm -rf \"$MENUBAR_APP\"", uninstall_script)

        self.assertIn("/health", menubar_source)
        self.assertIn("launchctl", menubar_source)
        self.assertIn("Quit Volume Remote", menubar_source)
        self.assertIn("bootout", menubar_source)
        self.assertIn("AGENT_LABEL", menubar_source)
        self.assertIn("MENUBAR_LABEL", menubar_source)
        self.assertIn("ensure_related_services", menubar_source)
        self.assertIn("ensure_launchd_label", menubar_source)
        self.assertIn("launchctl\", \"bootstrap", menubar_source)
        self.assertIn("launchctl\", \"kickstart", menubar_source)
        self.assertIn("if not healthy:", menubar_source)
        self.assertIn("self.ensure_launchd_label(AGENT_LABEL, AGENT_PLIST)", menubar_source)
        self.assertNotIn("VolumeRemoteApp(", menubar_source)

    def test_tunnel_helper_uses_branded_executable_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "cloudflared"
            source.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            source.chmod(0o755)

            with patch.object(main, "LSREGISTER", root / "missing-lsregister"):
                command = main.prepare_branded_tunnel_command(
                    str(source),
                    applications_dir=root / "Applications",
                )

            helper = Path(command)
            info_plist = helper.parents[1] / "Info.plist"

            self.assertEqual(helper.name, "Volume Remote Tunnel")
            self.assertTrue(helper.is_file())
            self.assertIn("Volume Remote Tunnel", info_plist.read_text(encoding="utf-8"))
            self.assertIn("com.mchuguyev.volume-remote.tunnel.helper", info_plist.read_text(encoding="utf-8"))

    def test_tunnel_helper_falls_back_when_command_is_unresolved(self) -> None:
        self.assertEqual(
            main.prepare_branded_tunnel_command("definitely-not-cloudflared"),
            "definitely-not-cloudflared",
        )


class HealthLoggerTests(unittest.TestCase):
    def test_short_quiet_outage_does_not_log_degraded_or_recovered(self) -> None:
        logger = RecordingLogger()
        health = main.HealthLogger(logger)
        policy = main.HealthLogPolicy(min_duration_seconds=900, recovery_only_if_logged=True)

        with patch.object(main.time, "time", return_value=1000):
            health.degraded("telegram_poll", "timeout", "The read operation timed out", policy)
        with patch.object(main.time, "time", return_value=1030):
            health.recovered("telegram_poll", policy)

        self.assertEqual(logger.warnings, [])
        self.assertEqual(logger.infos, [])

    def test_long_outage_logs_once_and_logs_recovery(self) -> None:
        logger = RecordingLogger()
        health = main.HealthLogger(logger)
        policy = main.HealthLogPolicy(
            min_duration_seconds=900,
            daily_limit=2,
            recovery_only_if_logged=True,
        )

        with patch.object(main.time, "time", return_value=1000):
            health.degraded("telegram_poll", "timeout", "The read operation timed out", policy)
        with patch.object(main.time, "time", return_value=1901):
            health.degraded("telegram_poll", "timeout", "The read operation timed out", policy)
        with patch.object(main.time, "time", return_value=1910):
            health.recovered("telegram_poll", policy)

        self.assertEqual(len(logger.warnings), 1)
        self.assertEqual(logger.warnings[0][1][0], "telegram_poll")
        self.assertEqual(len(logger.infos), 1)
        self.assertEqual(logger.infos[0][1][0], "telegram_poll")

    def test_daily_limit_suppresses_later_outages(self) -> None:
        logger = RecordingLogger()
        health = main.HealthLogger(logger)
        policy = main.HealthLogPolicy(min_duration_seconds=0, daily_limit=1)

        with patch.object(main.time, "strftime", return_value="2026-04-29"):
            with patch.object(main.time, "time", return_value=1000):
                health.degraded("telegram_poll", "timeout-1", "first", policy)
                health.recovered("telegram_poll", policy)
            with patch.object(main.time, "time", return_value=2000):
                health.degraded("telegram_poll", "timeout-2", "second", policy)
                health.recovered("telegram_poll", policy)

        self.assertEqual(len(logger.warnings), 1)


class AppConfigTests(unittest.TestCase):
    def test_load_prefers_env_config_and_normalizes_allowed_origins(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_config = Path(tmp) / "env.json"
            default_config = Path(tmp) / "default.json"
            write_config(env_config, chat_id="111", telegram_user_id="222")
            write_config(default_config, chat_id="333", allowed_origins=["https://default.example/"])

            old_default = main.DEFAULT_CONFIG_PATH
            main.DEFAULT_CONFIG_PATH = default_config
            try:
                with patch.dict(os.environ, {"VOLUME_REMOTE_CONFIG": str(env_config)}, clear=False):
                    config = main.AppConfig.load()
            finally:
                main.DEFAULT_CONFIG_PATH = old_default

        self.assertEqual(config.config_path, env_config)
        self.assertEqual(config.chat_id, "111")
        self.assertEqual(config.telegram_user_id, "222")
        self.assertEqual(config.allowed_origins, ["https://example.github.io"])

    def test_load_falls_back_to_chat_id_for_telegram_user_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            default_config = Path(tmp) / "config.json"
            write_config(default_config, chat_id="111")

            old_default = main.DEFAULT_CONFIG_PATH
            main.DEFAULT_CONFIG_PATH = default_config
            try:
                with patch.dict(os.environ, {}, clear=True):
                    config = main.AppConfig.load()
            finally:
                main.DEFAULT_CONFIG_PATH = old_default

        self.assertEqual(config.telegram_user_id, "111")


class WebAppAuthTests(unittest.TestCase):
    def test_validate_webapp_init_data_accepts_official_signature(self) -> None:
        config = make_app_config()
        app = main.VolumeRemoteApp(config)
        init_data = signed_init_data(
            config.bot_token,
            {
                "auth_date": str(int(time.time())),
                "query_id": "query-1",
                "user": json.dumps({"id": 222}, separators=(",", ":")),
            },
        )

        self.assertEqual(app.validate_webapp_init_data(init_data), (True, "ok"))

    def test_validate_webapp_init_data_accepts_fallback_without_signature(self) -> None:
        config = make_app_config()
        app = main.VolumeRemoteApp(config)
        init_data = signed_init_data(
            config.bot_token,
            {
                "auth_date": str(int(time.time())),
                "query_id": "query-1",
                "user": json.dumps({"id": 222}, separators=(",", ":")),
            },
            sign_without_signature=True,
        )

        self.assertEqual(app.validate_webapp_init_data(init_data), (True, "ok"))

    def test_validate_webapp_init_data_accepts_compat_secret(self) -> None:
        config = make_app_config()
        app = main.VolumeRemoteApp(config)
        init_data = signed_init_data(
            config.bot_token,
            {
                "auth_date": str(int(time.time())),
                "query_id": "query-1",
                "user": json.dumps({"id": 222}, separators=(",", ":")),
            },
            compat_secret=True,
        )

        self.assertEqual(app.validate_webapp_init_data(init_data), (True, "ok"))

    def test_validate_webapp_init_data_rejects_unexpected_user(self) -> None:
        config = make_app_config(telegram_user_id="222")
        app = main.VolumeRemoteApp(config)
        init_data = signed_init_data(
            config.bot_token,
            {
                "auth_date": str(int(time.time())),
                "query_id": "query-1",
                "user": json.dumps({"id": 333}, separators=(",", ":")),
            },
        )

        self.assertEqual(
            app.validate_webapp_init_data(init_data),
            (False, "unexpected Telegram user"),
        )


class WebAppUrlAndOriginTests(unittest.TestCase):
    def test_build_web_app_url_replaces_api_and_version_but_keeps_other_query(self) -> None:
        config = make_app_config(web_app_base_url="https://example.github.io/app/?keep=1&api=old&v=1")
        app = main.VolumeRemoteApp(config)
        app.tunnel_url = "https://fresh.trycloudflare.com"

        result = app.build_web_app_url()

        self.assertEqual(
            result,
            "https://example.github.io/app/?keep=1&api=https%3A%2F%2Ffresh.trycloudflare.com&v=4",
        )

    def test_origin_allowlist(self) -> None:
        config = make_app_config(allowed_origins=["https://example.github.io"])
        app = main.VolumeRemoteApp(config)

        self.assertTrue(app.is_origin_allowed(""))
        self.assertTrue(app.is_origin_allowed("https://example.github.io"))
        self.assertFalse(app.is_origin_allowed("https://evil.example"))
        self.assertFalse(app.is_origin_allowed("https://example.github.io/path"))


if __name__ == "__main__":
    unittest.main()
