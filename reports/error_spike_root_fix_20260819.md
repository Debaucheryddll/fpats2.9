# 误差信号尖刺根本修复记录

日期：2026-08-19

## 原因

B 通道未接入实验信号，约 4 counts 的读数是电气底噪。旧逻辑要求 A、B
分别超过门限；B 的噪声在门限附近波动时，FPGA 会把 Q10 误差信号强制写成
零。ScopeGen 对连续样本降采样求平均后，这些零值表现为不同深度的向下尖刺。

此外，旧除法器只流水传递了数值和有效位，没有流水传递商的符号。连续输入
正、负分子时，输出商可能错误使用当前输入的符号，而不是对应事务的符号。

## 修复

- 有效条件改为总幅度 `A+B`，不再要求 A、B 单独超过门限。
- 总幅度进入门限为 3 ADC-equivalent counts，退出门限为 2 counts，形成滞回。
- A 有信号、B 只有底噪时允许输出有效的 `E=(A-B)/(A+B)`，结果趋近 `+1`。
- 总信号无效时保持最后一个有效误差，不再向 ScopeGen 注入零值。
- 除法器符号随完整 36 级流水线传递，与商和 `done` 严格对齐。
- 没有新增 CSR；重新生成的 CSR ABI 与 Stage 7 完全一致。

## 验证

- 误差信号、除法器、ScopeGen 和服务端相关回归：57 passed。
- 格式调整后除法器专项复验：2 passed。
- Vivado 2020.2 综合、布局、布线和 bitstream 生成成功。
- Routing：21930/21930 fully routed，routing errors 为 0。
- 资源：11784 LUT（66.95%）、12706 Register（36.10%）、30 BRAM
  Tile（50%）、40 DSP（50%）。
- 时序：WNS -0.755 ns，TNS -122.442 ns，仍未完全收敛；最差路径仍属于幅度
  平滑逻辑。本轮结果优于 Stage 7 的 WNS -0.951 ns。
- DRC：0 Error、0 Critical Warning；42 个既有 DSP pipeline 建议。

## 部署文件

- `deploy/stage8_spikefix_20260819/gateware.bin`
  - SHA-256：`E56902217D9DA0A0C370C01F75CC697D928F56769D105EC2C6A5F7CBB20655FD`
- `deploy/stage8_spikefix_20260819/csrmap.py`
  - SHA-256：`5AC6DFFB83391EA817D4F9994E31B1CC9387772A5246F3F3B5ADFC68F9E97E43`

`csrmap.py` 与当前服务端文件哈希相同，这是因为本轮只修复数据通路，没有改变
CSR 地址、宽度或数量。部署时仍建议让 `.bin` 与该 `csrmap.py` 成对替换和校验。
