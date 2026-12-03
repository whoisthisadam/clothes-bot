#!/usr/bin/env python3
"""Telegram bot that monitors a clothing catalog page and reports when a
wanted variant (color / size / height) comes into stock.

No third-party dependencies: Python 3.8+ only.
Settings come from environment variables or a .env file next to this script.
"""

import html
import json
import logging
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_dotenv(BASE_DIR / ".env")


def _list(name: str) -> set:
    return {s.strip().lower() for s in os.environ.get(name, "").split(",") if s.strip()}


TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_API = os.environ.get("TELEGRAM_API", "https://api.telegram.org")
PRODUCT_URL = os.environ.get("PRODUCT_URL", "").strip()
TARGET_COLOR = os.environ.get("TARGET_COLOR", "").strip().lower()   # empty = any color
TARGET_SIZES = _list("TARGET_SIZES")                               # empty = any size
TARGET_HEIGHT = os.environ.get("TARGET_HEIGHT", "").strip().lower()  # empty = any height
CHECK_INTERVAL = int(os.environ.get("CHECK_INTERVAL", "300"))       # seconds
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
STATE_FILE = Path(os.environ.get("STATE_FILE", BASE_DIR / "state.json"))
BOT_LANGUAGE = os.environ.get("BOT_LANGUAGE", "en").strip().lower()

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

log = logging.getLogger("clothes-bot")


# ---------- Bot messages ----------

MESSAGES = {
    "en": {
        "variant": "{color}, size {size}, height {height}",
        "any": "any",
        "appeared": "🎉 Back in stock!\n{lines}\n\n{url}",
        "gone": "😔 The wanted variant ({target}) is out of stock again.",
        "errors": "⚠️ Could not check the page {n} times in a row: {error}",
        "recovered": "✅ Page checks are working again.",
        "not_checked": "The page has not been checked yet, please try again shortly.",
        "watching": "Watching for: {target}\n",
        "in_stock_now": "In stock now:\n",
        "not_in_stock": "The wanted variant is not in stock.",
        "same_color": "\n\nAll in-stock variants in color «{color}»:\n",
        "size_height": "• size {size}, height {height}",
        "footer": "\n\nChecking every {minutes} min.\n{url}",
        "start": "You are subscribed. I will message you as soon as the wanted variant is in stock.\n"
                 "/status shows current stock, /stop turns notifications off.\n\n",
        "stop": "Notifications are off. Send /start to turn them back on.",
    },
    "ru": {
        "variant": "{color}, размер {size}, рост {height}",
        "any": "любой",
        "appeared": "🎉 Появилось в наличии!\n{lines}\n\n{url}",
        "gone": "😔 Нужный вариант ({target}) снова закончился.",
        "errors": "⚠️ Не получается проверить страницу уже {n} раз подряд: {error}",
        "recovered": "✅ Проверка страницы снова работает.",
        "not_checked": "Ещё не удалось проверить страницу, попробуйте чуть позже.",
        "watching": "Слежу за: {target}\n",
        "in_stock_now": "Сейчас в наличии:\n",
        "not_in_stock": "Сейчас нужного варианта нет.",
        "same_color": "\n\nВсе варианты цвета «{color}» в наличии:\n",
        "size_height": "• размер {size}, рост {height}",
        "footer": "\n\nПроверяю каждые {minutes} мин.\n{url}",
        "start": "Вы подписаны на уведомления. Как только нужный вариант появится, я напишу.\n"
                 "/status показывает текущее наличие, /stop отключает уведомления.\n\n",
        "stop": "Уведомления отключены. /start включает их снова.",
    },
}
T = MESSAGES.get(BOT_LANGUAGE, MESSAGES["en"])


# ---------- Page parsing ----------

OFFER_RE = re.compile(r'<span itemprop="offers"[^>]*>(.*?)</span>', re.S)
SKU_RE = re.compile(r'itemprop="sku"\s+content="([^"]*)"')
AVAIL_RE = re.compile(r'itemprop="availability"\s+href="([^"]*)"')


