# ScopeGen Stage 4 软件触发采集循环实施报告

日期：2026-08-18  
仓库：`E:\fpats_2.9_backup`  
阶段状态：已完成软件实现与仿真验证，尚未执行位流重新综合和板上验证

## 1. 本阶段目标

在不恢复 Sweep、Autolock 和 ScanTracking 触发连接的前提下，使 ScopeGen 使用软件立即触发连续采集完整帧，并保证触发失败不会永久等待或静默终止采集线程。

本阶段只恢复触发和连续帧循环。raw/PSD 的目标通道及 16384 点数据语义留在 Stage 5，GUI 整帧显示留在 Stage 6。

## 2. 实现结果

### 2.1 每帧触发顺序

服务端现在按以下顺序执行每次采集：

1. 复位 Scope 写状态机并清除旧触发源。
2. 配置点数对应的 `trigger_delay`、二次幂降采样倍数和平均模式。
3. Arm Scope。
4. 写入 `TriggerSource.immediately` 发出软件触发。
5. 等待触发源回到 `TriggerSource.none`，表示本帧采集完成。
6. 读取并解包完整帧。
7. 回到第 1 步采集下一帧。

未调用 `pyrp3.Scope.rearm()`。对项目约束的 `pyrp3==2.1.0` 源码核查表明，该方法会强制把 `trigger_delay` 改为物理缓冲深度 16384；这会破坏正常显示帧需要的 4096 点设置。因此本实现显式执行 reset/configure/arm，正常帧使用 `trigger_delay=4095`。

### 2.2 点数和时间参数

正常显示路径使用：

- 点数：4096。
- 当前默认降采样倍数：8。
- 理论采集时间：`4096 × 8 / 125 MHz = 262.144 µs`。
- 软件等待超时：250 ms。

超时不是固定只适用于快速帧，而是按下式自适应：

```text
expected = point_count × decimation / 125 MHz
timeout = max(0.25 s, 2 × expected + 0.1 s)
```

例如 4096 点、`D=2^19` 的理论采集时间为 17.179869184 s，对应超时为 34.459738368 s，因此后续采用秒级时间窗时不会被 250 ms 提前终止。

当前 `D=8` 只是软件默认值，用于验证触发链路；覆盖两个秒级脉冲包络所需的最终降采样倍数仍需在 Stage 7 根据板上实测选择。

### 2.3 超时、重试和线程恢复

每帧最多尝试三次。单次超时时会：

- 记录点数、降采样倍数、超时时间、尝试次数和最后触发源。
- 复位 Scope 写状态机。
- 重新配置、Arm 并再次立即触发。

三次均失败时，当前帧发布明确的 `error` 状态并抛出受控异常；采集外层循环捕获该异常、短暂退避后继续下一帧，因此线程不会因一个坏帧永久退出。

新增的采集状态包括运行阶段、健康状态、连续失败数、帧序号、点数、降采样倍数、尝试次数及最后错误。状态通过服务端 RPC `exposed_get_scope_acquisition_status()` 提供，便于 GUI 或诊断工具后续显示。

暂停与停止事件会在 1 ms 轮询周期内中断等待，不需要等到长时间降采样帧超时。

### 2.4 移除旧触发依赖

正常显示采集路径不再等待：

- `ext_posedge`。
- Sweep 触发。
- Autolock 状态或自动重触发。

未使用的外部触发 selector 固定为 zero 路由。HDL 中已有的 manual trigger 寄存器语义保持不变，避免扩大 Gateware 修改范围。

### 2.5 低速状态保持独立

Scope 完整帧写入服务端的帧数据槽；低速 CSR 标量仍独立更新 `latest_state`，数组不会覆盖状态栏、CSV 或门限逻辑使用的标量状态。

这只是服务端采集循环的连接点。GUI 当前仍消费低速标量；4096 点帧的最终发布语义和 GUI 接入将在 Stage 5、Stage 6 完成。

## 3. 修改文件

- `linien-server/linien_server/acquisition.py`
  - 软件立即触发状态机。
  - 自适应超时、三次尝试、错误恢复和线程存活。
  - 正常 4096 点与 raw 16384 点的触发参数选择。
  - Scope 采集状态及查询接口。
- `linien-server/linien_server/registers.py`
  - 未使用的外部触发 selector 固定为 zero。
- `linien-server/linien_server/server.py`
  - 暴露 Scope 采集状态 RPC；Fake server 提供兼容状态。
- `linien-common/linien_common/communication.py`
  - 补充 RPC 协议声明。
- `tests/test_scopegen_stage4_trigger.py`
  - 新增软件触发、超时、重试、暂停、连续恢复及源码依赖测试。
- `tests/red_pitaya_scope_stage4_trigger_tb.v`
  - 新增真实 Scope HDL 总线手动触发两帧的仿真 testbench。

## 4. 验证结果

### 4.1 Python 回归

执行 Stage 1～4 契约、Gateware 包装、服务端、触发、低速状态和负载控制测试：

```text
61 passed, 1 warning in 0.29s
```

唯一 warning 是既存 CSV 文件命名代码使用 `datetime.utcnow()` 的弃用提示，与 Stage 4 触发改造无关。

Stage 4 新增的 9 项测试覆盖：

- 不使用会覆盖帧长的 `pyrp3 rearm`。
- 触发源回到 none 后完成采集。
- pause 可中断等待。
- 多秒帧的自适应超时。
- 首次超时后重试成功。
- 三次超时后的错误状态。
- normal/raw 均使用软件触发。
- 坏帧后采集线程继续发布下一帧。
- 源码中不存在正常路径的外部触发等待依赖。

### 4.2 HDL 仿真

使用 Vivado 2020.2 对真实 `red_pitaya_scope.v`、`bus_clk_bridge.v` 和 Stage 4 testbench 执行编译、展开及 xsim。testbench 通过系统总线完成两轮 reset/configure/arm/manual-trigger，并检查：

- manual trigger 被 Scope 应答。
- 触发源在采集完成后自动清零。
- 写状态机停止。
- 第二帧可再次触发，没有永久等待。
- 外部触发全程保持为零。

仿真结果：

```text
PASS scopegen Stage 4 repeated manual trigger capture
$finish called at time : 1020 ns
```

## 5. 未在本阶段声称完成的内容

- raw/PSD 当前仍保留旧读取占位语义；将 error_signal_q10 的 16384 点 raw 帧和模式切换完全修正属于 Stage 5。
- GUI 尚未直接绘制 4096 点数组，属于 Stage 6。
- 未重新生成最终位流，未在 Red Pitaya 板上验证软件触发、帧率或帧间空隙，属于 Stage 7。
- 未确认能覆盖两个完整实验包络的最终降采样倍数，必须由实际包络间隔和宽度决定。

## 6. Stage 4 退出条件结论

软件层已能在无 Sweep/Autolock/外部触发连接时反复发起完整帧采集；等待有界、失败可见、尝试次数有限，单帧失败不会静默杀死采集线程。真实 Scope HDL 的连续两次手动触发仿真通过，因此 Stage 4 的软件与仿真退出条件满足，可以在用户确认后进入 Stage 5。
