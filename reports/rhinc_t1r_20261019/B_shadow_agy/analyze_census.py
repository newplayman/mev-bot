import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "forward_shadow_census.jsonl")) as f:
    records = [json.loads(line) for line in f]

active = [r for r in records if r.get("borrow_shares", 0) > 0]
active.sort(key=lambda x: x.get("health_ratio") or 999.0)

print(f"Total census records: {len(records)}")
print(f"Total active debt positions: {len(active)}")

print("\nTop 15 lowest health ratio positions:")
for i, p in enumerate(active[:15]):
    borrower = p["borrower"]
    hr = p.get("health_ratio")
    debt_usd = p.get("debt_usd")
    col_usd = p.get("collateral_usd")
    pred = p.get("prediction") or {}
    t_star = pred.get("T_star")
    kind = pred.get("trigger_kind")
    print(f"  {i+1:2d}. {borrower} | HR: {hr} | Debt: ${debt_usd} | Col: ${col_usd} | Pred: {kind} (T*: {t_star})")

b_1_1 = len([p for p in active if (p.get("health_ratio") or 999) < 1.1])
b_1_2 = len([p for p in active if 1.1 <= (p.get("health_ratio") or 999) < 1.2])
b_1_5 = len([p for p in active if 1.2 <= (p.get("health_ratio") or 999) < 1.5])
b_2_0 = len([p for p in active if 1.5 <= (p.get("health_ratio") or 999) < 2.0])
b_gt2 = len([p for p in active if (p.get("health_ratio") or 999) >= 2.0])
print(f"\nHealth brackets: <1.1: {b_1_1}, 1.1-1.2: {b_1_2}, 1.2-1.5: {b_1_5}, 1.5-2.0: {b_2_0}, >=2.0: {b_gt2}")

dust = [p for p in active if p.get("debt_usd", 0) < 0.05]
print(f"Dust positions (<$0.05 debt): {len(dust)}")