class PageError(Exception):
    pass


def fetch_page(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def parse_offers(page: str) -> list:
    """Return in-stock variants as (color, size, height) tuples.

    Reads schema.org Offer markup where each SKU is written as
    "color/size/height" (or "color/size") with availability InStock.
    """
    if 'itemprop="offers"' not in page and "JCCatalogElement" not in page:
        raise PageError("no product block found on the page: the markup may have changed")
    offers = []
    for block in OFFER_RE.findall(page):
        sku = SKU_RE.search(block)
        avail = AVAIL_RE.search(block)
        if not sku:
            continue
        if avail and not avail.group(1).endswith("InStock"):
            continue
        parts = [p.strip().lower() for p in html.unescape(sku.group(1)).split("/")]
        if len(parts) == 2:
            parts.append("")
        if len(parts) != 3:
            continue
        offers.append(tuple(parts))
    return offers


def _size_key(s: str):
    return (0, int(s), "") if s.isdigit() else (1, 0, s)


def matching(offers: list) -> list:
    found = {
        o for o in offers
        if (not TARGET_COLOR or o[0] == TARGET_COLOR)
        and (not TARGET_SIZES or o[1] in TARGET_SIZES)
        and (not TARGET_HEIGHT or o[2] == TARGET_HEIGHT)
    }
    return sorted(found, key=lambda o: (o[0], _size_key(o[1]), o[2]))


def fmt(o) -> str:
    return T["variant"].format(color=o[0], size=o[1], height=o[2] or "—")


def target_text() -> str:
    sizes = "/".join(sorted(TARGET_SIZES, key=_size_key)) or T["any"]
    return T["variant"].format(color=TARGET_COLOR or T["any"], size=sizes, height=TARGET_HEIGHT or T["any"])


# ---------- Telegram ----------

def tg(method: str, http_timeout: int = 40, **params):
    url = f"{TELEGRAM_API}/bot{TOKEN}/{method}"
    data = json.dumps(params).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=http_timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = json.loads(e.read().decode("utf-8") or "{}")
    if not body.get("ok"):
        raise RuntimeError(f"Telegram {method}: {body.get('description', body)}")
    return body["result"]


def send(chat_id, text: str) -> None:
    try:
        tg("sendMessage", chat_id=chat_id, text=text, disable_web_page_preview=True)
    except Exception as e:  # noqa: BLE001
        log.error("Could not send a message to %s: %s", chat_id, e)


# ---------- State ----------

def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log.warning("State file is corrupted, starting from a clean state")
    return {}


def save_state(state: dict) -> None:
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


# ---------- Bot ----------

ERROR_ALERT_AFTER = max(3, 3600 // max(CHECK_INTERVAL, 1))  # roughly an hour of failures


class Bot:
    def __init__(self):
        self.state = load_state()
        self.state.setdefault("subscribers", [])
        self.state.setdefault("available", [])
        self.state.setdefault("offset", 0)
        self.state.setdefault("errors", 0)
        if CHAT_ID and int(CHAT_ID) not in self.state["subscribers"]:
            self.state["subscribers"].append(int(CHAT_ID))
        self.last_offers = None
        save_state(self.state)

    def broadcast(self, text: str) -> None:
        for chat_id in self.state["subscribers"]:
            send(chat_id, text)

    def check(self) -> None:
        try:
            offers = parse_offers(fetch_page(PRODUCT_URL))
        except Exception as e:  # noqa: BLE001
            self.state["errors"] += 1
            log.warning("Check failed (%d in a row): %s", self.state["errors"], e)
            if self.state["errors"] == ERROR_ALERT_AFTER:
                self.broadcast(T["errors"].format(n=self.state["errors"], error=e))
            save_state(self.state)
            return

        if self.state["errors"] >= ERROR_ALERT_AFTER:
            self.broadcast(T["recovered"])
        self.state["errors"] = 0
        self.last_offers = offers

        found = matching(offers)
        prev = {tuple(x) for x in self.state["available"]}
        now = set(found)
        appeared = [o for o in found if o not in prev]
        log.info("In-stock variants: %d, matching: %d", len(offers), len(found))

        if appeared:
            lines = "\n".join(f"• {fmt(o)}" for o in appeared)
            self.broadcast(T["appeared"].format(lines=lines, url=PRODUCT_URL))
        elif prev and not now:
            self.broadcast(T["gone"].format(target=target_text()))

        self.state["available"] = [list(o) for o in found]
        save_state(self.state)

    def status_text(self) -> str:
        if self.last_offers is None:
            return T["not_checked"]
        found = matching(self.last_offers)
        text = T["watching"].format(target=target_text())
        if found:
            text += T["in_stock_now"] + "\n".join(f"• {fmt(o)}" for o in found)
        else:
            text += T["not_in_stock"]
        if TARGET_COLOR:
            same_color = sorted(
                (o for o in self.last_offers if o[0] == TARGET_COLOR),
                key=lambda o: (o[2], _size_key(o[1])),
            )
            if same_color:
                text += T["same_color"].format(color=TARGET_COLOR)
                text += "\n".join(T["size_height"].format(size=o[1], height=o[2] or "—") for o in same_color)
        return text + T["footer"].format(minutes=CHECK_INTERVAL // 60 or 1, url=PRODUCT_URL)

    def handle(self, update: dict) -> None:
        msg = update.get("message") or {}
        text = (msg.get("text") or "").strip()
        chat_id = (msg.get("chat") or {}).get("id")
        if not chat_id or not text.startswith("/"):
            return
        cmd = text.split()[0].split("@")[0].lower()
        subs = self.state["subscribers"]
        if cmd == "/start":
            if chat_id not in subs:
                subs.append(chat_id)
                save_state(self.state)
            send(chat_id, T["start"] + self.status_text())
        elif cmd == "/status":
            send(chat_id, self.status_text())
        elif cmd == "/stop":
            if chat_id in subs:
                subs.remove(chat_id)
                save_state(self.state)
            send(chat_id, T["stop"])

    def poll(self, timeout: int) -> None:
        try:
            # HTTP timeout is a bit longer than Telegram's long-poll timeout
            updates = tg("getUpdates", http_timeout=timeout + 15, offset=self.state["offset"], timeout=timeout)
        except Exception as e:  # noqa: BLE001
            log.warning("getUpdates: %s", e)
            time.sleep(5)
            return
        for upd in updates:
            self.state["offset"] = upd["update_id"] + 1
            try:
                self.handle(upd)
            except Exception:  # noqa: BLE001
                log.exception("Failed to handle an update")
        if updates:
            save_state(self.state)

    def run(self) -> None:
        me = tg("getMe")
        log.info("Bot @%s started. Target: %s. Interval: %d s.", me.get("username"), target_text(), CHECK_INTERVAL)
        next_check = 0.0
        while True:
            if time.time() >= next_check:
                self.check()
                next_check = time.time() + CHECK_INTERVAL
            self.poll(int(max(1, min(25, next_check - time.time()))))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if not PRODUCT_URL:
        sys.exit("PRODUCT_URL is not set (in .env or the environment).")
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        # One-off check without Telegram: print what is in stock now.
        offers = parse_offers(fetch_page(PRODUCT_URL))
        for o in sorted(offers):
            print("/".join(p for p in o if p))
        print("\nMatching:", ", ".join(fmt(o) for o in matching(offers)) or "none")
        return
    if not TOKEN:
        log.error("TELEGRAM_BOT_TOKEN is not set (in .env or the environment). Waiting for it.")
        while True:  # on a host, adding the variable restarts the service
            time.sleep(3600)
    Bot().run()


if __name__ == "__main__":
    main()
