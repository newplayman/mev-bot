# Eira Send over HTTP

> Free JSON-RPC endpoint for signed Robinhood Chain transactions: entries, API keys, sending from a paid plan's address, methods, examples, limits and errors.

Source: https://eiranodes.dev/docs/send-http · Updated 2026-09-25

Eira Send over HTTP accepts client-signed Robinhood Chain transactions as JSON-RPC 2.0 at `https://send.eiranodes.dev`
and at three per-zone entries (see Entries below). It is free: sign in with Telegram, create an API key and send.
No plan and no registered IP address are needed. On a paid plan, the plan's registered address can send without a key.
Eira never holds private keys; the endpoints accept signed transactions only.

## Get an API key

- In the [customer account](https://eiranodes.dev/account): sign in with Telegram, open **Eira Send** and select
  **Create key**.
- In the Telegram bot [@eiranodes_bot](https://t.me/eiranodes_bot): open the menu and choose **Send API key**.

One key per account. A key is `es_` followed by 32 letters and digits.

| Action | Effect |
|---|---|
| Rotate | Issues a new key. The old key stops working immediately |
| Revoke | Disables the key |

Keys can be blocked for abuse.

## Paid plans: send without a key

A request from the IPv4 address registered for an active paid plan (not a trial) is counted to that plan, with or
without a key. A key in the path or the header is then ignored, and the limits of the plan's address apply (see
Limits below). Addresses are managed in the bot; a change takes effect within a minute. When the paid period ends,
the address needs a key again.

## Entries

| Entry | Use it |
|---|---|
| `https://send.eiranodes.dev` | From anywhere. The default |
| `https://send-use2-az1.eiranodes.dev` | From a server in AWS us-east-2, availability zone ID `use2-az1` |
| `https://send-use2-az2.eiranodes.dev` | From a server in AWS us-east-2, availability zone ID `use2-az2` |
| `https://send-use2-az3.eiranodes.dev` | From a server in AWS us-east-2, availability zone ID `use2-az3` |

All entries take the same keys, methods and paths. Send each transaction to one entry: once an entry has submitted a
transaction, the other entries answer later copies of it with `-32006` for 30 s instead of submitting it again. the examples on this page use `send.eiranodes.dev`, and any entry
works in its place. Every answer carries the header `X-Eira-Entry` with the entry's name (`main`, `use2-az1`,
`use2-az2` or `use2-az3`).

### Choose an entry

AWS shuffles zone names such as `us-east-2a` between accounts, so match on the zone ID, which is the same for
everyone. On the server that sends:

```bash title="The server's availability zone ID (EC2 instance metadata)"
TOKEN=$(curl -s -X PUT http://169.254.169.254/latest/api/token -H "X-aws-ec2-metadata-token-ttl-seconds: 60")
curl -s -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/placement/availability-zone-id
```

- `use2-az1`, `use2-az2` or `use2-az3`: use that zone's entry.
- Not on EC2, or another region: measure the entries from the server and keep the fastest. The code below does that at
  startup; run it again when the bot moves to another server.

```python title="Python: pick the fastest entry"
import statistics, time, httpx

ENTRIES = [
    "https://send.eiranodes.dev",
    "https://send-use2-az1.eiranodes.dev",
    "https://send-use2-az2.eiranodes.dev",
    "https://send-use2-az3.eiranodes.dev",
]

def fastest_entry(rounds: int = 7) -> str:
    best = None
    for entry in ENTRIES:
        try:
            with httpx.Client(http2=True, timeout=5) as client:
                client.get(entry + "/ping")  # opens the connection, not timed
                samples = []
                for _ in range(rounds):
                    start = time.perf_counter()
                    client.get(entry + "/ping")
                    samples.append(time.perf_counter() - start)
        except httpx.HTTPError:
            continue
        median = statistics.median(samples)
        if best is None or median < best[0]:
            best = (median, entry)
    return best[1] if best else ENTRIES[0]
```

