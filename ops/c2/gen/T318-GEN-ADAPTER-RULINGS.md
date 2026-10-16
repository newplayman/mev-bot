1. 真实闭环障碍：provider需已seal的closed-state，gen却在构造前调用；原样/浅alias均UNKNOWN，不能造dummy tx。
2. A（建议）：批准gen scheme_a_candidates抽无tx证据组装/seal helper约40–80行，loop仍≤35；复用既有算法，当前context_reader另列真实来源缺口，未齐仍UNKNOWN。
3. B：让t2另起provider支持原始gen输入，须用户本人新写码原文；gen不动钱码。
4. 已停适配未扩文件，0RPC/生产；证据见REPORT-T318与stdout-v2。
