# FPATS / Linien ScopeGen 改造与 STEMlab ADC 排查交接记忆

更新时间：2026-08-20  
工作目录：`E:\fpats_2.9_backup`  
开发板：Red Pitaya STEMlab 125-14 v1.1，主机名 `rp-f0caf5.local`，已使用地址 `192.168.137.2`

> 本文件用于把当前长对话完整交接给下一个对话。下一个处理者应先阅读本文件及所列报告，不要仅凭某一条测试结果继续修改 FPGA。文中的“已确认”“推断”“未确认”必须严格区分。

## 1. 当前总体状态

项目目标是把此前改成“实时标量绘图”的采集方式恢复为 Linien 原版的整帧 ScopeGen 思路，同时采集和显示：

1. Amplitude A；
2. Amplitude B；
3. Error（Q10 小数）；
4. Auxiliary（暂未定义，当前固定为 0）。

Amplitude A+B 仅用于门限判定，不单独绘图。当前阶段不考虑 Sweep、Autolock 和 ScanTracking，ScopeGen 使用软件立即触发。

Stage 0 至 Stage 8 的主体功能已经完成；Stage 8 的误差信号尖刺根本修复已经由用户实际确认有效。随后为了把 GUI 显示从 4096 点扩大到 16384 点，完成了 Stage 9 和 Stage 9.1。开发板之后出现 Scope 区域 MMIO `Bus error`，`linien-server` 最终因 `SIGBUS` 退出。该故障在回退到 Stage 8、Stage 7、原版 6.30 gateware 后仍可复现，因此不能简单归因于 16384 点软件修改。

目前硬件测量显示：ADC 差分输入时钟已经到达 C35/C30，多个 ADC 周围去耦电容约为 1.833 V，主要电源测试点也合理。硬件没有明显的“无时钟/无供电”故障，但 ADC 输出时钟、准确参考电压以及系统 overlay/MMIO 映射仍未最终验证。

## 2. Git 与工作区状态

- Git 分支：`codex/checkpoint-20260629`
- 当前已知 HEAD：`dcf90d3`
- 工作区含大量未提交修改和新增构建/部署产物；Stage 0 之后的全部工作不能假定已经进入 GitHub。
- 不要执行 `git reset --hard`、`git checkout -- .` 等破坏性命令。
- 全项目初始安全备份：`E:\FPATS818_backup`
- Stage 0 备份核对记录：6547 个文件、502,892,168 字节，源与备份当时一致。

当前源码中可能同时含正式功能和 Stage 9.2～9.4 的诊断性 FPGA 修改。继续正式构建前，必须先依据报告和 diff 分离诊断代码，不能把当前工作树直接当作“生产版”。

## 3. 已冻结的采集与显示契约

### 3.1 四通道语义

| Scope 通道 | 名称 | 原始含义 | 存储/解释 |
|---|---|---|---|
| CH0 | Amplitude A | 通道 A CORDIC 幅值 | 原始 25 位无符号，Scope 中保存高 14 位，服务端恢复比例 |
| CH1 | Amplitude B | 通道 B CORDIC 幅值 | 原始 25 位无符号，Scope 中保存高 14 位，服务端恢复比例 |
| CH2 | Error Q10 | 误差信号 | 14 位有符号可精确保留当前 Q10 范围；GUI 除以 1024 显示小数 |
| CH3 | Auxiliary | 暂未定义 | 当前固定为 0 |

注意：幅值必须按无符号处理；误差信号必须保留小数，不可先转成整数物理量。

### 3.2 帧长度与模式

- FPGA Scope BRAM 物理深度：16384 点/通道。
- Stage 8 正常显示：4096 点；Raw/PSD：16384 点。
- Stage 9：GUI 普通显示扩为 16384 点。
- Stage 9.1：仍显示 16384 点，但底层每个物理 buffer 分 4 次、每次 4096 点读取后拼接。
- Stage 9/9.1 是服务端/公共 Python 层改动，不要求重新生成用于功能变化的 gateware；应和 Stage 8 正常 gateware 配套。

## 4. 各阶段完成情况

### Stage 0：基线与安全备份

