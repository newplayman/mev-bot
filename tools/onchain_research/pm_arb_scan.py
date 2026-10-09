#!/usr/bin/env python3
"""Polymarket structural-arbitrage scanner. STRICTLY READ-ONLY: public Gamma + CLOB
endpoints only, no auth, no signing, no orders. stdlib only.

Types (all use resting orders only, depth-walked, per-leg taker fee from market feeSchedule):
  MERGE   binary: buy YES ask + NO ask < 1, merge -> 1 pUSD  (instant capital return)
  SPLIT   binary: split 1 pUSD -> YES+NO, sell both at bids > 1 (instant)
  NR_YES  negRisk event (non-augmented): buy YES ask of ALL outcomes < 1  (CAPITAL_LOCK until resolution)
  NR_CONV negRisk: buy NO ask of all n outcomes, NegRiskAdapter.convertPositions -> (n-1) collateral (instant)
  NR_MINT negRisk: buy NO_i, convert (k=1 -> YES of every other outcome, no collateral), sell those YES at bids (instant)
Fee: fee = shares * rate * (p*(1-p))**exponent  (market.feeSchedule; docs.polymarket.com/trading/fees). Adapter feeBips = UNKNOWN (assumed 0).
Usage:
  pm_arb_scan.py --out DIR --duration SEC --interval 60 [--pidfile F]
  pm_arb_scan.py --show SLUG_SUBSTR [...]      # hand-verify: print book tops + sums
  pm_arb_scan.py --analyze DIR                 # persistence/distribution stats from JSONL
"""
import urllib.parse, argparse, json, os, sys, time, gzip, urllib.request, urllib.error, glob, signal
from collections import defaultdict

GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
UA = {"User-Agent": "research-readonly/1.0", "Accept-Encoding": "gzip"}
MIN_NET = 0.01  # analysis counts only opportunities with net >= $0.01


def http(url, body=None, tries=6):
    delay = 2.0
    for i in range(tries):
        try:
            h = dict(UA)
            data = None
            if body is not None:
                data = json.dumps(body).encode()
                h["Content-Type"] = "application/json"
            req = urllib.request.Request(url, data=data, headers=h)
            with urllib.request.urlopen(req, timeout=40) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                time.sleep(delay); delay = min(delay * 2, 60); continue
            raise
        except Exception:
            time.sleep(delay); delay = min(delay * 2, 60)
    raise RuntimeError("http failed: " + url)


def enumerate_events():
    evs, cur = [], None
    while True:
        u = f"{GAMMA}/events/keyset?limit=100&active=true&closed=false" + (("&after_cursor=" + urllib.parse.quote(cur)) if cur else "")
        d = http(u)
        evs.extend(d.get("events") or [])
        cur = d.get("next_cursor")
        page = d.get("events") or []
        if not cur or not page or len(evs) > 60000: break
        if all(float(e.get("volume24hr") or 0) <= 0 for e in page): break  # ordered by 24h volume desc: rest is idle
        time.sleep(0.15)
    return evs


MIN_LIQ = 500.0  # universe filter: market liquidityClob >= this (UNIVERSE LIMITATION, see report)


def mk_market(m, ev):
    try:
        toks = json.loads(m.get("clobTokenIds") or "[]")
        outs = json.loads(m.get("outcomes") or "[]")
    except Exception:
        return None
    if len(toks) != 2 or not m.get("enableOrderBook") or m.get("closed") or not m.get("acceptingOrders"):
        return None
    if not m.get("active", True):
        return None
    if float(m.get("liquidityClob") or 0) < MIN_LIQ:
        return None
    fs = m.get("feeSchedule") or {}
    fee = (float(fs.get("rate", 0)), float(fs.get("exponent", 1))) if m.get("feesEnabled") and fs else (0.0, 1.0)
    tags = ev.get("tags") or []
    cat = tags[0].get("label") if tags and isinstance(tags[0], dict) else None
    return dict(cid=m["conditionId"], slug=m.get("slug"), q=m.get("question"), yes=toks[0], no=toks[1],
                fee=fee, feeType=m.get("feeType"), minsz=float(m.get("orderMinSize") or 5),
                negRisk=bool(m.get("negRisk")), ev=ev.get("slug"), cat=cat or m.get("feeType") or "?",
                outcomes=outs, prices=m.get("outcomePrices"))


