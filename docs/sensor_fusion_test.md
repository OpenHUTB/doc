# 陆海空一体传感器测试（统一出口 5560）

传感器融合子系统把 **Carla（地面）/ 无人机（AirSim）/ 水下机器人（MuJoCo）** 三个域的传感器样本，统一成一条 ZMQ 出口（端口 **5560**）。本文用一条命令验证它确实在工作。

## 这是什么

- 在 settings 里打开 `SensorFusion.Enabled` 后，仿真器每一帧把三域样本以一行 JSON 发到 `tcp://*:5560`（ZMQ PUB，订阅者只收不看）。
- 测试脚本订阅 5560，检查四件事：**有样本、三域都在（0=Carla、1=AirSim、2=MuJoCo）、字段齐全、时间单调（t_sim 不倒退）**；任何一项不满足就报 FAIL 并以非 0 退出码结束（CI 也用它）。

## 准备

1. 安装依赖（**需要 pyzmq**）：

   ```powershell
   pip install pyzmq
   ```

2. 准备 settings：用 hutb 仓库自带的 `Unreal/CarlaUE4/settings_sensorfusion.json`（双模式 + 传感器统一出口已打开），覆盖到 `settings.json`：

   ```powershell
   copy Unreal\CarlaUE4\settings_sensorfusion.json Unreal\CarlaUE4\settings.json
   ```

   关键字段（JSON 不能写注释，含义见下表）：

   | 字段 | 值 | 作用 |
   | :--- | :--- | :--- |
   | `SimMode` | `Multirotor+Rov` | 双模式（无人机 + 水下机器人），这样三域才齐 |
   | `RovApiServerPort` | `41452` | 双模式下 ROV API 端口（无人机仍是 41451） |
   | `SensorFusion.Enabled` | `true` | 传感器融合总开关（默认 false） |
   | `SensorFusion.ZmqPort` | `5560` | 统一出口端口 |
   | `SensorFusion.ClockMode` | `realtime` | 统一时钟模式（按真实帧间隔推进 T_sim） |
   | `SensorFusion.ClockTakeover` | `true` | 让 AirSim / MuJoCo 的时钟跟随统一时钟 |
   | `SensorFusion.CollectCarla` / `CollectAirSim` / `CollectMujoco` | `true` | 三域采集开关 |
   | `SensorFusion.WaterPressure` | `true` | 新传感器示例（水压传感器，编号 201） |
   | `SensorFusion.LogPath` | `""` | 留空 = 自动写到 `Saved/Logs/SensorFusion_<时间>.csv` |

## 启动

和平常一样启动仿真（编辑器或打包版；双模式启动方式见 [双模式（无人机 + 水下机器人）](dual_simmode.md)）。启动日志里应能看到：

```text
SensorFusionSubsystem: enabled, clock mode=realtime ...
SensorFusionSubsystem: ZMQ PUB outlet bound to tcp://*:5560 (non-blocking, drop on EAGAIN)
```

## 跑测试脚本

脚本在 hutb 仓库：`PythonAPI/test/sensorfusion/test_sensor_fusion.py`

```powershell
python PythonAPI\test\sensorfusion\test_sensor_fusion.py
```

可选参数：`--zmq-port 5560`、`--carla-port 2000`（仿真不是默认 Carla 端口时用，例如 CI 用 3654）、`--no-carla-spawn`、`--duration 10`（采样秒数）、`--min-samples 50`、`--wait 60`（等仿真起来的最长秒数）。

> 说明：Carla 域（0）的样本只在场景里有 Carla 车辆时才出现。脚本若发现没有 Carla 车，会自动用 Carla Python API 生成一辆（`vehicle.audi.a2`），测试结束后再销毁——所以本地只需要装好 `pyzmq`（以及 hutb/carla 的 Python 包）。

## 预期输出

```text
carla vehicle      : spawned Carla vehicle id=25
subscribing to tcp://127.0.0.1:5560 ...
=== Sensor-fusion unified outlet test (tcp://127.0.0.1:5560) ===
samples collected : 1431  (window 5.0 s)
domains           : 0=Carla:221, 1=AirSim:550, 2=MuJoCo:660
sensor types      : 3:110, 10:331, 11:220, 12:110, 13:220, 15:110, 16:110, 17:110, 201:110
frame range       : 10690 .. 10800
t_sim range       : 400.681505 .. 405.747457  (5.066 s)
checks            : PASS (fields complete, 3 domains present, t_sim monotonic, frame monotonic)
RESULT: PASS
```

（数字随运行时长/帧率变化，重点是最后一行 `RESULT: PASS` 与退出码 0。）

## 关开关验证（确认测试真能抓坏）

1. 把 `settings.json` 里 `SensorFusion.Enabled` 改成 `false`（或删掉整个 `SensorFusion` 块），重启仿真；
2. 再跑一次脚本 → 等待 `--wait` 秒后报：

   ```text
   FAIL: no samples received from tcp://127.0.0.1:5560 within 60 s.
   RESULT: FAIL
   ```

   退出码为 **1**（非 0）。
3. 改回 `true` 重启，再跑 → `RESULT: PASS`，退出码 0。

## CI 里怎么跑

hutb CI（`.github/workflows/build_windows.yml` 的 `test` 步骤）已加入：

```text
make check.sensorfusion || exit /b 1
```

它等于 `Check.bat --sensorfusion`：先把包里的 `settings_sensorfusion.json` 复制成 `settings.json`，启动打包版仿真，再对 Python 3.7–3.14 的每个环境跑一遍本脚本（带 `--carla-port 3654`，因为 CI 的仿真用 3654 端口）。位置排在 `check.water` 之前（`check.water` 会切到水下模式，必须最后跑）。

## 常见问题

| 现象 | 原因 | 处理 |
| :--- | :--- | :--- |
| `FAIL: no samples received ...` | `SensorFusion.Enabled` 没开、没重启、或端口不是 5560 | 用 `settings_sensorfusion.json` 覆盖 settings.json 后重启；看启动日志有没有 `ZMQ PUB outlet bound to tcp://*:5560` |
| `ModuleNotFoundError: No module named 'zmq'` | 没装 pyzmq | `pip install pyzmq` |
| 报缺某个域（如 `missing domain(s): 2(MuJoCo)`） | 不是双模式（没有 ROV）或 `CollectMujoco=false` | 用 `settings_sensorfusion.json`（双模式） |
| 启动慢，等不到样本 | 仿真还在加载 | 加大 `--wait`（如 `--wait 120`） |

## 相关文档

- [双模式（无人机 + 水下机器人）](dual_simmode.md)
- [水下机器人（ROV）仿真](rov.md)