```javascript title="Node.js: pick the fastest entry"
const ENTRIES = [
  "https://send.eiranodes.dev",
  "https://send-use2-az1.eiranodes.dev",
  "https://send-use2-az2.eiranodes.dev",
  "https://send-use2-az3.eiranodes.dev",
];

async function fastestEntry(rounds = 7) {
  let best = null;
  for (const entry of ENTRIES) {
    try {
      await (await fetch(`${entry}/ping`)).text(); // opens the connection, not timed
      const samples = [];
      for (let i = 0; i < rounds; i++) {
        const start = performance.now();
        await (await fetch(`${entry}/ping`)).text();
        samples.push(performance.now() - start);
      }
      samples.sort((a, b) => a - b);
      const median = samples[samples.length >> 1];
      if (!best || median < best.median) best = { entry, median };
    } catch {}
  }
  return best ? best.entry : ENTRIES[0];
}
```

Then send to the chosen entry and keep its connection warm, as shown in Keep the connection warm below.

## Endpoint

| Form | Request |
|---|---|
| Key in the path | `POST https://send.eiranodes.dev/<API_KEY>` |
| Key in a header | `POST https://send.eiranodes.dev/` with the header `X-Api-Key: <API_KEY>` |
| Paid plan, from its registered address | `POST https://send.eiranodes.dev/`, no key needed |

With the key in the path, the URL works as the RPC URL of ethers, viem or web3 for broadcasting.

- The body is one JSON-RPC 2.0 request, at most 32 KB. Batch requests, a JSON array, are refused with `-32600`.
- CORS is open to any origin and `OPTIONS` preflight requests are answered, so a browser dapp can call the endpoint.
- `GET https://send.eiranodes.dev/` returns a short plain-text pointer to this page.
- `GET https://send.eiranodes.dev/ping` answers `ok` without a key; use it to keep a connection open (see Keep the
  connection warm below).

## Methods

| Method | Params | Result |
|---|---|---|
| `eth_sendRawTransaction` | `[signedTxHex]` | Transaction hash |
| `eth_sendRawTransactionConditional` | `[signedTxHex, options]` | Transaction hash |
| `eth_sendRawTransactionSync` | `[signedTxHex]` or `[signedTxHex, timeoutMs]` | Transaction receipt once the chain has it |

`eth_chainId`, `eth_blockNumber` and `net_version` are also answered, because client libraries call them before
broadcasting. Any other method answers JSON-RPC error `-32601`, `method not found`. Take the nonce, gas and fees from
a Robinhood Chain JSON-RPC node, sign locally, then broadcast here.

`options` is the Arbitrum conditional options object, with the fields `knownAccounts`, `blockNumberMin`,
`blockNumberMax`, `timestampMin` and `timestampMax`. A transaction whose conditions do not hold is rejected by the
chain.

`eth_sendRawTransactionSync` holds the request open until the receipt is available. Give the HTTP client a timeout of
at least 10 s.

**Deduplication.** The same signed transaction sent twice to one entry within 30 s is submitted once, and both calls get
the same answer. Retrying a call with the same signed bytes does not submit the transaction a second time within that
window, and the repeat does not count against the limits.

## curl

`SIGNED_TX` holds the signed transaction as `0x`-prefixed hex; `EIRA_SEND_KEY` holds your key.

```bash title="Send a signed transaction"
curl -sS "https://send.eiranodes.dev/$EIRA_SEND_KEY" \
  -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"eth_sendRawTransaction","params":["'"$SIGNED_TX"'"]}'
```

The `result` field of the answer is the transaction hash.

```bash title="Key in a header, wait for the receipt"
curl -sS --max-time 15 https://send.eiranodes.dev/ \
  -H "X-Api-Key: $EIRA_SEND_KEY" \
  -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"eth_sendRawTransactionSync","params":["'"$SIGNED_TX"'"]}'
```

```bash title="Conditional: valid for the next 10 seconds"
MAX_TS=$(printf '0x%x' $(( $(date +%s) + 10 )))
curl -sS "https://send.eiranodes.dev/$EIRA_SEND_KEY" \
  -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"eth_sendRawTransactionConditional","params":["'"$SIGNED_TX"'",{"timestampMax":"'"$MAX_TS"'"}]}'
```

## ethers v6

The wallet reads the nonce, gas and fees from a Robinhood Chain JSON-RPC node; the Send URL only broadcasts.

