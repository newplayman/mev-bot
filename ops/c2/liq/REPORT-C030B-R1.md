[DONE] C030B首轮部分接受，实际controller接入缺口退回R2；未部署/激活

- 首轮commit397d96bb、退出码0，5文件802行；git status干净。controller ff044a63 / manifest4d5032b7和已审v2 SHA未变，均核本地实际文件及HEAD字节。
- 核SHA：hub_trigger_source3cda8280、CLI2e3d6b47、candidate b45f236b；已审C030A组件387a75e4。提交范围与报告相符。
- 接受已证：AF_UNIX单订阅者/基础触发排空/订阅关闭不关闭hub、内存队列零spool的单元层行为；发送与启动硬阻断仍在。
- 原始日志核7 passed（C030A）、13 passed（C030B）、63 passed/1 deselected（相关回归）；这些不能证明真实controller接入。
- c2抽样复跑：python3 -m pytest -q .../test_c030b_hub_trigger.py -k 'backend_attaches or fragmented_jsonl or ram_queue_overflow'→3 passed/10 deselected in0.08s。
- 实际复现缺口①：source.ready后注入gap error，arm_sequence仍返回(5,0)，未fail-closed。
- 缺口②：transaction_count恒0；继承rehearse_arm_and_drain必等到超时。timeout_seconds=0实测C020Blocked golden event did not reach real R046 recorder；另triggers.queue接口为deque，与原闸mutex访问不兼容。
- 缺口③：queue_size/maxsize=0使两队列无界。缺口④：CLI未走C020Controller.run；现backend测试用__new__并仅检查gate callable，不能证明预算/nonce/lease/journal实际链路。
- 录制敏感字段测试只查gzip压缩bytes，证明弱；实际runtime RAM替换/溢出停止语义待证。
- R2只改新consumer/适配层/离线测试，保留execute硬阻断；按最新默认派agy medium，不涉及生产资金代码。spec C030B-R2-CONSUMER-INTEGRATION.md；截止06:50Z。
- 两轮上限：本轮返修后仍缺的记UNKNOWN/部分接受，不再第三轮。C038在改主controller时，后续集成必须重核新接口/pin。
- 原始证据：外置c2liq/c030b-offline-20261013/{c2-integration-audit.txt,c2-pytest-sample.log,controller-regressions-final.log}。
