# check.mujoco 误报：打包版 G1 网格退化包围盒丢失中心偏移导致倒地（UE4.26 + hutb）

本文记录 G1 自动 PD 的打包测试曾报告通过（`drop=0.000`），但在打包版 Town10HD 中实际查看时 G1 仍然倒地的问题。内容包括现象、日志、调用链、根因分析与修复方案。

> 环境：Ubuntu + UE4.26 + hutb，打包产物 `Build/UE4Carla/c5f1f4884-dirty/LinuxNoEditor`，Python 3.7 ~ 3.14 的打包 MuJoCo G1 测试。
>
> 相关文件：`PythonAPI/test/mujoco/test_packaged_g1_pd.py`、`PythonAPI/examples/mujoco/send_gains.py`、`Unreal/CarlaUE4/Plugins/UnrealRoboticsLab/Source/URLab/Private/MuJoCo/Core/Spec/MjSpecWrapper.cpp`、`Unreal/CarlaUE4/Plugins/UnrealRoboticsLab/Source/URLab/Private/MuJoCo/Components/Geometry/MjGeom.cpp`、`Unreal/CarlaUE4/Plugins/UnrealRoboticsLab/Source/URLab/Public/MuJoCo/Components/Geometry/MjGeom.h`、`Util/BuildTools/Check.sh`；测试地图为默认 `/Game/Carla/Maps/Town10HD`，G1 资产为 `/Game/Humanoid/g1_29dof_rev_1_0`。

---

## 1. 现象

- `make check.mujoco` 的打包级测试**通过**，输出：

  ```text
  test_pAackaged_g1_pd_stands (test_packaged_g1_pd.TestPackagedG1PD) ... ok
  G1 base_z: start=0.203 end=0.203 drop=0.000
  OK
  ```
- 但在打包版的 Town10HD 里可视化查看时，G1 仍然是**倒在地上**的：

  ![打包地图中倒地的 G1](../img/test/mujoco_g1_packaged_bbox_collision/g1_fallen.png)
- 关键矛盾：

  - 测试说 `drop=0.000`（没下降）；
  - 画面里 G1 却又明显倒地；
  - 日志里自动 PD 已经创建、绑定并播种了 29 个位置目标，增益也是 `Kp=300 / Kv=5`。

也就是说，不是“自动 PD 没创建”，而是 **G1 在测试开始采样前就已经倒地，之后一直保持躺地高度** `base_z≈0.203`，测试只检查了 `start - end` 所以误判通过。

修改之后的效果：

![打包地图中站稳的 G1](../img/test/mujoco_g1_packaged_bbox_collision/g1_standing.png)

---

## 2. 问题日志

### 2.1 打包测试输出

旧测试只比较首尾差值：

```text
G1 base_z: start=0.203 end=0.203 drop=0.000
```

实际站立时 G1 的 `base_z` 约 `0.81 m`（地面 z≈0.02 m + 模型默认 root 高度 0.793 m），`0.203 m` 是倒地后的 pelvis 高度。

### 2.2 模拟器侧：PD 正常创建，但网格退化成了无中心的包围盒

打包日志中 PD 创建与绑定完全正常：

```text
LogURLBab: AMjArticulation::PostSetup - Auto-created UMjPDController on 'g1_29dof_rev_1_8' for 29 torque actuators
LogURLab: [PDController] Bound 29 actuators with Kp[0]=300.00, Kv[0]=5.00, TorqueLimit[0]=50.0
LogURLab: [PDController] Seeded 29 position targets from qpos0
LogURLab: AMjArticulation::PostSetup - Bound controller 'MjPDController' with 29 actuators
```

同时，Cook 后的 StaticMesh 缺少 CPU 索引缓冲，MuJoCo 网格导出失败并退化为包围盒：

```text
LogURLabWrapper: Warning: PrepareMeshForMuJoCo: 'SM_left_knee_link_0_left_knee_link_STL' 的索引缓冲没有 CPU 副本（cooked 包常见），跳过网格导出
LogURLab: Warning: [MjGeom] 'Geom_Mesh10' 网格 'left_knee_link' 未注册（打包版无 CPU 数据），退化为包围盒 (0.052, 0.036, 0.178) m
```

注意旧日志只有 `extent`，没有中心偏移。

