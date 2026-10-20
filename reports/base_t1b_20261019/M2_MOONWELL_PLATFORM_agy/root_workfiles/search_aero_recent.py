import urllib.request
import json
import urllib.parse

url = f"https://forum.moonwell.fi/search.json?q={urllib.parse.quote('AERO')}"
req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
with urllib.request.urlopen(req) as resp:
    data = json.loads(resp.read().decode())

topics = data.get("topics", [])
print(f"Total topics for AERO: {len(topics)}")
for t in topics:
    created = t.get("created_at")
    print(f"[{t.get('id')}] {t.get('title')} ({created}) https://forum.moonwell.fi/t/{t.get('slug')}/{t.get('id')}")

