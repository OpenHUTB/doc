# G1 的 Python 行走控制（walk_g1.py，UE4.26 + hutb）

本文记录为 G1 人形机器人增加的 Python 侧行走控制功能。脚本 `walk_g1.py` 通过 ZMQ 读取 URLab/MuJoCo 仿真中的关节与机身状态，在 Python 侧运行仓库自带的 AMO 策略，以 50Hz 向 UE 下发 29 个关节的目标角度，让 G1 在 Town10HD 中前进、转向和横向移动。本功能只新增 Python 脚本和单元测试，不修改 UE 插件源码，复用已有的 ZMQ 状态/控制/信息通道与自动 PD 控制器。

> 环境：Ubuntu + UE4.26 + hutb，打包产物 `Build/UE4Carla/c5f1f4884-dirty/LinuxNoEditor`，Python 3.11 + `torch 2.5.1+cpu` / `numpy` / `pyzmq`。
>
> 相关文件：`PythonAPI/examples/mujoco/walk_g1.py`、`PythonAPI/test/mujoco/test_walk_g1.py`、`Unreal/CarlaUE4/Plugins/UnrealRoboticsLab/URLab_Bridge/RoboJuDo/assets/models/g1/amo/`、`Unreal/CarlaUE4/Plugins/UnrealRoboticsLab/URLab_Bridge/RoboJuDo/assets/robots/g1/g1_29dof_rev_1_0.xml`、`Unreal/CarlaUE4/Plugins/UnrealRoboticsLab/Source/URLab/Private/MuJoCo/Net/ZmqControlSubscriber.cpp`、`ZmqSensorBroadcaster.cpp`、`Components/Controllers/MjPDController.cpp`、`Core/MjArticulation.cpp`；测试地图为默认 `/Game/Carla/Maps/Town10HD`，G1 actor 为 `g1_29dof_rev_1_3`。

---

## 1. 功能概述

- **自主行走**：加载 RoboJuDo 的 G1 AMO TorchScript 策略，在 CPU 上实时推理，输出 12 条腿 + 3 个腰关节的目标角度偏移。
- **速度控制**：支持前进速度、横向速度、转向命令，默认 `--vx 0.8`；额外加入航向保持和横向位置保持的 P 反馈，抑制长时间直行的漂移。
- **兼容打包版**：使用统一 PD 增益 `Kp=300 / Kv=5`（力矩上限取 MJCF `actuatorfrcrange`）；该增益在打包版 Town10HD 的包围盒退化碰撞模型上也能稳定行走。

## 2. 总体架构

行走控制由**两个独立运行的进程**配合完成：

- **左侧 `walk_g1.py`（Python，50Hz）**：负责“决策”。它从仿真读取机器人当前状态，运行 AMO 神经网络算出下一帧 15 个关节的目标角度，再连同其余关节的保持角度一起发给 UE。
- **右侧 UE URLab 插件（MuJoCo，500Hz）**：负责“执行”。它接收 Python 发来的目标和 PD 增益，用 PD 控制器把目标角度换算成关节力矩，交给 MuJoCo 物理步进，并把最新的机器人状态发布出来。

两者之间没有直接的函数调用，全部通过本机 ZMQ 的三个端口交换消息（`:5555` 状态、`:5556` 控制、`:5557` 信息）。图中箭头方向表示数据流向：`◄──` 是 UE 发布、Python 订阅；`──►` 是 Python 发布、UE 订阅。

```text
+-------------------------------+                              +-------------------------------------+
| walk_g1.py (Python, 50Hz)     |                              | UE URLab plugin (MuJoCo, 500Hz)     |
|                               |                              |                                     |
| 1. SUB info  :5557            |<-- actuator_list (JSON) -----| ZmqControlSubscriber::BroadcastInfo |
|    actuator_list -> prefix/id |                              |   -> PUB :5557 (JSON)               |
| 2. SUB state :5555            |<-- joint / base_state -------| ZmqSensorBroadcaster::PostStep      |
|    joint + base_state         |                              |   -> PUB :5555 (joint/base_state)   |
| 3. AMO policy inference (CPU) |                              |                                     |
|    obs 1043 -> action 15      |                              |                                     |
| 4. PUB control :5556          |--- set_gains ------------ -->| ZmqControlSubscriber::PreStep       |
|    (actuator id, target)      |--- control -------------- -->|   -> SetNetworkControl(target)      |
|                               |                              | UMjPDController::ComputeAndApply    |
|                               |                              |   -> torque clamp -> MuJoCo step    |
+-------------------------------+                              +-------------------------------------+
```

