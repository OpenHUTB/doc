# 双模式（无人机 + 水下机器人）仿真

双模式让**无人机（Multirotor）**和**水下机器人（ROV）**在同一个进程、同一张地图里一起跑。做法是在一份 AirSim 配置里把 `SimMode` 写成 `Multirotor+Rov`：无人机 API 仍在 41451，ROV API 换到 41452。

## 准备配置

hutb 仓库自带双模式配置 `Unreal/CarlaUE4/settings_dual.json`，直接覆盖到 `settings.json` 即可：

```powershell
copy Unreal\CarlaUE4\settings_dual.json Unreal\CarlaUE4\settings.json
```

air 仓库里的 `docs/dual_simmode_example.json` 是同一份配置。

关键字段：

```json
{
  "SettingsVersion": 1.2,
  "SimMode": "Multirotor+Rov",
  "RovApiServerPort": 41452,
  "Vehicles": {
    "SimpleFlight": { "VehicleType": "SimpleFlight" },
    "RovSimple": { "VehicleType": "RovSimple" }
  }
}
```

| 字段 | 作用 |
| :--- | :--- |
| `SimMode` | `Multirotor+Rov`，同时启动无人机和 ROV 两个 SimMode |
| `RovApiServerPort` | ROV API 端口，双模式里用 `41452` |
| `Vehicles` | 一架无人机（`SimpleFlight`）和一个 ROV（`RovSimple`），各自带 `PawnPath`、传感器等 |

## 端口对照

| 端口 | 谁在监听 | 用哪个客户端 |
| :--- | :--- | :--- |
| 41451 | 无人机（Multirotor）API | `airsim.MultirotorClient()`（默认端口） |
| 41452 | 水下机器人（ROV）API | `airsim.RovClient(port=41452)` |
| 2000 | Carla RPC | `carla.Client('127.0.0.1', 2000)` |

> **注意：`RovClient` 的默认端口和无人机一样是 41451。** 双模式里直接 `airsim.RovClient()` 会连到无人机服务器，调 `getRovState()` 时会报：
> `rpclib: server could not find function 'getRovState' with argument count 1`。连 ROV 记得带 `port=41452`。

## 启动

配置就绪后，和平常一样启动（编辑器或打包版）。启动日志里应能看到：

```text
SimWorldGameMode: Dual SimMode (Multirotor + Rov) requested.
SimModeWorldRov: Api server started on port 41452
SimWorldGameMode: AirSim bootstrap complete. API server started.
```

## Python 控制

无人机（41451，默认端口）：

```powershell
python PythonClient\multirotor\hello_drone.py
```

ROV（**必须带 `--port 41452`**）：

```powershell
python PythonClient\rov\hello_rov.py --port 41452
```

自己写脚本：

```python
import airsim

drone = airsim.MultirotorClient()          # 41451
rov = airsim.RovClient(port=41452)         # 41452
```

两个客户端可以同时连、各连各的端口。

单独模式用法不变：`SimMode` 为 `Rov` 时 ROV 仍在 41451，`hello_rov.py` 不带参数即可；`SimMode` 为 `Multirotor` 时无人机在 41451。ROV 的接口与按键说明见 [水下机器人（ROV）仿真](rov.md)。

## 常见问题

| 现象 | 原因 | 处理 |
| :--- | :--- | :--- |
| `getRovState` 报 `server could not find function 'getRovState'` | 连到了无人机服务器（默认 41451） | 用 `airsim.RovClient(port=41452)`，或 `hello_rov.py --port 41452` |
| 连不上 ROV（41452） | 配置里没写 `RovApiServerPort`，或不是双模式 | 用 `settings_dual.json` 覆盖 `settings.json` 后重启 |
| 单独 ROV 模式下带 `--port 41452` 连不上 | 单独 ROV 仍在 41451 | 单独模式用默认端口（不带 `--port`） |
| `getRovState()` 的 `kinematics_estimated` 位置一直接近 0 | ROV 的 kinematics 未同步（已知现象） | 用 `simGetVehiclePose(vehicle_name='RovSimple')` 读真实位姿 |

## 相关文档

- [水下机器人（ROV）仿真](rov.md)
- [无人车](vehicle.md)
- [MuJoCo 插件（水下）](https://openhutb.github.io/mujoco_plugin/underwater/)
