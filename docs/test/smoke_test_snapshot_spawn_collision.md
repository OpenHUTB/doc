# check.smoke 失败：test_snapshot 随机大车在相邻出生点碰撞（UE4.26 + hutb）

本文记录 CI 中 `make check.smoke` 的一次偶发失败：`smoke.test_snapshot.TestSnapshot.test_spawn_points` 断言失败，但测试本身只输出布尔值，真正的错误藏在模拟器日志里。内容包括现象、完整日志、调用链、根因分析与修复方案。

> 环境：Ubuntu + UE4.26 + hutb，打包产物 `Build/UE4Carla/161ac1cdb-dirty/LinuxNoEditor`，Python 3.14 的 smoke 测试。
>
> 相关文件：`PythonAPI/test/smoke/test_snapshot.py`、`PythonAPI/test/smoke/__init__.py`、`Util/BuildTools/Check.sh`

---

## 1. 现象

- CI 的 `make check.smoke` 步骤失败，43 个 smoke 测试中只有 1 个失败：

  ```text
  FAIL: test_spawn_points (smoke.test_snapshot.TestSnapshot.test_spawn_points)
  ----------------------------------------------------------------------
  Traceback (most recent call last):
    File ".../PythonAPI/test/smoke/test_snapshot.py", line 35, in test_spawn_points
      self.assertFalse(any(x.error for x in response))
  AssertionError: True is not false
  ```

- 断言只输出 `True is not false`，**看不到是哪条命令、什么错误**；

- 该测试用 `random.choice` 随机选车、随机分配到前 20 个出生点，属于偶发失败：换一组随机结果可能通过；

- 冒烟步骤在第一个 Python 版本（3.14）失败后，由于 shell 的 `-e` 行为，后续版本不再执行；

- 同一次 CI 中 `TestSpawnpoints.test_spawn_points`（对所有出生点、所有车型逐一 spawn）是通过的，说明不是 spawn 功能整体坏了。

---

## 2. 问题日志

### 2.1 客户端侧（CI 日志）

CI 只保留了断言的布尔结果，没有服务端返回的错误文本。要定位必须去看模拟器日志。

### 2.2 模拟器侧

`Check.sh` 会把模拟器的 stdout/stderr 保存到工作区外（`Build/` 会被 CI 清理）：

日志如下：

```text
LogPhysics: Warning: UWorld::FindTeleportSpot called with an actor that is intersecting geometry.
LogSpawn: Warning: SpawnActor failed because of collision at the spawn location
  [X=-7788.717 Y=3320.693 Z=64.888] for [BP_FusoRosa_C]
LogCarla: Warning: Failed to spawn actor 'vehicle.mitsubishi.fusorosa'
LogCarla: Error: Actor not Spawned
LogCarlaServer: Responding error: Spawn failed because of collision at spawn position
```

---

## 3. 根因分析

### 3.1 调用链

完整调用链如下。**行号基于 hdd4 工作区**（submit 仓库可能因未提交改动而偏移，找函数名即可）：

```text
test_snapshot.py:29-35
└─ client.apply_batch_sync(batch, False)                        // Python 绑定
   └─ ApplyBatchCommandsSync                                    // PythonAPI/carla/source/libcarla/Client.cpp:58
      └─ carla::client::Client::ApplyBatchSync                  // LibCarla/source/carla/client/Client.h:171
         └─ detail::Simulator::ApplyBatchSync                   // LibCarla/source/carla/client/detail/Simulator.h:810
            └─ detail::Client::ApplyBatchSync                   // LibCarla/source/carla/client/detail/Client.cpp:780
               └─ RawCall("apply_batch", ...)                   // detail/Client.cpp:61
                  │  msgpack-rpc / TCP（测试端口 3654）
服务端（游戏线程）
BIND_SYNC(apply_batch)                                          // Unreal/.../Server/CarlaServer.cpp:3242
└─ command_visitor 的 SpawnActor 分支                           // CarlaServer.cpp:3188
   └─ spawn_actor(Description, Transform)                       // CarlaServer.cpp:943（同进程直调，不是二次 RPC）
      └─ call_spawn_actor                                       // CarlaServer.cpp:3421
         └─ Episode->SpawnActorWithInfo(Transform, Description) // Game/CarlaEpisode.cpp:464
            └─ ActorDispatcher->SpawnActor(...)                 // Game/CarlaEpisode.cpp:477
               └─ SpawnFunctions[UId-1](Transform, Desc)        // Actor/ActorDispatcher.cpp:69(通过查得到对应的工厂)
                  └─ ActorFactory.SpawnActor(...)               // 工厂对象，如 BP_VehicleFactory
                     └─ ACarlaActorFactoryBlueprint::SpawnActor // Actor/CarlaActorFactoryBlueprint.h:32
                        └─ 蓝图事件 SpawnActor(..., FActorSpawnResult&)
                           └─ SpawnActor from Class → UWorld::SpawnActor
                              └─ 碰撞检测失败，返回 nullptr
错误回程
FActorSpawnResult{Status=Collision, Actor=nullptr}
└─ dispatcher 返回 (Collision, nullptr)                         // ActorDispatcher.cpp:90
   └─ call_spawn_actor: RESPOND_ERROR_FSTRING(StatusToString)    // CarlaServer.cpp:3421
      └─ CommandResponse(error) → apply_batch 结果数组 → msgpack-rpc 响应
         └─ Python Response.error = GetError().What()           // libcarla/Commands.cpp:67
```