图上文字说明：

- 左框是 Python 脚本，右框是 UE 插件；框内数字 `1~4` 是 Python 侧的执行顺序，右框是 UE 侧对应的 ZMQ 收发与 PD 执行组件；
- `actuator_list (JSON)` 箭头向左：UE 发布、Python 订阅；
- `joint / base_state` 箭头向左：UE 每个物理步发布状态、Python 订阅；
- `set_gains`、`control` 箭头向右：Python 发布、UE 订阅；
- 图中保留英文关键词是为了保证等宽字体下的对齐；中文含义见下方按时间顺序的说明。

按时间顺序理解这张图：

1. **启动阶段（图中 1、2）**：

   - Python 先订阅 `:5557`，UE 的 `ZmqControlSubscriber` 周期广播 `actuator_list`（JSON），告诉客户端当前 G1 的 actor 前缀和每个关节对应的执行器 id；
   - Python 再用这个前缀去订阅 `:5555`，UE 的 `ZmqSensorBroadcaster` 在每个物理步之后发布 29 个关节状态（`joint/...`）和机身状态（`base_state/...`）；
   - Python 同时向 `:5556` 连发几次 `set_gains`，把全部关节的 PD 增益和力矩上限设置到 UE 侧的 `UMjPDController`。
2. **运行阶段（图中 3、4 循环）**：

   - Python 每 20ms（50Hz）取一次最新状态，送入 AMO 策略推理，得到 15 个动作关节的角度偏移，拼成 29 个关节的目标角度（其余关节保持默认站姿）；
   - Python 把 `(执行器 id, 目标角度)` 列表发到 `:5556` 的 `<前缀>/control `；
   - UE 的 `ZmqControlSubscriber::PreStep` 在物理步开始前收包并调用 `SetNetworkControl(target)` 写入目标；`UMjPDController::ComputeAndApply` 每个物理步（2ms，500Hz）计算 `tau = kp*(target-pos) - kv*vel` 并限幅，然后 MuJoCo 推进一步，脚和地面的接触使机器人向前移动；
   - 物理步结束后 `ZmqSensorBroadcaster::PostStep` 再把新的关节和机身状态发回 `:5555`，供 Python 下一帧使用。
3. **为什么一边 50Hz、一边 500Hz**：

   - 策略推理只需要 50Hz（每 20ms 一次），开销小且足够平滑；
   - 物理和 PD 控制需要 500Hz（每 2ms 一次）来保证接触稳定；
   - 两次 Python 指令之间，UE 的 PD 控制器会一直用上一次收到的目标以 500Hz 持续输出力矩，所以两边不需要同步等待，ZMQ 的 PUB/SUB 天然是“各自按自己频率跑、取最新值”的方式。

整个闭环可以简写为：

```text
UE/MuJoCo 当前状态
  └─ 每 20ms（50Hz）发给 Python：
       29 个关节角度/速度、机身姿态/角速度
          ↓
Python AMO 策略（已训练好的权重）
  根据状态 + vx/vy/turn 指令，算出 15 个关节的目标角度
          ↓
Python 发 29 个关节的目标角度给 UE
          ↓
UE 的 PD 控制器每个物理步（500Hz）算力矩：
  tau = Kp*(目标角 - 当前角) - Kv*当前角速度
          ↓
MuJoCo 物理步进：力矩 → 腿摆动 → 脚和地面接触 → 身体前进
          ↓
产生新的关节状态和机身状态，再被 UE 发出来
```

