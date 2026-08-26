# ScopeGen 显示帧扩展到 16384 点

日期：2026-08-19

## 结论

正常显示帧已从 4096 点扩展到 16384 点，即使用完 ScopeGen 每通道的全部
物理 BRAM 深度。FPGA 原本已经提供四路各 16384 点缓冲，因此本次只修改公共
帧契约、服务端读取长度和相应测试，不需要重新生成或部署 `.bin`/`csrmap.py`。

保持硬件降采样系数 `DECIMATION=8` 时：

- 采样间隔：64 ns；
- 原 4096 点横轴跨度：约 262.080 us；
- 新 16384 点横轴跨度：约 1.048512 ms；
- 单帧数据量约为原来的 4 倍，GUI 最大刷新率可能下降。

## 验证

ScopeGen 帧契约、服务端读取与触发、raw/PSD 模式、GUI 帧校验与绘图、服务端
负载路径共 64 项回归测试通过。

## 部署包

`deploy/stage9_display_16384_20260819/fpats_stage9_display_16384.tar.gz`

SHA-256：
`E2D69B91585B6C887C4493F0DA34A456CBE3E9155688994D70CC4DD6A36993BE`

包内只包含：

- `linien_common/common.py`
- `linien_server/acquisition.py`
- `linien_server/parameters.py`

Windows GUI 使用当前项目的 editable 安装时会直接读取修改后的
`linien_common/common.py`，无需重新安装；GUI 必须完全退出并重新启动，以清除
已导入的旧常量。
