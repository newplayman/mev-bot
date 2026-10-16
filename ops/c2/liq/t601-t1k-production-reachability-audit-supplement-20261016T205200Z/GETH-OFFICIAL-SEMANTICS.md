# 官方来源：eth_simulateV1状态锚

已访问 https://geth.ethereum.org/docs/interacting-with-geth/rpc/ns-eth （页面显示Last edited October7,2026）。其参数说明把第二参数块号/tag定义为“specifying the parent block for the simulation”。模拟块建立在该父块上。成功返回是生成块及calls(status/returnData/gasUsed/logs)，不是人工税资格审定metadata。参见[官方eth Namespace](https://geth.ethereum.org/docs/interacting-with-geth/rpc/ns-eth#eth_simulatev1)。

因此消费方仅以anchor=N且无blockOverride，不能据请求tag把生成块执行context标成原N；具体响应块number/timestamp必须核实。此文件是官方文档语义核对，不是节点RPC执行证据；本次0节点RPC。
