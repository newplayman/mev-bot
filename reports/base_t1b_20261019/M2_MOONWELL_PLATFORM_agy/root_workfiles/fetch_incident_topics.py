import urllib.request
import json

topics_to_fetch = [
    (2224, "https://forum.moonwell.fi/t/2224.json"),
    (2208, "https://forum.moonwell.fi/t/2208.json"),
    (2068, "https://forum.moonwell.fi/t/2068.json"),
    (2084, "https://forum.moonwell.fi/t/2084.json"),
    (1983, "https://forum.moonwell.fi/t/1983.json"),
    (2022, "https://forum.moonwell.fi/t/2022.json"),
    (732,  "https://forum.moonwell.fi/t/732.json")
]

for tid, url in topics_to_fetch:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read().decode())
            title = data.get("title")
            created_at = data.get("created_at")
            first_post = data.get("post_stream", {}).get("posts", [{}])[0]
            raw = first_post.get("raw", "")
            cooked = first_post.get("cooked", "")
            print(f"==================================================")
            print(f"TOPIC {tid}: {title} ({created_at})")
            print(f"URL: https://forum.moonwell.fi/t/{data.get('slug')}/{tid}")
            print(f"Raw snippet (first 1000 chars):\n{raw[:1000]}\n")
            with open(f"topic_{tid}.txt", "w") as f:
                f.write(f"Title: {title}\nDate: {created_at}\nURL: https://forum.moonwell.fi/t/{data.get('slug')}/{tid}\n\n{raw}")
    except Exception as e:
        print(f"Failed to fetch {tid}: {e}")

