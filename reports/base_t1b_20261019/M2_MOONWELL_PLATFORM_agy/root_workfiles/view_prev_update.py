with open("topic_1772_post_86.txt", "r") as f:
    text = f.read()
idx = text.find("Liquidations")
if idx != -1:
    print(text[idx:idx+1500])
else:
    print(text[:1500])
