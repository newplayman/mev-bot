# T637 设计纠正（旧T626方案保留，禁止照旧执行）

旧方案引用NativeWeiLedger.initialize/BootstrapProof重建原生账本不成立；daily_proof不恢复。冻结native62241只读核既有11行b1a/完整attempt history，财务状态仅由_load解析。持批准钱包锁、同轮nonce latest=pending=320且所有原件/批准绑定通过后，只能由已有ArbExtensionLedger.initialize一次O_EXCL创建新arb扩展genesis（import事件），绑定nativeSHA/next_nonce320。缺native/扩展已存/nonce不符/历史缺失/未知未闭环均拒；不创建生产账本或锁、不RPC。

实际已有函数链与行号见EXISTING-CALL-CHAIN.json。现initialize没有链nonce查询、正式main没有bootstrap/cursor模式，故完整受审wrapper尚缺；命令仅为明确不可运行的候选，不谎称现成入口。EXACT-BOOTSTRAP-CANDIDATE.json列精确argv模板及真实既有路径、待最终ART解析的命名字段；最终实值/解释器/新入口须经审后才可称exact可执行命令。

cursor冻结策略/生成器，不预钉未来offset。启动readiness后同FD/inode有界追到完整LF前缀，留prefixSHA/行数/候选数/boot/mono；前缀仅启动前未尝试/排除，绝非settled。后续同FD读新行且原构造mono起全部300ms照常，不靠预审旧offset/重置clock/自动重建cursor绕时效。生成器与消费者同FD衔接尚需最窄实现/独审；当前仅设计，不生产执行。
