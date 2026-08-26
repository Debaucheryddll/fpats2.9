# ScopeGen Stage 6 GUI 整帧绘图实施报告

日期：2026-08-18  
仓库：`E:\fpats_2.9_backup`  
阶段状态：软件实现和 Stage 1～6 联合回归已完成；实际 GUI/板卡联调留待 Stage 7

## 1. 本阶段目标

将正常显示链路从“低速 CSR 标量 + GUI 历史队列”切换为 ScopeGen 语义整帧：

1. 服务端把 4096 点 display 帧发布到 `to_plot`。
2. 低速 CSR 状态通过独立的 `acquisition_scalar_state` 发布。
3. GUI 只绘制 Amplitude A、Amplitude B 和 Error Signal。
4. Error 在 GUI 边界由 Q10 整数除以 1024，保留小数分辨率。
5. X 轴根据帧内 `sample_interval_s` 使用真实秒值。

Amplitude A+B 仍只用于门限和运行状态，不形成曲线；第四路 Auxiliary 仍随帧传输并校验，但不绘制、也不提供显示开关。

## 2. 服务端发布路径

`RedPitayaControlService._push_acquired_data_to_parameters()` 现在在每轮中独立处理两类数据：

- display 模式的 ScopeGen 完整帧写入 `parameters.to_plot`；
- CSR/Kalman 低速状态写入 `parameters.acquisition_scalar_state`。

raw/PSD 模式仍把 16384 点 raw 帧写入 `acquisition_raw_data`，但低速状态继续刷新。这样数组帧、PSD 数据和状态栏数据不再争用同一个参数，也不会把一个标量误当成波形追加到 GUI。

`to_plot` 的 display 帧元数据增加了明确的：

```text
"frame_type": "display"
```

GUI 会拒绝类型、点数、Q10 格式、降采样或采样间隔不符合契约的帧。

## 3. GUI 帧转换

新增 `linien_gui.scope_frame.prepare_scope_display_frame()` 作为无 Qt 依赖的帧边界：

- 要求 A、B、Error、Auxiliary 均为一维 4096 点；
- 要求 Error 为 14 位范围内的整数 Q10；
- 执行 `error_decimal = error_q10 / 1024`；
- 校验 `sample_interval_s = decimation / 125 MHz`；
- 生成 `time_s = arange(4096) * sample_interval_s`；
- 拒绝负数或非有限幅度值。

默认 `DECIMATION=8` 时，相邻点间隔为 64 ns：

- 第一个点：0 s；
- 最后一个点：262.08 µs；
- 4096 个采样区间对应的完整采集时窗：262.144 µs。

若后续调整 decimation，GUI 会直接使用每帧元数据重新计算时间轴，不依赖固定的 0～4095 样本编号。

## 4. 三条曲线和显示开关

主图现在只创建三条数据曲线：

- Error Signal：左 Y 轴，Q10 恢复后的无量纲小数；
- Amplitude A：右 Y 轴；
- Amplitude B：右 Y 轴。

View 面板对应三个独立设置：

- Show Amplitude A；
- Show Amplitude B；
- Show Error Signal。

旧 `show_channel_a/show_channel_b` 设置在读取配置时自动迁移，避免已有用户配置文件导致启动错误。绘图代码中的 Error/A/B 标量历史 `deque` 已删除，每次只缓存并渲染最新完整帧。

幅度默认按各通道显示校准值 Vpp，也可用图中按钮切换为服务端恢复后的 counts；这只改变显示单位，不改变帧协议或门限所用的 counts。

## 5. 状态栏保持独立

主窗口状态栏不再订阅 `to_plot`，而是订阅 `acquisition_scalar_state`。以下低速信息因此不会随 4096 点数组覆盖：

- Amplitude A/B 和 A+B；
- A+B 门限；
- 标量误差；
- Kalman 运行状态与诊断；
- 其他现有运行状态字段。

Amplitude A+B 继续用于门限判断和状态显示，但没有任何 A+B 绘图曲线或显示开关。

## 6. 修改文件

- `linien-server/linien_server/acquisition.py`
  - display 帧增加 `frame_type=display`。
- `linien-server/linien_server/parameters.py`
  - 定义独立 `acquisition_scalar_state`，重写 display/scalar 参数契约说明。
- `linien-server/linien_server/server.py`
  - display 完整帧与低速 scalar 状态分开发布；Fake 服务同步使用新协议。
- `linien-gui/linien_gui/scope_frame.py`
  - 4096 点帧校验、Q10 恢复和真实时间轴。
- `linien-gui/linien_gui/ui/plot_widget.py`
  - 删除标量历史队列，改为最新整帧渲染；只保留三条目标曲线。
- `linien-gui/linien_gui/config.py`
  - 三个独立显示设置和旧配置迁移。
- `linien-gui/linien_gui/ui/view_panel.py`、`view_panel.ui`
  - 三个显示开关及目标曲线名称。
- `linien-gui/linien_gui/ui/main_window.py`
  - 状态栏改订阅独立低速状态参数。
- `linien-gui/linien_gui/voltage_calibration.py`
  - 增加幅度整帧向量化显示校准。
- `tests/test_scopegen_stage6_gui.py` 及相关回归测试
  - 覆盖 Q10 边界、时间轴、帧拒绝、三开关、无历史队列和发布路径。

## 7. 验证结果

Python 语法编译通过。Stage 1～6 契约、Gateware 包装、触发、服务端模式、PSD、数据推送和 GUI 帧逻辑联合回归：

```text
98 passed, 1 warning in 0.83s
```

唯一 warning 是既存幅度 CSV 文件名使用 `datetime.utcnow()` 的弃用提示，与 Stage 6 无关。

`view_panel.ui` 和 `main_window.ui` 均通过 XML 解析。当前基础 Python 环境没有安装 `pyqtgraph`，因此本阶段没有启动真实 Qt 窗口进行人工视觉检查；真实刷新率、OpenGL 绘图表现、网络负载和板上帧内容将在 Stage 7 联调中验证。

本阶段未修改 Stage 2/4 已验证的 Gateware，因此没有重复 Vivado 仿真或重新综合。

## 8. Stage 6 退出条件结论

软件链路已实现每帧三条曲线长度一致、共享真实时间轴，Error Q10 小数在 GUI 边界恢复；Amplitude Sum 和 Auxiliary 不绘制，正常路径不存在标量历史队列。Stage 6 软件退出条件满足。下一阶段为 Stage 7 系统验证、重新综合、板上测试及根据两个实际包络调整 decimation。
