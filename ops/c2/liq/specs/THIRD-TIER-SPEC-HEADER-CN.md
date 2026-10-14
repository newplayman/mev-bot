禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory 或 TempDir Drop 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff。临时目录用 tempfile.mkdtemp() 或 Rust keep()/into_path() 只建不删；命中自动清理时交执行器机械替换后复跑，实质内容按原证据保留。 执行器禁止宽 ps -ef / ps aux / ps -o args 参数查询及读取 /proc/*/cmdline；只按已知 PID 查 pid/ppid/etime/stat/comm 安全字段；不转写、不搜索、不复制暴露凭据值，不翻执行器会话日志找它，凭据轮换仅用户处理。

来源：一级2026-10-13约23:20Z当轮指令；此行必须复制进今后每份三级spec首段，当前三份active spec已补。源代码改动仅原位补丁，不删除再重建；报告、日志、manifest、临时证据使用新唯一路径，不覆写既有原件。允许创建后立即keep()/into_path()脱离Drop的Rust TempDir，不允许会自动删除的Drop/cleanup。
先保留扫描命令与命中原件，再做SHA/测试验收；新增或交付脚本有自动清理调用先阻止该测试执行，机械替换成持久目录并复跑；不因此否掉实质内容。旧diff移除危险调用的删除行保留为移除证据，不冒称曾执行；任何真实删/自动清理仍按实际一次记TASKS。
