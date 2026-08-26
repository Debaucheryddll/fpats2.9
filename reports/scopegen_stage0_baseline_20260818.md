# ScopeGen Stage 0 修改前基线

记录日期：2026-08-18  
工作区：E:\fpats_2.9_backup  
计划文档：docs/superpowers/plans/2026-08-18-scopegen-frame-acquisition-restoration.md

## 1. 备份与 Git 状态

- 已创建完整备份：E:\FPATS818_backup
- 备份文件数：6547
- 备份总字节数：502,892,168
- 源目录和备份目录文件数、总字节数一致。
- 关键文件 SHA-256 一致。
- 源目录和备份目录的 Git 工作区状态一致。
- 当前分支：codex/checkpoint-20260629
- 当前 HEAD：dcf90d3
- 相对 origin/codex/checkpoint-20260629：ahead 5
- 建立基线时已有 35 个 tracked 文件被修改，另有多个 untracked 文件或目录。

已有工作区改动全部视为用户现有工作，本阶段没有覆盖或还原这些文件。

## 2. 本地开发环境

- 操作系统：Windows / PowerShell
- Python：3.12.4（D:\anaconda\python.exe）
- pytest：7.4.4
- 本地 pyrp3：未安装
- linien-server 声明的板端依赖：pyrp3>=2.1.0,<3.0，仅 armv7l

因此本地能够验证 HDL 中的 manual trigger 语义，但无法证明实际板卡安装版本是否暴露 TriggerSource.immediately。该 API 名称需要在板端部署或 Stage 4 硬件验证前确认；实现必须保留直接写 manual trigger 寄存器的兼容路径。

## 3. 当前采集常量

当前 linien-common/linien_common/common.py：

- DECIMATION = 8
- MAX_N_POINTS = 16384
- N_POINTS = 2048

现状将 Scope 缓冲深度、正常显示点数和 raw/PSD 点数通过同一组常量间接耦合。目标契约将其拆分为：

- SCOPE_BUFFER_POINTS = 16384
- DISPLAY_FRAME_POINTS = 4096
- RAW_PSD_POINTS = 16384

## 4. 当前 ScopeGen 通道和地址

当前 Python/Migen 名称：

- adc_a
- adc_b
- adc_a_q
- adc_b_q

当前 Verilog 端口和 BRAM 也沿用以上名称。ScopeGen Python 输入为 25 位有符号 Signal，在连接 14 位 Verilog 端口时统一右移 11 位。

当前物理地址协议：

| 地址区域 | 低 14 位通道 | 高 14 位通道 |
|---|---|---|
| 0x10000 | adc_a | adc_b |
| 0x20000 | adc_a_q | adc_b_q |

当前四个 selector CSR：

- scopegen_adc_a_sel：bank 6, offset 0x013, width 4
- scopegen_adc_b_sel：bank 6, offset 0x014, width 4
- scopegen_adc_a_q_sel：bank 6, offset 0x015, width 4
- scopegen_adc_b_q_sel：bank 6, offset 0x016, width 4

当前 registers.py 根据运行状态设置不同映射，并未固定为新的幅度 A、幅度 B、Q10 误差和辅助通道契约。

## 5. 当前触发基线

服务端 program_acquisition_and_rearm 当前使用：

~~~text
TriggerSource.ext_posedge
~~~

当前 LinienModule 没有恢复原版 Sweep/Autolock 触发连接，因此直接进入 Scope 读取路径存在持续等待外部触发的风险。

底层 red_pitaya_scope.v 已确认：

- trigger source 1：manual/software trigger
- trigger source 2/3：A 上升/下降沿
- trigger source 4/5：B 上升/下降沿
- trigger source 6/7：external 上升/下降沿
- trigger source 8/9：ASG 上升/下降沿

Stage 4 默认使用 software/manual trigger，不恢复 Sweep、Autolock 或 ScanTracking 触发。

## 6. 当前 raw/PSD 故障基线

AcquisitionService 初始化 read_from_csr=True。

采集循环进入 CSR 分支时只赋值 data；raw_acquisition_enabled=True 时，发布分支却序列化 data_raw。当前路径可能抛出 UnboundLocalError，导致后台采集线程退出。

这是修改前已存在的问题，Stage 5 将通过互斥的 normal/raw 状态机修复。

## 7. 数值格式与动态范围审计

### 7.1 Q10 误差

