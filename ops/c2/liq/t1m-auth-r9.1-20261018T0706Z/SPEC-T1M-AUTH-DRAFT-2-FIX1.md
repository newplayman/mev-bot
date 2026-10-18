# 执行方式（最重要，先读）

**不要写方案、不要问、不要等批准——没有人会回复你。** 直接做完、打印验证。以方案或提问结束 = 不达标。

# GOAL（一处定点修正）

一级审 `USER-AUTH-R9-DRAFT.txt`（sha256 `f0e867818c114329477ad84363450fffe98156217f875a8762bea1a254d81bef`）发现一处遗漏：第 5 条里仍保留 R7 原句片段 `t2须采用最新一份并核SHA`。本轮执行者已改为用户本人，这句会被误读为"由 t2 核"。

做法（只做这些）：
1. 把 `USER-AUTH-R9-DRAFT.txt` **原样复制**为 `USER-AUTH-R9.1-DRAFT.txt`，然后在新文件里把**唯一一处** `t2须采用最新一份并核SHA` 替换为 `我本人启动前须采用最新一份并核SHA`。新文件里不得有任何其它字节差异。
2. 把 `DIFF-VS-R7-R9.md` 原样复制为 `DIFF-VS-R7-R9.1.md`，在第一节差异表末尾追加一行：旧句片段 `t2须采用最新一份并核SHA` / 新句片段 `我本人启动前须采用最新一份并核SHA` / 类别 `【执行主体变更】` / 依据 `T1M 审 R9 意见；与第 6 条同源`；并把文件第一行标题里的 `R9` 改为 `R9.1`。不得改其它内容。
3. 不得修改 `USER-AUTH-R9-DRAFT.txt`、`DIFF-VS-R7-R9.md` 或任何其它既有文件；不跑写入性 git；不连网。

# 验证（stdout 末尾原样打印）

1. `diff USER-AUTH-R9-DRAFT.txt USER-AUTH-R9.1-DRAFT.txt` 的完整输出（应只有第 22 行一处变化）。
2. Python：把两个文件按字符比较，打印 `len_diff`（新长度−旧长度）与"去掉这一处替换后两文件是否逐字相同"的布尔值。
3. `grep -c "t2须" USER-AUTH-R9.1-DRAFT.txt`（应为 0）；`grep -c "t2-liq" USER-AUTH-R9.1-DRAFT.txt`。
4. `diff DIFF-VS-R7-R9.md DIFF-VS-R7-R9.1.md` 的完整输出。
5. `shasum -a 256 USER-AUTH-R9.1-DRAFT.txt DIFF-VS-R7-R9.1.md`；`git status --porcelain`。