- 建立 `E:\FPATS818_backup`。
- 记录项目结构、关键路径和测试基线。

### Stage 1：四通道数据契约

- 定义 Amplitude A、Amplitude B、Error Q10、Auxiliary 四通道。
- 当时显示 4096 点，Raw/PSD 16384 点。
- 当时测试结果：15 passed，5 xfailed。

### Stage 2：FPGA 通道语义与位宽处理

- Migen/Verilog 连接四路 Scope 信号。
- 幅值明确按 unsigned 处理，并选择适合 Scope 14 位存储的高位。
- Error Q10 精确保留。
- 测试曾达到 38 passed、2 xfailed，Vivado 仿真通过。

### Stage 3：服务端 CSR/BRAM 读取

通道选择 CSR：

- `scopegen_amplitude_a_sel`：索引 9，bank 6 offset `0x013`
- `scopegen_amplitude_b_sel`：索引 10，offset `0x014`
- `scopegen_error_q10_sel`：索引 7，offset `0x015`
- `scopegen_auxiliary_sel`：索引 0，offset `0x016`

BRAM 约定：

- `0x10000`：Amplitude A 位 `[13:0]`，Amplitude B 位 `[29:16]`
- `0x20000`：Error 与 Auxiliary

### Stage 4：无 Sweep/Autolock 的软件立即触发

服务端采用 reset/configure/arm/software-trigger/wait/read 流程，带自适应超时和最多 3 次重试，不再等待已删除的 Sweep/Autolock 外部触发。

### Stage 5：Display 与 Raw/PSD 路径分离

- 显式区分 DISPLAY 与 RAW_PSD。
- Raw error 为 Q10、16384 点。
- 修复 `raw_acquisition_enabled=True` 下可能使用未赋值 `data_raw` 的风险。
- 清理 PSD 模式退出和异常恢复。

### Stage 6：GUI 整帧绘图

- GUI 绘制 A、B、Error 三条整帧曲线。
- 使用真实时间轴。
- Error 显示值为 `raw_q10 / 1024`。
- Auxiliary 暂不显示。

另修复 GUI 启动错误：`psd_plot_widget.py` 曾导入已经不存在的 `V`，已移除不再需要的引用。之后验证过 `GUI_APP_IMPORT_OK`。

### Stage 7：本地构建、csrmap 与部署包

- 使用项目自带 `fpga-image-helper` 生成 `csrmap.py`。
- 193 个 CSR 匹配。
- Stage 7 bitstream：
  - `top.bit` SHA256：`A8EB1E0FB9988B4A21AD839BC2A3406972AB1238FD592C6B4E69ED65D036190F`
  - `gateware_stage7.bin` SHA256：`16D206B1636BB00E6C9D54870B9995DEBEAEFC566223109446838CBC1A5D0DF5`
  - `csrmap.py` SHA256：`5AC6DFFB83391EA817D4F9994E31B1CC9387772A5246F3F3B5ADFC68F9E97E43`
- 资源：11851 LUT、12772 registers、30 BRAM tiles、40 DSP。
- 时序：WNS -0.951 ns，TNS -79.533 ns，197 failing endpoints。最差路径主要不是 Scope，而是 amplitude smoothing；正式使用前仍应继续关注时序收敛。

### Stage 8：误差信号尖刺根本修复

用户发现 B 通道未接信号，仅约 4 counts 电噪声。旧逻辑要求 A 和 B 分别超过门限，导致有效标志反复失效，并把 error 强制清零；在整帧/平均显示中表现为向下尖刺。同时 divider 的符号与数据流水延迟未严格对齐。

修复内容：

- 有效性改为依据 Amplitude A+B 总幅度。
- 进入有效状态连续 3 个样本，退出连续 2 个样本，形成迟滞。
- 无效期间保持最近一个有效 error，而不是写 0。
- divider sign 延迟对齐 36 级流水。

用户在开发板上验证后明确反馈：误差信号尖刺已经消失。

Stage 8 gateware：