### 2.3 客户端测：第一帧就已经在倾倒

从打包服务器启动前就开始订阅 `tcp://127.0.0.1:5655` 的 `base_state`，G1 开始发遥测后的第一帧（约 5.9s）已经明显倾斜并带速度：

```text
[  5.92] prefix=g1_29dof_rev_1_8
  5.92 ... pos=(0.133,-10.206,0.690) quat=(0.094,0.574,0.237,0.778) linv=(0.99,-0.19,-0.97)
  6.18 ... pos=(0.421,-10.342,0.390) quat=(0.296,0.751,0.242,0.537) linv=(1.24,-0.72,-2.06)
  6.43 ... pos=(0.503,-10.460,0.285) ...
  7.19 ... pos=(0.366,-10.584,0.200) ...
```

期望的出生位置约为 `x=0, y=-10, z=0.813 m`（G1 放在 UE 坐标 `(0, 1000, 2) cm`，MuJoCo 做 Y 轴翻转并换算为米）；遥测开始时它已经偏移、倾斜并迅速掉到 `z≈0.20`。

---

## 3. 根因分析

### 3.1 调用链

完整链路分两个阶段：启动时在游戏线程编译并构建 MuJoCo 模型，随后在物理线程步进仿真。

```text
AAMjManager::BeginPlay()                                          // AMjManager.cpp
├─ 自动创建 UZmqSensorBroadcaster(5555) / UZmqControlSubscriber(5556)
├─ Compile()                                                      // AAMjManager.cpp
│  └─ UMjPhysicsEngine::Compile()                                 // MjPhysicsEngine.cpp
│     ├─ PreCompile()
│     │  ├─ m_spec = mj_makeSpec(); mj_defaultVFS(&m_vfs)
│     │  └─ 遍历关卡 actor → AMjArticulation::Setup(m_spec, &m_vfs)   // MjArticulation.cpp
│     │     ├─ m_ChildSpec = mj_makeSpec()
│     │     ├─ m_wrapper = new FMujocoSpecWrapper(m_ChildSpec, m_vfs)
│     │     ├─ AddDefault(...) 处理 <default> 组件树
│     │     ├─ 找到 UMjWorldBody，遍历根 UMjBody / UMjFrame
│     │     │  └─ UMjBody::Setup()                                // MjBody.cpp
│     │     │     ├─ Wrapper->CreateBody(...)
│     │     │     ├─ 递归子 UMjBody / UMjFrame
│     │     │     └─ 对每个 IMjSpecElement 子组件（以 UMjGeom 为例）：
│     │     │        ├─ [预扫描] Wrapper->PrepareMeshForMuJoCo(SMC, bComplexMeshRequired)
│     │     │        │     // 返回值未保存；打包版这里第一次打印警告
│     │     │        └─ UMjGeom::RegisterToSpec(*Wrapper, BodyToAttachTo)   // MjGeom.cpp
│     │     │           ├─ mjs_addGeom(ParentBody, SpecDef)
│     │     │           ├─ PrepareMeshForMuJoCo(SMC, bComplexMeshRequired)  // MjSpecWrapper.cpp
│     │     │           │  ├─ Mesh->HasValidRenderData() / LODResources[0]
│     │     │           │  ├─ PositionBuffer = LOD.VertexBuffers.PositionVertexBuffer
│     │     │           │  ├─ NumIndices = IndexBuffer.GetNumIndices()  // CachedNumIndices 仍有值
│     │     │           │  ├─ IndexBuffer.GetIndexDataSize() <= 0      // cooked 包剥离 CPU 索引
│     │     │           │  └─ UE_LOG Warning "... 索引缓冲没有 CPU 副本..." → return 空数组
│     │     │           │     // RegisterToSpec 内第二次调用，因此同一警告打印两次
│     │     │           ├─ bMeshRegistered = !MeshName.IsEmpty() &&
│     │     │           │     mjs_findElement(Spec, mjOBJ_MESH, MeshName) != nullptr
│     │     │           │     → false（该 mesh 没有注册进 MuJoCo spec）
│     │     │           ├─ 旧兜底（退化包围盒）：
│     │     │           │  ├─ Type = Box
│     │     │           │  ├─ Size = SourceMesh->GetBoundingBox().GetExtent() * 0.01
│     │     │           │  ├─ // 只取了半尺寸 Extent，没有取 GetCenter()
│     │     │           │  └─ UE_LOG Warning "[MjGeom] ... 退化为包围盒 (0.052, 0.036, 0.178) m"
│     │     │           └─ UMjGeom::ExportTo(geom, SpecDef)       // MjGeom.cpp
│     │     │              ├─ Geom->type = Box / Geom->size = Size
│     │     │              ├─ Location = GetRelativeLocation()    // 导入 mesh 的 geom 默认 (0,0,0)
│     │     │              └─ Geom->pos = UEToMjPosition(Location) // 盒子中心停在关节原点
│     │     ├─ 注册 worldbody 直接子项、flexcomp、肌腱、传感器、执行器、contact / equality / keyframe
│     │     └─ mjs_addFrame + mjs_attach(attachmentFrame → m_ChildSpec, prefix=GetName()+"_")
│     ├─（其他 actor）UMjQuickConvertComponent::Setup / AMjHeightfieldActor::Setup
│     ├─ m_model = mj_compile(m_spec, &m_vfs)                     // 退化盒子合法，编译成功
│     ├─ m_data = mj_makeData(m_model); ApplyOptions()
│     └─ PostCompile()
│        ├─ UMjQuickConvertComponent::PostSetup()
│        └─ AMjArticulation::PostSetup(m_model, m_data)           // MjArticulation.cpp
│           ├─ 遍历 UMjComponent::Bind() → 绑定 body/geom/joint/actuator 的 MuJoCo ID
│           ├─ 建立 ActuatorIdMap / GeomIdMap / ...
│           ├─ CachedController = CreateAutoPDController()       // 自动 PD（Kp=300, Kv=5）
│           ├─ CachedController->Bind(m_model, m_data, ActuatorIdMap)
│           ├─ AutoCtrl->SeedTargetsFromInitialPose(m_model)
│           └─ UE_LOG "Bound controller 'MjPDController' with 29 actuators"
├─ 注册 ZMQ 的 PreStep / PostStep 回调
└─ PhysicsEngine->RunMujocoAsync()
```

