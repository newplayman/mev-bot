[DONE] R044 Alchemy恢复修改已派发；实际冒烟尚未启动，不声称PASS。
依据一级17:20Z/INBOX恢复，先完成必要离线修改，根验收后新run部署。
新任务按v2第1档agy gemini-3.8-flash-medium，40min，失败0；独立树liq/r044-alchemy/base e56fd4ee。
worker PID 49909，wrapper 49908，独立PID守护 49910；截止2026-10-10T18:01:22.261584+00:00。
规格：T001/R044-ALCHEMY-SPEC.md；实际派发证据T001/R044-ALCHEMY-DISPATCH.json。
仅env引用Alchemy，gate从env读取避免URL进入argv，异常/日志脱敏；执行器不SSH/不读取env/不连真实RPC。
全局12rps；冒烟12000、正式100000总请求硬限额含bootstrap/bridge/batch，超限或429锁存即停。
新增实际处理去重块/同观测窗口链上块>=95%及bootstrap真实成功率，无法证明即UNKNOWN/FAIL。
同步修客户端超时/并发、bridge追块与sampler全生命周期覆盖；保留engine d3430b50与原输入。
不含hook模型，旧tax UNKNOWN；本次不得声称利润或准确率。
交付后根抽查fake测试与SHA，再启动900s冒烟；PASS先notify一级再2h，失败停并notify。
旧运行包/两轮原始输出保留，未触碰钱包、私钥、生产服务或Ohio~/rh。