- SHA256：`E56902217D9DA0A0C370C01F75CC697D928F56769D105EC2C6A5F7CBB20655FD`
- `csrmap.py` SHA256：`5AC6DFFB83391EA817D4F9994E31B1CC9387772A5246F3F3B5ADFC68F9E97E43`
- 资源：11784 LUT、12706 registers、30 BRAM、40 DSP。
- 时序：WNS -0.755 ns，TNS -122.442 ns；routing/DRC 正常，但仍存在负时序裕量。

### “保存最近 5 帧”功能

原 GUI 中“Record Power A/B samples (50 Hz)”功能被改为保存最近 GUI 显示的 5 个完整 Scope 帧：

- 内部 deque 保存最近 5 帧。
- 用户勾选/触发时，按时间顺序输出 5 个 CSV。
- 文件名末尾 `_1`～`_5`，1 最旧、5 最新。
- 字段包含 sample index、time、A counts/Vpp、B counts/Vpp、error decimal/error_q10。
- 主要实现：`linien-gui/linien_gui/scope_frame_export.py`
- 测试：`tests/test_scope_frame_export.py`

### Stage 9：显示扩展到 16384 点

- 把普通 GUI 显示帧由 4096 改为 16384。
- 此阶段是 Python/服务端协议层改动。
- 当时测试：64 tests passed。

### Stage 9.1：16384 显示，底层 4×4096 分块读取

- 保留 16384 点完整显示。
- 每个 Scope 物理 buffer 分 4 次，每次读取 4096 点，再拼成 16384 点。
- 当时测试：89 tests passed。
- 该包应作为 Stage 8 正常完整恢复包之后的软件覆盖层使用。

### Stage 9.2～9.4：仅用于 ADC/总线诊断

这些 gateware 是诊断镜像，不是正式功能版本：

- Stage 9.2：ADC clock recovery/status 诊断。
- Stage 9.3：ADC frequency counter 诊断；首次暴露方式存在总线字节读取问题，得到重复 `0x010101`，不能当真实计数。
- Stage 9.4：修复诊断寄存器总线读取，得到变化的边沿计数和 `status=0x09`。

不要把 Stage 9.2～9.4 镜像作为最终 Linien 运行镜像。

## 5. 本地部署/备份产物清单

### 5.1 正常功能恢复基线

| 文件 | 用途 | SHA256 |
|---|---|---|
| `deploy\fpats_stage8_full_board_restore_20260819.tar.gz` | 推荐的完整 Stage 8 正常恢复包 | `65E75B04EF18E6788CB5B7423BDA0E1CA132958EC062076E801D53C9DF91B591` |
| `deploy\stage8_spikefix_20260819\gateware.bin` | 已消除尖刺的正常 gateware | `E56902217D9DA0A0C370C01F75CC697D928F56769D105EC2C6A5F7CBB20655FD` |
| `deploy\stage8_spikefix_20260819\csrmap.py` | 与 Stage 8 gateware 配套 | `5AC6DFFB83391EA817D4F9994E31B1CC9387772A5246F3F3B5ADFC68F9E97E43` |
| `deploy\stage7_board_bundle_20260819\fpats_stage7_board_payload.tar.gz` | 较早的 Stage 7 回退包 | `8B6648D2A94AD53B3FCA2CFB6B5AAD8BAB8E261824721B3AEB475DDA672D5DF0` |

### 5.2 16384 点软件覆盖层

| 文件 | 用途 | SHA256 |
|---|---|---|
| `deploy\stage9_display_16384_20260819\fpats_stage9_display_16384.tar.gz` | Stage 9：16384 点显示 | `E2D69B91585B6C887C4493F0DA34A456CBE3E9155688994D70CC4DD6A36993BE` |
| `deploy\stage9_1_scope_chunked_20260819\fpats_stage9_1_scope_chunked.tar.gz` | 推荐 Stage 9.1：16384 点显示、4×4096 读取 | `87CB1C7A83F8B6374206CC648E11C89160965A597FF71AC00FF257722D7042E3` |
| `deploy\stage9_diagnostic_rollback_4096_20260819\fpats_stage9_diagnostic_rollback_4096.tar.gz` | 临时回退至 4096 的诊断包 | `D6FC63DBC464A74B6C9A4070B7A08A3130B5BFC2CADFBFC3C5B8AFC9A46410EB` |

