# T655 自包含分发包/精确命令草案，只准备0远程/RPC
执行器gpt-6-luna/high新会话。T653作者自然退出后控制器冻结三源供你只读。根级sol独审在并行进行，你不重复独审/改实现，不等审结论才能准备包，但包不能冒已独审通过。
旧T640 ROOT=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t640-same-author-directed-closeout-20261016T225217Z/evidence。新T653 ROOT=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t653-t640-three-patches-luna-high-fresh-20261016T232749Z/evidence。你的ROOT/OUT=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t655-t653-selfcontained-distribution-prepare-luna-high-20261016T234054Z/evidence，TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t655-t653-selfcontained-distribution-prepare-luna-high-20261016T234054Z/tmp。只有新OUT/TMPDIR可写，无主仓/TASKS/git/SSH/SCP/远程暂存/RPC/生产锁账/key/签发。不启动collector --run，不创建approved=true，不调用真实HTTPTransport，不另派模型。

## 1 冻结输入组合，绝不改三源
控制器BASELINE-SOURCE-SNAPSHOT.json记录作者退出后三源（预期tracer6334bc5c96203aba93313558c1680b9a3474ed76a7907dada7d39e7a02fa140f，reader1d8b05be4fb1f71f637808c062b8d49ab30d3354d7e48b8346796643513809ee，test003accdbfc34ff965a39dd9ab7872059e8686254c9628246ea0df7780d3b17d8）；不符报告并停止，不能静默改包或跟移动稿。
在package根放T653这三个原字节文件、T640原REQUEST-INDEX.json、requests/下原五请求，以及T640原inputs/所需原件按原SHA（原carry/原请求/proof/其他load读取材料，逐项列来源，不空目录/漏依赖）。T640旧INDEX SHA0aea1a2dffc279716312d82670de7dca649da30c58f49e312aa49d1b63e685e2不可重写；其6313旧body c87565616029c7816f83d1cc9a776d06953075ee21624c988438b0d9bb879e02用于旧index核验，必须保留。read collector load_plan实际生成最新tracer body，故旧INDEX不是实际发送body清单，不冒同SHA。
无cache/构建产物/巨测试复制；静态来源Mac路径可以在provenance侧表，但AMD运行读取依赖必须全部在stage根或既有明确批准的共享carry/proof路径。检索实际open/read路径，不能把Mac fixture env依赖带AMD。所有包成员regular、路径相对无穿越/链接，manifest逐字节SHA；tar不需包含自身manifest自引用。

## 2 实际派生五body（0网络），双清单准确区分
在自包含package根、显式清除T653_FIXTURE_ROOT环境的独立Python进程，从本包reader.load_plan()/expected_requests()真实派生五条，输出actual-requests/五文件及ACTUAL-REQUESTS.json（每条id/order/method/role/bytes/SHA/来源旧bodySHA/差异）。不要改reader逻辑/猴补load路径/直接手写新tracerbody冒真实生成。预期6313新body SHA fedb1292128e5ca49962975d17b4ccf9998fbedbd9ed3da8ccdae607c5836a10/20707B，四条其它body全同；如不符停报。原tx字节/calldata670c96f4/N/hash/timeout5s/minProfit不变。
明确正式运行发送的是reader派生body，不是将actual清单覆盖旧INDEX；可把actual文件放审计子目录，只要不改变正式代码读取逻辑。契约approval_contract的source/request fingerprints必须依本包真实派生，输出完整APPROVAL-CONTRACT-UNAPPROVED.json，不创建approved=true；不构造假T1许可。新6313和三源都待根级批准。

## 3 自包含离线preflight验证
只本机新临时解包根，用显式unset T653_FIXTURE_ROOT运行真实reader --preflight（不--run），确保RC0/准确5body/原carry55行27attempt与6309/5686/3854582；该preflight是离线包完整性检查，不冒AMD实机预检/生产ready。用socket拦截离线验证为0网络；不要靠外部fixture目录/改sys.path指Mac。记录环境变量不存在证据/command/stdout/stderr/rc及cwd/path；无需重跑整个27test套件或61帧测试。若必须改任一源码才能自包含，停止提出具体缺项，不擅改。

## 4 精确stage/preflight/run命令仅草案，不执行
固定生产代码STAGING_ROOT=/data2/liq-t640-prepared-20261016T225217Z，APPROVAL_PATH=/data2/liq-research-scope/approvals/T640-execution-approval.json；新输出=/data2/liq-t640-source143-custom-trace-20261016T225217Z；carry/lock既有共享路径不变。不要换路径绕硬编码。远程是否已存在未知，必须标成未来0RPC预检/拒覆盖条件，不能声称已空。
给EXACT-COMMANDS.json/txt并列transport/stage/default-preflight/approval-place/run顺序及必要cwd；全部DRAFT_NOT_APPROVED，外部T1批准SHA唯一占位非有效64hex，不能生成许可true。当前无任何SSH/scp执行。SSH候选前缀ssh -T -o BatchMode=yes -o ConnectionAttempts=1 -o ConnectTimeout=10 d3-111-claude；具体transport stdin/tar与O_EXCL stage步骤可复用T628/T629已审方法（只引用或准备原字节，不执行），stage接收需先SHA验证且regular/no-follow/新目录拒覆盖。若复用脚本硬编码不适配，列明最小需审delta，勿擅写新远程执行器。精确注明future approval创建不属于本轮，必须根级后续签发。
所有正式preflight/run显式清除T653_FIXTURE_ROOT（例如env -u T653_FIXTURE_ROOT /usr/bin/python3 -B ...）；不得设置Mac fixture值。包内运行命令在AMD只读包/既有共享proof/carry，不带/Volumes依赖；本机解包验证命令允许本机路径但明确不作为AMD命令。
下一顺序：根级独审通过+核包与argv后，根级才另审0RPC运输/stage，再绑定新实际contract与批准SHA审余5执行。不自动继续、无新审批循环/不冒已有许可。

## 交件
package/tar+完整成员manifest/源映射SHA，旧index与实际五请求双清单，6313新SHA，UNAPPROVED契约，精确argv草案，完整本地preflight原件，REPORT与总manifest。每工具输出<=200行/12KB。报告只本地准备COMPONENT_PENDING_REVIEW，未远程未RPC未许可；原旧测试/失败保留。