## 3. ZMQ 协议与数据格式

默认端口如下，均可通过环境变量或脚本参数覆盖：

| 通道                   | 方向         | 默认端口 | 环境变量                   | 脚本参数               |
| ---------------------- | ------------ | -------- | -------------------------- | ---------------------- |
| 状态 PUB → 客户端 SUB | UE → Python | `5555` | `URLAB_ZMQ_STATE_PORT`   | `--state-endpoint`   |
| 控制 PUB → 服务端 SUB | Python → UE | `5556` | `URLAB_ZMQ_CONTROL_PORT` | `--control-endpoint` |
| 信息 PUB → 客户端 SUB | UE → Python | `5557` | `URLAB_ZMQ_INFO_PORT`    | `--info-endpoint`    |

消息格式：

- **状态**（UE PUB，脚本按 `<prefix>/` 订阅）：
  - `<prefix>/joint/<joint_name>`：16 字节 `<Ifff` = `int32 jid, float pos, float vel, float acc`；
  - `<prefix>/base_state/<name>`：52 字节 `<13f` = `pos[3] + quat[4](x,y,z,w) + linvel[3] + angvel[3]`，位置单位为米。
- **信息**（UE PUB，周期 JSON）：`{"type":"actuator_list","robot":"g1_29dof_rev_1_3","names":["<prefix>_<joint>", ...],"ids":[...], ...}`；脚本用其中的 `robot` 作为前缀，并建立短关节名 → 执行器 id 的映射。
- **增益**（Python PUB）：`<prefix>/set_gains ` + JSON，`{ "<short_joint_name>": {"kp": 300.0, "kv": 5.0, "torque_limit": <XML 上限>} }`；启动时连发 5 次，避免连接初期丢包。
- **控制**（Python PUB）：`<prefix>/control ` + 二进制 `int32 N`，后跟 `N × (int32 actuator_mj_id, float32 target_angle)`；脚本每帧发送全部 29 个关节，未使用的关节也发送默认站姿保持。
- 主题名带尾部空格是协议约定（`"<prefix>/control "`、`"<prefix>/set_gains "`），订阅端按带空格的前缀过滤。

坐标约定：MuJoCo 世界坐标（米）与 UE 坐标（厘米）满足 `x_mj = x_ue/100`、`y_mj = -y_ue/100`、`z_mj = z_ue/100`（见 `MjUtils::UEToMjPosition`）。脚本在启动时记录初始位置 `pos0` 和偏航 `yaw0`，日志与最终位移均换算到**初始朝向坐标系**下。

## 4. AMO 策略实现

### 4.1 模型与关节

- 模型文件：`assets/models/g1/amo/amo_jit.pt`（主策略）、`adapter_jit.pt`（观测适配器）、`adapter_norm_stats.pt`（适配器输入/输出归一化统计）。
- 参考实现：`URLab_Bridge/RoboJuDo/robojudo/policy/amo_policy.py` 与 `config/g1/policy/g1_amo_policy_cfg.py`。
- 关节拆分（`split_amo_joints`）：
  - 观测 **23** 个关节：去掉 6 个手腕关节；顺序为 12 条腿 + 3 个腰 + 左臂肩/肘 4 个 + 右臂肩/肘 4 个；
  - 动作 **15** 个关节：前 15 个，即 12 条腿 + 3 个腰（`waist_yaw/roll/pitch`）；
  - 其余 14 个关节（双臂 + 手腕）保持 `AMO_DEFAULT_POS` 默认站姿，手腕目标为 0。
- 模型在 CPU 上运行时，需遍历 TorchScript 图把硬编码的 `torch.device("cuda:0")` 常量改写为 `cpu`；脚本在 `AmoPolicy.__init__` 中完成这一步。

### 4.2 观测（1043 维）

每帧构造：

