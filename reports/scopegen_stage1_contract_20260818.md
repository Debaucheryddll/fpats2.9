# ScopeGen Stage 1 通道与数据格式契约

记录日期：2026-08-18  
契约测试：tests/test_scopegen_frame_contract.py  
Stage 0 基线：reports/scopegen_stage0_baseline_20260818.md

## 1. Stage 1 结果

Stage 1 已冻结以下行为：

| 通道 | 名称 | Scope 存储格式 | 地址/位置 |
|---|---|---|---|
| CH0 | amplitude_a | 14 位无符号 | 0x10000 低 14 位 |
| CH1 | amplitude_b | 14 位无符号 | 0x10000 高半字有效 14 位 |
| CH2 | error_signal_q10 | 14 位有符号 Q10 | 0x20000 低 14 位 |
| CH3 | auxiliary_signal | 当前为零 | 0x20000 高半字有效 14 位 |

同时冻结：

- Scope 物理深度：16384 点。
- 正常显示帧：4096 点。
- raw/PSD 帧：16384 点。
- amplitude sum 不占用 Scope 通道且不绘图。
- Q10 误差的原始整数必须逐位无损往返。
- 幅度必须按无符号 14 位解包。

## 2. 幅度格式

25 位幅度原始值映射为：

~~~text
scope_amplitude_u14 = amplitude_raw_u25 >> 11
~~~

该映射将完整的 25 位无符号动态范围映射至 14 位无符号动态范围：

~~~text
0 .. 33,554,431  →  0 .. 16,383
~~~

必须保留低 11 位对应的比例信息，服务端恢复显示值时使用同一缩放。幅度量化是有意的显示格式；不能把该规则应用到 Q10 误差。

契约覆盖了 8191/8192 边界，明确证明：

- 8192 是合法幅度。
- 将 8192 当作有符号 14 位会得到 -8192。
- 因此 Gateware 累加、BRAM 读取和服务端解包必须按通道区分符号。

## 3. Q10 误差格式

测试值：

- -1024
- -1
- 0
- 1
- 341
- 1024

每个值均通过：

~~~text
Q10 整数
→ 14 位二进制补码
→ 14 位有符号解包
→ 原 Q10 整数
~~~

测试同时验证显示换算保持：

~~~text
display_error = error_q10 / 1024
~~~

## 4. 测试结果

运行：

~~~powershell
$env:PYTHONPATH='linien-common;linien-server;linien-client;linien-gui;.;.tmp_migen_test'
D:\anaconda\python.exe -m pytest tests/test_scopegen_frame_contract.py -q -rxX
~~~

结果：

~~~text
15 passed, 5 xfailed
~~~

15 个通过项覆盖：

- 四通道顺序。
- 两块 BRAM 地址布局。
- Q10 正负值和边界往返。
- 幅度 8191/8192/16383 边界。
- 32 位字的两路 14 位打包。
- 4096/16384 点数分离。

5 个严格预期失败对应尚未进入的实现阶段：

1. ScopeGen Python/Migen 语义名称——Stage 2。
2. ScopeGen Verilog 端口和 BRAM 语义名称——Stage 2。
3. Verilog 幅度无符号处理——Stage 2。
4. CSR selector 语义名称——Stage 3。
5. common.py 独立点数常量——Stage 3。

这些测试使用 strict xfail。实现完成后如果仍保留 xfail 标记，pytest 会以 XPASS 失败提醒移除标记并将测试正式转绿。

## 5. 对 Stage 2 的输入

Stage 2 必须遵守：

1. ScopeGen Python 通道顺序严格为 amplitude_a、amplitude_b、error_signal_q10、auxiliary_signal。
2. Verilog 端口、内部数据、累加器和 BRAM 使用相同语义名称。
3. amplitude A/B 使用无符号 14 位数据和无符号累加。
4. error 使用有符号 Q10，不能统一右移丢失低位。
5. auxiliary 初始连接 zero。
6. BRAM 深度、0x10000/0x20000 地址和 32 位打包位置保持兼容。
7. Stage 2 不提前修改 CSR、服务端状态机或 GUI。

## 6. Stage 1 完成判定

- 通道名称、顺序和地址已经通过可执行测试固定。
- Q10 精度要求已经通过逐整数位测试固定。
- 幅度无符号边界已经通过测试固定。
- 幅度 25 位到 14 位映射已经确定。
- 第四通道 zero 行为已经确定。
- 尚未实现部分均有明确、可追踪的预期失败。

Stage 1 完成，可以在用户审阅后进入 Stage 2。

