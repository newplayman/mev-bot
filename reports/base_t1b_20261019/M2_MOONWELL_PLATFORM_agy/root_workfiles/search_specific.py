import urllib.request
import json
import urllib.parse

def search(q):
    url = f"https://forum.moonwell.fi/search.json?q={urllib.parse.quote(q)}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read().decode())
            print(f"=== Search: {q} ===")
            topics = data.get("topics", [])
            print(f"Found {len(topics)} topics")
            for t in topics[:6]:
                print(f"[{t.get('id')}] {t.get('title')} ({t.get('created_at')}) https://forum.moonwell.fi/t/{t.get('slug')}/{t.get('id')}")
    except Exception as e:
        print(f"Search failed for {q}: {e}")

search("AERO liquidation")
search("MIP-B")
search("MIP-X")
search("MIP-X66")
search("Anthias")
