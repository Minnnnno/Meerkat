"""Telegram: asks for floater staff, sent by a Telegram bot. Only two things send a message:
  - a high-risk alert (HIGH_RISK) has gone on for STUCK_AFTER seconds without being resolved, or
  - more than TOO_MANY high-risk alerts are going on at once.

Text only: no pictures leave this computer. Messages say what happened, where and when, e.g.
"Meerkat: floater needed / Out of bounds · Child 3 in Kitchen / Going on for 2 min / Room K1 · 14:02".
Sending happens on a background thread, so a slow or failed send never holds up the camera.

Setup (once):
  1. In Telegram, message @BotFather, send /newbot and follow the steps. It gives you a bot token.
  2. Put it in a file called .env in the project folder (it is never uploaded to GitHub):
         TELEGRAM_BOT_TOKEN=123456:ABC...
  3. Send any message to your new bot (or add it to a staff group and send a message there), then run
         python -m meerkat.telegram --find-chat
     and add the chat ID it prints to .env:
         TELEGRAM_CHAT_ID=123456789
  4. python -m meerkat.telegram --test     sends a test message.

With no token or chat ID set, nothing is sent and the app works as before.
"""
import json
import os
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import live_ui as ui

API = "https://api.telegram.org/bot{token}/{method}"
ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
MIN_GAP = 1.1        # seconds between messages: Telegram allows about one a second per chat
BUNDLE_AFTER = 3     # more alerts than this waiting: send them as one message instead of a burst
TIMEOUT = 10
HIGH_RISK = {"strike", "push", "yank", "shake", "facedown", "climb", "out_of_bounds"}
STUCK_AFTER = 120    # seconds a high-risk alert can go on before asking for a floater
TOO_MANY = 10        # more high-risk alerts than this at once: ask for a floater
STALE = 15           # an alert not updated for this long belongs to a stopped camera: forget it


def read_env(path=ENV_FILE):
    """KEY=value lines from .env (no extra packages needed). Real environment variables win."""
    values = {}
    if path.is_file():
        # utf-8-sig: PowerShell and Notepad may start the file with a BOM
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip("'\"")
    return {k: os.environ.get(k) or values.get(k) for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")}


def _call(token, method, params=None, opener=urllib.request.urlopen):
    """One Bot API call -> its "result". Errors never include the token, so they are safe to show."""
    data = urllib.parse.urlencode(params or {}).encode()
    try:
        with opener(urllib.request.Request(API.format(token=token, method=method), data=data), timeout=TIMEOUT) as r:
            reply = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode()).get("description", "")
        except ValueError:
            detail = ""
        raise RuntimeError(f"Telegram refused {method}: HTTP {e.code} {detail}".strip()) from None
    except (urllib.error.URLError, OSError) as e:
        raise RuntimeError(f"Could not reach Telegram: {getattr(e, 'reason', e)}") from None
    if not reply.get("ok"):
        raise RuntimeError(f"Telegram refused {method}: {reply.get('description', 'unknown error')}")
    return reply["result"]


def alert_text(a, room=None, at=None):
    """Message for one alert, built from the same words as the desktop notification."""
    title, body, _ = ui.notify_message(a)
    when = time.strftime("%H:%M", time.localtime(at if at is not None else time.time()))
    place = f"Room {room} · {when}" if room else when
    return f"{title}\n{body}\n{place}"


def _place(room, at):
    when = time.strftime("%H:%M", time.localtime(at))
    return f"Room {room} · {when}" if room else when


def stuck_text(a, room=None, at=None):
    """Floater request for one high-risk alert that has not been resolved."""
    at = time.time() if at is None else at
    title, body, _ = ui.notify_message(a)
    mins = max(1, round((at - a.get("wall", at)) / 60))
    return (f"Meerkat: floater needed\n{title.removeprefix('Meerkat: ')} · {body}\n"
            f"Going on for {mins} min\n{_place(room, at)}")


def too_many_text(n, room=None, at=None):
    """Floater request when many high-risk alerts are going on at once."""
    return f"Meerkat: floater needed\n{n} high-risk alerts at once\n{_place(room, time.time() if at is None else at)}"