```javascript title="ethers v6"
import { JsonRpcProvider, Wallet } from "ethers";

// Nonce, gas and fees come from a Robinhood Chain JSON-RPC node.
const reader = new JsonRpcProvider(process.env.READ_RPC_URL);
const wallet = new Wallet(process.env.PRIVATE_KEY, reader);

// Broadcast only. batchMaxCount 1: one request per call, never a batch.
const sender = new JsonRpcProvider(process.env.EIRA_SEND_URL, 4663, {
  staticNetwork: true,
  batchMaxCount: 1,
});

const tx = await wallet.populateTransaction({ to: process.env.TO_ADDRESS, value: 0n });
const signed = await wallet.signTransaction(tx);
const response = await sender.broadcastTransaction(signed);
console.log(response.hash);

// Or wait for the receipt in the same call:
// const receipt = await sender.send("eth_sendRawTransactionSync", [signed]);
```

`EIRA_SEND_URL` is `https://send.eiranodes.dev/<API_KEY>`. Keep `batchMaxCount: 1`: by default ethers combines
concurrent calls into a batch request, and batches are refused.

## viem

```javascript title="viem"
import { createWalletClient, defineChain, http } from "viem";
import { privateKeyToAccount } from "viem/accounts";

const robinhood = defineChain({
  id: 4663,
  name: "Robinhood Chain",
  nativeCurrency: { name: "Ether", symbol: "ETH", decimals: 18 },
  rpcUrls: { default: { http: [process.env.READ_RPC_URL] } },
});
const account = privateKeyToAccount(process.env.PRIVATE_KEY);

// Nonce, gas and fees come from a Robinhood Chain JSON-RPC node.
const reader = createWalletClient({ account, chain: robinhood, transport: http(process.env.READ_RPC_URL) });
// Broadcast only, through Eira Send over HTTP.
const sender = createWalletClient({ transport: http(process.env.EIRA_SEND_URL) });

const request = await reader.prepareTransactionRequest({ to: process.env.TO_ADDRESS, value: 0n });
const serializedTransaction = await reader.signTransaction(request);
const hash = await sender.sendRawTransaction({ serializedTransaction });

// Or wait for the receipt:
// const receipt = await sender.sendRawTransactionSync({ serializedTransaction });
```

## Keep the connection warm

A request on a new connection first waits for a DNS lookup, a TCP handshake and a TLS handshake. Measured from a
server in Chicago: 91 ms for a request on a new connection, 9 ms on an open one. Open the connection before you need
it and keep it open.

- Idle connections stay open for 300 s. HTTP/1.1 answers carry `Keep-Alive: timeout=300`. HTTP/2 is supported, and
  one HTTP/2 connection carries concurrent sends.
- `GET https://send.eiranodes.dev/ping` answers `200 ok`, on every entry. It needs no key and does not count against the
  key's limits; it counts toward the per-address limit of 20 requests per second.
- While idle, ping every 30 to 60 s. Use one client per process and reuse it for every send.
- A client that sends on a connection the server has already closed gets a connection error on that request. The
  ping keeps the connection open, so the send does not hit that error.

```python title="Python, httpx with HTTP/2"
import threading, time, httpx

URL = "https://send.eiranodes.dev/" + EIRA_SEND_KEY
client = httpx.Client(http2=True, timeout=15)  # pip install "httpx[http2]"

def keep_warm():
    while True:
        try:
            client.get("https://send.eiranodes.dev/ping")
        except httpx.HTTPError:
            pass
        time.sleep(30)

threading.Thread(target=keep_warm, daemon=True).start()

def send(signed_hex: str) -> str:
    r = client.post(URL, json={"jsonrpc": "2.0", "id": 1, "method": "eth_sendRawTransaction", "params": [signed_hex]})
    body = r.json()
    if "error" in body:
        raise RuntimeError(body["error"])
    return body["result"]
```

```javascript title="Node.js: fetch and viem"
import { Agent, setGlobalDispatcher } from "undici";

// fetch (and viem's http transport) pool connections in undici; keep idle sockets for 5 minutes
setGlobalDispatcher(new Agent({ keepAliveTimeout: 300_000, keepAliveMaxTimeout: 300_000 }));

setInterval(() => fetch("https://send.eiranodes.dev/ping").catch(() => {}), 30_000);
```

