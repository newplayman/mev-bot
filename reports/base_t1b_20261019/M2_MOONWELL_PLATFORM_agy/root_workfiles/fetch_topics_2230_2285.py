import urllib.request
import json
import re

def clean_html(raw_html):
    cleanr = re.compile('<.*?>')
    return re.sub(cleanr, '', raw_html)

for tid in [2230, 2285]:
    url = f"https://forum.moonwell.fi/t/{tid}.json"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read().decode())
            first_post = data.get("post_stream", {}).get("posts", [{}])[0]
            text = clean_html(first_post.get("cooked", ""))
            with open(f"topic_{tid}_text.txt", "w") as f:
                f.write(f"Title: {data.get('title')}\nURL: https://forum.moonwell.fi/t/{data.get('slug')}/{tid}\nDate: {data.get('created_at')}\n\n" + text)
            print(f"Saved {tid}: {data.get('title')}")
    except Exception as e:
        print(f"Error {tid}: {e}")

