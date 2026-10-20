import urllib.request
import json
import re

def clean_html(raw_html):
    cleanr = re.compile('<.*?>')
    return re.sub(cleanr, '', raw_html)

# We want posts from Topic 1772, 1759, 786
for tid in [1772, 1759, 786]:
    url = f"https://forum.moonwell.fi/t/{tid}.json"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read().decode())
            posts = data.get("post_stream", {}).get("posts", [])
            print(f"=== Topic {tid}: {data.get('title')} ({len(posts)} posts) ===")
            for p in posts:
                created = p.get("created_at")
                if "2026-10" in created:
                    pnum = p.get("post_number")
                    text = clean_html(p.get("cooked", ""))
                    print(f"--- Post #{pnum} ({created}) ---")
                    print(text[:1200])
                    print("...\n")
                    with open(f"topic_{tid}_post_{pnum}.txt", "w") as f:
                        f.write(f"Topic {tid}: {data.get('title')}\nPost: #{pnum}\nDate: {created}\nURL: https://forum.moonwell.fi/t/{data.get('slug')}/{tid}/{pnum}\n\n{text}")
    except Exception as e:
        print(f"Error {tid}: {e}")

