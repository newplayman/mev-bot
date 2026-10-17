[ESCALATE] T666 诊断许可创建遇缺失父目录，已停；未run/0新RPC

本地许可按唯一字段与canonical+LF核为3359B/SHA3dd766534a0882438ca9aa0c4da626f41d7651cc0b08e8065ad9897a048806fe，未改时间/字段。
实际一次SSH创建动作00:02:28.709888Z开始、00:02:29.056958Z rc1：O_DIRECTORY|NOFOLLOW逐段打开固定父目录时FileNotFoundError: approvals。既有目录要求不满足，错误在mkdir/写许可/读carry之前；未创建任何远程文件，无重试/删除/换路。step4执行目录未创建，collector --run未调用，0新RPC。
原件 `ops/c2/liq/t666-approved-remaining5-diagnostic-once-20261017T000151Z` 含argv/UTC/rc/stdout/stderr、实际stdin/本地许可与sha。RESULT为STOP_NO_RETRY。当前不冒已核许可存在或carry新状态。

待本级裁：最窄补建固定/data2/liq-research-scope/approvals（仅0700、拒链接与既有冲突，固定父链核），再另批一次许可O_EXCL/精确step4。现未获建目录授权，不自行执行；余5尚未支出。仅历史诊断，非资金/税许可。
