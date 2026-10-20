import urllib.request
import json
import re

def clean_html(raw_html):
    cleanr = re.compile('<.*?>')
    return re.sub(cleanr, '', raw_html)

for tid in [1772, 1759, 786]:
    url = f"https://forum.moonwell.fi/t/{tid}.json"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req) as resp:
        data = json.loads(resp.read().decode())
    
    stream = data.get("post_stream", {}).get("stream", [])
    print(f"Topic {tid}: {data.get('title')}, total post IDs in stream: {len(stream)}")
    
    # get last 5 post ids
    last_ids = stream[-5:] if len(stream) > 5 else stream
    ids_param = "&".join([f"post_ids[]={pid}" for pid in last_ids])
    posts_url = f"https://forum.moonwell.fi/t/{tid}/posts.json?{ids_param}"
    req_posts = urllib.request.Request(posts_url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req_posts) as resp_posts:
        pdata = json.loads(resp_posts.read().decode())
        posts = pdata.get("post_stream", {}).get("posts", [])
        for p in posts:
            pnum = p.get("post_number")
            created = p.get("created_at")
            text = clean_html(p.get("cooked", ""))
            print(f"=== Post #{pnum} in Topic {tid} ({created}) ===")
            print(text[:1500])
            print("...\n")
            with open(f"topic_{tid}_post_{pnum}.txt", "w") as f:
                f.write(f"Topic {tid}: {data.get('title')}\nPost: #{pnum}\nDate: {created}\nURL: https://forum.moonwell.fi/t/{data.get('slug')}/{tid}/{pnum}\n\n{text}")

