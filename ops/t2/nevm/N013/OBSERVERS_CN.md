五链低成本待命：每链仅一个observer入口，复用已交付N011 DefiLlama reader。各脚本单次退出，每UTC日最多一次尝试（失败不自动重试），免费免鉴权HTTP，缓存外置盘独立快照；只观察90日DEX量代理/爆发，无RPC、模型监督、cron/systemd或后台进程。脚本已保留但本轮未启动；既有历史采集工具仅存档、不作为另一个运行观察器。
入口：ops/t2/nevm/N013/observers/{XRPL,XLM,SEI,SUI,STRK}.sh。后续按需手动执行；不重写N011冻结缓存。OBSERVE_SOURCE.py复用来源SHA256 a6ab6baf20b02cf9549fafd9d834a02d4bca604a3a0bbd04d8696c773519ac44。
