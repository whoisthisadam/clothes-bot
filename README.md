# Clothes stock monitor bot

A Telegram bot that watches a clothing catalog page and notifies you when the variant
you want (color, size, height) comes into stock. It also lets you know when it sells out again.

No third-party dependencies: Python 3.8+ only.

## How it works

Every few minutes the bot downloads the product page and reads its
[schema.org `Offer`](https://schema.org/Offer) markup. The page lists in-stock variants with SKUs
in the form `color/size/height` (or `color/size`). The bot filters them by your settings and
sends a message to every subscriber when a matching variant appears.
You get one notification per new appearance, not one per check.

## Setup

1. In Telegram, open [@BotFather](https://t.me/BotFather), send `/newbot` and copy the token.
2. Copy the settings file and fill it in:
   ```bash
   cp .env.example .env
   nano .env
   ```
3. Check that the page is parsed correctly (no Telegram needed):
   ```bash
   python3 bot.py --check
   ```
4. Start the bot:
   ```bash
   python3 bot.py
   ```
5. Open your bot in Telegram and press **Start**. Any number of people can subscribe.

### Bot commands

| Command | What it does |
|---|---|
| `/start` | subscribe to notifications and show current stock |
| `/status` | show what is in stock right now |
| `/stop` | unsubscribe |

## Configuration

Settings are read from environment variables or from a `.env` file next to `bot.py`.

| Variable | Default | Description |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | — | bot token, required |
| `PRODUCT_URL` | — | product page to watch, required |
| `TARGET_COLOR` | any | color name as shown on the site |
| `TARGET_SIZES` | any | comma-separated sizes; any of them matches |
| `TARGET_HEIGHT` | any | height |
| `CHECK_INTERVAL` | `300` | check interval in seconds |
| `TELEGRAM_CHAT_ID` | — | subscribe this chat on startup |
| `BOT_LANGUAGE` | `en` | language of bot messages: `en` or `ru` |
| `STATE_FILE` | `state.json` | where subscribers and last seen stock are stored |

If the page cannot be checked for about an hour, subscribers get a warning,
and another message once checks work again.

## Running 24/7

The bot needs to run continuously on a machine that stays on.

**Docker**
```bash
docker build -t clothes-bot .
docker run -d --restart=always --env-file .env -v clothes-bot-data:/data --name clothes-bot clothes-bot
```

**Railway**

Deploy the repository: the service is built from the `Dockerfile`. Attach a volume mounted at
`/data` so subscribers survive restarts, and set the variables from the table above.

**Linux server (systemd)**
```bash
sudo mkdir -p /opt/clothes-bot && sudo cp bot.py .env /opt/clothes-bot/
sudo cp clothes-bot.service /etc/systemd/system/
sudo systemctl enable --now clothes-bot
journalctl -u clothes-bot -f
```
