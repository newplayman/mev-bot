[BLOCKED] R044A离线包9c89292f初验：第三方bridge与假PASS反例通过，但当前源码的新二进制未生成；已按一级16:37Z派原档小返修。
A PID37333于16:36:12Z exit0；实现9c89292f/报告abca1e66存在，tracked clean，仅原spec未跟踪。
根抽验test_r044_acceptance.py：5cases，4反例FAIL、正例PASS；1s/exit1/blocks0明确FAIL。
根抽验test_r044_fake_e2e.py：6/6 PASS，RH4663、updates2、pushes2、rollingpeak6，均为本地fake服务器。
已实现只读gate→HTTP轮询→WS、真实退出码、960/7260 watchdog、10s资源/延迟、CPU summary先写、2h绑定PASS输入SHA。
已有包READY已正确标BLOCKED/current_binary SHA null；源码树READY仍旧，补构建须同步当前meta，不得误用旧f076二进制。
初始构建找musl core失败；一级明确复用R040既有rust-src的build-std，不安装/下载target，不算升级。
参考命令R040/final/commands.txt已核：RUSTC_BOOTSTRAP=1 cargo -Z build-std=std,panic_abort build --release --target aarch64-unknown-linux-musl。
linker为外置codex-t2/tmp/r040-zig-linker.sh（实际文件存在）；manifest换rh_engine/Cargo.toml且features tri3，offline缓存。
原gpt-6-luna medium session01a12698-88b3-7821-bd9c-a1ce700e5250只补构建/必要pack元数据，PID42921、独立guard42922。
实际ps/header确认executor和guard存活、模型medium；deadline仍16:54:52.981917Z，原预算内一次小修，不新增失败/升级。
新binary要求唯一文件名保留旧证据，file/size/全SHA、真实源码commit与READY/PACK_SHA同步；失败到期交真实错误。
B d0709635最小包已接受，缺证UNKNOWN、实际研究PENDING；A根部署统一gate18600/bridge18601避免端口不一致。
报告与证据T001/R044A-BUILD-STD-SMALL-REPAIR-{SPEC.md,DISPATCH.json}；本线TASKS与板已追加，已notify一级。
Ohio900s/2h尚未启动；新binary核SHA且整包终验后冒烟，PASS先notify再2h。无真钱/私钥/feed。