```javascript title="Node.js: ethers v6"
import https from "node:https";

// ethers v6 sends through Node's global HTTPS agent, whose idle sockets close after 5 s by default
https.globalAgent = new https.Agent({ keepAlive: true, timeout: 300_000 });

setInterval(() => sender.send("eth_chainId", []).catch(() => {}), 30_000); // sender from the ethers example
```

```go title="Go"
client := &http.Client{
	Timeout: 15 * time.Second,
	Transport: &http.Transport{ForceAttemptHTTP2: true, IdleConnTimeout: 5 * time.Minute},
}
go func() {
	for range time.Tick(30 * time.Second) {
		if r, err := client.Get("https://send.eiranodes.dev/ping"); err == nil {
			io.Copy(io.Discard, r.Body)
			r.Body.Close()
		}
	}
}()
```

With ethers, a ping through `eth_chainId` works as well: the entry answers it itself, and it counts only toward the
per-address limit.

## Limits

Limits count sent transactions per API key, or per plan for requests from a paid plan's address, at each entry.
Repeats of the same signed transaction within 30 s, `eth_chainId`, `eth_blockNumber`, `net_version` and `/ping` do not
count.

| Limit | Free key | Key with a paid plan | Paid plan's address, no key |
|---|---|---|---|
| Sustained rate | 2 per second, 20 per 10 s | 5 per second, 50 per 10 s | 20 per second, 200 per 10 s |
| Burst | up to 5 in one second | up to 10 in one second | up to 40 in one second |
| Daily | 20,000 per 24 hours | 200,000 per 24 hours | 200,000 per 24 hours |

- Per source IP, across all keys: 20 requests per second, every request counted. A paid plan's address has no such
  limit.
- The free tier shares a common capacity. When it is full, requests answer HTTP 429 with `free tier busy, retry`.
- A paid plan from the [pricing page](/pricing) applies its limits to the key of the same account.
- Request body at most 32 KB.

## Errors

Errors from the endpoint carry an HTTP status and a JSON-RPC error with `id` null, except the last three rows below,
which answer the request's `id`:

```json title="Rate limit"
{"jsonrpc":"2.0","error":{"code":-32005,"message":"rate limited"},"id":null}
```

| Condition | Status | Code and message | Next step |
|---|---|---|---|
| No key in the path or header | HTTP 401 | `-32001` `missing API key` | Add the key |
| Key not valid | HTTP 401 | `-32001` `invalid API key` | Check the key in the account or the bot |
| Key blocked | HTTP 403 | `-32003` `API key blocked` | Contact [Eira](https://t.me/eiranodes_bot) |
| Rate limit reached | HTTP 429, `Retry-After: 1` or `5` | `-32005` `rate limited` | Wait the seconds in `Retry-After` |
| Daily limit reached | HTTP 429, `Retry-After: 3600` | `-32005` `daily limit reached` | Wait the seconds in `Retry-After` |
| Free tier capacity full | HTTP 429, `Retry-After: 1` | `-32005` `free tier busy, retry` | Retry after a second |
| Body over 32 KB | HTTP 413 | `-32600` `request too large` | — |
| Nothing was submitted (a short burst of load) | HTTP 200 | `-32005` `no idle upstream connection; not sent, retry` | Retry at once: the transaction was not submitted |
| Outcome unknown | HTTP 200 | `-32000` `one or more routes have an uncertain outcome; reconcile hash, no automatic retry` | Look the hash up before sending again |
| Another entry already submitted this transaction (within 30 s) | HTTP 200 | `-32006` `already submitted through another Eira Send entry; not sent again` | Nothing to do: the first entry's submission stands |

- A blocked source address has its connection closed before any answer. Contact [Eira](https://t.me/eiranodes_bot).
- A batch request, a JSON array body, answers JSON-RPC error `-32600`.
- A method other than the three above answers JSON-RPC error `-32601`, `method not found`.
- An HTTP method other than `POST`, `OPTIONS` or `GET` answers HTTP 405.

Errors returned by the chain, such as nonce too low or insufficient funds, come back unchanged as JSON-RPC errors with
HTTP 200. Read the `error` field of the answer, not only the HTTP status.

## Keep your key private

The key authorizes requests against your account's limits. Keep it out of public repositories, logs and shared
screenshots. A key in a public web page can be copied by any visitor. If a key leaks, rotate it in the
[customer account](https://eiranodes.dev/account) or the bot: the old key stops working immediately.
