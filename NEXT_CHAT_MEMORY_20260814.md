# FPATS / Linien 项目交接记忆（2026-08-14）

这份文件用于把当前长期对话的关键上下文交给下一个 Codex 对话继续工作。当前工作区：

`E:\fpats_2.9_backup`

## 1. 项目目标与当前主线

用户正在基于 Linien / FPATS 项目实现论文式的光学时序鉴相与 TPFC 时间跟踪链路，参考论文包括：

- Caldwell 等 2022：The time-programmable frequency comb and its use in quantum-limited ranging
- Caldwell 等 2023：Quantum-limited optical time transfer for future geosynchronous links

当前项目主线是：

1. 采集 A、B 两路幅值数据；
2. 用主峰计算误差信号；
3. 将误差信号 E 标定为时间偏差 fs；
4. 将时间偏差输入 server 端 TPFC Kalman tracker；
5. Kalman 输出时间估计、不确定度，以及映射回 FPGA/PID 可接收的控制量；
6. 在 GUI 与日志中观察关键状态，逐步验证闭环功能。

误差信号公式按当前项目理解为：

`E = (|V1| - |V2|) / (|V1| + |V2|)`

GUI 端显示时，FPGA 原始 Q10 误差信号会除以 `1024`，显示范围缩放到 `-1.0 ~ +1.0`。

## 2. 已完成的数据分析与标定思路

用户提供过多组 CSV 幅度数据，扫描速度包括 `0.25 ps/s` 和 `0.01 ps/s`。已完成的分析包括：

- 分别找 A、B 两路最大幅值峰；
- 计算主峰 FWHM；
- 计算 A、B 主峰时间偏差；
- 对 0.5 m 补偿光纤引入的偏移进行解释；
- 修正过一次物理理解：补偿光纤不是简单按整段光纤传播延迟计算，而是利用保偏光纤快慢轴折射率差造成相对延迟。

后续误差信号-时间偏差标定采用：

- 以误差信号零值点为中心；
- 截取“一对一映射”的最大可用区间；
- 后来用户要求严格对称，最终采用 `-110 fs ~ +110 fs`；
- 在该对称区间拟合中间斜率；
- 当前标定 profile 在日志中显示为 `pmf_20260703_v1`；
- 当前启用标定范围日志中显示：
  - `time_range=[-110.0, +110.0] fs`
  - `error_range=[-0.855628357381524, 0.8141979998556936]`

## 3. 当前代码实现概况

### 3.1 标定模块 / 离线回放

已经完成“第一阶段”：

- 增加误差信号到时间偏差的标定模块；
- 支持离线回放与测试；
- TPFC tracker 可以将归一化误差信号 E 映射为 `calibrated_fs`；
- 对低幅度、越界、非有限值等异常测量做保护。

重点文件：

- `linien-server/linien_server/tracking/tpfc_tracker.py`
- `linien-server/linien_server/kalman_filter.py`
- 相关 tests：
  - `tests/test_tpfc_tracker_calibration_observer.py`
  - `tests/test_tracking_log_rate_limiting.py`
  - `tests/test_kalman_logging.py`

### 3.2 Kalman filter

当前 Kalman filter 已按论文思路改为三状态 timing-domain 模型：

`x = [time_offset_fs, rate_fs_per_s, drift_fs_per_s2]^T`

状态转移大意：

```text
t_k+1 = t_k + f_k * dt + 0.5 * d_k * dt^2
f_k+1 = f_k + d_k * dt
d_k+1 = d_k
```

当前 Kalman 输出仍需要映射回 FPGA/PID 能接受的有限数值范围，避免 14 bit PID 直接吃整数 fs 导致过大。

已做的关键逻辑：

- Kalman 内部保留 fs 单位的时间状态；
- 输出给 PID 时，不直接输出整数 fs，而是映射回等效归一化误差信号 E/Q10，保护 FPGA/PID 数值范围；
- GUI 显示：
  - Kalman 是否运行；
  - Kalman measurement mode：`normal` / `fade`；
  - 输入给 Kalman 的时间偏差 fs；
  - Kalman 估计时间偏差 fs；
  - Kalman 时间不确定度 fs，当前 GUI 显示精度已改为小数点后 5 位；
  - 幅度门限、scan 状态、scan 幅度、PID setpoint 等。

重点文件：

