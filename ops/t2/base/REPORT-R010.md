[DONE] R-010首版已验收：OP分层50/801、Base近端样本；总体判定仍为证据不足，继续低成本补采。
OP：严格同币sender子集34笔已知费后代理净余量中位0.000459982/P90 0.003032966 WETH；33笔条件保本余量中位2310秒/P90 14690秒。
集中度：OP50笔tx.from top1/3/5=42%/76%/90%，跨pair batch未知；Base373tx中多pair24（6.43%），不外推总体。
Base：同币30笔条件毛保本余量中位41秒/P90 51秒；独立一笔receipt扣已知L2/L1费后代理余量0.000004414 WETH；完整净USD未知。
可达性：OP一个成交前两块的cap覆盖原lot；Base一个前两块cap不足原lot但更小lot毛差为正；均不证明整段净可执行窗口。R-011最近30天公共池补采已派发。

统计口径：OP确定性等距时间分层50笔，非随机总体；34笔筛选要求sender直接WETH变化等于pair差额、无其他直接ERC-20变化、tx.value=0、非pending且transfer无溢出。33笔另有可恢复前驱状态。费用按API报告gas×price+l1Fee，ETH/WETH按1:1折算；internal native、operator费/归属及历史USD估值未闭合。16笔其他受益路径不计入sender净利分布。秒数为固定目标lot与后续成交费用的条件阈值，不等于真实历史余额可达窗口，未将秒数直接换算为块数。

920bb45f（含cd2279b8）已核合并：旧P90误取P91及floor/同秒边界缺失已修复，二级实际抽跑独立已知结果/边界测试2 passed。4b08c394收紧净阈值到33笔，实际sample50_analysis_command_output.txt已读：fee 50/50、curve49/49、transfer complete50/50、严格34笔均正代理余量。完整细节见REPORT-T003b-OP.md与docs/base/T003B_TPDA_BREAK_EVEN_CN.md。

Base0c838453：20pair period覆盖393事件，373可恢复前驱事件全部匹配，其中22floor/351非floor；38个每pair首事件前态未知。5b74f867进一步读tokenIn/out发现一个WETH/WETH pair，31笔独立tx中30笔有前驱，条件毛差中位4765489330505/P90 5874865127835 wei WETH。异币样本不能把raw币数相减。

历史可达性单点：OP pair e288…698c，block157239017（实际成交前2块/4秒）cap=4268565101411964、原lot=4268367487820323、曲线输入价4260485699400198 wei WETH，毛差7881788420125。公共端点实际失败后仅一次Alchemy状态兜底，含健康/header共public4+Alchemy4 begin；没有历史扫块。
Base pair f472…4f0f，block52324968（实际成交前2块/4秒）public base_public实际cap=2474260715421052，低于原lot2474375242226861；曲线输入价2469170260189916，按cap较小lot毛差5090455231136 wei WETH。public4 begin，Alchemy0。后4秒receipt已知费用1248214905151 wei ETH只可作代理，不是当时gas报价；operator/native/归属和USD仍未知。实际raw参数、返回与同provider同块header已核。方法和request IDs见docs/base/T003B_SOURCE_AVAILABILITY_CN.md，外盘source-availability-r010及source-availability-base-r010/probe_summary.json。

Base独立receipt a63320d5：tx45b4…171b6e status=1，WETH surplus5662193454442 wei转tx.from，扣已知费后代理差4413978549291 wei。前阶段分层10笔receipt均403，三级未遵守先3笔成功才扩10的阶段门槛，记有效验收失败1次；保留全部失败并更正为只补一笔，最终公共base_public成功，不升级模型，不称10笔费用统计完成。

剩余工作：OP801详情仍按0.1RPS采集，≤2000PRO/200MB/3连续失败/01Z停止，共享credits到80%用量降速；Base旧连续覆盖[52003938,52344937]共341k块，R-011改最近30天阶梯与公共池分段，≤2000新增public begin/200MB/全池3轮失败/01Z停止。没有批准Base付费PRO、没有Alchemy十块扫历史。缺完整净USD/历史余额窗口，既不判普遍竞争饱和，也不判普遍可达盈利。无新增待批。
