# ScopeGen Stage 5 三路径拆分与 PSD 实施报告

日期：2026-08-18  
仓库：`E:\fpats_2.9_backup`  
阶段状态：软件实现和 Python 回归已完成；未执行板上采集验证

## 1. 本阶段目标

将采集逻辑明确拆分为三条职责独立的路径：

1. normal/display：ScopeGen 四通道 4096 点完整帧。
2. raw/PSD：只采集 `error_signal_q10` 的 16384 点完整帧。
3. scalar state：限频读取 CSR 标量，用于状态、CSV 和门限显示。

同时消除旧 `data_raw` 未赋值风险、旧幅度缓冲区双通道 tuple 语义、模式切换旧帧以及 PSD 异常可能传播到数据推送线程的问题。

GUI 直接消费 4096 点 normal 帧属于 Stage 6，本阶段没有提前修改绘图行为。

## 2. 最终数据协议

### 2.1 normal/display 帧

- 模式：`display`。
- 点数：4096。
- 通道：Amplitude A、Amplitude B、Error Q10、Auxiliary。
- 当前由采集服务写入完整帧数据槽。
- Stage 6 以前，GUI 的 `to_plot` 仍继续接收低速 scalar state。

### 2.2 raw/PSD 帧

raw 数据不再是无法判断语义的 `(channel_a, channel_b)` tuple，而是以下字典：

```text
{
    "error_signal_q10": int16[16384],
    "frame_metadata": {
        "frame_type": "raw_psd",
        "channel": "error_signal_q10",
        "sequence": ...,
        "point_count": 16384,
        "decimation": 2**exponent,
        "sample_interval_s": decimation / 125 MHz,
        "trigger_source": "software_immediate",
        "timestamp_utc": ...,
        "error_fractional_bits": 10
    }
}
```

服务端只读取 Scope 错误缓冲区 `0x20000` 的低 14 位通道。幅度缓冲区 `0x10000` 不再参与 PSD。

Q10 整数在采集和传输过程中逐位保持不变。PSD 消费端在计算前执行：

```text
error_decimal = error_signal_q10 / 1024
```

因此 `-1`、`1` 和 `341` 等 Q10 原始整数分别恢复为 `-1/1024`、`1/1024` 和 `341/1024`，不会因右移而丢失小数分辨率。

### 2.3 scalar state

低速 CSR 状态仍保存在独立 `latest_state` 中，不被数组帧覆盖。

Scalar 刷新现在也在软件触发等待循环中限频执行。因此 raw 帧使用大降采样、单帧持续数秒甚至更久时，状态、CSV 和门限数据不必等待整帧结束才更新。

服务端数据推送器在 raw 模式下同时处理：

- `acquisition_raw_data`：供 PSD 使用的完整 raw 帧。
- `to_plot`：供现有 GUI 和状态逻辑使用的低速 scalar state。

## 3. 模式切换和旧帧隔离

采集服务新增两个明确模式：

- `ScopeAcquisitionMode.DISPLAY`
- `ScopeAcquisitionMode.RAW_PSD`

模式和 raw 降采样指数在同一把锁内读取，并附带单调递增的 mode generation。每帧开始时保存 generation；读取完成后若 generation 已变化，该帧会以受控中断拒绝发布。

模式切换还会立即清除旧 `data` 和 `data_hash`，因此：

- normal → raw 时不会把最后一帧 normal 当作 PSD 数据。
- raw → normal 时不会继续发布旧 raw 帧。
- 即使调用方没有按约定先 pause，正在飞行的旧模式帧也不会越过代次检查。

raw 降采样指数限制为 0～31，对应 Scope 32 位 decimation 寄存器可表示的 `1`～`2^31`。原参数上限 32 会产生无法写入 32 位寄存器的 `2^32`，现已修正为 31。

## 4. PSD 完成、停止和异常恢复

PSD 现在会校验：

- payload 必须是语义字典。
- `frame_type` 必须是 `raw_psd`。
- 通道必须是 `error_signal_q10`。
- 数组和元数据必须都是 16384 点。
- 小数位必须是 Q10。
- decimation 必须是二次幂。
- 采样间隔必须与 decimation 和 125 MHz 一致。
- 帧 decimation 必须与当前 PSD 档位一致，过期帧会被忽略。

