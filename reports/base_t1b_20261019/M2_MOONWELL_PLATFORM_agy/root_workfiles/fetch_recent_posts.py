import urllib.request
import json
from datetime import datetime

url = "https://forum.moonwell.fi/posts.json"
req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
try:
    with urllib.request.urlopen(req) as resp:
        data = json.loads(resp.read().decode())
        posts = data.get("latest_posts", [])
        print(f"Fetched {len(posts)} latest posts across the forum:")
        for p in posts:
            created = p.get("created_at")
            topic_id = p.get("topic_id")
            topic_title = p.get("topic_title")
            raw = p.get("raw", "")
            cooked = p.get("cooked", "")
            if "2026-10" in created:
                print(f"[{created}] Topic {topic_id}: {topic_title}")
                print(f"Snippet: {raw[:150] if raw else cooked[:150]}\n")
except Exception as e:
    print("Error:", e)