- `obs_prop`（93 维）：
  - `base_ang_vel * 0.25`（3）
  - 对齐后的 roll/pitch（2）
  - `sin/cos(dyaw)`（2）
  - 23 个观测关节相对默认站姿的位置偏差（23）
  - 关节速度 `* 0.05`（23）
  - 上一帧动作 15 维 + 手臂位置偏差/0.25（8）（共 23）
  - 步态相位参考 `sin(2π * gait_cycle)`（2，步态频率 `1.3 Hz`）
  - adapter 输出（15）
- `obs_demo`（17 维）：手臂 8 关节位置 + 命令/默认量；
- `obs_priv`（3 维，置 0）；
- 本体历史 10 帧 × 93 维（930）；
- 合计 `93 + 17 + 3 + 930 = 1043`，另将 25 帧 × 93 维的 `extra_history`（2325）作为第二个输入张量传给 `amo_jit.pt`。

`adapter_jit.pt` 的输入是 4 维命令段 + 8 个手臂关节位置，先按 `input_mean/std` 归一化，推理后再按 `output_mean/std` 反归一化，输出 15 维拼入 `obs_prop`。
这里的维值的是一个数组数的个数，而并不是空间维度的维。

### 4.3 动作

```python
raw_action = self.model(obs_tensor, extra_tensor)
raw_action = np.clip(raw_action, -40.0, 40.0)
self.last_action = raw_action.astype(np.float32).copy()
return raw_action * AMO_ACTION_SCALE      # AMO_ACTION_SCALE = 0.25
```

- 策略输出 15 个动作关节的偏移，乘 `0.25` 后加到默认站姿 `AMO_DEFAULT_POS[:15]`；
- 命令映射与 RoboJuDo 的 `commands_map` 一致（带 `0.02` 归一化死区）：`LeftY` → 前进、`RightX` → 转向、`LeftX` → 侧移。

### 4.4 从站立到行走：步态是如何产生的

**不是“站立控制器 → 行走控制器”的切换，而是同一个策略在不同输入下的连续输出。**

- **脚本运行前**：UE 侧自动创建的 `UMjPDController` 把目标初始化为出生姿态 `qpos0`，G1 只是被 PD 保持在站姿，此时没有策略参与。
- **脚本运行后**：脚本加载同一个 AMO 网络，默认 `--vx 0.8` 从一开始就作为前进指令传入策略。该网络是在不同速度/转向指令下训练的条件策略：指令接近 0（`abs(cmd[0:3]) < 0.1`）时输出保持站立/原地平衡的目标；指令变为向前时输出迈步目标。
- **起步过渡**：`--blend`（默认 1.0 秒）内，`alpha = elapsed / blend`，29 个关节目标按 `(1 - alpha) * init_qpos + alpha * target` 从当前站姿线性过渡到策略目标，避免第一帧目标突变导致力矩冲击。

**先迈左脚还是右脚没有硬编码规则，由网络权重和步态相位共同决定：**

- 策略权重里学到的是“给定当前状态、历史和节奏，各关节应输出什么目标”；没有代码去判断“这一步该左腿还是右腿”。
- 站立时（`in_place_stand=True`）相位被保持在 `[0.25, 0.25]`；进入行走后，当两个相位都接近 0.25 时会被重置为 `[0.25, 0.75]`，每帧送入网络的是 `sin(2π * gait_cycle)` 的两个数：`0.25` 对应 `+1`，`0.75` 对应 `-1`，正好一个是波峰、一个是波谷；即相差半个周期，给网络提供左右交替的节拍参考。
- 为什么不直接用标志位，一是连续相位让每帧输入和输出都平滑变化，关节目标不会在左右切换瞬间突然跳变；二是模型就是按连续 `sin(2π * gait_cycle)` 训练的，换成 0/1 标志位属于输入变了，不是平滑问题而是网络可能根本不会用；
- 网络结合相位和身体状态输出第一个重心转移/抬脚动作；由于左右腿结构近似对称且没有人为指定先左先右，从静止起步时先迈哪只脚由权重和初始状态决定，推一下或换初始姿态就可能换成另一只。

**迈出一只脚后，怎么知道要出另一只脚：靠每 20ms 的闭环反馈重新计算，而不是记住上一步。**