def build_universe(evs):
    mkts, events = [], {}
    for ev in evs:
        ms = ev.get("markets") or []
        good = [x for x in (mk_market(m, ev) for m in ms) if x]
        mkts.extend(good)
        if ev.get("negRisk") and good:
            ok = True  # non-tradable siblings must be closed with Yes~0, else set not provably exhaustive
            for m in ms:
                if mk_market(m, ev): continue
                try:
                    yp = float(json.loads(m.get("outcomePrices") or "[0,1]")[0])
                except Exception:
                    yp = 1.0
                if not (m.get("closed") and yp < 0.01):
                    ok = False
            events[ev["slug"]] = dict(markets=good, aug=bool(ev.get("negRiskAugmented")),
                                      other=any(m.get("negRiskOther") for m in ms), ok=ok)
    return mkts, events


def fetch_books(token_ids, workers=8):
    from concurrent.futures import ThreadPoolExecutor
    chunks = [token_ids[i:i + 400] for i in range(0, len(token_ids), 400)]

    def one(chunk):
        return http(f"{CLOB}/books", [{"token_id": t} for t in chunk])
    books = {}
    with ThreadPoolExecutor(workers) as ex:
        for res in ex.map(one, chunks):
            for b in res:
                bids = sorted(((float(x["price"]), float(x["size"])) for x in b.get("bids", [])), reverse=True)
                asks = sorted((float(x["price"]), float(x["size"])) for x in b.get("asks", []))
                books[b["asset_id"]] = (bids, asks)
    return books


def feef(p, fee):
    r, e = fee
    return r * (p * (1 - p)) ** e if r else 0.0


def walk(legs, const, use_fee, minsz):
    """legs: [(levels[(price,size)] best-first, 'buy'|'sell', fee)]. Per-set marginal =
    const + sum(sell: p-fee ; buy: -(p+fee)). Returns (sets, profit, capital_out, top_marginal)."""
    if any(not l[0] for l in legs): return 0.0, 0.0, 0.0, None
    ptr = [0] * len(legs); used = [0.0] * len(legs)
    sets = profit = cap = 0.0; top = None
    while True:
        m = const; step = float("inf"); capm = 0.0
        for k, (lv, side, fee) in enumerate(legs):
            if ptr[k] >= len(lv): return _fin(sets, profit, cap, top, minsz)
            p, s = lv[ptr[k]]; rem = s - used[k]
            f = feef(p, fee) if use_fee else 0.0
            if side == "buy": m -= p + f; capm += p + f
            else: m += p - f
            step = min(step, rem)
        if top is None: top = m
        if m <= 1e-9: break
        sets += step; profit += m * step; cap += capm * step
        for k, (lv, side, fee) in enumerate(legs):
            used[k] += step
            if used[k] >= lv[ptr[k]][1] - 1e-9: ptr[k] += 1; used[k] = 0.0
    return _fin(sets, profit, cap, top, minsz)


def _fin(sets, profit, cap, top, minsz):
    if sets < minsz: return 0.0, 0.0, 0.0, top
    return sets, profit, cap, top


def evaluate(mkts, events, books):
    opps = []
    edges = defaultdict(list)

    def rec(typ, key, legs_info, const, minsz, cat, lock, slug, n=None):
        gs, gp, gc, gtop = walk(legs_info, const, False, minsz)
        ns, npf, nc, ntop = walk(legs_info, const, True, minsz)
        if gtop is not None: edges[typ].append(gtop)
        if gp > 0 or npf > 0:
            cap = nc if ns else gc
            if typ == "SPLIT": cap = (ns if ns else gs) * 1.0
            opps.append(dict(type=typ, key=key, slug=slug, cat=cat, lock=lock, n=n,
                             gross_sets=round(gs, 2), gross=round(gp, 4),
                             net_sets=round(ns, 2), net=round(npf, 4), capital=round(cap, 4),
                             top_gross=round(gtop, 5) if gtop is not None else None,
                             top_net=round(ntop, 5) if ntop is not None else None))

    for m in mkts:
        by, ay = books.get(m["yes"], ([], [])); bn, an = books.get(m["no"], ([], []))
        if ay and an:
            rec("MERGE", m["cid"], [(ay, "buy", m["fee"]), (an, "buy", m["fee"])], 1.0, m["minsz"], m["cat"], False, m["slug"])
        if by and bn:
            rec("SPLIT", m["cid"], [(by, "sell", m["fee"]), (bn, "sell", m["fee"])], -1.0, m["minsz"], m["cat"], False, m["slug"])
    for es, ev in events.items():
        ms = ev["markets"]; n = len(ms)
        if n < 2 or not ev["ok"]: continue
        bk = [(books.get(m["yes"], ([], [])), books.get(m["no"], ([], []))) for m in ms]
        minsz = max(m["minsz"] for m in ms); cat = ms[0]["cat"]
        aug = ev["aug"] or ev["other"]
        if not aug and all(y[1] for y, _ in bk):
            rec("NR_YES", es, [(y[1], "buy", m["fee"]) for (y, _), m in zip(bk, ms)], 1.0, minsz, cat, True, es, n)
        if all(no[1] for _, no in bk):
            rec("NR_CONV" + ("_AUG" if aug else ""), es, [(no[1], "buy", m["fee"]) for (_, no), m in zip(bk, ms)], float(n - 1), minsz, cat, False, es, n)
        best = None
        for i, m in enumerate(ms):
            if not bk[i][1][1]: continue
            if not all(bk[j][0][0] for j in range(n) if j != i): continue
            legs = [(bk[i][1][1], "buy", m["fee"])] + [(bk[j][0][0], "sell", ms[j]["fee"]) for j in range(n) if j != i]
            _, _, _, gtop = walk(legs, 0.0, False, minsz)
            if gtop is None: continue
            if best is None or gtop > best[0]: best = (gtop, i, legs)
        if best:
            _, i, legs = best
            rec("NR_MINT" + ("_AUG" if aug else ""), es + "#" + ms[i]["slug"], legs, 0.0, minsz, cat, False, es, n)
    return opps, edges


