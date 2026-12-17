import threading
import time
import urllib.parse
import urllib.request


class Notifier:
    def __init__(self, cfg, db):
        self.cfg = cfg
        self.db = db
        self.lock = threading.Lock()
        self.sent = []

    def _deliver(self, tg, token, chat, text):
        url = "https://api.telegram.org/bot%s/sendMessage" % token
        data = urllib.parse.urlencode(
            {
                "chat_id": chat,
                "text": text,
                "disable_web_page_preview": "true",
            }
        ).encode("utf-8")
        proxy = (tg.get("proxy") or "").strip()
        handlers = []
        if proxy:
            handlers.append(
                urllib.request.ProxyHandler({"http": proxy, "https": proxy})
            )
        opener = urllib.request.build_opener(*handlers)
        req = urllib.request.Request(url, data=data)
        with opener.open(req, timeout=15) as resp:
            resp.read()

    def send(self, event, text):
        tg = self.cfg.data.get("telegram") or {}
        if not tg.get("enabled"):
            return False
        events = tg.get("events") or {}
        if not events.get(event, False):
            return False
        token = (tg.get("token") or "").strip()
        chat = str(tg.get("chat_id") or "").strip()
        if not token or not chat:
            return False
        now = time.time()
        with self.lock:
            self.sent = [t for t in self.sent if now - t < 3600]
            if len(self.sent) >= int(tg.get("max_per_hour") or 10):
                return False
            self.sent.append(now)
        last_error = ""
        for attempt in range(3):
            try:
                self._deliver(tg, token, chat, text)
                self.db.add_notify_log(event, True, "", text[:500])
                return True
            except Exception as exc:
                last_error = str(exc)
                if attempt < 2:
                    time.sleep(attempt + 1)
        self.db.add_notify_log(event, False, last_error, text[:500])
        return False

    def test(self):
        tg = self.cfg.data.get("telegram") or {}
        token = (tg.get("token") or "").strip()
        chat = str(tg.get("chat_id") or "").strip()
        if not token or not chat:
            return False, "未填写 Token 或 Chat ID"
        try:
            self._deliver(tg, token, chat, "MetaCubeXD 智能调度：测试消息")
            self.db.add_notify_log("test", True, "", "测试消息")
            return True, ""
        except Exception as exc:
            self.db.add_notify_log("test", False, str(exc), "测试消息")
            return False, str(exc)