1. 一只脚迈出后，机身倾斜、角速度、支撑腿关节位置/速度都发生变化；
2. 这些新状态连同推进了的步态相位、上一帧动作、10 帧历史一起组成新的 1043 维观测；
3. 网络看到重心偏向一侧、相位进入下一个半周期，就输出抬另一只脚并调整腰/支撑腿的目标角；
4. UE 的 PD 以 500Hz 跟踪目标，脚地接触力把关节运动变成身体前进，产生再下一个状态；
5. 循环往复，形成“策略 + PD + 地面接触”的稳定周期运动。

因此步态来自 AMO 权重和物理闭环的共同作用，不是脚本里预先录好的一段左右脚动作序列。把 `--vx` 改为 0 时，同一网络会回到站立/原地平衡状态。

## 5. 控制循环与稳定性设计

### 5.1 启动流程

1. 解析命令行参数，加载 AMO 模型并 `warmup()`；
2. 在 info 端口等待匹配 `--match`（默认 `g1_29dof`）的 `actuator_list`，校验 29 个关节是否全部有执行器 id；
3. 连接状态端口并按 `<prefix>/` 订阅；
4. 向 `<prefix>/set_gains ` 发送 5 次统一增益（`Kp=300 / Kv=5` + XML 力矩上限）；
5. 等待收到 `base_state` 和全部 29 个关节状态（默认超时 10 秒）；
6. 静置 `--settle`（默认 0.5 秒）后记录初始位置 `pos0`、姿态 `quat0`、`yaw0` 与初始关节角 `init_qpos`；
7. 进入 50Hz 控制循环。

### 5.2 50Hz 控制循环

```text
drain() 读最新状态
  ├─ 23 个观测关节的位置/速度
  ├─ base_state：quat 用初始 yaw0 对齐 → rpy
  ├─ 位移用 yaw0 旋转到初始朝向坐标系 → dx_al, dy_al
  ├─ 航向反馈：rx = clip(turn + steer_kp * rpy[2], -1, 1)
  ├─ 横向反馈：lx = clip(vy   + lateral_kp * dy_al, -1, 1)
  ├─ policy.set_command(lx, vx, rx)
  ├─ obs = policy.get_observation(...)
  ├─ action = policy.get_action(obs)
  ├─ target[15 个动作关节] = 默认站姿 + action
  ├─ 前 --blend 秒从 init_qpos 平滑过渡到 target
  └─ send_target(target) → 29 × (actuator_id, target) 发往 :5556
```

- **统一 PD 增益**：打包版 Town10HD 中网格碰撞会退化为 AABB (中心轴包围盒)（详见 [mujoco_g1_packaged_bbox_collision.md](mujoco_g1_packaged_bbox_collision.md)），AMO 自带的按关节分组增益在该模型上会让 G1 前扑；统一 `Kp=300 / Kv=5` 在打包版包围盒模型和编辑器网格模型上都稳定。UE 侧 `UMjPDController::ComputeAndApply` 计算 `tau = kp*(target-pos) - kv*vel` 并限幅到关节力矩上限。
- **航向保持 `steer_kp=10`**：AMO 只接受转向速度指令，并不主动回正；`rpy[2]` 是相对初始朝向的偏航误差（弧度），`steer_kp=10` 意味着约 `0.1 rad ≈ 5.7°` 误差时转向指令饱和，用于抑制直行时的缓慢偏航。`--steer-kp 0` 可关闭。
- **横向保持 `lateral_kp=3`**：乘在初始坐标系下的横向偏移 `dy_al`（米）上，`--lateral-kp 0` 可关闭。
- **倒地检测**：`base_state` 高度低于 `--fall-z`（默认 0.35m）时打印倒地信息并以退出码 1 结束；正常站立时约为 0.77~0.81m。
- **平滑退出**：正常结束或 `Ctrl+C` 时，把最后一帧目标在 0.4 秒内插值回 AMO 默认站姿并保持 0.8 秒再退出；脚本退出后不再有策略闭环，若仿真继续运行，G1 仍可能随后倒地，需要重置仿真后再测。

