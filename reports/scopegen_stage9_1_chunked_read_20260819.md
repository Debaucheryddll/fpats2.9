# ScopeGen Stage 9.1：16384 点分块读取

日期：2026-08-19

## 问题

Stage 9 将正常显示帧从 4096 点扩大到 16384 点后，开发板进程在数据采集线程
启动后收到 `SIGBUS`，systemd 报告 `status=7/BUS`。Python 无法捕获该信号，
因此服务在监听 18862 端口前退出，Windows GUI 得到连接拒绝。

崩溃发生在首次 Scope 帧读取阶段。Stage 9 曾把一个物理缓冲区作为单次
16384-word 请求交给 pyrp3 的 `/dev/mem` 后端；该原生访问超过了此前验证过的
4096-word 传输大小。

## 修改

- 显示帧、raw/PSD 帧和 GUI 契约继续保持 16384 点；
- 每个物理 Scope 缓冲区固定从地址 0、4096、8192、12288 开始读取；
- 每次 pyrp3 调用严格读取 4096 word；
- 四块在 Python 内存中拼接，再根据触发写指针旋转为原有环形时间顺序；
- amplitude A/B 缓冲区执行四次读取，error/auxiliary 缓冲区执行四次读取；
- 不修改 FPGA、`gateware.bin` 或 `csrmap.py`。

## 验证

新增测试验证：

- 每个完整物理缓冲区恰好四次 4096-word 读取；
- 所有底层读取长度均不超过 4096；
- 非零触发写指针下的环形顺序保持不变；
- raw/PSD 只读取 error 缓冲区且保留 Q10；
- 4096 点以下的通用跨尾部读取仍正确。

ScopeGen、触发、服务端、GUI、负载控制及最近五帧导出相关回归共 89 项通过。

## 部署包

`deploy/stage9_1_scope_chunked_20260819/fpats_stage9_1_scope_chunked.tar.gz`

SHA-256：

`87CB1C7A83F8B6374206CC648E11C89160965A597FF71AC00FF257722D7042E3`

包内包含：

- `linien_common/common.py`
- `linien_server/acquisition.py`
- `linien_server/parameters.py`