推荐最终恢复顺序是：先恢复 Stage 8 完整正常包，再叠加 Stage 9.1 软件包。当前 MMIO/SIGBUS 未解决前，不要继续执行这一部署。

### 5.3 诊断镜像

| 镜像 | SHA256 |
|---|---|
| Stage 9.2 clock recovery | `640953E07B08CA7D26318C2B4A6628F8647CA555F57EFF55B7580B8752360518` |
| Stage 9.3 ADC frequency | `69DFBDCCE7CB2E24DF24DD92C263538A05D88B5FD1F2514BC08AFFBEB160C8A2` |
| Stage 9.4 bus-fixed ADC frequency | `78F7B1FE3E124EF094879E8DF9694D329AB7ED58C187AC1443285CBEF1B34276` |

诊断包 `deploy\fpats_stage9_2_clock_recovery_20260819.tar.gz` SHA256：`D506BB917CD494362CC4832AC90CB888A0248318FEA6C67A6CD52043B7BA304C`。

### 5.4 已知开发板端备份目录

- `/root/FPATS818_stage7_backup_20260818_061857`
- `/root/FPATS818_stage9_1_before_4096_ab_20260818_070137`
- `/root/numpy_1.26.4_backup_20260818_072145`

Stage 8 完整恢复脚本可能另建了带时间戳的备份，但当前对话没有保留其准确路径，不应猜测。连接开发板后用 `ls -ld /root/FPATS818* /root/numpy*` 重新盘点。

## 6. 开发板环境与服务状态

- OS：Ubuntu 22.04.5 LTS，armv7l。
- Red Pitaya Ecosystem：2.07，build `3afd5c148`。
- 型号：`z10_125`。
- Linien 安装目录：`/usr/local/lib/python3.10/dist-packages/linien_server`。
- systemd 服务：`linien-server.service`。
- 服务端预期端口曾使用 18862。
- 官方 FPGA overlay：v0.94。
- `cat /sys/class/fpga_manager/fpga0/state` 返回 `operating`。

当前确切安装文件不能仅凭历史记录假定。下一次连接首先记录：

```bash
INSTALL_DIR=/usr/local/lib/python3.10/dist-packages/linien_server
sha256sum "$INSTALL_DIR/gateware.bin" "$INSTALL_DIR/csrmap.py"
systemctl --no-pager --full status linien-server.service
journalctl -u linien-server.service -n 150 --no-pager
```

## 7. NumPy/SciPy 处理记录

板端曾存在：

- NumPy 1.26.4：`/usr/local/lib/python3.10/dist-packages`
- SciPy 1.8.0：`/usr/lib/python3/dist-packages`

SciPy 1.8.0 提示要求 NumPy `<1.25`，因此出现 warning。处理过程中：

1. 先备份 NumPy 1.26.4 到 `/root/numpy_1.26.4_backup_20260818_072145`。
2. `pip uninstall numpy` 后发现系统 `python3-numpy` 文件实际缺失，短暂导致 SciPy 无法导入。
3. 复制备份恢复了 `/usr/local` 的 NumPy 1.26.4。
4. 随后离线上传并安装 armhf Debian 包：
   - `python3-numpy_1.21.5-1ubuntu22.04.1_armhf.deb`
   - SHA256：`598B5F218113BCFC98C9C77838B8E5B1522009CFF075A7A910767680876F610E`
5. 验证 `/usr/lib/python3/dist-packages/numpy/__init__.py` 已恢复。
6. 使用 `python3 -S` 并手动插入系统路径验证 NumPy 1.21.5，`show_config=True`。

重要结论：Python 包冲突可以影响服务端算法和导入，但不可能改变 FPGA 硬件 MMIO 地址是否响应，也不能直接造成命令行 `monitor 0x40100000` 的硬件 Bus error。NumPy warning 与当前 Scope MMIO/SIGBUS 不能视为同一根因。

正常 `python3` 最终到底优先导入 `/usr/local` 1.26.4 还是系统 1.21.5，没有在最后状态中完整记录；后续应只读复查，不要再次盲目卸载：

