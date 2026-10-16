只读独立收尾，最多9次自家节点RPC、≤2rps，无重试；不取锁、不签发、不写账。仅待已知上链tx后调用，输出必须新目录；尚待收尾或无回执输出PENDING_OR_UNKNOWN不假绿。gasUsedForL1缺失单列UNKNOWN。tx查询的签名字段不落盘。脚本只准备，未自动调用。