- `linien-server/linien_server/kalman_filter.py`
- `linien-server/linien_server/tracking/tpfc_tracker.py`
- `linien-server/linien_server/server.py`
- `linien-server/linien_server/parameters.py`
- `linien-gui/linien_gui/ui/main_window.py`
- `linien-gui/linien_gui/ui/main_window.ui`
- `linien-gui/linien_gui/ui/locking_panel.ui`

### 3.3 低幅度 / 异常 E 保护

此前日志中出现过明显异常 E，例如接近：

- `±64`
- `±16384`
- 或 `x > 1`

这些不应作为物理有效的归一化误差信号。根本原因判断为：

- FPGA/CSR 定点格式异常；
- 饱和；
- 低幅度除法导致分母太小；
- 没有输入信号时 A+B 幅度很低，E=0 被误解释为 0 fs。

已经调整为更稳的逻辑：

- 低于 hard threshold 时，误差信号不用于 Kalman update；
- 初始化阶段拒绝用异常 E 初始化；
- 已初始化后遇到 fade/低幅度，则只做 predict/fade-hold，不用坏观测拉偏状态；
- 异常 E、非有限值、超物理范围值会被拒绝；
- 日志做了限频，避免刷屏。

当前无输入时，日志中看到 amplitude 约 2~3、E=0、被判定为低幅度并拒绝 update，这是符合当前保护逻辑的。

### 3.4 fade 下 predict 逻辑

用户问过“信号衰落时该怎么预测时间偏差值”。当前实现思路是：

- 低幅度/硬 fade 时不更新观测；
- 使用 `predict_fade_hold()`；
- 初期允许按已有 rate 小幅外推；
- 连续 fade 时间过长后冻结速度/漂移外推，避免不确定度和估计值无限漂移；
- 主要增加 timing uncertainty，而不是让坏观测强行修正状态。

相关文件：

- `linien-server/linien_server/kalman_filter.py`
- `linien-server/linien_server/tracking/tpfc_tracker.py`

## 4. GUI 当前显示与绘图

当前 GUI runtime status 重点显示：

- `Error E`：显示为归一化 E，范围约 `-1.0 ~ +1.0`；
- `Amplitude A (Vpp)`；
- `Amplitude B (Vpp)`；
- `Amplitude A+B (Vpp)`；
- `Kalman status`；
- `Kalman mode`：normal/fade；
- `Kalman input Δt (fs)`；
- `Kalman estimated Δt (fs)`；
- `Kalman uncertainty (fs)`，小数点后 5 位；
- `Amplitude A+B threshold (counts)`；
- `Scan state`；
- `Scan amplitude A+B (counts)`；
- `PID setpoint`。

当前绘图相关：

- GUI render 定时器目标约 `200 Hz`；
- `linien-gui/linien_gui/config.py` 中 `DEFAULT_PLOT_RATE_LIMIT = 0.005`；
- `linien-gui/linien_gui/ui/plot_widget.py` 中 `TARGET_RENDER_FPS = 200`；
- server 端 `to_plot` 发布做了批量/节流，`linien-server/linien_server/server.py` 中 `PLOT_BATCH_INTERVAL_S = 0.02`，实际端到端绘图速率还受 server 推送、网络、GUI 解码和渲染能力限制。

## 5. 当前开发板 DAC 输出与幅度标定

按当前 gateware 源码：

- DAC A / OUT1 接的是 `sine_source_a.output`；
- DAC B / OUT2 接的是 `sine_source.output`；
- 原先直接把 PID/fast control 输出接到 DAC A 的代码已经被注释：

```python
# self.analog.dac_a.eq(self.logic.limit_fast1.y)
self.analog.dac_a.eq(self.sine_source_a.output)
self.analog.dac_b.eq(self.sine_source.output)
```

也就是说：

- 当前两个高速 DAC 物理输出都是 sine source；
- `logic.limit_fast1.y` / PID 控制量仍存在，但不再直接输出到 DAC A；
- PID feedback to sine 当前只作用到 `sine_source`，也就是 DAC B；
- `sine_source_a.pid_amplitude_input` 当前被固定为 0。

注意命名容易混：

- `sine_source` 无后缀：当前对应 DAC B；
- `sine_source_a`：当前对应 DAC A。

### sine_source 设定幅度标定

当前代码仍然把 GUI 上的 sine source 幅度按 Vpp 显示/设置，再换算为 FPGA raw counts。

关键常数在 `linien-common/linien_common/common.py`：

```python
SINE_SOURCE_COUNTS_PER_VPP = 3110.0
SINE_SOURCE_DEFAULT_AMPLITUDE_RAW = 3110
```

换算关系：

