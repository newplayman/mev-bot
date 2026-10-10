# N015 Neo N3 首档核验

- [DONE] source430ce8526c259bf2c70d0b41cbffc09666c2dfbb，rc0；三applicationlog SHA/status/rawfee与sender独立核实。
- 三例HALT；原始sysfee2313020、netfee38764各笔；sender均NWfQNiCVdiZP9qWJCfkyDck4qtPrS2xu5d。
- 三例各一个第三方Transfer amount1，sender gross出/入均空；仅缓存样本证据，不证全部owner/循环总体0。
- 实跑n015_neo_test.py（5 tests OK）、n015_neo_verify.py（4raw SHA/文件/schema核验exit0）；测试复制gate而非实际生产路径。
- strict gate由len(transfers)//2估DEX次数和eventname swap/order猜协议，拒收严格检测器；旧0候选/全链/日净/可达UNKNOWN。
- 首次验收失败后v2 flash-high首次排队，优先冻结数据；23:01:31Z配额恢复后由脚本启动，不用luna绕过。
- 证据ops/t2/nevm/N015/NEO/T2-RAW3-VERIFY.json、T2-MEDIUM-FAIL.json、T2-VERIFY.log、REPORT-T044。
