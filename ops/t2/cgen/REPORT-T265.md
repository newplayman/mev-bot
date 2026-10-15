[BLOCKED] T264首次自然余量监视收口：22样本最多30，物理命令未启动

- 2026-10-15T22:01:49.556219+00:00：独立supervisor原始结果command_started=false/outcome GATE_WAIT_DEADLINE_NO_RPC；21:47:45→21:59:09共22个只读SSH样本，remaining min0/max30/末29，全<60；公共0/付费0/API0/实际CU$增量0（未发命令），EIP1898/真RTT/49code原证均未测，UNKNOWN不称PASS。
- 前一监视为run预留900s加20s，故21:59结束，并非用户原30min额度已到期。原T263绝对截止22:14:45.335仍有效。root纠正保守预留，不因这段monitor结束放弃尚余的授权时窗。
- T265把driver运行时限及外层alarm再收紧180s（原cf73业务及driver字节不改；仅root薄审计alarm与manifest路径/时间收紧），在原截止前185s停止等待，确保同一原窗口内；未读key/未签发，不停止S0、不绕小时闸。仍只有一次物理执行机会，若任何实际请求失败即停不重跑。
- 原监视/所有封存路径保留；新stage独占新路径仅防覆盖，不重置任何已耗额度（此前全部0）。原件 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t264-gate-release-window-xgydkony：SUPERVISOR-RESULT/GATE-SAMPLES/ROOT-SEAL；未生成WINDOW-START或runtime报告，因为确未启动。

## 待一级裁决的最小子窗口（未实施/不改当前闸）
原窗口0请求且minute级余量长期<=30。建议只在原总时限/原60free+4paid总上界内，先做2个免费B header+chainId1（共3free）和3paid EIP-1898/RTT/profile；49code/当前head2另列UNKNOWN。为此需一级明确准该子窗启动余量门槛60→3（仅因实际公共清单缩至3，不改小时2400/1rps/暂停或任何资金闸）；不获裁决继续原>=60监视，过期0RPC收口。S0不暂停、不改、不重启。
