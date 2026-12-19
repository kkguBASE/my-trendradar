"""Route ntfy reports to two independently pausable agents."""
import os
from collections import defaultdict
import time
from email.utils import parsedate_to_datetime
from pathlib import Path
import yaml
import requests
from . import pause_digest as legacy

AGENTS = ("foreign", "domestic")

def empty():
    return {"paused": False, "items": {}, "seen": {}}

def rules():
    config = yaml.safe_load(Path("config/ntfy_agents.yaml").read_text(encoding="utf-8")) or {}
    return {k: {str(x).strip().casefold() for x in config.get(k, [])}
            for k in ("domestic_rss_names", "domestic_search_names")}

def route(kind, source, config):
    source = str(source or "").strip().casefold()
    if kind == "hot":
        return "domestic"
    return "domestic" if source in config.get("domestic_" + kind + "_names", set()) else "foreign"

def split(report, rss, rss_new, standalone, search, search_new, agent, config):
    def groups(data, kind):
        output = []
        for group in data or []:
            items = [item for item in group.get("titles", [])
                     if route(kind, item.get("source_name") or group.get("source_name") or group.get("word"), config) == agent]
            if items:
                output.append({**group, "titles": items, "count": len(items)})
        return output
    def feeds(data, kind):
        return [feed for feed in data or [] if route(kind, feed.get("name") or feed.get("id"), config) == agent]
    stats = groups(report.get("stats"), "hot")
    new = groups(report.get("new_titles"), "hot")
    hot = {"stats": stats, "new_titles": new,
           "failed_ids": report.get("failed_ids", []) if agent == "domestic" else [],
           "total_new_count": sum(len(g["titles"]) for g in new)}
    standalone = standalone or {}
    separate = {"platforms": feeds(standalone.get("platforms"), "hot"),
                "rss_feeds": feeds(standalone.get("rss_feeds"), "rss")}
    return (hot, groups(rss, "rss"), groups(rss_new, "rss"), separate,
            groups(search, "search"), groups(search_new, "search"))

def load():
    state = legacy.load()
    if "channels" in state:
        state["channels"]["foreign"]["paused"] = False
        return state
    # Preserve old pending links and seen hashes on upgrade.
    config = rules()
    old_domestic = {"今日头条", "百度热搜", "百度", "华尔街见闻", "澎湃新闻",
                    "bilibili 热搜", "哔哩哔哩", "财联社热门", "财联社",
                    "凤凰网", "贴吧", "微博", "抖音", "知乎"}
    channels = {a: empty() for a in AGENTS}
    for a in AGENTS:
        channels[a]["paused"] = bool(state.get("paused"))
        channels[a]["seen"] = dict(state.get("seen", {}))
    for key, item in state.get("items", {}).items():
        source = item.get("source", "")
        a = "domestic" if source in old_domestic else route("rss", source, config)
        channels[a]["items"][key] = item
    # Foreign notifications are always delivered as source digests.
    channels["foreign"]["paused"] = False
    return {"channels": channels}

def initialize():
    legacy.save(load())

def targets(target):
    if target == "both":
        return AGENTS
    if target not in AGENTS:
        raise ValueError("Unknown ntfy agent")
    return (target,)

def control(action, target):
    if not legacy.enabled():
        raise RuntimeError("Configure NTFY_DIGEST_KEY to enable persistent pause")
    state = load()
    for agent in targets(target):
        if agent == "foreign":
            print("foreign: backend pause disabled")
            continue
        state["channels"][agent]["paused"] = action == "pause"
        print(agent, "paused:", state["channels"][agent]["paused"])
    legacy.save(state)

def remember(channel, items, queue):
    now = int(time.time())
    seen = channel["seen"]
    if queue:
        channel["items"].update({k: v for k, v in items.items() if k not in seen})
    seen.update({k: now for k in items})
    channel["seen"] = {k: t for k, t in seen.items()
                       if t >= now - 30 * 86400 or k in channel["items"]}

