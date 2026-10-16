[DONE] T340：已提供真实部署runtime原始响应与精确字节码，0新RPC

AMD唯一新目录 `/data2/liq-deployed-runtime-adc63869-20261016T023512Z`：`runtime.bin` 14231B SHA256 adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4；`runtime.hex` 同一字节码十六进制。
原始请求/响应 `eth_getCode.request.json` / `eth_getCode.response.json`，source-record.json、PROVENANCE.json、MANIFEST.json齐；复制后AMD根重核bytes/SHA同，manifestSHA d6723550e36b9097f0584bf5648a118409f268f90f4304c1d394cab75c7448cf。
取自T332已核ledger seq4，真实部署0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe @ block89679510；原响应SHA f14eefaa7426b728012ce90a8fd1a75a04ad17ea5b82dfe66ba3bfab40521527，requestSHA 2bab904936911a53d14a79ff84142bb01df039fef3f9a40159cb750ddfcdd3f6，RPC id 4；id/SHA与既有ledger全同，不用重编产物冒原部署代码。
Mac镜像 `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/deployed-runtime-adc63869-20261016T023512Z`，copy.stdout/stderr/exit齐。仅从已有原件解码与拷贝，无新链RPC/私钥/签发/服务启停。交一级转作者补冻结runtime字节码测试。
