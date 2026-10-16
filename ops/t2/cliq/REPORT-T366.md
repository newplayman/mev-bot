[ESCALATE] T366 阶段D真实提交适配器规格已起草，待一级审

规格 ops/c2/liq/specs/T366-G2-STAGED-REAL-SUBMIT-ADAPTER-20261016T0520Z.md，SHA256 e66fe5bd587def792328096999559cebc1d456952fbfc21c853be1cfb4ba2a19。
本线自写规格，未派码；绑定既审Rust原语6562f431、实际runtime adc63869，明确TLS长连/NODELAY/单次write、共享连接硬帽、无重试回退、恰1次fdatasync、令牌UDS/uid与A类key边界、UNKNOWN nonce及预算冻结、Rust回执首读、release全链合同与smoke网络实测衔接。
现阶段0网络/0key/0签发，v3.1 ROOT禁并发写；实际API与配置尚需D实现时以最终接收快照freeze，不编造未冻结SHA。
