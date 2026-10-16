[DONE] C072 HOOK-M2-S2第二次部分验收：Top5分类与已测容量通过，生产模型仍未就绪
UTC 2026-10-16T05:20:58Z。执行器第一档agy2 gemini-3.8-flash/high 第2次45802已退出，首轮失败1保留。此次关键修复有实际数据/PC/trace，未只出计划。
Top5已测正样本并集29笔，跨日窗口归一gross-floor=$250.09974336/天；父级C057全部30正样本=$254.66335486/天。两者都是全赢假设下已测部分容量，非实盘净收益、非统计下界；全量区间上界UNKNOWN。Top5逐hook相加$253.1987/day含重叠，不能当并集。

| hook前缀(完整地址见rows) | 特征/条件分类 | 已测正例 | 归一gross-floor$/天(可重叠) |
|---|---|---:|---:|
| 0x048F2DC8 | ReturnDelta权限；实际回调delta规则未证，需逐hook建模 | 1 | 28.04 |
| 0x06a88987 | 动态费标志；实际每笔feeOverride未证，需逐hook建模 | 14 | 197.05 |
| 0xC15b155a | 动态费；37回滚根因未知，当前测量未证，不永久否决 | 0 | 0个已证正例，收益UNKNOWN |
| 0xE5e70264 | ReturnDelta权限；实际delta规则未证，需逐hook建模 | 10 | 22.87 |
| 0xB85138cb | 静态费/无ReturnDelta，回调状态语义未证，条件补齐后才可标准V4报价 | 6 | 5.24 |

父级独立核：13项输入/代码/输出SHA全符；5个S3锚定getCode原文SHA与解码code SHA吻合，逐opcode跳PUSH/启发式分离Solidity尾部metadata后DELEGATECALL计数均0，SSTORE分别8/71/37/44/20，与PC列表一致；原f4均立即数假阳性不能判代理。解析不等于可达控制流分析，槽0/无该指令都不独自证明不可升级。
父级独立读取37个hook3失败trace首试，37/37含失败transferFrom节点，目标0x5fc536..与其delegatecall目标0x68184c..，输出0x356680b7；授权/余额/限制规则根因UNKNOWN，不能归因hook黑名单，不能用注入资金后的诊断当真实身份可达。
整数容量从C2_PROOF_AUDIT按tx/hook映射与weight独立复算，29笔并集$250.09974336/day吻合。每笔正值范围$0.0138–96.5632是每笔样本分布，不是$/天收益区间；不与日容量混用。最小反例设计已改集中流动性V4前提，但没有把“设计”当已验证模型。
父级元数据纠正(不改原件)：S2误把S3 resp000004的latest头0x55a7845/05:02:30Z当锚0x559c385的header；锚定时间应UNKNOWN。其余current-head身份也仍UNKNOWN，等待S3r2有限新证，不用该错误时间作准入。二级C2_ACCEPTED_SUMMARY单独冻结正确采信范围；worker报告“实测日收益”一律按仿真容量解读，不采信实得表述。
验收PARTIAL_ACCEPTED_MODEL_CLASSIFICATION：权限/PC/失败定位与测量容量可用，5hook均未获生产报价准入；不把当前证据缺口硬算第二次质量失败，不续派S2。第4项设计待S3r2证据后按最小安全条件派，仍不部署。
OUT=/data2/c2-nevm-hook-m2-20261016T0455Z/S2/r2/；本地ACCEPT_S2_R2/含原RESULT/脚本/fixture与C2_TRACE_AUDIT、C2_SHA_AUDIT、C2_ACCEPTED_SUMMARY。RESULT实际SHA dacced167885242382b745cd9acc92c38692314e1f502d906704a2d4ac17c26f，日志文字中的不同后缀不作证据。
