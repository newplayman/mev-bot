[BLOCKED] T263 已批准窗口真机0RPC预飞因共享小时余量0正确拒

- 2026-10-15T21:48:23.725023+00:00：T262工具第2轮已核，root重跑10/10 mock/exit0，原driver SHA4d90b5ba/MANIFEST9703f37d、静态防删0，cf73业务/四fee模块不改。正常acquire并不代替小时reserve，driver仅1次reserve每公共attempt，无双扣。
- root补薄只读审计 ROOT_RUN_WINDOW.py(实测66行，SHA dbc03d52)，真实urlopen禁重定向/精确id与mono发出返回/原始SHA，钥匙仅既有helper引用、禁止其它secret文件；固定manifest/seal/profileSHA。唯一命令与seal见/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t263-window-run-iz2xtwqe/ROOT-SEAL.json。
- 真机21:44:45开始0RPC预飞，2.41s/SSH exit1：_phase_0_preflight读共享小时remaining=0<60拒；physical目录空，未走任何免费/付费RPC、未读RPC key、未签发/未启生产。此前消息“STARTED”仅SSH预飞启动，不是物理窗口已开。
- 21:45:46只读核：2400/2400、原paid ledger SHA40e8a7b2同(即seq1384/累计付费$0.00522)、S0 PID3696337活且cmdSHA9c0a4811同；若无新请求，约286.6秒后才可释放60。S0仍在跑，未承诺此预测必兑现，不停S0/不绕闸。
- 原件 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t263-window-run-iz2xtwqe：封存driver/manifest/seal/UPLOAD/REAL-WINDOW-start/end/stdout/stderr/GATE-RELEASE-READONLY。保留全现场，不清空目录。
- T264在原30min内有界只读等待自然余量，具备>=60才按同批准0已耗预算在新唯一路径执行一次；若任何实际RPC失败/403/429即停止保现场，不自动重跑。
