# ScopeGen Stage 3 CSR 与服务端解包实施报告

记录日期：2026-08-18  
前置阶段：Stage 0/1/2  
实施范围：CSR ABI、固定选择映射、帧长度常量、两块 Scope BRAM 的四通道读取与 4096 点帧构造

## 1. 完成结果

Stage 3 已完成。当前源代码中的 ScopeGen 四通道 ABI 为：

| 通道 | selector CSR | selector 值 | 信号来源 | BRAM/位段 | 服务端解包 |
|---|---|---:|---|---|---|
| CH0 | scopegen_amplitude_a_sel | 9 | err_calc_amplitude_signal_a_out | 0x10000, bits 13:0 | unsigned 14 位 |
| CH1 | scopegen_amplitude_b_sel | 10 | err_calc_amplitude_signal_b_out | 0x10000, bits 29:16 | unsigned 14 位 |
| CH2 | scopegen_error_signal_q10_sel | 7 | err_calc_out_e | 0x20000, bits 13:0 | signed 14 位 Q10 |
| CH3 | scopegen_auxiliary_signal_sel | 0 | zero | 0x20000, bits 29:16 | signed 14 位，当前全零 |

四个 selector 的 bank、offset 和 width 保持原物理位置不变：

- bank 6, offset 0x013, width 4：amplitude A。
- bank 6, offset 0x014, width 4：amplitude B。
- bank 6, offset 0x015, width 4：error Q10。
- bank 6, offset 0x016, width 4：auxiliary。

锁定状态和 dual-channel 状态不再改变这四路来源。amplitude A+B 仍不占用 Scope 通道。

## 2. 帧长度契约

`linien-common/linien_common/common.py` 现在明确区分：

- SCOPE_BUFFER_POINTS = 16384：物理 BRAM 深度。
- DISPLAY_FRAME_POINTS = 4096：正常显示帧长度。
- RAW_PSD_POINTS = 16384：后续 raw/PSD 帧长度。

兼容名称暂时保留：

- MAX_N_POINTS 指向 SCOPE_BUFFER_POINTS。
- N_POINTS 指向 DISPLAY_FRAME_POINTS。

DECIMATION 仍保留现值 8。正常显示最终降采样值及软件触发编程属于 Stage 4 和板上参数验证，不在本阶段修改。

## 3. 服务端读取与解包

`linien-server/linien_server/acquisition.py` 新增了以下能力：

1. `_read_scope_words`：读取 0～16384 点，并在 16384 点物理边界正确环回。
2. `_unpack_scope_pair`：按通道分别指定 signed/unsigned，不再对两路统一符号扩展。
3. `read_scope_frame_channels`：从 0x10000 和 0x20000 各读取一次，恢复四个语义数组。
4. `read_scope_display_frame`：生成四个 4096 点数组和帧元数据。

正常显示帧字段为：

- amplitude_signal_a：float64，按 Stage 2 的 25→14 位移位比例恢复到现有服务端 input-I/Q amplitude scale。
- amplitude_signal_b：同上。
- error_signal：int16 数组，数值仍是逐位精确的 Q10 原始整数。
- auxiliary_signal：int16 数组，当前全零。
- frame_metadata：sequence、point_count、decimation、sample_interval_s、trigger_source、timestamp_utc、error_fractional_bits、amplitude_storage_shift。

误差信号保留 `int16 Q10` 是为了不丢失小数位。其物理显示值仍为：

```text
error_display = error_signal / 1024
```

GUI 执行该除法属于 Stage 6。

## 4. CSR 生成映射同步

Stage 2 将 amplitude A/B 加入 `ErrorSignalCalculator.signal_out` 后，cross-connect 会为它们生成 clr/max/min CSR。Stage 3 已在 `csrmap.py` 同步加入：

- amplitude A：0x026 / 0x027 / 0x02b。
- amplitude B：0x02f / 0x030 / 0x034。

`csrmap.signals` 也已按 Gateware 顺序更新；后续信号索引相应后移，但服务端所有选择值均通过信号名称求索引，避免硬编码错位。

## 5. 测试结果

新增测试：`tests/test_scopegen_stage3_server.py`。

覆盖内容：

- 新 selector 名称、地址、信号索引和固定路由。
- 新增 amplitude A/B cross-connect CSR offset。
- amplitude 8192/16383 不被解释为负数。
- error -341 正确进行 14 位符号扩展。
- 两块 BRAM 同时读取。
- 16382 → 16383 → 0 → 1 的循环地址拼接。
- 四个 4096 点数组、幅度恢复比例、Q10 原始整数和完整帧元数据。
- 超过 16384 点的读取被明确拒绝。

针对 Stage 1～3、Gateware 展开和现有低速状态采集的组合测试：

```text
42 passed, 1 warning
```

warning 是既有 `datetime.utcnow()` 弃用提示，与本阶段逻辑无关。

额外回归组结果：

```text
27 passed, 3 failed
```

相同命令在改动前完整备份 `E:\FPATS818_backup` 上也是 `27 passed, 3 failed`。三个既有失败分别来自测试使用已删除的 `logic_sweep_run`、旧 `err_calc_error_signal` 名称，以及 FakeRP 缺少宽 CSR 所需的 `reads()`，因此 Stage 3 没有增加该回归组的失败数。

Python 编译检查和 `git diff --check` 均通过；后者只报告仓库已有的 LF→CRLF 提示，没有空白错误。

## 6. 有意保留到后续阶段的内容

本阶段没有提前实施：

- Scope Arm、software immediate trigger、完成等待、超时与重试——Stage 4。
- 将新 4096 点帧接入持续采集循环——Stage 4。
- raw/PSD 分支改读 0x20000 error 通道和修复 `data_raw` 未赋值——Stage 5。
- GUI 直接绘制数组并对 error 除以 1024——Stage 6。
- 完整位流重生成、综合、时序和板上验证——Stage 7。

因此当前新增的四通道读取和帧构造已经过软件测试，但尚未由现有采集主循环调用，也不应在 Stage 4/7 完成前部署为最终板上版本。

## 7. Stage 3 退出条件

已满足：软件测试可从已知 32 位打包字恢复幅度 A、幅度 B、Q10 误差和 auxiliary 四个正确数组，并能生成带元数据的 4096 点正常显示帧。
