"""Opt-in ntfy pause queue. Plaintext state lives only on the runner."""
import hashlib
import json
import os
from pathlib import Path
import time
from collections import defaultdict
from urllib.parse import urlsplit

STATE = Path(os.environ.get("NTFY_DIGEST_STATE", ".ntfy-digest-state.json"))

def enabled():
    return os.environ.get("NTFY_DIGEST_ENABLED") == "1"

def load():
    if not STATE.exists():
        return {"paused": False, "items": {}, "seen": {}}
    return json.loads(STATE.read_text(encoding="utf-8"))

def save(state):
    temp = STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    temp.replace(STATE)

def control(action):
    state = load()
    if action in ("pause", "resume"):
        state["paused"] = action == "pause"
    save(state)
    print("ntfy digest paused:", state["paused"], "queued:", len(state["items"]))

def collect(report, rss, rss_new, standalone, search, search_new):
    items = {}
    def add(item, fallback):
        source = str(item.get("source_name") or fallback)
        url = str(item.get("mobile_url") or item.get("mobileUrl") or item.get("url") or "")
        try:
            parsed = urlsplit(url)
        except ValueError:
            return
        if parsed.scheme not in ("http", "https") or not parsed.netloc or any(c.isspace() or c in "<>" for c in url):
            return
        title = " ".join(str(item.get("title") or url).split())
        key = hashlib.sha256((source + "\0" + url).encode()).hexdigest()
        items[key] = {"source": source, "title": title, "url": url}
    for group in (report.get("stats", []), report.get("new_titles", []), rss or [], rss_new or [], search or [], search_new or []):
        for stat in group:
            for item in stat.get("titles", []):
                add(item, stat.get("source_name") or stat.get("word") or "其他")
    for group in ("platforms", "rss_feeds"):
        for feed in (standalone or {}).get(group, []):
            for item in feed.get("items", []):
                add(item, feed.get("name") or feed.get("id") or "其他")
    return items

def intercept(report, rss, rss_new, standalone, search, search_new):
    if not enabled():
        return False
    state = load()
    items = collect(report, rss, rss_new, standalone, search, search_new)
    seen = state.setdefault("seen", {})
    now = int(time.time())
    # Track recently observed links in ordinary reports too, so pause does not
    # re-queue the same current-ranking entries from before the pause.
    pending = state["paused"] or bool(state["items"])
    if pending:
        state["items"].update({k: v for k, v in items.items() if k not in seen})
    seen.update({k: now for k in items})
    state["seen"] = {k: t for k, t in seen.items() if t >= now - 30 * 86400 or k in state["items"]}
    save(state)
    if pending:
        print("ntfy digest queued:", len(state["items"]))
    return pending

def batches(entries, limit=3800):
    grouped = defaultdict(list)
    for key, item in entries.items():
        grouped[item["source"]].append((key, item))
    for source, items in grouped.items():
        label = " ".join(source.split())[:120]
        header = "**" + label.replace("*", "") + " · 暂停期间资讯汇总**\n\n"
        body, keys = header, []
        for key, item in items:
            url = item["url"]
            title = item["title"].replace("[", "（").replace("]", "）")
            line = "- " + title + "\n<" + url + ">\n"
            while len((header + line).encode()) > limit and title:
                title = title[:max(0, len(title)-max(1,len(title)//4))]
                line = "- " + title + "\n<" + url + ">\n"
            if len((header + line).encode()) > limit:
                print("Skipped oversized URL; retained in queue")
                continue
            if keys and len((body + line).encode()) > limit:
                yield label, body, keys
                body, keys = header, []
            body += line
            keys.append(key)
        if keys:
            yield label, body, keys

def flush():
    if not enabled():
        return
    state = load()
    if state["paused"] or not state["items"]:
        return
    import requests
    server = (os.environ.get("NTFY_SERVER_URL") or "https://ntfy.sh").rstrip("/")
    topics = [x.strip() for x in os.environ.get("NTFY_TOPIC", "").split(";") if x.strip()]
    tokens = [x.strip() for x in os.environ.get("NTFY_TOKEN", "").split(";")]
    if len(topics) != 1 or len(tokens) != 1:
        raise RuntimeError("Digest requires one ntfy topic and at most one token")
    headers = {"Content-Type": "application/json"}
    if tokens[0]:
        headers["Authorization"] = "Bearer " + tokens[0]
    for label, body, keys in batches(state["items"]):
        try:
            response = requests.post(server + "/", json={"topic": topics[0], "title": label + " · 资讯汇总", "message": body, "markdown": True}, headers=headers, timeout=30)
        except requests.RequestException:
            print("ntfy digest network failure; remaining entries retained")
            break
        if response.status_code != 200:
            print("ntfy digest HTTP", response.status_code, "; remaining entries retained")
            break
        for key in keys:
            state["items"].pop(key, None)
        save(state)
        time.sleep(5)
    if state["items"]:
        raise RuntimeError("Some digest entries remain queued; next run can retry")

if __name__ == "__main__":
    import sys
    action = sys.argv[1]
    if action == "flush":
        flush()
    elif action in ("pause", "resume", "status"):
        control(action)
    elif action in ("seal", "unseal"):
        # The public state branch must never contain plaintext queue data.
        import base64
        from cryptography.fernet import Fernet
        secret = os.environ.get("NTFY_DIGEST_KEY") or os.environ.get("NTFY_TOKEN")
        if not secret:
            raise RuntimeError("Set NTFY_DIGEST_KEY or an existing NTFY_TOKEN")
        cipher = Fernet(base64.urlsafe_b64encode(hashlib.sha256(("trendradar-pause-v1:" + secret).encode()).digest()))
        artifact = Path(sys.argv[2])
        if action == "seal":
            artifact.write_bytes(cipher.encrypt(json.dumps(load(), ensure_ascii=False).encode()))
        else:
            save(json.loads(cipher.decrypt(artifact.read_bytes())))
    else:
        raise ValueError("Unknown action")
