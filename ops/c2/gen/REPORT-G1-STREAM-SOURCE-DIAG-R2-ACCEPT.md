[DONE] G1流诊断两质量轮有界部分接受并收口；载荷恢复已证，生产G1⑤仍未通过，不第三同spec。

实际UTC 2026-10-13T21:40:20Z。high89092已退，WT519d8938 clean，无源码/生产/网络/RPC/安装变更。二级将driver DATA_R2改指parent-review独立重放（原产物不覆盖），exit0/0.102s/Python RSS53.06MiB；frame与tx证据JSON和作者原输出确定性一致，4raw原SHA不变。资源数仅该Python进程实测，不把未量Node RSS假当已测。

mainnet原333939B=333856压缩载荷+83个分隔newline，83帧/1753144解码B；Sepolia136242B=136159+83，83帧/420693解码B。逐frame实际消费offset/len/raw片SHA/decodedSHA核全覆盖，0漏/0重复；总2173837B≈2.07MiB。mainnet块52568333–52568340（8连续块）；Sepolia48078870–48078878（9块），index0–10，index0有base.timestamp，metadata.block_number/diff.transactions可得。

1077/353 raw交易本地RLP+Crypto真Keccak解析，分布无error类型；to/selector/txhash是流内调用意图锚，不是规范链成功回执。现样本166帧无receipts/logs，有限窗所检索selector匹配0；未核完审定feed/全部transmit ABI，不称全网oracle0事件，也不称真实成功transmit不存在。逐帧recvUTC未录，canonical receipt/实际提前量/reorg一致性全部UNKNOWN，本轮没有RPC补证。

仅两base.org WS握手405（原raw异常记录支持）、两raw握手收到字节；不可推断全部免费应用provider不可用/必须Alchemy。应用应接支持Flashblocks的订阅，官方raw用途nodeoperator，握手诊断不等生产应用资格。字段/schema依据[官方Base API](https://docs.base.org/base-chain/api-reference/flashblocks-api/flashblocks-api-overview)；无日志的raw仍能本地识别RLP调用意图，不必为识别to/selector先全EVM。

免费报错 OR 存在HF<1.03才有付费切换触发，provider侧硬cap/alerts由用户开户设置后才接入；原AND错误不继承。其他provider未测的帧数/字节数记UNKNOWN而非0；尚未开户/付费/索取key/截图。原报告表把cdd5ec32集合inventorySHA写为每流decodedSHA，二级不沿用；逐帧decoded hash以frame_recovery_evidence.json为准。

结论：解析方法与已有有限样本有界ACCEPT，真实provider应用流+transmit+canonical提前量还未获得，G1⑤保持PARTIAL/流来源FAIL，不合生产、不作LIVE资格。两质量轮后不再第三同spec，后续实际应用流接入是另scope/需核合法入口与相应预算。
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g1-stream-source-diag-20261013/r2：REPORT-G1-STREAM-SOURCE-DIAG-R2.md、driver.py/.sh/stdout/exit、frame_recovery_evidence.json、transaction_decode_evidence.json；parent-review/replay.py/replay.stdout/exit、parent-audit.json及独立两JSON。下一空槽先G1④全HF<1本地评估账本，生产整合等S0诊修验收。
