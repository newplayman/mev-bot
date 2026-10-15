[NEED-APPROVAL] 仅供一级终审的待定版草稿，尚未具备最终资格SHA，不发t2、不作为授权。

同意按本人已贴的RH常设R2信封，在其既有窗口与原生wei限额内，由t2-liq自核最终已审候选及资格manifest（新SHA待独审与一级原件落定后填入），仅发送1笔RH链4663 CREATE；部署initcode SHA须为789a9f874035d837486b0b09e1d07a258f36046b5045e1f63161446ed4c7444d，value=0，nonce/余额/费用/同SHA闸与单路由不变，maxFee取min(准备值,3×签前latest baseFee)。逐笔遵守CREATE≤300000000000000 wei、UTC日≤1000000000000000 wei、信封累计≤2000000000000000 wei及余额底线400000000000000 wei。发送后至少15块确认，getCode SHA须等于adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4且owner=部署EOA，并核PoolManager与余额/nonce/实际fee；UNKNOWN/失败或RPC预算耗尽即停在对账、不重发。既有31次预算不扩大，必要时家庭节点只读补对账；停止与收尾按原信封。此句只批准该笔部署，不提前触发冒烟或套利。

最终填入项：candidate source SHA、runtime-config SHA、source closure SHA、qualification manifest SHA、独审与一级review SHA/ART commit。上句为草稿，须一级审核完整值并由用户本人在t2-liq贴，二级不得代贴或发执行指令。
