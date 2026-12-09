# Operations

## Configuration and authentication

The agent reads configuration in this order:

1. The file named by `VOLUME_REMOTE_CONFIG`, if set.
2. `~/.config/volume-remote/config.json`.
3. Legacy fallback `agent/config.json`, which must remain ignored by Git.

Use `scripts/migrate-config.sh` to move a legacy repo-local config to the standard
home-directory location. Never put real credentials in `config.example.json`.
The example deliberately leaves bot and user identifiers empty.

Requests to `/cmd` must pass Telegram signature, user ID and auth-age validation.
Browser requests must also match `allowed_origins`. The server listens only on
loopback. The quick tunnel is a transport, not an authentication boundary.
The `/health` endpoint reports process availability without exposing credentials.

## Services

`scripts/install-launchd.sh` installs the agent and menu-bar launchd jobs for the
current macOS user. It uses `venv/bin/python` when present. Keep the source checkout
at its installed location: the generated launchers refer to that path. Run the
installer again after intentionally moving the project.

The menu-bar app can restart the agent. A restart creates a new tunnel and control
panel. Existing open web pages can retain an expired tunnel address: reopen the
latest panel rather than changing authentication settings to bypass the error.
Do not run multiple copies against the same bot token.

## Unified frontend hosting

Canonical source: `index.html` in `mchuguyev/volume-remote-public`.
Canonical site: <https://mchuguyev.github.io/volume-remote-public/>.

The old site at <https://mchuguyev.github.io/volume-remote-pages/> redirects to the
canonical site, preserving the query and fragment exactly. It does not load the
Telegram SDK before navigating. Both paths have the same HTTPS origin, so the
existing `https://mchuguyev.github.io` origin allowlist stays valid.

For a hosting migration, publish and verify the new site before changing the old
one. Then update `web_app_base_url` in local configuration. The running agent loads
config only at startup; the redirect supports its existing buttons until the next
normal restart. No forced restart is required merely to move the static site.

Publish future interface changes only from this complete snapshot repository.
The legacy repository should retain its redirect rather than a second interface.

## Troubleshooting

- **No API URL:** open the Mini App using the bot's button, not the bare Pages URL.
- **Open in Telegram / session expired:** reopen the Mini App from the bot.
- **Origin blocked:** check the exact HTTPS origin in `allowed_origins`; do not
  add a wildcard or disable signed-user validation.
- **Agent offline / timeout:** check the agent, internet connectivity and
  `cloudflared`; use `scripts/status.sh` and the local logs.
- **Volume/playback not changing:** check macOS Automation permissions and the
  selected output device. Do not publish a config or raw log while debugging.

The local agent attempts recovery if its Cloudflare quick tunnel exits and
updates the Telegram panel when a new tunnel is ready. Telegram polling retries
transient network errors; repeated failures are summarized in local health logs.
