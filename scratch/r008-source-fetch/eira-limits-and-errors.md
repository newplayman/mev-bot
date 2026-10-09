# Limits and errors

> What each plan includes and the exact response a client sees when a limit is reached.

Source: https://eiranodes.dev/docs/limits-and-errors

## Plans

Prices are prepaid per period in USDG on Robinhood Chain, the only stablecoin on the chain: the exact amount
to the treasury address from a wallet linked in the Telegram bot [@eiranodes_bot](https://t.me/eiranodes_bot).
Plan decision of 18 September 2026.

### Starter

| Item | Value |
|---|---|
| Price | $250 / month |
| JSON-RPC node | HTTPS and WSS, data at the CONFIRMED level |
| Pulse gRPC | not included |
| WebSocket connections | 2 |
| RPC rate | 50 requests per second |
| Source IP addresses | 1 |

### Pro

| Item | Value |
|---|---|
| Price | $2,000 / month |
| JSON-RPC node | HTTPS and WSS |
| Pulse gRPC | all levels: RECEIVED, PROCESSED, CONFIRMED |
| gRPC streams | 4, of which one at the RECEIVED level |
| WebSocket connections | 4 |
| RPC rate | 200 requests per second |
| Source IP addresses | 1 |

### Day pass

| Item | Value |
|---|---|
| Price | $200 for 24 hours |
| Contents | everything in Pro |
| JSON-RPC node | HTTPS and WSS |
| Pulse gRPC | all levels: RECEIVED, PROCESSED, CONFIRMED |
| gRPC streams | 4, of which one at the RECEIVED level |
| WebSocket connections | 4 |
| RPC rate | 200 requests per second |
| Source IP addresses | 1 |

### Week pass

| Item | Value |
|---|---|
| Price | $900 for 7 days |
| Contents | everything in Pro |
| JSON-RPC node | HTTPS and WSS |
| Pulse gRPC | all levels: RECEIVED, PROCESSED, CONFIRMED |
| gRPC streams | 4, of which one at the RECEIVED level |
| WebSocket connections | 4 |
| RPC rate | 200 requests per second |
| Source IP addresses | 1 |

The passes are sold in the bot and by resellers and run from the moment they are activated: 24 hours for the day
pass, 7 days for the week pass. A pass and Pro are the same access, so paid time carries over between them.

### Dedicated

| Item | Value |
|---|---|
| Price | from $8 000 / month |
| Contents | infrastructure dedicated to one client |
| Limits | by agreement |
| Source IP addresses | by agreement |

### Trial

| Item | Value |
|---|---|
| Price | 2 hours, by invitation: a reseller or we issue it for your IP |
| Pulse gRPC | all three levels, in the one stream |
| gRPC streams | 1 |
| WebSocket connections | 1 |
| RPC rate | 10 requests per second |
| Source IP addresses | 1 |

## Shared rules

- `eth_getLogs`: at most 10 000 blocks and 5 000 logs per request, at most 10 requests per 10 s per client,
  at most 2 concurrent node-wide.
- Method families `debug_`, `trace_`, `admin_`, `txpool_`, `miner_`, `engine_`, `reth_`, `ots_`, `rpc_` are
  closed.
- Request body at most 16 KB.
- Pulse: 64 named filters and 4096 addresses and topics per subscription; account updates on up to 2 streams and
  for up to 256 accounts per plan.
- History roughly one week deep; the node is fast, not an archive.
- Access is personal to the registered IPs. Retransmitting, restreaming, proxying or reselling the Pulse
  stream or the RPC responses to third parties, in any format, is not allowed; it ends the access without
  refund. Resellers sell access, not data: their clients connect to Eira directly with their own IPs.

## Eira Send over HTTP

[Eira Send over HTTP](/docs/send-http) is free and limited per API key, not per plan. A paid plan raises the limits of
the key on the same account, and the plan's registered address can send without a key. Limits count sent
transactions at each entry; repeats of the same signed transaction within 30 s and the read calls do not count.

| Limit | Free key | Key with a paid plan | Paid plan's address, no key |
|---|---|---|---|
| Sustained rate | 2 per second, 20 per 10 s | 5 per second, 50 per 10 s | 20 per second, 200 per 10 s |
| Burst | up to 5 in one second | up to 10 in one second | up to 40 in one second |
| Daily | 20,000 per 24 hours | 200,000 per 24 hours | 200,000 per 24 hours |
| Per source IP, all requests | 20 per second | 20 per second | none |
| Request body | 32 KB | 32 KB | 32 KB |

The free tier shares a common capacity; when it is full, requests answer HTTP 429 with `free tier busy, retry`. The
error responses of the endpoint are listed in [Eira Send over HTTP](/docs/send-http).

## Errors

| Condition | Status | Body or message |
|---|---|---|
| More streams than the plan allows | gRPC `RESOURCE_EXHAUSTED` | `connection limit reached` |
| Client queue full: 4096 events (65,536 on streams with `accounts` or `from_block`) or 16 MiB | gRPC `RESOURCE_EXHAUSTED` | `slow consumer: bounded queue exhausted; reconcile via RPC` |
| A second stream at the RECEIVED level | gRPC `RESOURCE_EXHAUSTED` | `one RECEIVED stream per plan` |
| More streams with account updates than the plan allows | gRPC `RESOURCE_EXHAUSTED` | `2 streams with accounts per plan` |
| More watched accounts than the plan allows | gRPC `RESOURCE_EXHAUSTED` | `256 watched accounts per plan` |
| More than 64 named filters | gRPC `INVALID_ARGUMENT` | `at most 64 named filters` |
| More than 4096 addresses and topics in a subscription | gRPC `INVALID_ARGUMENT` | `at most 4096 addresses and topics across filters` |
| More than 16 `LogFilter`s in one filter | gRPC `INVALID_ARGUMENT` | `at most 16 log conditions per filter` |
| A topic that is not 32 raw bytes | gRPC `INVALID_ARGUMENT` | `topics must be raw 32 bytes` |
| The same filter name in two maps | gRPC `INVALID_ARGUMENT` | `filter names must be unique across transactions, transaction_statuses and accounts` |
| A `sender` filter at RECEIVED | gRPC `INVALID_ARGUMENT` | `sender filters are served at PROCESSED and CONFIRMED; at RECEIVED, recover the signer from raw_tx` |
| `raw` at PROCESSED or CONFIRMED | gRPC `INVALID_ARGUMENT` | `raw is a RECEIVED stream` |
| `slim` at PROCESSED or CONFIRMED | gRPC `INVALID_ARGUMENT` | `slim applies to RECEIVED` |
| `accounts` at RECEIVED | gRPC `INVALID_ARGUMENT` | `account updates are delivered at PROCESSED or CONFIRMED` |
| An account filter without accounts | gRPC `INVALID_ARGUMENT` | `each account filter needs at least one account` |
| More than 64 named account filters | gRPC `INVALID_ARGUMENT` | `at most 64 named account filters` |
| More than 4096 accounts or 4096 storage slots in a subscription | gRPC `INVALID_ARGUMENT` | `at most 4096 accounts per stream`, `at most 4096 storage slots per stream` |
| An account that is not 20 raw bytes, a slot that is not 32 raw bytes | gRPC `INVALID_ARGUMENT` | `accounts must be raw 20 bytes`, `storage slots must be raw 32 bytes` |
| A system account that is not available for account updates | gRPC `PERMISSION_DENIED` | `account 0x… is not available for account updates` |
| An address that is not 20 raw bytes | gRPC `INVALID_ARGUMENT` | `addresses must be raw 20 bytes` |
| A filter name outside 1–64 bytes | gRPC `INVALID_ARGUMENT` | `filter names must be 1..64 bytes` |
| A transaction hash that is not 32 raw bytes | gRPC `INVALID_ARGUMENT` | `transaction hash must be raw 32 bytes` |
| First request is not `replace` | gRPC `INVALID_ARGUMENT` | `first request must replace subscription` |
| No subscription within 5 s of opening the stream | gRPC `DEADLINE_EXCEEDED` | `initial subscription required within 5s` |
| RPC rate of the plan exceeded | HTTP 429, `retry-after: 1`, or `retry-after: 5` for a ten-second window | `{"jsonrpc":"2.0","error":{"code":-32005,"message":"rate limited"},"id":null}` |
| More than 10 `eth_getLogs` per 10 s | HTTP 429, `retry-after: 5` | `{"jsonrpc":"2.0","error":{"code":-32005,"message":"eth_getLogs rate limited: 10 per 10 s"},"id":null}` |
| More than 2 concurrent `eth_getLogs` node-wide | HTTP 503 after waiting up to 1 s | `{"jsonrpc":"2.0","error":{"code":-32005,"message":"eth_getLogs busy, retry"},"id":null}` |
| `eth_getLogs` range over 10 000 blocks | HTTP 200, JSON-RPC error `-32602` | `query exceeds max block range 10000` |
| `eth_getLogs` result over 5 000 logs | HTTP 200, JSON-RPC error `-32602` | `query exceeds max results 5000, retry with the range <from>-<to>` |
| A closed method family | HTTP 403 | `{"jsonrpc":"2.0","error":{"code":-32601,"message":"method not available on fast endpoint"},"id":null}` |
| Request body over 16 KB | HTTP 413 | `{"jsonrpc":"2.0","error":{"code":-32600,"message":"request too large"},"id":null}` |
| Source IP not on the allowlist | TCP reset right after connecting | none; add or replace the address in the bot |

A connection that is reset right after it opens, before any TLS handshake or gRPC response, means the source address
is not on the allowlist. Add or
replace the address in the bot [@eiranodes_bot](https://t.me/eiranodes_bot); outbound NAT or a new instance
changes the address a bot connects from.

## Behaviour on a limit

A gRPC stream closed with `RESOURCE_EXHAUSTED` can be reopened immediately; resume it with `from_block` (see
[resume after a reconnect](/docs/pulse#resume-after-a-reconnect)) or reconcile what you missed through `PROCESSED`
events or the JSON-RPC node. On HTTP 429, wait the number of seconds in the `retry-after` header.
On HTTP 503 from `eth_getLogs`, retry: the cap is on concurrency, not on the request itself. A `-32602` error
arrives with HTTP 200, so check the JSON-RPC error field and not only the status code; on
`query exceeds max results 5000` the message carries the block range to retry with.