- 容器位宽：25 位有符号
- 小数位：10
- 当前限幅：约 ±1024 原始整数，即约 ±1.0
- 14 位有符号存储范围：-8192～8191

结论：Q10 原始整数可以逐位无损存入 14 位 Scope 通道。不能沿用统一右移 11 位；必须单独对齐。

### 7.2 幅度 A/B

- 来源：ErrorSignalCalculator 的 25 位无符号幅度输出
- 理论原始范围：0～2^25-1
- 目标 Scope 格式：取原始幅度高 14 位，即 raw >> 11
- Scope 存储范围：0～16383，无符号

该映射覆盖完整 25 位幅度范围，不会溢出。服务端必须使用同一右移比例恢复显示量。

仿真审计：

| 输入/增益条件 | 25 位幅度原始值 | 右移 11 后 |
|---|---:|---:|
| I=Q=8191<<11，默认补偿增益 2487 | 5,930,183 | 2895 |
| I=Q=8191<<11，Q4.12 unity 增益 4096 | 9,766,800 | 4768 |
| 25 位 I/Q 满量程，Q4.12 unity 增益 | 9,767,990 | 4769 |

结论：

- 默认和 unity 审计用例均在无符号 14 位范围内。
- 任何有效 25 位幅度值右移 11 后都不会超过 16383。
- 当前 Verilog 对四路统一使用 $signed(...)，因此 8192～16383 会被错误解释为负数；Stage 2 必须将 amplitude A/B 的累加和解包改为无符号。
- 幅度会损失低 11 位，这是约定的显示量化；误差 Q10 不允许采用该量化。

### 7.3 第四通道

第四通道命名为 auxiliary_signal，初始连接 zero。格式在信号用途确定前保持未定义，当前验收要求是整帧为零且不绘制。

## 8. FPGA 资源与时序基线

器件：xc7z010-clg400-1

报告时间：2026-06-29。报告早于当前未提交改动，只能作为已有构建基线，Stage 7 必须重新综合。

| 资源 | 已用 | 总量 | 利用率 |
|---|---:|---:|---:|
| Slice LUT | 13,044 | 17,600 | 74.11% |
| Slice Register | 14,213 | 35,200 | 40.38% |
| Block RAM Tile / RAMB36 | 32 | 60 | 53.33% |
| DSP48E1 | 74 | 80 | 92.50% |

ScopeGen/red_pitaya_scope 单独使用 28 个 RAMB36。

时序：

- WNS：-5.165 ns
- TNS：-24,298.633 ns
- 失败端点：11,765
- 报告结论：Timing constraints are not met

后续 Gateware 修改不得只判断“能否综合”，必须比较资源和关键路径增量。

## 9. 修改前测试基线

运行的相关测试组：

- test_error_signal_cordic_amplitude.py
- test_acquisition_latest_state.py
- test_gui_amplitude_curves.py
- test_gui_plot_callback_resilience.py
- test_plot_data.py
- test_performance_stats.py
- test_server_load_shedding.py

结果：

- 43 passed
- 1 failed
- 1 warning

已有失败：

- tests/test_gui_plot_callback_resilience.py::test_plot_dispatch_continues_after_one_callback_fails
- 原因：被单独加载的方法引用 monotonic，但测试注入环境没有提供 monotonic，触发 NameError。

另外两个文件在测试收集阶段已有错误：

1. tests/test_common.py
   - 无法从 linien_common.common 导入 SpectrumUncorrelatedException。
2. tests/test_registers.py
   - 测试 stub 中的 linien_server.iir_coeffs 不提供 registers.py 当前导入的 make_filter。

上述失败均在 Stage 1 契约测试创建前出现，本阶段不顺手修复。

## 10. Stage 0 结论

Stage 0 已形成以下可比较基线：

- 完整可恢复项目备份。
- Git 分支、HEAD 和已有工作区改动记录。
- Python/pytest/板端依赖状态。
- Scope 四通道、CSR、BRAM 地址和触发行为记录。
- Q10 与幅度动态范围审计。
- FPGA 资源和时序报告。
- 相关测试通过/失败清单。

已知限制：

- 本机没有 pyrp3，板端 TriggerSource 枚举仍需在硬件环境确认。
- 现存 Vivado 报告不是当前脏工作区重新综合结果。
- 当前测试集本身存在 1 个失败和 2 个收集错误。

