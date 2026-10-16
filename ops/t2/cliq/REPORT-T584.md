[ESCALATE] T584 更正T580：verification-v2.rc为字面0\n共3字节，不是rc3。

证据 ops/c2/liq/t584-t580-rc-byte-correction-20261016T191701Z/CORRECTION.json，原字节hex 305c6e，SHA101770a4004c3406015d7e013e2729f1d23b7e8ceb486069d48f2693088cf7c4。本级先前从目录文件stat大小3错误推断成退出码3，撤回该误报，原T580报告/原字节保留不改。已queue原作者撤销不存在的故障诊断；如补规范rc只在新唯一输出实际捕获，不抹旧件。

按T1K实际全量核结果登记CLI通道组件：181events=46UNKNOWN+99FAIL_CLOSED+36WOULD_SEND，36journal原SHA多重集同、36公开字节与真实时钟/boot均通过；FULLEXEC0/0发送；writer181/3drop/0invalid/0failed，drop归UNKNOWN3、候选0。旧包不批准重启，最终冻结源/ARM包+非作者尚待，不以CLI组件冒放行。
