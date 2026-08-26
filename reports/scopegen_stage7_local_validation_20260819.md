# ScopeGen Stage 7 本机验证记录

日期：2026-08-19  
结论：本机验证完成；板上验证、包络测量和最终 decimation 选择尚未完成。

## 1. Python 与 Gateware 仿真

- Stage 1～6 相关 Python 回归：`131 passed, 1 warning`。
- 幅度增益/CSR 宽度独立回归：`5 passed`。
- 唯一 warning 是现有 CSV 文件名使用 `datetime.utcnow()` 的弃用提示，不影响采集行为。
- Stage 2 HDL 仿真：`PASS scopegen Stage 2 channel arithmetic`。
- Stage 4 HDL 仿真：`PASS scopegen Stage 4 repeated manual trigger capture`。
- 辅助通道已改成显式 `[24:11]` 截取，消除了 25 位信号连接 14 位端口的综合警告。

## 2. CSR ABI 检查

当前 Gateware 的 FastChain IIR 系数宽度是 18 位，而旧服务端映射仍按 25 位分配，曾造成 72 个 CSR 条目的宽度或后续地址不一致。Stage 7 已使用 `gateware/fpga_image_helper.py` 中的 `get_csrmap()` 从当前 Top 重新生成映射，并同步到服务端。

- Gateware 与服务端 CSR 条目数：均为 193。
- `states` 和 `signals`：一致。
- 四个 Scope selector：bank、地址、宽度全部一致。
- 自动生成映射与服务端 `csrmap.py` SHA-256 相同：`5AC6DFFB83391EA817D4F9994E31B1CC9387772A5246F3F3B5ADFC68F9E97E43`。

上板时不得混用旧 `csrmap.py` 与本轮位流。

## 3. Vivado 2020.2 实现结果

目标器件：`xc7z010clg400-1`。

| 指标 | Stage 0 基线 | Stage 7 最终候选 | 变化 |
|---|---:|---:|---:|
| Slice LUT | 13044 / 17600 (74.11%) | 11851 / 17600 (67.34%) | -1193 |
| Slice Register | 14213 / 35200 (40.38%) | 12772 / 35200 (36.28%) | -1441 |
| Block RAM Tile | 32 / 60 (53.33%) | 30 / 60 (50.00%) | -2 |
| DSP | 74 / 80 (92.50%) | 40 / 80 (50.00%) | -34 |
| WNS | -5.165 ns | -0.951 ns | 改善 4.214 ns |
| TNS | -24298.633 ns | -79.533 ns | 明显改善 |
| Setup failing endpoints | 11765 | 197 | -11568 |

- 综合、布局、布线及 bitstream 生成均成功，Vivado 退出码为 0。
- 22073 个可布线网络全部完成，routing errors 为 0。
- DRC 无 Error/Critical Warning；有 42 个 DSP pipeline 建议（DPIP-1 19、DPOP-1 8、DPOP-2 15）。
- 估算总片上功耗 2.471 W，结温 53.5 °C。
- 时序约束尚未满足。最差路径位于 `amplitude_a_filtered` 幅度平滑逻辑，Data Path Delay 8.399 ns；ScopeGen 不在最差路径中。

该结果满足“没有相对基线恶化且明确记录”的 Stage 7 本机检查要求，但不等价于全设计时序收敛。烧写前应由实验人员确认是否接受这一既有风险；若要求严格 timing closure，需要另立任务为幅度平滑链增加流水级并重新验证其延迟影响。

## 4. 候选发布物

- `gateware/stage7_build/top.bit`  
  SHA-256：`A8EB1E0FB9988B4A21AD839BC2A3406972AB1238FD592C6B4E69ED65D036190F`
- `gateware/stage7_build/gateware_stage7.bin`  
  SHA-256：`16D206B1636BB00E6C9D54870B9995DEBEAEFC566223109446838CBC1A5D0DF5`
- `gateware/stage7_build/generated_csrmap.py`  
  SHA-256：`5AC6DFFB83391EA817D4F9994E31B1CC9387772A5246F3F3B5ADFC68F9E97E43`

`.bin` 使用项目正式 `fpga_image_helper.py` 相同的 `bit2bin(..., flip=True)` 转换方式生成。当前文件保持在隔离候选目录中，尚未覆盖正式 `linien_server/gateware.bin`。

## 5. 仍需完成

1. 用户确认旧服务端和旧位流可以回退，并决定是否接受已记录的时序风险。
2. 将本轮匹配的服务端、`csrmap.py` 和 `gateware_stage7.bin` 一起部署。
3. 连续采集 60 秒，验证软件触发、帧 sequence、超时和帧间空隙。
4. 保存正、负、近零 Q10 误差帧以及高幅度 A/B 帧。
5. 完成 raw/PSD 正常结束与主动停止后的 display 恢复验证。
6. 测量两个脉冲包络的间隔和宽度，再确定最终 decimation。

具体操作顺序见 `reports/scopegen_stage7_operator_checklist_20260819.md`。

## 6. 板端部署记录

板卡：`rp-f0caf5.local`（Red Pitaya GNU/Linux Ecosystem 2.07，Ubuntu 22.04，ARMv7）。

2026-08-18 06:19 UTC 已完成候选服务端和位流部署：

- 板端服务包目录：`/usr/local/lib/python3.10/dist-packages/linien_server`。
- `gateware.bin` SHA-256 校验：通过。
- `csrmap.py` SHA-256 校验：通过。
- 回退备份：`/root/FPATS818_stage7_backup_20260818_061857`。
- `linien-server.service`：`active (running)`，主进程 `/usr/bin/python3 /usr/local/bin/linien-server run`。

上述状态仅证明部署、位流文件匹配和服务启动成功；连续 Scope 帧、Q10 正负值、幅度符号、raw/PSD 恢复以及包络覆盖仍需实测。

## 7. GUI 启动兼容修正

板端部署后首次启动 Windows GUI 时发现，Stage 6 已删除 `plot_widget.V=8192`，但 `psd_plot_widget.py` 仍导入并使用该旧常量，导致 GUI 在模块导入阶段退出。现已移除该跨模块依赖和 `psd / V` 二次缩放，并将 PSD 纵轴标为 `Error / Sqrt[Hz]`。这是因为 Stage 5 已在计算 PSD 前把 Q10 整数恢复为小数误差单位，继续除以 8192 会产生错误比例。

- 实际 GUI 虚拟环境完整导入：`GUI_APP_IMPORT_OK`。
- Stage 5 PSD 与 Stage 6 GUI 回归：`17 passed`。
