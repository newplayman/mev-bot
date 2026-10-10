# N015 Vaulta/EOS 有限历史锚点验收

- [DONE] high恢复rc0，源c4e0bfadbb11f66d142dd79dd65a1a17de53b04c，自有树干净；二级自主部分接受。
- 三raw gzip+解压bytes SHA、executed、授权actor、canonical receiver转账与CPU/NET原始用量独立核实。
- owner swapdogedoge；A四位raw净5/3、EOS四位raw净2，均仅token gross差额，不含实际资源成本。
- 三锚点block524713704/524703325/524703228，时间21:32:06/20:05:36.500/20:04:48，全部早于冻结窗口524717800..524725000。
- 因此不计入声明窗口，不采3窗口strict/覆盖外推/日化；HU/CHEX尘埃需按raw单位重审而非小数近0。
- 实跑assert_test exit0：57gzip SHA与RESULT/schema断言；后两套主要验证RESULT，非独立原始业务证明。
- 交付说明CPU110683/NET7652与RESULT165199/7531冲突，两汇总不采；CPU/NET不能直接当现金费用。
- 全链循环/日净/可达/费用覆盖比UNKNOWN，低成本待命为研究建议；不合通用检测器、不追加第三轮审。
- 证据N015/VAULTA/HIGH/QUOTA_RESUME/T2-RAW3-VERIFY.json、T2-VERIFY.log、T2_ACCEPTED_RESULT.json；REPORT-T050。
