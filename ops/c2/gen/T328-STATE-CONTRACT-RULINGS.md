1. A建议：仅gen HostRateLimiter共享state读改用冻结transport._read_and_validate_state，约2–4行；同文件/同锁/同帽/同pause，不改S0或paid模块。
2. 只放弃对混写共享文件的journal双写相等假设；cursor/HB/gate仍严格，真实guard文件与所有旧journal不手改/不删/不reset，不另建空state。
3. 三writer副本交错+坏JSON/NaN/负数拒→非作者high三raw→target0RPC共享loader自检→重新绑gen/cursor10gap的起跑包交一级。
4. T326实际WATCH=d356e0c2，1paid head20CU/$0.000006，2.51s语义错误停，非可重启的瞬时网络故障；当前observer停。
