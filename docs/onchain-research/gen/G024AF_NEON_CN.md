# G024AF Neon EVM

- 主网预期 chainId=245022934；尝试免费公共端点 `neon-evm-rpc.publicnode.com`。
- 原窗口 UNKNOWN：首个 `eth_chainId` 请求 HTTP 404，未取得 snapshot、timestamp 或区块范围。
- 本次请求 1；累计请求 1；ledger 2 行（唯一 pre / post），HTTP404错误记录有证，本次无body，raw SHA未证。
- 未把 RPC error 当成空数据；未换端点/IP，未做候选、receipt 或费用采样。
- 事件、闭环、route、net、infra、native identity 和覆盖均 UNKNOWN；closed fixture NOT_TESTED，WETH/native NOT_VALIDATED。
- G015 NOT_RATED；证据在外置 `gen/g024af/neon/`。
