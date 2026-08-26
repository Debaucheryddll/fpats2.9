# ScopeGen Stage 2 Gateware 实施报告

记录日期：2026-08-18  
前置契约：reports/scopegen_stage1_contract_20260818.md

## 1. 完成内容

Stage 2 已完成 ScopeGen Gateware 的语义通道、位宽格式和降采样算术改造。

四通道顺序：

| 通道 | Migen/Verilog 名称 | 进入 14 位 Scope 的方式 | 降采样符号 |
|---|---|---|---|
| CH0 | amplitude_a | 25 位无符号值的 [24:11] | 无符号 |
| CH1 | amplitude_b | 25 位无符号值的 [24:11] | 无符号 |
| CH2 | error_signal_q10 | 有符号 Q10 的 [13:0] | 有符号 |
| CH3 | auxiliary_signal | 暂用高 14 位，当前 selector 默认 zero | 暂按有符号 |

## 2. 修改文件

### gateware/lowlevel/scopegen.py

- 将 adc_a/adc_b/adc_a_q/adc_b_q 替换为四个语义信号。
- 幅度 A/B 改为 25 位无符号 Signal。
- 误差和辅助通道保留有符号 Signal。
- 幅度 A/B 连接 Verilog 时使用 [24:11]。
- Q10 误差连接 Verilog 时使用 [13:0]，不再统一右移 11 位。
- auxiliary_signal 当前保持临时格式，实际 selector 默认选择 zero。

### gateware/logic/errorsignalcalculator_1.py

仅扩展 signal_out：

- 保留 out_e。
- 保留 amplitude_signal_out，继续用于总幅度门限。
- 新增 amplitude_signal_a_out。
- 新增 amplitude_signal_b_out。

没有修改现有 CORDIC、增益、平滑、门限、除法或误差计算。

新增 A/B 输出后，cross_connect 可以在 Stage 3 将 Scope 的幅度通道 selector 固定到这两个信号。

### gateware/verilog/red_pitaya_scope.v

- 四个端口、数据寄存器、累加器、BRAM 和读回信号全部使用语义名称。
- amplitude_a_sum 和 amplitude_b_sum 为 48 位无符号累加器。
- error_signal_q10_sum 和 auxiliary_signal_sum 为 48 位有符号累加器。
- 复用 averaged_sample 函数选择各个二次幂降采样对应的 14 位商。
- 幅度阈值比较改为无符号比较。
- A/B 默认阈值都设为无符号 5000。
- BRAM 深度仍为 2^14 = 16384。
- 0x10000 仍打包第一对通道，现为 amplitude A/B。
- 0x20000 仍打包第二对通道，现为 error Q10/auxiliary。
- 32 位字中的两个 14 位字段位置保持不变。

## 3. Cross-connect 和固定映射边界

ScopeGen 输入仍由现有 cross_connect 生成的 selector CSR 驱动。

本阶段没有在 LinienModule 中增加第二组直接组合驱动，原因是：

- cross_connect 已经同步驱动 ScopeGen.signal_in。
- 再直接连接同一 Signal 会造成多驱动。
- CSR 的语义重命名和固定 selector 数值属于 Stage 3，必须与服务端 csrmap/registers 原子更新。

Stage 2 已完成 Gateware 结构准备：

- Scope 输入具有正确语义和格式。
- ErrorSignalCalculator 已向 selector 信号表公开 A/B 独立幅度。
- auxiliary selector 的复位值仍选择信号表索引 0，即 zero。

在 Stage 3 完成前，不应把当前 Gateware 单独部署到板卡，因为旧服务端仍使用旧 selector 名称。

## 4. 测试

### 4.1 Stage 1/2 Python 契约与回归

运行：

~~~powershell
D:\anaconda\python.exe -m pytest \
  tests/test_scopegen_frame_contract.py \
  tests/test_scopegen_stage2_gateware.py \
  tests/test_error_signal_cordic_amplitude.py \
  tests/test_amplitude_gain_configuration.py -q -rxX
~~~

结果：

~~~text
38 passed, 2 xfailed
~~~

两个 xfail 均属于 Stage 3：

- csrmap 的新 selector 名称。
- common.py 的 4096/16384 独立点数常量。

### 4.2 Migen 展开

tests/test_scopegen_stage2_gateware.py 实际实例化 ScopeGen 并生成 Verilog，验证：

- amplitude_a/amplitude_b 为无符号。
- error_signal_q10/auxiliary_signal 为有符号。
- 实例端口名称正确。
- amplitude A/B 连接 [24:11]。
- error Q10 连接 [13:0]。

结果：

~~~text
2 passed
~~~

### 4.3 Vivado Verilog 编译

使用 Vivado 2020.2 xvlog 编译：

- gateware/verilog/bus_clk_bridge.v
- gateware/verilog/red_pitaya_scope.v
- tests/red_pitaya_scope_stage2_tb.v

结果：语法分析和 elaboration 通过。

### 4.4 Vivado 算术仿真

测试场景：

- amplitude A 两点为 8191 和 8192。
- Q10 error 两点为 -341 和 -343。
- decimation = 2，average enabled。
- auxiliary = 0。

结果：

~~~text
amplitude A sum = 16383
amplitude A average = 8191
Q10 error sum = -684
Q10 error average = -342
auxiliary = 0
PASS scopegen Stage 2 channel arithmetic
~~~

8191/8192 跨越 14 位有符号边界，因此该用例可以识别旧的错误有符号幅度累加。

## 5. 本阶段未做

- 未修改 linien-server/linien_server/csrmap.py。
- 未修改 linien-server/linien_server/registers.py。
- 未修改采集服务状态机。
- 未修改 normal/raw 帧长。
- 未修改 GUI。
- 未生成或部署新位流。
- 未执行完整 Vivado 综合、布局布线或时序分析。

完整综合和资源/时序比较仍按计划在系统验证阶段进行；在 Stage 3 完成前也不具备可部署的软件/位流 ABI。

## 6. Stage 2 完成判定

- 四通道语义名称已经落实到 Migen 和 Verilog。
- 幅度 A/B 已按无符号格式处理。
- Q10 误差低位已经无损进入 14 位 Scope。
- A/B 独立幅度已暴露给 Scope selector。
- BRAM 深度、地址和打包位置保持兼容。
- Python、Migen、Verilog 编译和 Vivado 算术仿真均通过。
- Stage 3 尚未实现内容保持为明确 xfail。

Stage 2 完成，可以在用户审阅后进入 Stage 3。