核心缺口：**旧兜底把网格的轴对齐包围盒放到 geom 原点（也就是关节原点），但很多导入的 STL 网格并不是以关节原点为中心的。**

### 3.2 为什么旧测试会误报

`Check.sh` 的运行顺序是：

```text
restart_unreal_service
└─ 等 ZMQ 状态端口 5655 可连接
   └─ sleep 2
      └─ 运行 test_packaged_g1_pd
         └─ send_gains.py --observe-only --duration 8
```

旧测试的断言只有：

```python
start_z = zs[0]
end_z = sum(zs[-3:]) / len(zs[-3:])
drop = start_z - end_z
self.assertLess(drop, 0.15)
```

G1 在服务器启动到遥测开始采样前就已经倒地：

- 第一帧采样到的 `start_z` 已经是躺地高度 `0.203`；
- 8 秒后 `end_z` 还是 `0.203`；
- `drop=0.000 < 0.15`，测试通过，但它验证的只是“倒地后没有继续往下掉”。

---

## 4. 解决方案

### 4.1 修复思路

- 在打包版退化为包围盒时，同时计算网格包围盒的**中心**和**尺寸**；
- 用 `FBox::TransformBy(MeshRel)` 把网格局部包围盒经 `StaticMeshComponent` 相对 `UMjGeom` 的变换转到 geom 局部空间，分别取 `GetExtent()` 与 `GetCenter()`；导出时把中心按 geom 姿态旋转后与 geom 位置相加，再转成 MuJoCo 坐标写入 `Geom->pos`；
- 不修改 UE 组件相对位置，避免把挂在 `UMjGeom` 下的视觉 `Viz_*` StaticMeshComponent 一起平移；
- 测试增加绝对高度断言，防止“采样前已倒地但 drop=0”的误报。

### 4.2 关键改动