```text
raw_counts = Vpp * 3110
Vpp = raw_counts / 3110
```

例子：

- GUI 设置 `1.000 Vpp` -> 发送给 FPGA `3110 counts`
- GUI 设置 `0.200 Vpp` -> 发送给 FPGA `622 counts`

这个 3110 来自示波器实测后对旧换算系数 `4095.75 counts/Vpp` 的修正。旧 GUI 标称值下实测输出偏大，拟合得到输出增益约 `1.3161235955`，所以：

```text
4095.75 / 1.3161235955 ≈ 3110 counts/Vpp
```

### 接收幅度显示标定

server 从 FPGA 读到 CORDIC magnitude 后，先恢复为 amplitude counts：

```text
amplitude_counts = cordic_value * 4 / 1.646760258121
```

其中 `1.646760258121` 是 CORDIC circular gain，`4` 来自 CORDIC magnitude 输入 shift。

GUI 再用：

```python
AMPLITUDE_COUNTS_PER_VOLT = 2788.491911042814
```

显示为：

```text
Amplitude(Vpp 显示值) = amplitude_counts / 2788.491911042814
```

小于 `0.001` 的显示值被压成 `0.0`，避免噪声底在 GUI 上显示成有意义的电压。

重要：这是 GUI 显示标定；Kalman/scan 的幅度门限仍主要使用恢复后的 `A+B amplitude counts`。

### 用户最新倾向

用户刚刚提出：sine_source 设定幅度和接收幅度曾被标定为 V 单位，但现在觉得“不太合适”，倾向于“还是按照实际的数值来传递”。

这件事尚未正式修改。若下一步执行，建议拆成两部分：

1. sine_source GUI 控件从 Vpp 改回 raw counts：去掉 `sine_source_vpp_to_raw()` / `sine_source_raw_to_vpp()` 转换，标签改成 counts；
2. 接收幅度 GUI 显示可改为直接显示 restored amplitude counts，或者同时显示 counts 与 Vpp，避免丢失实验直观性。

## 6. server / GUI / board 部署信息

开发板：

- hostname：`rp-f0caf5.local`
- IP：`192.168.50.110`
- SSH 用户：`root`
- 密码用户曾在对话中提供过；为安全起见，本交接文件不明文保存密码。

建议连接时优先使用 IP，而不是 `.local`：

- 用户发现 `rp-f0caf5.local` 连接 GUI 时很慢；
- 改成 `192.168.50.110` 后快很多；
- 主要原因判断为 mDNS / `.local` 解析慢，而不是 server 初始化慢。

开发板上的关键路径：

- server package：
  - `/usr/local/lib/python3.10/dist-packages/linien_server`
- common package：
  - `/usr/local/lib/python3.10/dist-packages/linien_common`
- gateware：
  - `/usr/local/lib/python3.10/dist-packages/linien_server/gateware.bin`
- CSR map：
  - `/usr/local/lib/python3.10/dist-packages/linien_server/csrmap.py`
- server 可执行：
  - `/usr/local/bin/linien-server`
- systemd service：
  - `/etc/systemd/system/linien-server.service`
  - `ExecStart=/usr/bin/env linien-server run`

开发板日志路径：

```bash
/root/.local/share/linien/linien.log
```

查看连接性能日志：

```bash
grep "CONN_PERF" /root/.local/share/linien/linien.log
tail -f /root/.local/share/linien/linien.log | grep -E "CONN_PERF|Kalman|kalman|fade|normal"
```

PC 端日志路径曾出现为：

```text
C:\Users\Lenovo\AppData\Local\linien\linien\linien.log
```

## 7. 已上传/部署到开发板的 server 文件

此前已经把以下 server Python 文件上传到开发板：

- `/usr/local/lib/python3.10/dist-packages/linien_server/server.py`
- `/usr/local/lib/python3.10/dist-packages/linien_server/parameters.py`
- `/usr/local/lib/python3.10/dist-packages/linien_server/kalman_filter.py`
- `/usr/local/lib/python3.10/dist-packages/linien_server/tracking/tpfc_tracker.py`

远程备份目录：

```bash
/root/fpats_py_update_backup_20260813_112730
```

远程导入检查曾通过：

```text
IMPORT_CHECK=ok
SINE_SOURCE_COUNTS_PER_VPP=3110.0
SINE_SOURCE_DEFAULT_AMPLITUDE_RAW=3110
PARAM_KALMAN_DT=0.01
```

## 8. gateware 编译 / 上传

用户的 gateware 编译流程：