完成、用户停止或数据格式异常时，清理流程会：

1. 停止 PSD 状态。
2. 移除 raw callback。
3. pause acquisition。
4. 关闭 raw 模式。
5. 写入设置。
6. 在 `finally` 路径恢复 acquisition。
7. 清空通用 task handle，允许再次启动 PSD。

格式异常会被记录并在 PSD 内部消化，不再向设置 `acquisition_raw_data` 的服务器数据推送线程重新抛出。

项目删除 Autolock 参数块时也删除了 PSD 仍依赖的通用 `task` 参数。Stage 5 将它作为与 Autolock 无关的 `sync=False` 服务端任务句柄恢复，否则 `start_psd_acquisition()` 会直接访问不存在的参数。

## 5. 关于 raw 低通参数

原版 Linien 的 raw 低通依赖 `logic_raw_acquisition_iir` 以及运行时 Scope selector 切换。当前工程已经删除该 Gateware 信号，并且 Stage 2 将四个 Scope 通道固定为新的语义来源，因此现有 `acquisition_raw_filter_*` 参数实际上无法控制任何 FPGA 滤波器。

Stage 5 保留这些参数以兼容客户端协议，但明确保持 disabled；当前有效的降采样滤波是 ScopeGen 内部逐块平均。这样不会向用户声称一个实际不存在的 IIR 正在工作。

如果板上 PSD 证明 ScopeGen 平均的阻带抑制不足，需要在后续方案中为 `error_signal_q10` 增加明确的专用抗混叠滤波器，再同步定义其位宽、Q10 比例和 selector 行为。

## 6. 修改文件

- `linien-common/linien_common/common.py`
  - 增加统一的 125 MHz Scope 时钟和 Q10 小数位常量。
- `linien-server/linien_server/acquisition.py`
  - 显式 display/raw_psd 模式、模式代次和原子配置。
  - 16384 点 error-only raw 帧读取及元数据。
  - 删除旧 `read_data_raw` 双通道 tuple 路径。
  - raw 等待期间独立刷新低速 CSR 状态。
- `linien-server/linien_server/noise_analysis.py`
  - 严格 raw 帧校验、Q10 小数恢复、过期帧过滤和异常回退。
  - PSD 清理后恢复 display 并允许再次启动。
- `linien-server/linien_server/server.py`
  - raw 帧和 scalar state 同时推送，不再互相阻塞。
- `linien-server/linien_server/parameters.py`
  - 恢复 PSD 所需的通用 task handle。
  - decimation 指数上限修正为 31。
- `tests/test_scopegen_stage5_modes.py`
  - Scope raw 读取、模式切换、旧帧隔离和 scalar 独立刷新测试。
- `tests/test_noise_analysis_stage5.py`
  - Q10 小数、协议拒绝、PSD 完成和异常恢复测试。
- `tests/test_server_load_shedding.py`
  - raw 模式下 scalar 状态仍持续发布的回归测试。

## 7. 验证结果

Stage 1～5 契约、Gateware 包装、服务端、触发、PSD、低速状态和数据推送联合回归：

```text
77 passed, 1 warning in 0.88s
```

唯一 warning 是既存 CSV 文件名代码使用 `datetime.utcnow()` 的弃用提示，与 Stage 5 无关。

扩展兼容性测试中，17 项通过，1 项失败。失败项仍期望已被用户现有工程修改淘汰的 sine source 默认值 3110，而当前工程及备份使用 FPGA 原生值 4096；它不涉及 Scope、raw/PSD 或 Stage 5 修改。依赖已删除 Autolock API 的旧测试仍不能收集，与 Stage 0 记录的既有状态一致。

本阶段没有修改 Gateware，因此没有重复 Stage 2/4 的 Vivado 仿真。最终位流综合和 Red Pitaya 板上 raw/PSD 验证仍属于 Stage 7。

## 8. Stage 5 退出条件结论

normal、raw/PSD 和低速 scalar 已在软件结构、数据协议及发布路径上明确分离。PSD 使用 16384 点 Q10 error 数据，可在完成、停止或格式异常后恢复 normal 模式；切换旧帧不会跨模式发布，采集与数据推送线程不会因单帧 PSD 格式错误而退出。Stage 5 软件退出条件满足，可以在用户确认后进入 Stage 6 GUI 整帧绘图。