| 文件                                             | 改动                                                                                                                                                                                                                                                                                                            |
| ------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `.../Components/Geometry/MjGeom.h`             | 增加 `bHasFallbackBoxCenter` / `FallbackBoxCenter`（geom 局部 UE cm，仅用于导出，不改变 UE 组件变换）                                                                                                                                                                                                       |
| `.../Components/Geometry/MjGeom.cpp`           | 退化包围盒时用 `FBox::TransformBy(MeshRel)` 把网格局部 `FBox` 转到 geom 局部空间，取 `GetExtent()` 作为半尺寸、`GetCenter()` 作为中心偏移；`ExportTo()` 用 `Location += Quat.RotateVector(FallbackBoxCenter)` 把中心偏移叠加到 `Geom->pos`；日志同时输出 MuJoCo 坐标下的 `extent` 与 `center` |
| `PythonAPI/test/mujoco/test_packaged_g1_pd.py` | 断言 `base_z` 绝对高度（站立约 `0.81m`，躺地约 `0.20m`），同时保留 `drop < 0.15`                                                                                                                                                                                                                        |

`MjGeom.cpp` 中的核心计算（简化）：

```cpp
FTransform MeshRel = MeshSourceSMC->GetRelativeTransform();
if (MeshSourceSMC->GetAttachParent() != this)
{
    MeshRel = MeshSourceSMC->GetComponentTransform().GetRelativeTransform(GetComponentTransform());
}
// TransformBy 内部按变换后的中心 ± |M|·extent 计算新 AABB，等价于变换 8 个角点
const FBox BoxGeom = SourceMesh->GetBoundingBox().TransformBy(MeshRel);
const FVector LocalExtentM = BoxGeom.GetExtent() * 0.01; // cm -> m
if (LocalExtentM.GetMin() > 1e-4 && LocalExtentM.GetMax() < 100.0)
{
    ExtentM = LocalExtentM;
    FallbackBoxCenter = BoxGeom.GetCenter(); // geom 局部 UE cm
    bHasFallbackBoxCenter = true;
}
```

日志里的 `center` 仍按 MuJoCo 坐标（米）输出：`UEToMjPosition(FallbackBoxCenter, CenterMj)`。

`ExportTo()` 中把中心偏移加到 geom 位置（只影响 MuJoCo 物理，不移动视觉组件）：

```cpp
FVector Location = GetRelativeLocation();
FQuat Quat = GetRelativeRotation().Quaternion();
if (bHasFallbackBoxCenter)
{
    // FallbackBoxCenter 在 geom 局部空间（UE cm），按 geom 姿态转到父级空间后叠加到 geom 位置
    Location += Quat.RotateVector(FallbackBoxCenter);
}
if (!Location.IsZero())
{
    double pos[3] = { 0, 0, 0 };
    MjUtils::UEToMjPosition(Location, pos);
    Geom->pos[0] = pos[0];
    Geom->pos[1] = pos[1];
    Geom->pos[2] = pos[2];
}
```

测试断言改动：

```diff
         start_z = zs[0]
         end_z = sum(zs[-3:]) / len(zs[-3:])
         drop = start_z - end_z
-        self.assertLess(drop, 0.15, ...)
+        # G1 站立时 pelvis 高度约 0.79~0.81 m，倒地后约 0.20 m。
+        # 只判断 drop 会漏掉“测试开始前就已经倒地并躺平”的情况。
+        self.assertGreater(
+            min(start_z, end_z), 0.55,
+            f"G1 没有站在地面上（base_z 过低，已倒地/坍缩）："
+            f"start={start_z:.3f}, end={end_z:.3f}, drop={drop:.3f}"
+        )
+        self.assertLess(drop, 0.15, ...)
```

### 4.3 退化盒子的 `pos` 和 `size` 是怎么来的

打包版拿不到网格三角形，只能用 MuJoCo 的 `box` geom 近似，而 MuJoCo 定义一个 box 只需要两个量：

- `size`：三个轴的**半尺寸**（half-extent），盒子范围是 `pos ± size`；
- `pos`：盒子**中心**在父级 body 坐标系里的位置。

它们都是从 cooked 包里仍然可用的 `UStaticMesh::GetBoundingBox()` 算出来的，不是 XML 里原 mesh 的参数。

#### `size`

`RegisterToSpec()` 退化分支里：

```cpp
const FBox BoxGeom = SourceMesh->GetBoundingBox().TransformBy(MeshRel);
const FVector LocalExtentM = BoxGeom.GetExtent() * 0.01; // cm -> m
...
ExtentM = LocalExtentM;                                   // -> Size -> Geom->size[0..2]
```