### 5.3 50Hz Python 如何处理 500Hz UE 的消息

UE 物理 500Hz（每 2ms 一步），Python 策略 50Hz（每 20ms 一次），一个 Python 周期大约对应 10 个 UE 物理步。两边不需要同步，各自按自己的频率运行：

**UE → Python（状态流）：读干净、只留最新值**

- UE 的 `ZmqSensorBroadcaster::PostStep` 每个物理步发布一轮状态（约 29 个 `joint/...` + 1 个 `base_state/...`，500Hz 约 1.5 万条/秒），消息先进入 ZMQ SUB 的接收缓冲区；
- Python 不是每 10 条抽 1 条，而是每 20ms 调用一次 `drain()`：用 `zmq.NOBLOCK` 循环读取所有已到达的消息直到 `zmq.Again`（一个周期约 10 轮 × 30 条 ≈ 300 条）；
- 读到同一个关节时直接覆盖 `jpos[name]`、`jvel[name]`，`base_state` 覆盖 `base[0]`，因此 `drain()` 结束后保存的是这批消息中**最新的快照**，中间旧帧被自然丢弃；
- ZMQ PUB/SUB 是“发后不管”：PUB 发送不会阻塞 UE 物理线程；若 Python 偶尔落后导致队列超过 HWM，PUB 会丢弃积压的旧消息。由于策略只需要最新状态，丢中间帧没有影响；
- 严格来说，读取过程中可能混合到相邻 2ms 物理步的关节/机身消息，但时间差不超过一个物理步，对 50Hz 控制可忽略；
- Python 用绝对时间 `next_tick += dt` 排程 20ms 周期；如果某一帧计算超时，`next_tick` 重置为当前时间，跳过错过的周期而不是连发补帧。

**Python → UE（控制流）：发完整目标，UE 持续跟踪最新目标**

- Python 每 20ms 发送一次全部 29 个关节的完整目标角（不是增量）；
- UE 的 `ZmqControlSubscriber::PreStep` 每个物理步（2ms）用 `ZMQ_DONTWAIT` 把已到达的控制消息全部收掉，收到后通过 `SetNetworkControl(target)` 写入各执行器；
- 两次 Python 指令之间的约 10 个物理步里，UE 不会等待新指令，PD 控制器一直以 500Hz 使用上一次保存的目标计算力矩；
- 下一条 Python 指令到达后整体覆盖旧的 29 个目标。即使偶尔丢一条控制消息，下一帧也会重发完整目标，不会累积误差。

### 5.4 命令行参数

| 参数                                                                | 默认值                          | 说明                                  |
| ------------------------------------------------------------------- | ------------------------------- | ------------------------------------- |
| `--vx`                                                            | `0.8`                         | 前进指令，范围 `[-1, 1]`            |
| `--vy`                                                            | `0.0`                         | 横向指令，范围 `[-1, 1]`            |
| `--turn`                                                          | `0.0`                         | 转向指令，范围 `[-1, 1]`            |
| `--steer-kp`                                                      | `10.0`                        | 航向保持反馈增益（0 关闭）            |
| `--lateral-kp`                                                    | `3.0`                         | 横向位置保持反馈增益（0 关闭）        |
| `--duration`                                                      | `0.0`                         | 运行秒数；0 表示一直走到 `Ctrl+C`   |
| `--settle`                                                        | `0.5`                         | 记录初始状态前的静置时间（秒）        |
| `--blend`                                                         | `1.0`                         | 从初始姿态过渡到策略目标的时长（秒）  |
| `--fall-z`                                                        | `0.35`                        | 倒地判定高度（米）                    |
| `--match`                                                         | `g1_29dof`                    | info 中匹配的 actor 前缀子串          |
| `--xml`                                                           | 仓库内 G1 MJCF                  | 关节顺序与力矩上限来源                |
| `--model-dir`                                                     | 仓库内 `assets/models/g1/amo` | AMO 模型目录                          |
| `--device`                                                        | `cpu`                         | 目前仅支持 `cpu`                    |
| `--state-endpoint` / `--control-endpoint` / `--info-endpoint` | 环境变量或 `5555/5556/5557`   | ZMQ 地址                              |
| `--timeout`                                                       | `10.0`                        | 等待 actuator_list 与状态的超时（秒） |