def pct(a, q):
    if not a: return None
    a = sorted(a); return a[min(len(a) - 1, int(q * len(a)))]


def run(args):
    os.makedirs(args.out, exist_ok=True)
    if args.pidfile:
        open(args.pidfile, "w").write(str(os.getpid()))
    stop = [False]
    signal.signal(signal.SIGTERM, lambda *a: stop.__setitem__(0, True))
    signal.signal(signal.SIGINT, lambda *a: stop.__setitem__(0, True))
    t_end = time.time() + args.duration
    path = os.path.join(args.out, f"snap_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.jsonl")
    f = open(path, "a", buffering=1)
    n = 0; mkts = events = toks = None
    while not stop[0] and time.time() < t_end:
        t0 = time.time()
        try:
            if mkts is None or n % args.refresh == 0:
                mkts, events = build_universe(enumerate_events())
                order, seen = [], set()
                for ev in events.values():
                    for m in ev["markets"]:
                        for t in (m["yes"], m["no"]):
                            if t not in seen: seen.add(t); order.append(t)
                for m in mkts:
                    for t in (m["yes"], m["no"]):
                        if t not in seen: seen.add(t); order.append(t)
                toks = order
            tb = time.time()
            books = fetch_books(toks)
            t1 = time.time()
            opps, edges = evaluate(mkts, events, books)
            f.write(json.dumps(dict(kind="snap", ts=round(tb, 2), t_fetch=round(t1 - tb, 1), n_mkts=len(mkts),
                                    n_events=len(events), n_books=len(books), opps=opps,
                                    edge_stats={k: dict(n=len(v), max=max(v), p50=pct(v, .5), n_pos=sum(1 for x in v if x > 0)) for k, v in edges.items()})) + "\n")
        except Exception as e:
            f.write(json.dumps(dict(kind="err", ts=time.time(), err=repr(e))) + "\n")
        n += 1
        if args.max_snaps and n >= args.max_snaps: break
        sl = args.interval - (time.time() - t0)
        while sl > 0 and not stop[0]:
            time.sleep(min(sl, 1)); sl -= 1
    if args.pidfile and os.path.exists(args.pidfile): os.remove(args.pidfile)
    print("done", n, "snapshots ->", path)


def show(args):
    mkts, events = build_universe(enumerate_events())
    for sub in args.show:
        ms = [m for m in mkts if sub in (m["slug"] or "") or sub == m["ev"]]
        for m in ms[:6]:
            bk = fetch_books([m["yes"], m["no"]])
            by, ay = bk[m["yes"]]; bn, an = bk[m["no"]]
            print(f'{m["slug"]} fee={m["fee"]} min={m["minsz"]} negRisk={m["negRisk"]}')
            print(" YES bid", by[:1], "ask", ay[:1], "| NO bid", bn[:1], "ask", an[:1])
            if ay and an: print("  askY+askN =", round(ay[0][0] + an[0][0], 4))
            if by and bn: print("  bidY+bidN =", round(by[0][0] + bn[0][0], 4))
        ev = events.get(sub)
        if ev:
            books = fetch_books([t for m in ev["markets"] for t in (m["yes"], m["no"])])
            sy = sum(books[m["yes"]][1][0][0] for m in ev["markets"] if books[m["yes"]][1])
            sby = sum(books[m["yes"]][0][0][0] for m in ev["markets"] if books[m["yes"]][0])
            sn = sum(books[m["no"]][1][0][0] for m in ev["markets"] if books[m["no"]][1])
            nn = len(ev["markets"])
            print(f"EVENT {sub} n={nn} aug={ev['aug']} other={ev['other']} ok={ev['ok']} sumYESask={sy:.4f} sumYESbid={sby:.4f} sumNOask={sn:.4f} (n-1={nn-1})")
            o, _ = evaluate(mkts, {sub: ev}, books)
            print("  scanner event opps:", o if o else "none")


