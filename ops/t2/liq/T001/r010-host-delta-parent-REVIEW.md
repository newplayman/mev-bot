[DONE] R010 第二次返修的窄范围父验收通过；允许正式 HTTP 采样。
- 冻结：d8bace42cb470224fa85508839ea94ab90cd3adc；交付 HEAD 5a79ebdbbe2fac5fa37eae0924de6fbb0e43dce2，git status --short 无输出。
- 父实际运行 test_same_name_credentials_are_source_isolated 与 test_shadow_discovery_is_http_chainstack_and_fail_closed，输出 parent: 2 fixtures PASS。
- 源码抽查：HTTPS、无 userinfo、host 等于或以点分隔后缀匹配 p2pify.com / chainstack.com / chainstacklabs.com；攻击者 lookalike 被拒绝。
- 父独立 SSH 核目录 /home/ubuntu/ohio_research/liq-r010-rpc-20261009T153442Z；三 SHA 与本地一致，RAW_ABSENT。
- runner fd7fc9509035c37a12b7cb00ac4c505e657c0ae66acc97e8d3cc6391c5d4e119；keccak b34ea8620ccaa3a6597cbc68f88149ef8c51a1cc63607cc08b4ea25c3d67777e；wrapper 67ed12ac59d7ffcd7a676a29bb9ba683c72f10e835edb8e71f5310f71e2fb670。
- 初次父命令误用相对目录导致 sed/shasum 路径失败，随即在实际目录重跑成功；两项 fixture 首次即 PASS。
- 原独立审查 da68a87d 的失败记录保留；新独立线程受工具配额限制，本次仅由父核上述修复，未重跑全量测试。
- 此验收只放行只读 RPC 基准，不代表 C2/C3 或真钱交易放行；现场结论尚待原始数据。
