[DONE] T685 T1技术记录与固定stage/import stdin已冻结，待T1通知T2

记录 `ops/c2/liq/t685-t1-stage-import-technical-record-20261017T010857Z/T1-TECHNICAL-RECORD.json`，依据本轮T1K明确原文，NOT_FUNDS_ACCEPT；C2未自行发T2指令、未执行。绑定receiver0f5/importc1b/bindingsf3c/原tar5df；两个stdin实际framing逐字节与旧bindings一致，不改源/包。
仅T2现状自核后step1固定stage、成功才step2 Linux import，各一次；父链/目录/摘要不符或任一步失败即停保全，无重试/换路/删除。不跑PERF/main、不读真key/账本/锁、不RPC/初始化。正式PERF另裁定。
