[DONE] S0心跳停更核实：大批次回退定价仍推进，非当前卡死/小时闸暂停
- 一级11:54指令已执行只读诊断；11:54→11:56 checkpoint16→17/head52551557→52551608；RPC累计11081→11182。
- observer恢复后168行一次读入，offset先移动、候选HB整批后写；HB停更而线程仍处理。rolling2400精确计数UNKNOWN，无GateTrip alert。
- 未重启pipeline2133741，continuous908277仍在；保留批次避免跳过已提前移动offset的未完成仓位。不碰代码/限额/资金。
- 详REPORT-S0-CANDIDATE-HB-STALL.md与DATA/s0-stall-20261013/probe-{1,2,3,4}.txt。批内HB/恢复offset修复排队，P1两项仍运行。
