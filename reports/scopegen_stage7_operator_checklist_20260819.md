# ScopeGen Stage 7 板上验证操作清单

日期：2026-08-19  
状态：本机验证及板端部署完成，正在进行板上数据链路验证；候选位流存在已记录的非 ScopeGen 时序违例

## 1. 工作分工

本机自动完成：

1. Stage 1～6 Python 联合回归。
2. ScopeGen 算术和重复软件触发 HDL 仿真。
3. 从当前源码重新生成 Top 和 CSR 映射。
4. Vivado 综合、布局布线、位流生成及资源/时序比较。
5. 准备采集记录和结果分析工具。

需要实验人员配合：

1. 确认 Red Pitaya 型号为 STEMlab 125-14，并保持稳定供电和网络。
2. 确认当前可回退的旧 `gateware.bin` 和服务端备份仍可用。
3. 确认接受本轮已记录的幅度平滑路径时序风险后，允许部署相互匹配的新服务端和候选位流。
4. 按本文连接实验信号，观察 GUI，并保存指定数据。

## 2. 烧写前检查

未满足以下条件时不要上板：

- Python 相关回归全部通过。
- 两组 HDL 仿真均出现 `PASS`。
- 新生成 CSR 中四个 selector 与服务端 `csrmap.py` 一致。
- Vivado 能生成位流。
- 新报告已记录 LUT、寄存器、BRAM、DSP、WNS 和 TNS。
- 即使时序仍不满足，也必须确认没有相对基线出现不可接受的恶化。
- 旧位流和旧服务端可恢复。

## 3. 实验接线

- Amplitude A 的实验输入接 FAST IN 1。
- Amplitude B 的实验输入接 FAST IN 2。
- 两个输入必须共地，幅度不得超过 Red Pitaya 输入量程。
- 本验证不连接 Sweep、Autolock 或 ScanTracking 触发。
- 如果使用双通道信号源验证符号，两个通道应同频、相位稳定，并能独立微调幅度。

第一次验证建议先断开高风险执行器，只观察采集和显示；确认输出配置安全后再恢复完整实验回路。

## 4. 上板后的验证顺序

### 4.1 软件触发和连续帧

1. 启动板端服务端并连接 GUI。
2. 查询 Scope acquisition status。
3. 连续观察至少 60 秒。
4. 确认状态在 `capturing/ready` 间运行，`healthy=true`。
5. 确认 sequence 持续增加，没有永久停在等待触发。
6. 记录 timeout、retry 和连续失败次数；正常情况下应为 0。

在已经安装本项目客户端依赖的 Python 环境中，可用下列命令自动保存帧和统计结果；将 `<板卡IP>` 替换为实际地址，密码不写在命令行时会安全提示输入：

```powershell
python scripts\capture_stage7_scope_frames.py --host <板卡IP> --duration 60 --autostart-server
```

结果默认写入 `outputs/scopegen_stage7_board_时间戳/`，其中包含 `summary.json`、`frames.csv` 和最多 50 个原始 `.npz` 帧。若当前 Python 环境提示缺少 `rpyc`、`fabric` 或 Linien 包，应切换到正常运行该项目 GUI/客户端的环境，不要临时在 Red Pitaya 板端安装桌面依赖。

### 4.2 三条 GUI 曲线

分别切换：

- Show Amplitude A；
- Show Amplitude B；
- Show Error Signal。

确认每个开关只影响自己的曲线。GUI 中不得出现 Amplitude A+B 或 Auxiliary 曲线。

### 4.3 Q10 正负值和小数

依次产生三种输入：

1. A 幅度略大于 B：Error 应为正。
2. A 幅度略小于 B：Error 应为负。
3. A 与 B 尽量相等：Error 应接近 0。

必须保存原始 `error_signal` 整数。检查值中包含 `-1`、`1`、`341` 一类非 1024 整倍数时，GUI 应分别显示 `-1/1024`、`1/1024`、`341/1024`，而不是被截断为 0。

### 4.4 幅度无符号解释

在安全输入量程内逐步提高 A、B 幅度：

- 所有幅度样本必须始终大于或等于 0。
- 跨过较高幅度时曲线不得突然翻转为负数。
- 若实验条件能使 Scope 14 位存储值超过 8191，应专门保存该帧作为板上符号边界证据。

### 4.5 raw/PSD 往返

1. 启动一次 PSD 采集。
2. 确认 raw 帧为 16384 点 `error_signal_q10`。
3. 正常完成一次 PSD。
4. 再主动停止一次 PSD。
5. 两种情况下都确认 GUI 自动恢复正常 4096 点 display 帧。

### 4.6 帧率和帧间空隙

连续记录至少 60 秒：

- 每帧 sequence；
- GUI/客户端收到帧的本机时间；
- point_count、decimation、sample_interval；
- Scope 状态和失败次数；
- payload 字节数。

根据 sequence 差值检查漏帧，根据到达时间差统计平均值、P95 和最大帧间隔。由于软件触发、BRAM 读取和网络传输之间存在空隙，该结果用于判断当前捕获概率是否可接受。

## 5. 两个脉冲包络与 decimation

一帧时间窗为：

```text
T_frame = 4096 × D / 125 MHz
```

先从实测帧中记录：

- 两个包络峰值间隔 `T_gap`；
- 每个包络完整宽度 `T_width`；
- 希望保留的前后余量 `T_margin`。

覆盖条件：

```text
4096 × D / 125 MHz >= T_gap + T_width + T_margin
```

同时建议每个包络至少保留 100 点：

```text
D / 125 MHz <= T_width / 100
```

计算满足条件的 D 后向上选择最接近的二次幂，再进行一次完整采集确认。当前默认 `D=8` 的帧窗只有 262.144 µs；如果历史约 6.1 s 的峰间隔仍适用，候选值 `D=2^19` 可提供约 17.18 s 的帧窗，但最终值必须以本次实验实测为准。

修改正常显示 D 只改变运行时 Scope decimation 和软件常量，不需要重新设计 Scope BRAM；仍需重新部署匹配的 common/server 软件并重新运行时间轴测试。

## 6. 需要保存的证据

- Vivado 资源、时序、DRC 和 route status 报告。
- 最终 `.bit` 和 `gateware.bin` 的 SHA-256。
- 至少一帧正 Error、一帧负 Error、一帧近零 Error。
- 至少一帧高幅度 A/B 数据。
- PSD 完成及停止后恢复 display 的记录。
- 60 秒帧率/空隙统计。
- 包络峰间隔、宽度、最终 decimation 和最终帧窗。
- GUI 三个开关的人工检查结果。

上述数据齐全后，才能将 Stage 7 和整个 ScopeGen 改造标记完成。
