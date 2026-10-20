import urllib.request
import json
from datetime import datetime

url = "https://forum.moonwell.fi/latest.json"
req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
with urllib.request.urlopen(req) as resp:
    data = json.loads(resp.read().decode())

topics = data.get("topic_list", {}).get("topics", [])
print(f"Total latest topics: {len(topics)}")

oct_topics = []
for t in topics:
    created = t.get("created_at")
    # check if in Oct 2026
    if "2026-10" in created or "2026-09" in created:
        print(f"[{t.get('id')}] {t.get('title')} ({created}) - slug: {t.get('slug')}")
        oct_topics.append(t)