def analyze(args):
    snaps = []
    for p in sorted(glob.glob(os.path.join(args.analyze, "snap_*.jsonl"))):
        for line in open(p):
            try: d = json.loads(line)
            except Exception: continue
            if d.get("kind") == "snap": snaps.append(d)
    snaps.sort(key=lambda d: d["ts"])
    out = dict(n_snaps=len(snaps))
    if snaps:
        ts = [d["ts"] for d in snaps]; gaps = [b - a for a, b in zip(ts, ts[1:])]
        out.update(t0=time.strftime("%FT%TZ", time.gmtime(ts[0])), t1=time.strftime("%FT%TZ", time.gmtime(ts[-1])),
                   median_interval_s=pct(gaps, .5), n_mkts=snaps[-1]["n_mkts"], n_events=snaps[-1]["n_events"],
                   median_fetch_s=pct([d["t_fetch"] for d in snaps], .5))
    bytype = defaultdict(list)
    for si, d in enumerate(snaps):
        for o in d["opps"]:
            if o["net"] >= MIN_NET: bytype[o["type"]].append((si, o))
    res = {}
    for typ, lst in bytype.items():
        keys = defaultdict(list)
        for si, o in lst: keys[o["key"]].append((si, o))
        runs = []
        for k, v in keys.items():
            cur = 1
            for (a, _), (b, _) in zip(v, v[1:]):
                if b == a + 1: cur += 1
                else: runs.append(cur); cur = 1
            runs.append(cur)
        nets = [o["net"] for _, o in lst]; grs = [o["gross"] for _, o in lst]
        sz = [o["net_sets"] for _, o in lst]; capv = [o["capital"] for _, o in lst]
        kbest = {k: max(o["net"] for _, o in v) for k, v in keys.items()}
        cats = defaultdict(int)
        for k, v in keys.items(): cats[v[0][1]["cat"]] += 1
        top = sorted(kbest.items(), key=lambda x: -x[1])[:10]
        cap_top = {k: max(o["capital"] for _, o in keys[k]) for k, _ in top}
        res[typ] = dict(obs=len(lst), distinct_keys=len(keys), snapshots_with_any=len({si for si, _ in lst}),
                        net_p50=pct(nets, .5), net_p90=pct(nets, .9), net_max=max(nets),
                        gross_p50=pct(grs, .5), gross_p90=pct(grs, .9), gross_max=max(grs),
                        sets_p50=pct(sz, .5), sets_p90=pct(sz, .9), sets_max=max(sz),
                        capital_p50=pct(capv, .5), capital_p90=pct(capv, .9),
                        run_len_p50=pct(runs, .5), run_len_p90=pct(runs, .9), run_len_max=max(runs),
                        frac_runs_len1=round(sum(1 for r in runs if r == 1) / len(runs), 3),
                        categories=dict(sorted(cats.items(), key=lambda x: -x[1])[:8]),
                        top_keys=top, capital_for_top10_sum=round(sum(cap_top.values()), 2), lock=lst[0][1]["lock"])
    out["by_type_net_ge_0.01"] = res
    es = defaultdict(lambda: [0, 0.0])
    for d in snaps:
        for k, v in d["edge_stats"].items(): es[k][0] += v["n_pos"]; es[k][1] = max(es[k][1], v["max"])
    out["gross_top_of_book_positive_obs(before fee/min-size)"] = {k: dict(obs=v[0], max_top_gross_per_set=v[1]) for k, v in es.items()}
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out"); ap.add_argument("--duration", type=float, default=1800)
    ap.add_argument("--interval", type=float, default=60); ap.add_argument("--pidfile")
    ap.add_argument("--refresh", type=int, default=15, help="re-enumerate Gamma every N snapshots")
    ap.add_argument("--max-snaps", type=int, default=0)
    ap.add_argument("--show", nargs="+"); ap.add_argument("--analyze")
    a = ap.parse_args()
    if a.show: show(a)
    elif a.analyze: analyze(a)
    else: run(a)
