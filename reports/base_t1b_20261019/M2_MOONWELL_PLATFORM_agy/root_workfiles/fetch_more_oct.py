import urllib.request
import json

for page in range(0, 5):
    url = f"https://forum.moonwell.fi/latest.json?page={page}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read().decode())
            topics = data.get("topic_list", {}).get("topics", [])
            for t in topics:
                created = t.get("created_at")
                if "2026-10" in created:
                    print(f"OCT 2026: [{t.get('id')}] {t.get('title')} ({created}) https://forum.moonwell.fi/t/{t.get('slug')}/{t.get('id')}")
                elif "2026-09" in created:
                    print(f"SEP 2026: [{t.get('id')}] {t.get('title')} ({created}) https://forum.moonwell.fi/t/{t.get('slug')}/{t.get('id')}")
    except Exception as e:
        print(f"Error on page {page}: {e}")

