# Volume Remote

Control a Mac's output volume and Apple Music playback from a Telegram bot and
its Mini App. This repository contains the complete application: the Python
agent, macOS menu-bar app, web interface, installation scripts and tests.

- **Web interface:** <https://mchuguyev.github.io/volume-remote-public/>
- **Operations and troubleshooting:** [docs/OPERATIONS.md](docs/OPERATIONS.md)

The web interface is intended to open from your bot's **Open remote** button.
Opening the website directly has no authenticated Telegram session or connection
to your Mac, so its controls remain disabled.

## How it works

The agent runs on your Mac, polls your Telegram bot and creates a Cloudflare quick
tunnel to its loopback HTTP endpoint. The bot supplies that tunnel URL to the Mini
App. GitHub Pages hosts only the static interface from this same repository.
Telegram's signed Mini App data identifies the allowed user; the bot token stays
in your local configuration and is never embedded in the web page.

## Install on a Mac

Requirements: macOS, Python 3.10 or newer, and `cloudflared` on PATH. The agent
uses the Python standard library; the optional menu-bar app uses `rumps` and PyObjC.
The current macOS installation was verified with Python 3.14 and rumps 0.4.0.

Download and extract this repository's ZIP, or clone it, then open Terminal in
that directory:

```sh
brew install python cloudflared
python3 -m venv venv
venv/bin/python -m pip install -r requirements.txt
mkdir -p "$HOME/.config/volume-remote"
cp -n agent/config.example.json "$HOME/.config/volume-remote/config.json"
chmod 600 "$HOME/.config/volume-remote/config.json"
```

The copy command preserves an existing config. Edit the local file:

```sh
./scripts/edit-config.sh
```

Fill in these values for **your own** bot and Telegram account:

| Key | Meaning |
| --- | --- |
| `bot_token` | Token for a bot you create using Telegram's official BotFather |
| `chat_id` | Your private chat ID with that bot |
| `telegram_user_id` | Your Telegram user ID, authorized to use the Mini App |
| `web_app_base_url` | Keep the published interface URL, or use your own HTTPS Pages site |
| `allowed_origins` | The interface origin, without a path: `https://mchuguyev.github.io` for the hosted version |

In a private conversation, your user ID is also the chat ID. Send `/start` to
your newly created bot before running the agent so it can send you its panel.
If you need to discover the ID, inspect your bot's `getUpdates` response using
your token locally; do not paste the token into a public URL, issue or screenshot.

Start the agent in Terminal:

```sh
venv/bin/python agent/main.py
```

Allow macOS Automation access when prompted for playback/system-control actions.
The bot sends its control panel to the configured chat. Use its Mini App button
to open the authenticated web controls. Only one polling agent should use a bot
token at a time; stop the foreground process before installing the background service.

## Optional background service and menu-bar app

```sh
./scripts/install-launchd.sh
./scripts/status.sh
```

Installation creates user launchd jobs and branded app bundles under
`~/Applications`. It also starts the agent and menu-bar app. The latter provides
status, restart, log/config access and quit actions. Logs are local under
`~/Library/Logs/VolumeRemote/`.

```sh
./scripts/uninstall-launchd.sh
```

This removes the launchd setup and generated helper apps. Your token and config
are separate from the repository. See the operations guide for configuration
precedence, recovery and hosting details.

## Tests

```sh
python3 -m unittest discover -s tests -v
node --test tests/test_redirect.mjs
```

The tests use synthetic Telegram credentials and mocked commands. They do not
send Telegram messages, change real volume or start a production tunnel. Node.js
is needed only for the redirect regression tests, not to run the application.

## Hosting and public snapshots

`index.html` is the canonical interface. Enable GitHub Pages from `main`, root
(`/`), to publish it; `.nojekyll` keeps it a static site. GitHub Pages does not run
the Python agent. If you use another account/repository, update both hosting
settings in your local config.

The previous `volume-remote-pages` site contains only a compatibility redirect.
Its source is maintained in `legacy-pages/index.html` here. The redirect preserves
the query string and fragment, including the tunnel address and Telegram launch
parameters. Existing bot buttons therefore continue to open the current interface.

This repository starts with one sanitized snapshot and no private Git ancestry.
Credentials, real Telegram identifiers, logs, local environments and generated
app bundles are excluded. See [COPYRIGHT.md](COPYRIGHT.md); no open-source license
is granted for the original code at this time.
