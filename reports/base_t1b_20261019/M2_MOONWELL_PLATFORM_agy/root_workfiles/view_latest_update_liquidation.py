with open("topic_1772_post_87.txt", "r") as f:
    text = f.read()
# find Liquidations in text
idx = text.find("Liquidations")
if idx != -1:
    print(text[idx:idx+2000])
else:
    print(text[2000:4000])