```bash
python3 -c "import numpy, scipy; print(numpy.__version__, numpy.__file__); print(scipy.__version__, scipy.__file__)"
python3 -m pip check
```

## 8. MMIO/SIGBUS 故障记录

### 8.1 共同症状

多个 gateware 加载均显示 FPGA manager 成功，但：

```text
monitor 0x40000000 -> 可读，常见 0x00000001
monitor 0x40100000 -> Bus error，返回码 135
monitor 0x40200000 -> Bus error
monitor 0x40300000 -> Bus error
```

`linien-server` 能初始化参数、加载 gateware、启动 data pusher 并写部分寄存器，随后在采集线程访问 Scope 区域时以 `status=7/BUS` 退出，GUI 因服务端未继续监听而无法连接。

该现象已在以下镜像上复现：

- Stage 9/9.1 相关版本；
- 回退到 4096 点软件版本；
- Stage 8 已知良好 gateware（SHA `E569...`）；
- Stage 7 gateware；
- 原版 Linien 6.30 gateware。

因此，“16384 点代码本身导致所有镜像 0x40100000 Bus error”不符合现有证据。16384 修改可能暴露了问题发生的时间点，但在加载完全不同的旧 gateware 后，物理地址仍然 Bus error。

### 8.2 官方 v0.94 测试

- `/opt/redpitaya/sbin/overlay.sh v0.94` 执行成功。
- FPGA manager 为 `operating`。
- `monitor -f` 返回 `z10_125`。
- `monitor -c` 返回 `-559038737`，即常见 `0xDEADBEEF` 哨兵值。
- 对 `0x40000000`、`0x40100000` 等读取曾返回 `0xdeadbeef` 而非 Bus error。
- SCPI 服务可以连接，`*IDN?` 返回 `REDPITAYA,INSTR2025,,01-21`。
- SCPI acquisition 中 write position 一直为 16111；触发后状态 TD，但 buffer_full 为 0，write position/trigger position 仍为 16111。

这些结果说明官方 overlay 加载和 SCPI 进程启动并不等于 ADC 采集链路已正常完成。`0xdeadbeef` 也可能是官方逻辑的占位/哨兵值，不能单独作为硬件损坏证明。

### 8.3 Stage 9.4 诊断

修正诊断总线读取后：

- `status=0x09`
- 计数约在 212615～228395 之间变化。

这支持 FPGA 中存在 ADC 时钟活动；`status` 的具体位含义应结合 Stage 9.4 源码读取。早期固定 `0x010101` 是诊断寄存器暴露/读取错误，不是 65793 个真实边沿。

## 9. ADC 时钟与电源硬件测量

### 9.1 原理图资料

本地参考：

- `tmp\pdfs\Schematics_STEM_125-14_v1.1.pdf`
- `tmp\pdfs\hires\adc_clock-04.png`

ADC 为 LTC2145 系列双通道 ADC（板上 U2）。时钟链大致为：

```text
Y1 125 MHz oscillator
  -> R25 / R26 差分支路
  -> AC coupling C35 / C30
  -> U2 ENC+ / ENC-（ADC 差分时钟输入）
  -> U2 CLKOUT+ / CLKOUT-
  -> FPGA ADCLK_P / ADCLK_N
```

R27/R28 是可选的 FPGA/外部时钟路径配置件，并非 ADC 的 CLKOUT 输出测试点；板上可能未装，不应把它们当成必须存在 125 MHz 的 ADC 输出节点。

### 9.2 电源测试点

用户重新确认的板上测试点：

| 测试点 | 电压 |
|---|---:|
| TP10 | 4.89 V |
| TP13 | 4.85 V |
| TP14 | 3.3 V |
| TP15 | 1.5 V |
| TP16 | 1.016 V |
| TP17 | 1.825 V |
| TP18 | -3.3 V |

这些数值整体合理，没有显示主要电源轨缺失。