def send_foreign_digest(server, topic, token, items):
    """Group by source immediately; no secret or queue required."""
    if not topic or not items:
        return False
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    delivered = set()
    ok = True
    for label, body, keys in legacy.batches(items):
        body = body.replace(" · 暂停期间资讯汇总**", " · 资讯汇总**", 1)
        try:
            response = requests.post(server.rstrip("/") + "/", json={
                "topic": topic, "title": label + " · 资讯汇总",
                "message": body, "markdown": True},
                headers=headers, timeout=30)
        except requests.RequestException:
            print("foreign digest network failure")
            ok = False
            break
        if response.status_code != 200:
            print("foreign digest HTTP", response.status_code)
            ok = False
            break
        delivered.update(keys)
        print("foreign digest sent:", label, len(keys), "articles")
        time.sleep(5)
    return ok and len(delivered) == len(items)

def dispatch(*, send, server_url, foreign_topic, foreign_token, report, rss,
             rss_new, standalone, search, search_new, sender_kwargs):
    """Send foreign source digests; preserve domestic routing and optional state."""
    config = rules()
    persistent = legacy.enabled()
    state = load() if persistent else {"channels": {a: empty() for a in AGENTS}}
    domestic_topic = os.environ.get("NTFY_DOMESTIC_TOPIC", "").strip()
    domestic_token = os.environ.get("NTFY_DOMESTIC_TOKEN", "").strip()
    foreign_topic = str(foreign_topic or "").strip()
    if domestic_topic and domestic_topic == foreign_topic:
        raise RuntimeError("Domestic and foreign ntfy topics must be different")
    if ";" in domestic_topic or ";" in foreign_topic or ";" in str(foreign_token):
        raise RuntimeError("One topic per ntfy agent is required")
    endpoints = {"foreign": (foreign_topic, foreign_token),
                 "domestic": (domestic_topic, domestic_token)}
    results = []
    for agent in AGENTS:
        data = split(report, rss, rss_new, standalone, search, search_new, agent, config)
        hot, r, rn, separate, s, sn = data
        items = legacy.collect(*data)
        channel = state["channels"][agent]
        topic, token = endpoints[agent]
        if agent == "foreign":
            # With no optional persistence, send this run immediately.
            if not persistent:
                if topic and items:
                    results.append(send_foreign_digest(server_url, topic, token, items))
                continue
            audited = ("deepseek", "Qwen", "kimi", "glm", "MiniMax", "Qoder", "OpenCode")
            for name in audited:
                selected = {k for k, v in items.items() if str(v.get("source", "")).casefold() == name.casefold()}
                known = sum(k in channel["seen"] for k in selected)
                pending_count = sum(str(v.get("source", "")).casefold() == name.casefold() for v in channel["items"].values())
                print(f"[NTFY-AUDIT] {name} eligible={len(selected)} seen={known} new={len(selected)-known} pending_before={pending_count}")
            remember(channel, items, True)
            legacy.save(state)
            print("foreign queued:", len(channel["items"]), "paused:", channel["paused"])
            results.append(True)
            continue
        # Domestic uses the same persistent incremental queue as foreign.
        # Never send the full current ranking directly when persistence is on:
        # it includes already seen entries, and partial delivery can repeat them.
        if persistent:
            known = sum(k in channel["seen"] for k in items)
            remember(channel, items, True)
            legacy.save(state)
            print(f"[NTFY-AUDIT] domestic eligible={len(items)} seen={known} new={len(items)-known} pending={len(channel['items'])} paused={channel['paused']}")
            results.append(True)
            continue
        if not topic:
            print(agent, "topic not configured; no delivery")
            continue
        if not items:
            continue
        ok = send(server_url=server_url, topic=topic, token=token,
                  report_data=hot, rss_items=r, rss_new_items=rn,
                  standalone_data=separate, search_items=s, search_new_items=sn,
                  ai_analysis=None, account_label=agent, **sender_kwargs)
        results.append(ok)
    return any(results)

def retry_delay(response):
    """Honor ntfy's Retry-After (seconds or HTTP date); otherwise wait an hour."""
    value = response.headers.get("Retry-After", "")
    try:
        return max(60, int(value))
    except (TypeError, ValueError, OverflowError):
        try:
            return max(60, int(parsedate_to_datetime(value).timestamp() - time.time()) + 1)
        except (TypeError, ValueError, OverflowError, AttributeError, OSError):
            return 3600