- `GetBoundingBox()` 给出网格局部空间的 AABB(**Axis-Aligned Bounding Box** ，**轴对齐包围盒）**；
- `TransformBy(MeshRel)` 把它转到 geom 局部空间；
- `GetExtent()` 是三个轴的半边长度（UE cm），乘 `0.01` 转成米存入 `ExtentM`，随后写进 `Geom->size[0..2]`。

例如 `left_knee_link` 的 bbox 半边是 `(5.19, 3.58, 17.76) cm`，得到 `size = (0.052, 0.036, 0.178) m`。

#### `pos`

分两步。

1. 在 `RegisterToSpec()` 里保存包围盒中心（geom 局部 UE cm）：

```cpp
FallbackBoxCenter = BoxGeom.GetCenter();
bHasFallbackBoxCenter = true;
```

2. 在 `ExportTo()` 里把中心偏移叠加到 geom 位置，再转成 MuJoCo 坐标：

```cpp
FVector Location = GetRelativeLocation();          // geom 组件自身在父级里的位置
FQuat Quat = GetRelativeRotation().Quaternion();    // geom 自身姿态
if (bHasFallbackBoxCenter)
{
    // FallbackBoxCenter 在 geom 局部空间（UE cm），按 geom 姿态转到父级空间后叠加到 geom 位置
    Location += Quat.RotateVector(FallbackBoxCenter);
}
if (!Location.IsZero())
{
    double pos[3] = { 0, 0, 0 };
    MjUtils::UEToMjPosition(Location, pos);         // cm -> m，Y 取反
    Geom->pos[0] = pos[0];
    Geom->pos[1] = pos[1];
    Geom->pos[2] = pos[2];
}
```

即：

```text
pos = UEToMjPosition( Location_UE + Quat.RotateVector(bbox_center_UE) )
```

- `Location` / `Quat` 来自 `UMjGeom` 组件自身的相对变换：如果 XML 的 `<geom>` 带了 `pos` / `quat`，`ImportFromXml` 会写进组件相对变换；否则是 `(0,0,0)` / 单位旋转（G1 的连杆 geom 大多是后者）。
- 中心是在 geom 局部空间量的，必须先按 geom 姿态 `Quat.RotateVector` 转到父级（body）空间，才能和 `Location` 相加。
- `UEToMjPosition` 完成 cm→m 换算和左右手系转换（Y 取反）。

以 `left_knee_link` 为例（假设 `Location=(0,0,0)`、`Quat` 为单位旋转）：

- `FallbackBoxCenter = (1.2, 0, -13.75) cm`
- `Location = (1.2, 0, -13.75) cm`
- `pos = (0.012, 0, -0.1375) m`，日志里显示为 `center=(0.012, -0.000, -0.138)`

等价于在 MuJoCo 里生成：

```xml
<geom name="Geom_Mesh10" type="box" size="0.052 0.036 0.178" pos="0.012 0 -0.1375"/>
```

盒子从 `pos - size` 到 `pos + size`，z 方向为 `[-0.3151, +0.0401] m`，正好覆盖真实小腿网格的包围盒；而旧代码没有 `FallbackBoxCenter`，`pos` 留在 `(0,0,0)`，盒子 z 范围变成 `[-0.1776, +0.1776] m`，整体高了约 13.75 cm。

---

## 5. 总结

`make check.mujoco` 之前通过是误报：打包版 Cook 后 StaticMesh 缺少 CPU 索引缓冲，`PrepareMeshForMuJoCo` 退化为包围盒时只取了 mesh 的 `Extent`、忽略了 `Center`；G1 的小腿、脚踝等 STL 网格中心并不在关节原点，导致碰撞盒整体错位，G1 一出生就失去平衡倒地（`base_z≈0.203m`）。旧测试只比较 `start_z - end_z`，G1 在采样前已躺平，所以 `drop=0.000` 误判通过。

修复方式是在包围盒退化时计算并导出网格 bbox 中心偏移（只写 `Geom->pos`，不动视觉组件），同时把测试断言改为要求 `base_z` 绝对高度 > 0.55 m 且 drop < 0.15 m。重新编译打包后，打包日志显示中心偏移正确，`make check.mujoco` 所有 Python 版本均通过且 `base_z=0.811m`，G1 站稳。