用户后来在 ADC 周围大部分去耦电容上测到多次约 1.833 V，接近 TP17 的 1.825 V。这强烈支持 ADC 附近 1.8 V 电源网存在且稳定，但由于尚未逐个确认电容编号和网络，不能把它表述成“U2 每一个 VDD/OVDD 引脚均已被逐脚验证”。

原理图上仍值得精确确认的少数节点：

- U2 本地 VDD 去耦（例如 C26/C27/C28 一带）：约 1.8 V。
- OVDD：约 1.8 V。
- VREF（C34 一带）：典型约 1.25 V。
- VCM（C29/C25 一带）：典型约 0.9 V。

### 9.3 ADC 输入时钟测量

用户先在 R25/R26 的四个焊盘测量，单端波形都能看到约 125 MHz，但被 500 MHz 被动探头和较长地线显著钝化。

双通道同时测量 R25/R26 时：

- 两路相位互补；
- 约 125 MHz；
- 测得约 471.1 mVpp 和 502.5 mVpp。

随后在 C35/C30 的 ADC 侧同时测量：

- 两路仍为互补的约 125 MHz；
- 单端约 471～493 mVpp；
- 两路周期约 8 ns。

已确认结论：125 MHz 差分时钟已经穿过耦合电容到达 ADC 的 ENC+/ENC- 输入附近。当前问题不是“Y1 无输出”或“时钟在 R25/R26 到 C35/C30 之间消失”。

波形接近正弦/圆钝是合理的：125 MHz 差分时钟经 AC 耦合、终端网络，再叠加 500 MHz 被动探头负载，不应要求看到理想方波。

### 9.4 尚未完成的关键硬件验证

1. ADC 的 VREF 与 VCM 是否分别稳定在约 1.25 V 和 0.9 V。
2. U2 CLKOUT+/CLKOUT- 是否输出稳定差分采样时钟。
3. 该 CLKOUT 是否真正到达 Zynq/FPGA 的 ADCLK_P/N 引脚。
4. FPGA 输入时钟缓冲/MMCM/PLL 在正式 gateware 下是否锁定。

直接探 U2 细间距引脚有短路风险。优先根据 PCB/原理图寻找串联电阻、过孔或测试焊盘，并使用地弹簧，不要用长鳄鱼夹地线测 125 MHz。

## 10. 当前可下的结论

### 10.1 已确认

- Stage 8 的误差信号尖刺根因修复有效，用户实际观测到尖刺消失。
- A/B/Error/Aux 四通道契约和 Q10 显示路径已经实现。
- 5 帧 CSV 导出功能已经实现。
- Stage 9.1 的 16384 显示与 4×4096 软件分块读取已经在本地测试通过。
- 板上主要电源测试点合理。
- ADC 周围存在稳定约 1.83 V 的电源网。
- 125 MHz 差分时钟已经到达 ADC ENC+/ENC- 输入侧。
- Scope MMIO Bus error 可以在 16384 改动之外的旧 gateware 上复现。
- NumPy/SciPy 版本 warning 不是 `monitor` 访问 FPGA 地址 Bus error 的直接根因。

### 10.2 高概率推断，但尚非最终证明

- ADC 的基础供电大概率正常。
- 板子不太像是 Y1、R25/R26 或 C35/C30 的硬件故障。
- 问题更可能位于 ADC 输出时钟到 FPGA 的链路、FPGA 时钟锁定、overlay/device-tree/MMIO 映射，或系统当前加载状态，而不是 GUI 绘图点数本身。

### 10.3 不能下的结论

- 不能仅凭多个电容为 1.833 V 就宣布 ADC 全部电源、参考与共模均完全正常。
- 不能仅凭 ADC 输入有 125 MHz 就宣布 ADC 数字输出和 CLKOUT 正常。
- 不能仅凭 FPGA manager 显示 `operating` 就宣布所有 AXI/MMIO 从设备正常。
- 不能仅凭 `0xdeadbeef` 或一次 SCPI 卡住就确定某颗芯片物理损坏。
- 目前没有充分证据证明开发板硬件必须更换。

## 11. 建议下一对话的排查顺序

### 第一步：冻结代码，记录开发板当前状态