- 在 VMware Ubuntu 虚拟机中编译；
- 使用脚本：

```bash
./gateware/build_fpga_image.sh
```

注意：该脚本只能在 Linux 环境跑。曾遇到：

```text
ImportError: cannot import name 'SINE_SOURCE_DEFAULT_AMPLITUDE_RAW'
```

原因判断：

- 编译环境导入了虚拟环境/系统中旧版 `linien_common.common`；
- 旧版本没有 `SINE_SOURCE_DEFAULT_AMPLITUDE_RAW`；
- 需要确保 VM 编译时使用当前源码里的 `linien-common`，或更新安装包/设置 `PYTHONPATH`。

用户后来确认 board 上 `gateware.bin` 存在，并且 server 启动日志显示：

```text
Using fpgautil to deploy gateware.
Time taken to load BIN is 37.000000 Milli Seconds
BIN FILE loaded through FPGA manager successfully
```

最新用户更新：

- 用户已将最新源码重新编译为 `.bin` 文件并在开发板上运行；
- 因此后续分析当前 FPGA 行为时，可以优先按当前源码中的 gateware 逻辑理解；
- 用户确认对应生成的 `csrmap.py` 也已经同步替换到开发板；
- 因此当前可以认为开发板运行的是“最新源码编译得到的 gateware.bin + 匹配的 csrmap.py + 已上传的 server Python 文件”这一组版本。

如果要验证 gateware 新改动，原则上需要：

1. 在 VM 中替换/同步 `gateware/linien_module.py` 和 `gateware/logic/KalmanTargets.py`；
2. 重新运行 `./gateware/build_fpga_image.sh`；
3. 将生成的 `gateware.bin` 与 `csrmap.py` 上传到开发板：

```bash
scp linien-server/linien_server/gateware.bin \
    linien-server/linien_server/csrmap.py \
    root@192.168.50.110:/usr/local/lib/python3.10/dist-packages/linien_server/
```

4. 重启 `linien-server run` 或 systemd 服务。

## 9. 连接性能日志

已添加 `CONN_PERF` 相关日志，观察 GUI 连接慢时用。

server 端已看到类似：

```text
CONN_PERF server control_init_start host=None
CONN_PERF server base_service_init elapsed_s=0.011
CONN_PERF server registers_init elapsed_s=0.467
CONN_PERF server acquisition_resume elapsed_s=0.000
CONN_PERF server data_pusher_thread_started elapsed_s=0.005
CONN_PERF server write_registers elapsed_s=0.002
CONN_PERF server control_init_total elapsed_s=0.502
CONN_PERF server first_to_plot_publish elapsed_since_pusher_start_s=0.009 ...
CONN_PERF server init_parameter_sync uuid=... count=107 elapsed_s=0.004
CONN_PERF server register_remote_listeners uuid=... count=1 elapsed_s=0.145
```

这些说明 server 初始化本身很快，慢点主要不在 server 初始化，而在 `.local` hostname 解析/连接路径。用户改用 IP 后问题明显改善。

## 10. 当前 git 状态

最近一次提交：

```text
dcf90d3 checkpoint: save current fpats tracking work
```

当前工作区仍然是 dirty，有未提交修改。最新检查到的修改文件包括：

```text
 M gateware/linien_module.py
 M gateware/logic/KalmanTargets.py
 M linien-client/linien_client/connection.py
 M linien-client/linien_client/remote_parameters.py
 M linien-gui/linien_gui/app.py
 M linien-gui/linien_gui/ui/locking_panel.ui
 M linien-gui/linien_gui/ui/plot_widget.py
 M linien-server/linien_server/kalman_filter.py
 M linien-server/linien_server/parameters.py
 M linien-server/linien_server/server.py
 M linien-server/linien_server/tracking/tpfc_tracker.py
 M tests/test_kalman_logging.py
 M tests/test_tpfc_tracker_calibration_observer.py
 M tests/test_tracking_log_rate_limiting.py
?? tests/test_connection_performance_logging.py
```

下一次修改前一定要注意：

- 不要 `git reset --hard`；
- 不要覆盖用户未提交工作；
- 如果要做大改，先按用户要求备份或提交当前 dirty worktree；
- 如果要改 gateware，必须同步 VM 编译环境和 board 上的二进制。

## 11. 当前关键参数

`linien-server/linien_server/parameters.py` 中 Kalman 参数当前大致为：