### 3.2 直接原因：出生点间距放不下两辆大车

测试给这 20 个出生点各自随机选了一辆车，恰好：

- `sp[11]` 抽到 `vehicle.mitsubishi.fusorosa`（长巴士），spawn 成功；
- `sp[12]` 又抽到同一车型，碰撞体相交；
- UE4 的 `UWorld::SpawnActor` 做碰撞检测，目标位置被占，返回 `nullptr`；
- 蓝图工厂把结果标为 `Collision`，dispatcher 不注册 actor，返回 `(Collision, nullptr)`；
- `call_spawn_actor` 看到状态不是 `Success`，返回 RPC 错误。

测试如下：
两辆车都为fusorosa的情况下：

![1797075973733](../img/test/smoke_test_snapshot_spawn_collision/1797075973733.png)

两辆车都为audi的情况下：

![1797075929064](../img/test/smoke_test_snapshot_spawn_collision/1797075929064.png)

### 3.3 为什么只有 test_snapshot 出问题

测试基类里早就有“老城区不适配车型”的排除列表（`PythonAPI/test/smoke/__init__.py`）：

```python
VEHICLE_VEHICLES_EXCLUDE_FROM_OLD_TOWNS = [
    'vehicle.mitsubishi.fusorosa',
    'vehicle.carlamotors.european_hgv',
    'vehicle.carlamotors.firetruck',
]

def filter_vehicles_for_old_towns(self, blueprint_list):
    ...
```

只应用到了：

- `test_collision_sensor.py`
- `test_spawnpoints.py`
- `test_vehicle_physics.py`

**唯独漏掉了 `test_snapshot.py`**。而 `test_snapshot` 直接用未过滤的 `vehicle.*` 做 `random.choice`，于是可能抽到 fusorosa、HGV、消防车这类放不进老城区出生点间距的大车。同一轮 CI 中 `test_spawnpoints` 通过，正是因为它用了这个过滤器。

### 3.4 定位过程（可复用）

1. **断言无信息时，去服务端找错误文本**：客户端只有 `x.error` 的布尔值，错误字符串由服务端 `call_spawn_actor` 产生；
2. **从源码确定 grep 关键字**：`call_spawn_actor` 在失败分支必定打印 `Actor not Spawned`（`CarlaServer.cpp:3421`），`StatusToString` 给出 `Spawn failed because of collision at spawn position`（`ActorSpawnResult.cpp:22`）；
3. **最小化复现**：固定两辆 fusorosa 到 `sp[11]`/`sp[12]`，第二辆必现失败；同位置换小车成功，排除静态几何阻挡。

---

## 4. 解决方案

修改 `PythonAPI/test/smoke/test_snapshot.py`：随机选车前先过滤老城区不适配车型，同时把断言改成能输出具体错误。

```diff
         spawn_points = self.world.get_map().get_spawn_points()[:20]
         vehicles = self.world.get_blueprint_library().filter('vehicle.*')
-        batch = [(random.choice(vehicles), t) for t in spawn_points]
-        batch = [carla.command.SpawnActor(*args) for args in batch]
+        # 老城区的出生点间距太小，放不下最大的车辆：两辆 fusorosa 放在
+        # 相邻出生点会互相碰撞，导致第二辆出生失败。
+        vehicles = self.filter_vehicles_for_old_towns(vehicles)
+        spawns = [(random.choice(vehicles), t) for t in spawn_points]
+        batch = [carla.command.SpawnActor(bp, t) for bp, t in spawns]
         response = self.client.apply_batch_sync(batch, False)
 
-        self.assertFalse(any(x.error for x in response))
+        errors = [
+            "spawn point {}: {} -> {}".format(i, bp.id, result.error)
+            for i, (result, (bp, _)) in enumerate(zip(response, spawns))
+            if result.error]
+        self.assertFalse(errors, "Spawn errors:\n" + "\n".join(errors))
         ids = [x.actor_id for x in response]
```

两点考虑：

- **过滤而不是改 spawn 逻辑**：`Collision` 是引擎的合法拒绝，不是 bug；测试要验证的是“在合法出生点生成车辆后快照一致”，不是“所有车型都能塞进所有出生点”；
- **断言带上细节**：以后再出现同类失败，CI 日志直接给出「出生点序号 + 车型 + 服务端错误」，不需要再去翻 100 MB 的模拟器日志。

---

## 5.总结

`test_snapshot.test_spawn_points` 用随机车辆填前 20 个出生点，而 `sp[11]`/`sp[12]` 一旦随机抽到两辆 fusorosa，第二辆就会被 UE4 的碰撞检测拒绝，服务端返回 `Spawn failed because of collision at spawn position`。测试基类本来就有老城区车型排除列表，只是这个测试漏用了。补上 `filter_vehicles_for_old_towns()` 并让断言输出具体错误后，测试稳定通过。