class TelegramNotifier:
    def __init__(self, token=None, chat_id=None, opener=urllib.request.urlopen, sleep=time.sleep, watch_every=1.0):
        if token is None and chat_id is None:
            env = read_env()
            token, chat_id = env["TELEGRAM_BOT_TOKEN"], env["TELEGRAM_CHAT_ID"]
        self.token, self.chat_id = token, chat_id
        self._opener, self._sleep = opener, sleep
        self._q = queue.Queue(maxsize=200)
        self._thread = None
        self._lock = threading.Lock()
        self.sent, self.last_error = 0, None
        self._open = []          # high-risk alerts going on: [alert, room, last "seen", clock time it changed, asked]
        self._crowded = False    # the "too many at once" message was sent and the count is still over
        self._watch_every, self._watcher = watch_every, None

    @property
    def ready(self):
        return bool(self.token and self.chat_id)

    def alerts(self, new, room=None):
        """Note the high-risk alerts that just started (ZoneAlerts.update's second return value). Nothing is sent
        yet: ZoneAlerts keeps updating these same alerts ("seen" while they go on, "end" once resolved), and
        check() asks for a floater when one is stuck or too many are going on at once."""
        if not self.ready:
            return
        with self._lock:
            for a in new or []:
                if a.get("kind") in HIGH_RISK:
                    self._open.append([a, room, a.get("seen"), None, False])
            if self._watch_every and (self._watcher is None or not self._watcher.is_alive()):
                self._watcher = threading.Thread(target=self._watch, name="meerkat-floater", daemon=True)
                self._watcher.start()

    def check(self, at=None):
        """Forget resolved alerts, then ask for a floater: once per alert going on for STUCK_AFTER seconds, and once
        each time the number going on at once goes over TOO_MANY."""
        at = time.time() if at is None else at
        try:
            with self._lock:
                still = []
                for item in self._open:
                    a = item[0]
                    if a.get("end") is not None:
                        continue                                  # resolved
                    if item[3] is None or a.get("seen") != item[2]:
                        item[2], item[3] = a.get("seen"), at
                    elif at - item[3] > STALE:
                        continue                                  # no longer updated: the camera was stopped
                    still.append(item)
                self._open = still
                stuck = [item for item in still if not item[4] and at - item[0].get("wall", at) >= STUCK_AFTER]
                for item in stuck:
                    item[4] = True
                crowd = len(still) > TOO_MANY and not self._crowded
                self._crowded = len(still) > TOO_MANY
            for a, room, *_ in stuck:
                self.send(stuck_text(a, room, at))
            if crowd:
                self.send(too_many_text(len(still), still[-1][1], at))
        except Exception as e:     # an odd alert must never stop the camera
            self.last_error = f"Could not word an alert: {e}"

    def _watch(self):
        while True:
            time.sleep(self._watch_every)
            self.check()

    def send(self, text):
        if not self.ready:
            return
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="meerkat-telegram", daemon=True)
                self._thread.start()
        try:
            self._q.put_nowait(text)
        except queue.Full:
            self.last_error = "Too many alerts waiting; some were not sent"

    def send_now(self, text):
        """Send straight away and wait (for --test). Raises RuntimeError on failure."""
        return _call(self.token, "sendMessage", {"chat_id": self.chat_id, "text": text}, self._opener)

    def _run(self):
        while True:
            texts = [self._q.get()]
            while not self._q.empty():
                texts.append(self._q.get_nowait())
            if len(texts) > BUNDLE_AFTER:   # a burst: one message, so Telegram does not throttle the bot
                texts = [f"Meerkat: {len(texts)} new alerts\n\n" + "\n\n".join(texts)]
            for text in texts:
                try:
                    self.send_now(text[:4000])
                    self.sent += 1
                    self.last_error = None
                except RuntimeError as e:
                    self.last_error = str(e)
                self._sleep(MIN_GAP)


_shared = None


def notifier():
    """The one notifier for this process, set up from .env the first time it is needed."""
    global _shared
    if _shared is None:
        _shared = TelegramNotifier()
    return _shared


def find_chats(token, opener=urllib.request.urlopen):
    """(chat id, name) of chats that have recently messaged the bot."""
    seen = {}
    for update in _call(token, "getUpdates", opener=opener):
        msg = update.get("message") or update.get("channel_post") or update.get("my_chat_member") or {}
        chat = msg.get("chat")
        if chat:
            seen[chat["id"]] = chat.get("title") or " ".join(
                filter(None, [chat.get("first_name"), chat.get("last_name")])) or chat.get("username", "")
    return list(seen.items())


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Set up and test Meerkat's Telegram alerts.")
    ap.add_argument("--find-chat", action="store_true", help="list chats that have messaged the bot")
    ap.add_argument("--test", action="store_true", help="send a test message")
    a = ap.parse_args()
    env = read_env()
    if not env["TELEGRAM_BOT_TOKEN"]:
        raise SystemExit("No TELEGRAM_BOT_TOKEN. Create a bot with @BotFather and put the token in .env")
    if a.find_chat:
        chats = find_chats(env["TELEGRAM_BOT_TOKEN"])
        if not chats:
            raise SystemExit("No messages yet. Send your bot a message in Telegram, then run this again.")
        for chat_id, name in chats:
            print(f"TELEGRAM_CHAT_ID={chat_id}    ({name})")
    if a.test:
        n = TelegramNotifier()
        if not n.ready:
            raise SystemExit("No TELEGRAM_CHAT_ID yet. Run with --find-chat first.")
        n.send_now("Meerkat: test message\nTelegram alerts are working.")
        print("Sent. Check Telegram.")
    if not (a.find_chat or a.test):
        ap.print_help()


if __name__ == "__main__":
    main()