#### 运动与反馈参数说明

`--vx`、`--vy`、`--turn` 的映射关系如下（与 RoboJuDo 的 `G1AmoPolicyCfg.commands_map` 一致）：

| 参数       |    默认 | 内部命令                    | `commands_map` 映射（输入 `[-1, 0, 1]` → 输出）   |
| ---------- | ------: | --------------------------- | ------------------------------------------------------ |
| `--vx`   | `0.8` | `cmd[0]`（前后/前进速度） | `[-1, 0, 1]` → `[-1, 0, 1]`（不缩放、不反号）     |
| `--turn` | `0.0` | `cmd[1]`（转向角速度）    | `[-1, 0, 1]` → `[0.2, 0, -0.2]`（最大 0.2，反号） |
| `--vy`   | `0.0` | `cmd[2]`（横向速度）      | `[-1, 0, 1]` → `[0.8, 0, -0.8]`（最大 0.8，反号） |

- **`--vx`、`--vy`、`--turn`（归一化方向指令）**：

  - 三者都是归一化的摇杆轴指令，范围 `[-1, 1]`，`0` 为中立，不是物理单位（不是 m/s 或 rad/s）；越接近 `±1` 指令越强；
  - 脚本在 `set_command()` 中通过 `command_remap()`映射到 AMO 内部命令，映射关系见上表；
  - `--vx > 0` 前进，`< 0` 后退，`0` 接近原地站立；`--vx 0.8` 表示 80% 前进指令，百分比越大就越快；
  - `--turn` 和 `--vy` 分别叠加在转向/横向反馈之上；由于映射中反号，真跑时若发现方向与直觉相反，直接把参数取负即可；
  - 当 `cmd[0:3]` 的绝对值都 `< 0.1` 时，脚本判定 `in_place_stand`，保持站立/原地平衡，步态相位同步在 `[0.25, 0.25]`；
  - 反馈叠加后的 `rx`/`lx` 会先限幅到 `[-1, 1]` 再送入 `command_remap`；`commands_map` 的第 4 项 `height` 未开放命令行参数，保持默认。
- **`--steer-kp 10.0`（航向保持比例反馈）**：

  - 控制律：`rx = clip(--turn + steer_kp * rpy[2], -1, 1)`，其中 `rpy[2]` 是当前偏航角相对启动时初始朝向 `yaw0` 的误差（弧度，`align_quat_yaw()` 去掉初始偏航后计算）；
  - 例如偏航 `0.1 rad ≈ 5.7°` 时反馈项为 `10 × 0.1 = 1.0`，`rx` 达到上限；再经映射变成 AMO 内部约 `∓0.2` 的转向命令；
  - 作用：抑制直行时因步态不对称/地面不平产生的缓慢偏航，把机身拉回初始朝向；设为 `0` 关闭，`rx` 只等于 `--turn`；
  - 调参：增益过大可能左右摆动/振荡，过小回正慢；换模型或地面出现振荡时可调小。
- **`--lateral-kp 3.0`（横向位置保持比例反馈）**：

  - 控制律：`lx = clip(--vy + lateral_kp * dy_al, -1, 1)`，其中 `dy_al` 是当前位置相对启动点在初始朝向坐标系下的横向偏移（米，`align_xy(dx, dy, yaw0)` 计算）；
  - 例如横向偏移 `0.1 m` 时反馈项为 `3 × 0.1 = 0.3` 的横向指令；偏移约 `0.33 m` 时反馈接近 `±1` 饱和（再映射为 AMO 内部约 `∓0.8` 的横向命令）；
  - 作用：抑制直行时逐渐向一侧漂移；设为 `0` 关闭，`lx` 只等于 `--vy`；
  - 调参：过大可能引起横向晃动，过小修正慢。
