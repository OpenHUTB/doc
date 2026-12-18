# 原生 ROS 2 话题参考


本文说明了当 Carla 以 `--ros2` 模式运行时（可通过 `--rmw=fastdds|cyclonedds|zenoh` 选择中间件），其原生 ROS 2 接口所发布及订阅的所有话题（Topic）。该接口遵循一项作用域原则：仅公开真实线控车辆（drive-by-wire vehicle）会产生的数据，并接收此类车辆所能接受的控制指令。至于仿真控制（如生成对象、天气设置、同步时钟步进等），则仍由 Python API 负责。


标准的各类消息类型随每个 ROS 2 发行版一同提供。其中 `carla_msgs/*` 类型源自 [ros-carla-msgs](https://github.com/carla-simulator/ros-carla-msgs) 桥接包；若需对其进行反序列化，请在 ROS 端安装该软件包。


下文所列的话题名称均为 ROS 命名。在底层的 DDS 通信中，每个话题名称前都会带有标准的 `rt/` 前缀（例如 `rt/carla/map`），但在 ROS 2 工具中，该前缀会被自动隐藏。


## 整个仿真范围内的话题

在模拟器启动时即发布；无需参与者（Actor）进行选择性加入。

| 话题 | 类型 | 服务质量（QoS） | 节奏（Cadence） |
|-------|------|-----|---------|
| `/clock` | `rosgraph_msgs/Clock` | volatile | 每一帧 |
| `/carla/map` | `std_msgs/String` | transient_local | 每轮次一次 |
| `/carla/traffic_lights/info` | `carla_msgs/CarlaTrafficLightInfoList` | transient_local | 每轮次一次 |
| `/carla/traffic_lights/status` | `carla_msgs/CarlaTrafficLightStatusList` | transient_local | 在状态改变时 |
| `/tf_static` | `tf2_msgs/TFMessage` | transient_local | 在英雄车辆注册时 |
| `/tf` | `tf2_msgs/TFMessage` | volatile | 每一帧 |

- `/carla/map` 包含当前地图完整的 OpenDRIVE 描述，即 `carla.Map.to_opendrive()` 所返回的字符串。该话题采用“锁存”（latched）机制（被发布者缓存），因此后续加入的节点无需等待地图变更，即可直接获取该信息。
- `/carla/traffic_lights/info` 会在每个轮次（episode）中为每个交通灯提供一次描述信息，内容包括：Actor ID、世界坐标系下的位姿（pose），以及触发区域（trigger volume）——该区域以位姿为中心，并包含完整的长方体尺寸信息；这与 Python API 中 `actor.trigger_volume` 所呈现的内容一致。 
- `/carla/traffic_lights/status` 包含每个交通信号灯的状态（红灯=0，黄灯=1，绿灯=2，关闭=3，未知=4）。仅当至少有一个信号灯的状态发生变化时，才会重新发布完整的状态列表；通过“锁存”（latched）机制，即使在状态变更的间隙，新加入的订阅者也能获取到当前的信号灯状态。


## 自车（Ego vehicle）相关话题

当生成一个 `role_name` 为 `hero` 的车辆时，系统会创建这些话题。`<ros_name>` 即该车辆的 `ros_name` 属性（若未设置，则默认为 `actor<id>`）。销毁该车辆时，这些话题也会随之移除。

| 话题 | 方向 | 类型 | 服务质量（QoS） | 节奏（Cadence） |
|-------|-----------|------|-----|---------|
| `/carla/<ros_name>/odometry` | 发布 | `nav_msgs/Odometry` | volatile | 每一帧 |
| `/carla/<ros_name>/vehicle_status` | 发布 | `carla_msgs/CarlaEgoVehicleStatus` | volatile | 每一帧 |
| `/carla/<ros_name>/vehicle_info` | 发布 | `carla_msgs/CarlaEgoVehicleInfo` | transient_local | 在出生点时一次 |
| `/carla/<ros_name>/vehicle_control_cmd` | 订阅 | `carla_msgs/CarlaEgoVehicleControl` | volatile | 消费者驱动的 |
| `/carla/<ros_name>/ackermann_control_cmd` | 订阅 | `ackermann_msgs/AckermannDriveStamped` | volatile | 消费者驱动的 |

- 里程计位姿（odometry pose）即 ROS 坐标系下的真值，其中 `frame_id` 为 `odom`，`child_frame_id` 为 `<ros_frame_id>`；运动旋量（twist）则是在车辆本体坐标系下表示的。
- 车辆状态包含速度、加速度（根据速度历史计算得出）、世界坐标系下的朝向，以及最后一次所执行控制指令的反馈信息。 
- 车辆信息是指来自车辆物理控制系统的、已固定的静态描述，包括：质量、车轮、变速箱及质心。

## TF 树

这些变换（transform）话题构成了一棵符合 REP-105 标准的树：

```
map -> odom -> <vehicle frame> -> <sensor frames>
```

- `map -> odom`: 当主车（hero vehicle）注册时，其身份信息会关联至 `/tf_static`。由于 Carla 会发布真值（ground truth）数据，因此里程计坐标系（`odom` frame）绝不会相对于地图坐标`map`系产生漂移。
- `odom -> <vehicle frame>`: 在 `/tf` 上针对英雄载具每帧发布一次。
- `<parent frame> -> <sensor frame>`: 在启用 ROS 2 的情况下，每个传感器都会在每一帧向 `/tf` 发布数据；其中，父级（parent）为该传感器所挂载的“参与者”（actor）（若传感器未挂载于任何对象，则父级为 `map`）。 

传感器的坐标系（frame）默认采用其 `ros_name`，也可通过 `ros_frame_id` 属性进行覆盖；此外，可通过 `ros_publish_tf` 属性禁用针对特定参与者（actor）的 TF 发布功能。


## 传感器话题

传感器话题的发布需针对每个执行主体（actor）单独开启：可通过 Python API 在传感器对象上调用 `enable_for_ros()` 方法（[PythonAPI/examples/ros2](https://github.com/OpenHUTB/hutb/tree/hutb/PythonAPI/examples/ros2) 目录下的 `ros2_native.py` 脚本即实现了针对整个传感器栈的此项操作）。话题名称的基础部分由其挂载层级决定：若传感器已挂载，则话题名称为 `/carla/<父级 ros_name>/<传感器 ros_name>`；若未挂载，则为 `/carla/<传感器 ros_name>`。所有传感器话题均属于“瞬态”（volatile）类型，并按照传感器自身的更新频率（tick rate）进行发布。


| 传感器 | 话题 | 类型 |
|--------|--------|-------|
| RGB 相机 | `<base>/image`, `<base>/camera_info` | `sensor_msgs/Image`, `sensor_msgs/CameraInfo` |
| 深度相机 | `<base>/image`, `<base>/camera_info` | `sensor_msgs/Image`, `sensor_msgs/CameraInfo` |
| 语义分割相机 | `<base>/image`, `<base>/camera_info` | `sensor_msgs/Image`, `sensor_msgs/CameraInfo` |
| 实例分割相机 | `<base>/image`, `<base>/camera_info` | `sensor_msgs/Image`, `sensor_msgs/CameraInfo` |
| 法线相机 | `<base>/image`, `<base>/camera_info` | `sensor_msgs/Image`, `sensor_msgs/CameraInfo` |
| 光流相机 | `<base>/image`, `<base>/camera_info` | `sensor_msgs/Image`, `sensor_msgs/CameraInfo` |
| 动态视觉传感器（DVS） | `<base>/image`, `<base>/camera_info`, `<base>/point_cloud` | `sensor_msgs/Image`, `sensor_msgs/CameraInfo`, `sensor_msgs/PointCloud2` |
| 激光雷达（光线投射） | `<base>/point_cloud` | `sensor_msgs/PointCloud2` |
| 语义激光雷达 | `<base>/point_cloud` | `sensor_msgs/PointCloud2` |
| 混合固态激光雷达 | `<base>/point_cloud` | `sensor_msgs/PointCloud2` |
| 雷达 | `<base>/point_cloud` | `sensor_msgs/PointCloud2` |
| GNSS | `<base>` | `sensor_msgs/NavSatFix` |
| IMU | `<base>` | `sensor_msgs/Imu` |
| 碰撞 | `<base>` | `carla_msgs/CarlaCollisionEvent` |

车道侵入、障碍物检测及 RSS 传感器在 ROS 2 中没有原生的发布者（publisher）；请通过 Python API 读取这些传感器的数据。

## QoS 概要

每个发布者均采用“保留最新”（keep-last）的历史记录策略，且具备可靠性（reliable）。上文中标记为 `transient_local` 的主题采用了“锁定”（latched）机制，深度为 1：即晚加入的订阅者会立即收到最新发布的数据样本。在执行回显（echo）操作时，请确保其持久性（durability）配置相匹配，例如：

```sh
ros2 topic echo --qos-durability transient_local --qos-reliability reliable /carla/map
```
