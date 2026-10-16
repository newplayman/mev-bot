[DONE] T618 — 仅修复 HTTP 声明长度与 EOF 不一致判定；0 RPC。

最终脚本 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t605-t600-collector-luna-high-20261016T205503Z/evidence-t605-20261016T205503Z/evidence-t618-20261016T213028Z/x/scripts/collector_t618.py` SHA-256 `a319ffb04fa48fd67db838d7efbd8d0414625b29e0dc6b4885de7af21bef6c32`。旧 T611 原件保留未覆盖，SHA `bdd6316cb687a5dad051548d8f77edb6cf08f15908403ee1c61f2ebcb1b0b969`。最小差异见 `collector_t618.diff`：EOF 时以固定初始 `declared=r.length` 对照实际收取字节；声明非空且长度不等即抛 `TransportReadError(content_length_eof_mismatch)` 并保留 partial；hard-cap 分支同样检查声明长度，不读第 cap+1 字节，不依赖可能变化的 `r.length`。

最终目标测试 `scripts/targeted_test_t618_v3.py`，rc=0、3/3 PASS，stderr=0B；stdout 原件 `results-v3/framing.stdout.txt`。真实 stdlib `HTTPResponse` + 内存 socket.makefile/BytesIO：45/45、45B JSON 正常；62/45、45B JSON 拒为 UNKNOWN，长度差17B。45B partial 本身是合法 JSON，说明由 transport framing 拦截才避免误接纳。execute 集成：attempt=1、logical +1、raw_seq +1、partial响应 O_EXCL 原件45B、connection/request=1、无重试；原件路径 `execute-integration/run/raw/responses/5660-6283-eth_chainId.json`。网络 socket 尝试=0。

保留的早期目标测试稿也在 manifest 中：首稿因错误要求真实 HTTPResponse 的 `length` EOF 后必须归零而 rc=1（实测余17）；次稿错误要求 JSON 校验拒绝本来合法的45B JSON 而 rc=1。最终 v3 修正了测试断言，两处失败都不是最终脚本回归，原 stdout/stderr/rc 均保留。

精确未来 AMD argv 与全部27 body SHA：`EXACT-COMMANDS.json`。仅供后续授权；本轮 SSH/RPC/远程暂存/bootstrap/run 均未执行，执行权 PENDING。等待 T1K 定向复核及一级执行边界批准。