def warn_deferred(state, until):
    count = sum(len(c["items"]) for c in state["channels"].values())
    print(f"::warning title=ntfy delivery deferred::HTTP 429 rate limit; {count} queued articles retained; retry no earlier than UTC {time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(until))}")

def hourly_digest(entries, limit=3800):
    """One bounded message per channel, retaining overflow for later runs."""
    grouped = defaultdict(list)
    for key, item in entries.items():
        grouped[item['source']].append((key, item))
    body, keys = '', []
    for source, items in grouped.items():
        header = '**' + ' '.join(source.split()).replace('*', '')[:120] + '**\n'
        started = False
        for key, item in items:
            title = item['title'].replace('[', '（').replace(']', '）')
            url = item['url']
            prefix = '' if started else ('\n' if body else '') + header
            line = '- ' + title + '\n<' + url + '>\n'
            while len((header + line).encode()) > limit and title:
                title = title[:max(0, len(title)-max(1, len(title)//4))]
                line = '- ' + title + '\n<' + url + '>\n'
            if len((header + line).encode()) > limit:
                continue
            if len((body + prefix + line).encode()) > limit:
                continue
            body += prefix + line
            keys.append(key)
            started = True
    return body, keys

def flush():
    if not legacy.enabled():
        return
    state = load()
    server = (os.environ.get("NTFY_SERVER_URL") or "https://ntfy.sh").rstrip("/")
    endpoints = {
        "foreign": (os.environ.get("NTFY_TOPIC", "").strip(), os.environ.get("NTFY_TOKEN", "").strip()),
        "domestic": (os.environ.get("NTFY_DOMESTIC_TOPIC", "").strip(), os.environ.get("NTFY_DOMESTIC_TOKEN", "").strip()),
    }
    if endpoints["domestic"][0] and endpoints["domestic"][0] == endpoints["foreign"][0]:
        raise RuntimeError("Domestic and foreign ntfy topics must be different")
    # Both topics share the same ntfy server and runner IP. Do not keep
    # sending on a rate-limited server, even on the other topic.
    until = state.get("ntfy_retry_not_before", 0)
    if until > time.time():
        warn_deferred(state, until)
        return
    if "ntfy_retry_not_before" in state:
        state.pop("ntfy_retry_not_before")
        legacy.save(state)
    failures = []
    for agent in AGENTS:
        channel = state["channels"][agent]
        topic, token = endpoints[agent]
        if channel["paused"] or not channel["items"]:
            continue
        if not topic:
            print(agent, "topic not configured; queue retained")
            continue
        if ";" in topic or ";" in token:
            failures.append(agent)
            continue
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        label = "国外信息员" if agent == "foreign" else "国内信息员"
        body, keys = hourly_digest(channel["items"])
        if not keys:
            print(agent, "no deliverable entries; oversized links retained")
            continue
        try:
            response = requests.post(server + "/", json={"topic": topic,
                "title": label + " · 资讯汇总", "message": body, "markdown": True},
                headers=headers, timeout=30)
        except requests.RequestException:
            print(agent, "digest network failure; queue retained")
            failures.append(agent)
            continue
        if response.status_code == 429:
            until = int(time.time()) + retry_delay(response) + 1
            state["ntfy_retry_not_before"] = until
            legacy.save(state)
            warn_deferred(state, until)
            break
        if response.status_code != 200:
            print(agent, "digest HTTP", response.status_code, "; queue retained")
            failures.append(agent)
            continue
        print(f"[NTFY-AUDIT] {agent} sent articles={len(keys)} HTTP=200")
        for key in keys:
            channel["items"].pop(key, None)
        legacy.save(state)
        print(agent, "remaining queued:", len(channel["items"]))
        time.sleep(5)
    if failures:
        raise RuntimeError("Remaining ntfy digest entries in: " + ", ".join(failures))

if __name__ == "__main__":
    import sys
    if sys.argv[1] == "flush":
        flush()
    elif sys.argv[1] == "initialize":
        initialize()
    elif sys.argv[1] in ("pause", "resume"):
        control(sys.argv[1], sys.argv[2])
    else:
        raise ValueError("Unknown action")