在找到 MMIO 根因前，不再改动 16384 功能源码，也不刷新的诊断 gateware。先记录当前 gateware/csrmap 哈希、Python 包导入路径、服务日志和当前 overlay。

### 第二步：完整断电冷启动

不是 reboot，而是停止服务、正常关机、拔掉两路 USB/外部连接，等待电源放电后重新上电。冷启动后先测试官方 v0.94/SCPI，再测试 Linien。此前大量重复 FPGA reconfiguration 可能留下 overlay/驱动状态问题，冷启动是低风险必要步骤。

### 第三步：验证官方系统而非项目代码

优先使用官方已知良好的 SD 镜像或另一张 SD 卡启动，加载与 `z10_125` 匹配的官方 overlay，检查官方 Scope/SCPI 是否能完成采集。如果官方环境也失败，才把注意力继续放在硬件或底层系统；如果官方环境正常，问题更可能是当前 OS/overlay/device-tree/项目部署状态。

### 第四步：只测剩余最关键硬件节点

不需要继续扫描所有电容，只测：

1. VREF 约 1.25 V；
2. VCM 约 0.9 V；
3. U2 CLKOUT+/CLKOUT- 或最接近 FPGA 的安全可测等效节点。

如果 CLKOUT 正常而 FPGA仍不锁定，应重点检查 FPGA bank 电源、输入缓冲/约束和 gateware CRG。若 CLKOUT 缺失但 ENC 和供电/参考均正常，则重点怀疑 ADC 本身或其配置/复位条件。

### 第五步：恢复正式 16384 版本

只有在官方/基础 Scope MMIO 已恢复正常后执行：

1. 先安装 `fpats_stage8_full_board_restore_20260819.tar.gz`；
2. 校验 Stage 8 gateware 为 `E569...`，csrmap 为 `5AC6...`；
3. 再覆盖 Stage 9.1 的三个软件文件；
4. 启动服务，先无 GUI 检查 18862 端口和日志；
5. 再启动 Windows GUI，验证 16384 点帧和 5 帧导出。

## 12. 操作习惯与安全提醒

- `scp` 必须在 Windows PowerShell 中执行，不要在 `root@rp-f0caf5:~#` 提示符中运行 Windows 路径命令。
- Windows 提示符示例：`PS C:\...>`；开发板提示符示例：`root@rp-f0caf5:~#`。
- 每次覆盖开发板文件前先创建带时间戳备份并记录路径。
- `gateware.bin` 与 `csrmap.py` 必须按同一版本成对管理。
- 任何上传文件先比较 SHA256；不一致时停止。
- 示波器测 125 MHz 使用 10×探头、1 MΩ输入、地弹簧；探头和地同时固定后再上电，避免滑动短路。
- 不要让普通台式示波器的接地夹接到非系统地节点。

## 13. 重要报告索引

- `docs\superpowers\plans\2026-08-18-scopegen-frame-acquisition-restoration.md`
- `reports\scopegen_stage0_baseline_20260818.md`
- `reports\scopegen_stage1_contract_20260818.md`
- `reports\scopegen_stage2_gateware_20260818.md`
- `reports\scopegen_stage3_server_20260818.md`
- `reports\scopegen_stage4_trigger_20260818.md`
- `reports\scopegen_stage5_modes_psd_20260818.md`
- `reports\scopegen_stage6_gui_frames_20260818.md`
- `reports\scopegen_stage7_local_validation_20260819.md`
- `reports\scopegen_stage7_operator_checklist_20260819.md`
- `reports\error_spike_root_fix_20260819.md`
- `reports\scopegen_display_16384_20260819.md`
- `reports\scopegen_stage9_1_chunked_read_20260819.md`

## 14. 给下一位处理者的第一句话

当前最重要的不是继续改 GUI 或扩大帧，而是先把“官方环境/基础 Scope MMIO 为什么不能稳定采集”与“ADC 输出时钟是否到达 FPGA”分开验证。现有证据已经排除了 ADC 输入 125 MHz 缺失和主要 1.8 V 电源缺失，但尚未证明 ADC CLKOUT、参考电压、FPGA 时钟锁定及 overlay/MMIO 映射全部正常。
