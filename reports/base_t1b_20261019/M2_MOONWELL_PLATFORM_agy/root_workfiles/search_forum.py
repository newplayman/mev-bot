import urllib.request
import urllib.parse
import json

def forum_search(query):
    url = f"https://forum.moonwell.fi/search.json?q={urllib.parse.quote(query)}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read().decode())
            print(f"=== Query: {query} ===")
            topics = data.get("topics", [])
            print(f"Found {len(topics)} topics")
            for t in topics[:6]:
                print(f" - [{t.get('id')}] {t.get('title')} ({t.get('created_at')}) https://forum.moonwell.fi/t/{t.get('slug')}/{t.get('id')}")
    except Exception as e:
        print(f"Search failed for {query}: {e}")

if __name__ == '__main__':
    forum_search("bad debt")
    forum_search("liquidation")
    forum_search("AERO")
    forum_search("USDC utilization")
    forum_search("exploit")
    forum_search("incident")