```text
tpfc_kalman_dt = 0.01 s
tpfc_kalman_proc_noise_t = 0.05 fs
tpfc_kalman_proc_noise_f = 5.0 fs/s
tpfc_kalman_proc_noise_drift = 50.0 fs/s^2
tpfc_kalman_meas_noise_base = 1.2 fs
tpfc_kalman_meas_noise_fade = 36.0 fs
tpfc_kalman_power_threshold = 2000 counts
tpfc_kalman_init_t = 0.0 fs
tpfc_kalman_init_f = 0.0 fs/s
tpfc_kalman_init_d = 0.0 fs/s^2
tpfc_kalman_init_cov_t = 4.0
tpfc_kalman_init_cov_f = 25.0
tpfc_kalman_init_cov_d = 2500.0
```

GUI 上已经增加了不少 Kalman 参数控件，包括 dt、过程噪声、测量噪声、幅度门限、初始状态、初始协方差。

## 12. 近期实验现象与判断

1. 无输入信号时：
   - A+B amplitude 约 2~3；
   - E 可能显示 0；
   - Kalman 会进入 fade / hard low amplitude；
   - 不会用该 E 初始化或 update；
   - 这是预期行为。

2. Kalman uncertainty 一直不变时：
   - 如果 measurement update 稳定、Q/R 参数较小，显示两位小数时可能看起来不变；
   - 已把 GUI 精度改到小数点后 5 位；
   - uncertainty 含义是 Kalman 协方差矩阵 `P[0,0]` 的平方根，即时间状态的一 sigma 不确定度，单位 fs。

3. 信号衰落后 uncertainty 一直升高：
   - 这是 predict-only 时协方差增长的正常趋势；
   - 如果增长过快，需要调小过程噪声或使用 fade-hold/freeze 策略；
   - 当前已实现更保守的 fade-hold 逻辑，长时间 fade 后冻结速度/漂移外推。

4. 日志中的中文乱码：
   - 远程终端编码导致，不一定代表程序异常；
   - 日志逻辑本身仍可从关键词和数值判断。

## 13. 当前仍需小心的点 / 下一步候选

1. 用户正在重新思考“幅度以 Vpp 标定显示/设置是否合适”。
   - 可能下一步要把 sine_source 设定和接收幅度显示改回 raw counts；
   - 建议先明确：只改 GUI 显示，还是连参数命名/单位/日志也一起改。

2. 当前 DAC 输出不是直接 PID 输出。
   - DAC A/B 都是 sine source；
   - PID 只通过 feedback-to-sine 作用到 DAC B 的幅度调制；
   - 若用户要实际闭环控制外部链路，需要确认执行器到底接在哪个 DAC，以及想让 PID 直接控制电压还是调制 sine amplitude。

3. gateware 与 Python server 必须版本匹配。
   - 若只替换 Python 而未替换 gateware/CSR，部分新 CSR 或映射可能不生效；
   - 每次改 `gateware/linien_module.py` 或 `KalmanTargets.py` 后都要重新编译并上传 `gateware.bin` 和 `csrmap.py`。

4. 论文式完整链路仍缺实际闭环验证。
   - 当前已有误差信号、时间标定、Kalman 估计、GUI/日志观测；
   - 仍需真实光路输入、幅度足够、门限合理、PID/执行器接线明确后才能验证闭环效果。

5. 若下一对话继续，请优先读取：
   - `git status --short`
   - `linien-server/linien_server/tracking/tpfc_tracker.py`
   - `linien-server/linien_server/kalman_filter.py`
   - `linien-server/linien_server/parameters.py`
   - `gateware/linien_module.py`
   - `linien-common/linien_common/common.py`
   - `linien-gui/linien_gui/voltage_calibration.py`
   - `linien-gui/linien_gui/ui/main_window.py`
   - `linien-gui/linien_gui/ui/plot_widget.py`

## 14. 给下一个对话的优先结论

如果用户继续问“当前两个 DAC 输出是什么/幅度怎么标定”，直接回答：

- DAC A/OUT1 = `sine_source_a.output`
- DAC B/OUT2 = `sine_source.output`
- PID 不再直接接 DAC A；PID/control_signal 只可能通过 `pid_feedback_to_sine_enabled` 影响 DAC B 的 sine amplitude；
- sine_source 设置值当前仍按 `3110 counts/Vpp` 做 GUI Vpp 标定；
- 接收幅度当前先从 FPGA CORDIC magnitude 恢复 counts，再按 `2788.491911 counts/V` 显示为 Vpp；
- 如果用户要“按实际数值传递”，需要修改 GUI 控件和显示逻辑，当前尚未执行这个回退。
