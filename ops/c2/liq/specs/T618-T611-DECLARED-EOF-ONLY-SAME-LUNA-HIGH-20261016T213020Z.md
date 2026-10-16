# T618 同一luna作者，仅修HTTP声明长度EOF一处，0RPC
同会话UUID01a1467f；T1K native非作者对旧 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t605-t600-collector-luna-high-20261016T205503Z/evidence-t605-20261016T205503Z/evidence-t611-20261017T000000Z/x/scripts/collector_t611_v2.py SHA bdd6316cb687a5dad051548d8f77edb6cf08f15908403ee1c61f2ebcb1b0b969 判REJECT，旧脚本/测试/声明原件保留不可覆盖。
唯一实质阻断已用真实stdlib HTTPResponse+BytesIO(无网络/写盘)复验：Content-Length62，实际45B完整JSON id6283/result0x1237，read1 EOF可能把r.length清0，当前transport误complete=True且response_valid接纳；正常45/45应PASS。
SCOPE：仅在HTTPTransport沿用最初declared；任何EOF返回complete前若declared非None且len(data)!=declared，携带真实partial抛TransportReadError，标UNKNOWN并停止无重试。不要只看最终r.length。末尾已达hardcap分支也不得把未读完的declared漏判。原16MiB/256MiB真硬帽/chain4663/27body/32逻辑5rps25k/carry/O_EXCL/健康闸全部不改；不引入新代理/依赖/研究。
交新唯一文件collector_t618.py(或等价新版本)与最小diff：旧bdd文件不覆盖；新report/manifest/精确argvSHA更新，执行权仍PENDING。OUT在你原ROOT下新evidence-t618-<真实UTC>，不要伪用未来时间。
测试只必要目标：真实stdlibHTTPResponse+内存socket.makefile/BytesIO的45/45完整JSON正常、62/45假绿负例变partial UNKNOWN；同路径execute集成确认失败attempt仍计1/响应partial45B原件真实留存/没有第二请求。不得mock r.length语义代替真实HTTPResponse，不监听不连接。旧33项其他结论已由native收核，无需新全套研究/重复独审；若跑便宜原矩阵只作回归且标清。
全网阻断/0SSH/0RPC/0stage/0bootstrap/0run，无真实wallet/key/账/STOP或生产路径写。测试只留外置盘自己新唯一artifact目录不删除。代码与测试不改任何冻结资金pin。作者收后由T1K现有native定向复核，C2不再派第二审。
交付≤15行，工具输出每次≤200行/12KB；实际脚本SHA、最小diff、真实Framing正负例/stdout/stderr/rc/attempt计数与0网络证据、更新后的精确未来argv。切勿扩成新整体collector/循环刷历史输出。
