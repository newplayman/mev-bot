[DONE] G1流诊断两轮部分接受：原压缩载荷恢复完成，G1⑤生产资格仍未通过。

最终二级判定见REPORT-G1-STREAM-SOURCE-DIAG-R2-ACCEPT.md。首轮报告及错误原证完整保留于DATA/g1-stream-source-diag-20261013/REPORT-G1-STREAM-SOURCE-DIAG.md，首验REJECT-1及反例见REPORT-G1-STREAM-SOURCE-DIAG-R1-ACCEPT.md，不再把首轮误判当当前结论。

- 两raw WS有限接收83+83帧、两个base.org WS405，四原始SHA匹配；现成Node Brotli按实际消费字节无损恢复完整166帧，0漏/重复，总解码2173837B。
- 1430笔raw tx本地RLP+Keccak可获取to/selector/txhash调用意图；有限记录无receipts/logs，canonical成功event/recvUTC/提前量UNKNOWN，没有链上RPC补证。
- 原“没有字段/必须全EVM/必须Alchemy”推论纠正；其他合法应用provider免费档UNKNOWN。官方raw用途与应用订阅分开，握手不等生产应用资格。[官方Base API](https://docs.base.org/base-chain/api-reference/flashblocks-api/flashblocks-api-overview)
- 付费触发仍免费端点报错 OR 实际HF<1.03；provider硬cap+alerts/用户开户前不接入。不改变R5冻结/S1/observer/日闸/key2。G1六项仍有缺口，未自动开LIVE。