- **反馈覆盖范围**：这两个反馈只闭环控制**朝向**（`rpy[2]`）和**横向位置**（`dy_al`）；前进速度 `--vx` 是开环指令，没有对前进速度/距离做闭环修正。可用 `--turn`、`--vy` 给固定偏置修正持续单侧漂移。

## 6. 运行方式

### 6.1 依赖

```bash
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install numpy pyzmq
```

脚本把 `torch`/`numpy`/`pyzmq` 都延迟到 `main()` 中导入，因此 `--help` 和单元测试不需要安装这些包。

### 6.2 启动仿真

1. 启动 UE（编辑器 PIE 或打包版均可），打开/默认加载 `/Game/Carla/Maps/Town10HD`；地图需包含 `BP_MjManager`（`AAMjManager`，`PhysicsEngine.bIsPaused=false`）和 G1 actor；
2. 本地调试若需避开 CI 占用的默认端口，可在启动 UE 前设置隔离端口：

```bash
URLAB_ZMQ_STATE_PORT=5655 URLAB_ZMQ_CONTROL_PORT=5656 URLAB_ZMQ_INFO_PORT=5657 \
  ./CarlaUE4.sh --carla-rpc-port=3655 --carla-streaming-port=0 -nosound
```

### 6.3 运行脚本

```bash
python3 PythonAPI/examples/mujoco/walk_g1.py \
  --state-endpoint tcp://127.0.0.1:5655 \
  --control-endpoint tcp://127.0.0.1:5656 \
  --info-endpoint tcp://127.0.0.1:5657 \
  --vx 0.8 --duration 12
```

使用默认端口（`5555/5556/5557`）时可省略三个 endpoint 参数。预期输出：

```text
articulation: g1_29dof_rev_1_3 (29 actuators)
start base: pos=(-144.669, -173.700, 0.791) yaw=-0.000 rad
t= 0.0 pos=(+0.000,+0.000,+0.000) z=0.791 rpy=(-0.00,+0.06,-0.00) vx=+0.00
t= 0.5 pos=(+0.046,+0.016,-0.005) z=0.785 rpy=(-0.02,+0.06,+0.03) vx=+0.07
...
t=11.7 pos=(+2.492,-0.105,-0.035) z=0.756 rpy=(+0.05,+0.04,-0.10) vx=+0.23
done: displacement=(+2.844, -0.021) m, height=0.771 m
```

> 可视化提示：打包版默认 GameMode 是 `SimWorldGameMode`，窗口相机跟随 AirSim 无人机，而不是 G1。若窗口里只看到沙滩/无人机，需要通过 AirSim `settings.json` 给 `SimpleFlight` 配置靠近 G1 的 `X/Y/Z/Yaw` 出生位置，或用 WASD 把无人机飞到 G1 附近后再运行脚本；只看遥测日志时不影响脚本运行。

## 7. 已知限制与注意事项

- **只支持 CPU**：`--device` 只接受 `cpu`；依赖 `torch 2.5.1+cpu` 或兼容版本。
- **50Hz 定时敏感**：Python 进程与 UE 抢 CPU 时需保持单线程 torch；若机器负载过高或推理超过 20ms，控制周期抖动可能导致摔倒。
- **固定策略与固定步态**：步态来自 AMO 权重，脚本只提供速度/转向命令和外层 P 反馈，不具备避障或复杂地形适应能力；改变机器人模型、碰撞模型或质量参数后可能需要重新调整 `Kp/Kv` 或反馈增益。
- **脚本退出即失去平衡控制**：退出时只会平滑回到默认站姿并保持 0.8 秒；如果仿真继续运行，G1 随后可能倒地，再次测试前需要重置仿真/重新加载地图。
- **默认视角不在 G1**：打包版窗口默认跟随 AirSim 无人机；验证画面时需要按 6.3 节调整相机/无人机位置。
- **执行器数量校验**：脚本要求 `actuator_list` 中 29 个关节全部映射到执行器 id，否则报错退出；新增/删除关节的模型需要同步更新 `split_amo_joints` 与默认站姿。
