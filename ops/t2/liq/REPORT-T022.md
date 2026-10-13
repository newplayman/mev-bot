[DONE] T-022 只读诊断：确认 rh_official 403 根因与缺失 User-Agent 相符

- 目标机：`ip-172-31-17-139`。累计 8 次 RPC 只读调用，调用间隔 1.2 s；未打印凭证、签名、发送或写 journal。
- `rh_official`：`eth_blockNumber` 默认 UA → HTTP 403，正文 `error code: 1010`，29.9 ms；UA `rh-probe/1.0` → HTTP 200，19.2 ms；`eth_getTransactionByHash` 默认 UA → HTTP 403，正文 `error code: 1010`，17.0 ms。
- Alchemy（使用 bearer 文件引用）：blockNumber、transaction、receipt、pending、latest 均 HTTP 200；tx/receipt 为 null，pending/latest 为 `0x100`。凭证与长十六进制值均未输出。
- 结论：实测支持无 UA 被 rh_official 拒绝的假设；T-021 的 reconcile HTTPError 与此一致。详情及 C033c 修复、四组回归见 `ops/c2/liq/REPORT-C033.md`。
