# 打包版 Town10HD 的 UnderwaterROV 模型编译失败：AddDefault 的 TCHAR_TO_UTF8 悬垂指针导致 default 继承丢失（UE4.26 + hutb）

本文记录打包版 Town10HD 中 `BP_UnderwaterROV` 的 MuJoCo 模型编译失败的问题：日志先出现 `[AddDefault] Could not find Parent Class 'ur5e'`，随后 MuJoCo 报 `size 0 must be positive in geom`（`UnderwaterROV_gripper_left_pad1`），导致 `AMjManager` 模型初始化失败。

需要先说明证据边界：Town10HD 只有 `BP_UnderwaterROV`，**日志中没有任何 G1**；这份日志直接证明的是 **ROV 自身在旧打包版就会编译失败并使得整个 `AMjManager`无法使用**。之后按测试要求把 G1 放进默认 Town10HD 时，G1 与 ROV 共用同一个 `AMjManager` 模型，因此必须先修好 ROV 编译，否则同图中的 G1 也会被阻塞。修复后Town10HD 中 ROV 和 G1 都已同时编译成功。

> 环境：Ubuntu20.04 + UE4.26 + hutb，打包产物 `Build/UE4Carla/c5f1f4884-dirty/LinuxNoEditor`
> 相关文件：`Unreal/CarlaUE4/Plugins/UnrealRoboticsLab/Source/URLab/Private/MuJoCo/Core/Spec/MjSpecWrapper.cpp`、`Unreal/CarlaUE4/Plugins/UnrealRoboticsLab/Source/URLab/Private/MuJoCo/Core/MjArticulation.cpp`、`Unreal/CarlaUE4/Config/DefaultGame.ini`、Town10HD 地图（Content 仓库）。

---

## 1. 现象

- 旧打包版 Town10HD（当时地图中只有 `BP_UnderwaterROV`，没有 G1）启动时，首先出现一批 `AddDefault` 找不到父类的警告：

  ```text
  LogURLabWrapper: Warning: [AddDefault] Could not find Parent Class 'ur5e' for 'size3'
  LogURLabWrapper: Warning: [AddDefault] Could not find Parent Class 'ur5e' for 'collision'
  LogURLabWrapper: Warning: [AddDefault] Could not find Parent Class 'gripper_2f85' for 'gripper_collision'
  ...
  ```
- 接着 `AMjManager` 编译 MuJoCo 模型失败，报错元素是 `UnderwaterROV_gripper_left_pad1`：

  ```text
  LogURLab: Error: Model compilation failed: Error: size 0 must be positive in geom
  Element name 'UnderwaterROV_gripper_left_pad1', id 71
  LogURLab: Error: Skipping RunMuJoCoAsync: m_model or m_data is invalid.
  ```
- 所有 articulation 共用 `AMjManager` 的同一个 MuJoCo 模型；ROV 的模型编译失败会使整个 `Manager` 无效。因此后来把 G1 放入默认 Town10HD 时，G1 也会因为同一个 `Manager` 无法初始化而不能步进、无法创建自动 PD。
- 注意：UE 的 **cook / 打包阶段本身不会因此报错**，失败发生在打包产物启动后 `AMjManager` 编译 MuJoCo 模型的阶段。

---

## 2. 问题日志

### 2.1 旧打包日志：default 继承链断裂

打包版 Town10HD 启动时，日志先出现 `AddDefault` 警告：

```text
LogURLabWrapper: [AddDefault] Using root default for class 'main'
LogURLabWrapper: [AddDefault] Linked Class 'ur5e' to Parent 'main'
LogURLabWrapper: Warning: [AddDefault] Could not find Parent Class 'ur5e' for 'size3'
LogURLabWrapper: Warning: [AddDefault] Could not find Parent Class 'size3' for 'size3_limited'
LogURLabWrapper: Warning: [AddDefault] Could not find Parent Class 'ur5e' for 'size1'
LogURLabWrapper: Warning: [AddDefault] Could not find Parent Class 'ur5e' for 'collision'
LogURLabWrapper: Warning: [AddDefault] Could not find Parent Class 'collision' for 'eef_collision'
LogURLabWrapper: Warning: [AddDefault] Could not find Parent Class 'ur5e' for 'visual'
LogURLabWrapper: [AddDefault] Linked Class 'gripper_2f85' to Parent 'main'
LogURLabWrapper: Warning: [AddDefault] Could not find Parent Class 'gripper_2f85' for 'gripper_collision'
LogURLabWrapper: Warning: [AddDefault] Could not find Parent Class 'gripper_collision' for 'gripper_pad_box1'
LogURLabWrapper: Warning: [AddDefault] Could not find Parent Class 'gripper_collision' for 'gripper_pad_box2'
LogURLabWrapper: Warning: [AddDefault] Could not find Parent Class 'gripper_2f85' for 'gripper_coupler'
LogURLabWrapper: Warning: [AddDefault] Could not find Parent Class 'gripper_2f85' for 'gripper_driver'
LogURLabWrapper: Warning: [AddDefault] Could not find Parent Class 'gripper_2f85' for 'gripper_follower'
LogURLabWrapper: Warning: [AddDefault] Could not find Parent Class 'gripper_2f85' for 'gripper_spring_link'
LogURLabWrapper: Warning: [AddDefault] Could not find Parent Class 'gripper_2f85' for 'gripper_visual'
```

随后 `UnderwaterROV` 的 MuJoCo 模型在编译阶段失败：

```text
LogURLab: [Setup] 'UnderwaterROV' actuators: total=11, defaults=4, registered=7
LogURLab: [mjs_attach] 'UnderwaterROV' — Attaching child spec (element=0x173fb4f0) to world frame with prefix='UnderwaterROV_'
LogURLab: [mjs_attach] 'UnderwaterROV' — SUCCESS (returned 0x174757e8). Prefix='UnderwaterROV_'
LogURLab: Compiling MuJoCo model
LogURLab: Error: Model compilation failed: Error: size 0 must be positive in geom
Element name 'UnderwaterROV_gripper_left_pad1', id 71
LogURLab: [AAMjManager] Registering 2 ZMQ callbacks on PhysicsEngine
LogURLab: Error: Skipping RunMuJoCoAsync: m_model or m_data is invalid.
```

> 说明：日志中没有任何 G1 记录，Town10HD 当时只有 `BP_MjManager` 和 `BP_UnderwaterROV`。日志后半段加载 `/Game/URLabG1PDTest` 才是单独测试 G1 的地图，且 ROV 的失败发生在 Town10HD，不是 G1 与 ROV 同图失败的记录。它直接证明的是 **ROV 自身模型编译失败**；G1 受影响是因为两者共用同一个 `AMjManager` 模型，属于调用链上的必然结果，而不是另一条独立的 G1/ROV 冲突。

---

## 3. 根因分析

### 3.1 调用链

完整调用链如下。**行号基于 hdd4 工作区**（submit 仓库可能因未提交改动而偏移，找函数名即可）：

```text
AAMjManager::BeginPlay()                                  // AMjManager.cpp:87
└─ Compile()                                              // AMjManager.cpp:137 → :70
   └─ UMjPhysicsEngine::Compile()                         // MjPhysicsEngine.cpp:216
      ├─ PreCompile()                                     // MjPhysicsEngine.cpp:146
      │  ├─ m_spec = mj_makeSpec(); mj_defaultVFS(&m_vfs) // 整个关卡唯一的根 spec
      │  └─ GetAllActorsOfClass(...) -> 遍历关卡 Actor    // :155-158
      │     └─ AMjArticulation::Setup(m_spec, &m_vfs)     // :168-171
      │        ├─ m_ChildSpec = mj_makeSpec()             // MjArticulation.cpp:247
      │        ├─ m_wrapper = FMujocoSpecWrapper(m_ChildSpec, m_vfs)
      │        ├─ 1b. 标记全部 UMjDefault 的 bIsDefault
      │        │      并从附加关系同步 ParentClassName    // :259-299
      │        ├─ 2. 深度优先处理 default 树（父类先于子类）// :303-334
      │        │  └─ ProcessDefaultTree(Def)
      │        │     └─ FMujocoSpecWrapper::AddDefault(Def)// MjSpecWrapper.cpp:158
      │        │        ├─ 旧代码：const char* ClassName =
      │        │        │       TCHAR_TO_UTF8(*DefaultComp->ClassName)
      │        │        │       // 临时 FTCHARToUTF8 在本行分号结束析构
      │        │        ├─ parentDef = mjs_findDefault(Spec, ParentName)
      │        │        ├─ def = mjs_addDefault(Spec, ClassName, parentDef)
      │        │        │     └─ 读取已经悬垂的 ClassName → 注册名损坏
      │        │        └─ DefaultComp->ExportTo(def)    // 写入 geom/joint 默认值
      │        │
      │        ├─ 3. 构建 body / geom / joint 层次       // MjArticulation.cpp:338-487
      │        │  ├─ WorldBody->GetAttachChildren()      // :354
      │        │  │  └─ 对每个根 UMjBody:
      │        │  │     └─ UMjBody::Setup(nullptr, nullptr, m_wrapper) // :362
      │        │  │        │                           // MjBody.cpp:95
      │        │  │        ├─ Wrapper->CreateBody(...)   // :111 → mjs_addBody(...)
      │        │  │        │                           // MjSpecWrapper.cpp:60-77
      │        │  │        └─ 遍历 DirectChildren       // MjBody.cpp:146-225
      │        │  │           ├─ UMjBody / UMjFrame -> 递归 Setup   // :150-165
      │        │  │           └─ IMjSpecElement::RegisterToSpec(...) // :192-203
      │        │  │              ├─ UMjGeom::RegisterToSpec(...)      // MjGeom.cpp:556
      │        │  │              │  ├─ SpecDef = mjs_findDefault(Spec, MjClassName) // :569
      │        │  │              │  │     // 例：gripper_pad_box1 已被注册成损坏名
      │        │  │              │  │     //     返回 nullptr
      │        │  │              │  ├─ if (!SpecDef) SpecDef = mjs_getSpecDefault(Spec) // :570
      │        │  │              │  ├─ mjs_addGeom(ParentBody, SpecDef) // :573
      │        │  │              │  └─ ExportTo(geom, SpecDef)         // :746
      │        │  │              │        // gripper_left_pad1 没有显式 size，
      │        │  │              │        // 又没继承到 gripper_pad_box1 的 size
      │        │  │              │        // → geom->size 保持 0
      │        │  │              ├─ UMjJoint::RegisterToSpec(...)      // MjJoint.cpp
      │        │  │              ├─ UMjActuator::RegisterToSpec(...)   // MjActuator.cpp
      │        │  │              └─ 其他 IMjSpecElement（site/inertial 等）同理
      │        │  │
      │        │  ├─ 注册 worldbody 直接子组件              // MjArticulation.cpp:374-391
      │        │  ├─ 注册 flexcomp                          // :393-421
      │        │  └─ 注册 tendon / sensor / actuator / contact / equality / keyframe
      │        │                                             // :423-487
      │        │
      │        └─ 4. mjs_attach：把 child spec 合并进根 spec // MjArticulation.cpp:489-533
      │           ├─ parentWorld = mjs_findBody(Spec, "world")        // :489
      │           ├─ attachmentFrame = mjs_addFrame(parentWorld, 0)   // :490
      │           ├─ mjs_attach(attachmentFrame->element,             // :495
      │           │             m_ChildSpec->element, *m_prefix, "")
      │           │     └─ 成功：日志 [mjs_attach] ... SUCCESS
      │           │        child spec 元素并入根 spec
      │           └─ 用 ActorTransform 设置 attachmentFrame 位姿     // :519-531
      │
      ├─ UE_LOG(Log, "Compiling MuJoCo model")           // MjPhysicsEngine.cpp:220
      ├─ m_model = mj_compile(m_spec, &m_vfs)            // :226
      │  └─ MuJoCo 编译根 spec 内所有已 attach 的模型
      │     └─ 校验到 UnderwaterROV_gripper_left_pad1 -> size=0
      │        └─ 失败，返回 nullptr
      ├─ if (!m_model)                                   // :228
      │  ├─ spec_error = mjs_getError(m_spec)            // :230
      │  │     = "Error: size 0 must be positive in geom\nElement name 'UnderwaterROV_gripper_left_pad1', id 71"
      │  ├─ UE_LOG(Error, "Model compilation failed: %s")// :232
      │  └─ return;                                      // :237
      │        // m_data = mj_makeData(m_model) 不会执行（:308）
      │        // ApplyOptions()/PostCompile() 也不会执行（:318-319）
      │        // 因此各 articulation 的 PostSetup/自动 PD 也不会执行
      │
      └─ (返回 AAMjManager::BeginPlay)
         └─ PhysicsEngine->RunMujocoAsync()               // AMjManager.cpp:174
            └─ if (!m_model || !m_data)                   // MjPhysicsEngine.cpp:339
               └─ UE_LOG(Error, "Skipping RunMuJoCoAsync: m_model or m_data is invalid.")
                  return;                                 // :341-342
                  // 物理异步循环没有启动，所有 articulation 都不会步进
```

关键顺序是：`AddDefault` 在步骤 2 已经因为悬垂 `ClassName` 把 default 名注册坏了；步骤 3 的 `UMjGeom::RegisterToSpec` 只是发现 `mjs_findDefault` 找不到 `gripper_pad_box1`，退回 spec 默认值，因此 `gripper_left_pad1` 的 `size` 留在 0；步骤 4 `mjs_attach` 把子 spec 合进根 spec 后，`mj_compile` 才统一校验并抛出 `size 0 must be positive in geom`，然后整个 `AMjManager` 的模型失效。

### 3.2 直接原因：`TCHAR_TO_UTF8` 返回临时对象缓冲区指针

`MjSpecWrapper.cpp` 的旧写法：

```cpp
void FMujocoSpecWrapper::AddDefault(UMjDefault* DefaultComp)
{
    if (!DefaultComp) return;

    const char* ClassName =
        DefaultComp->ClassName.IsEmpty() ? nullptr : TCHAR_TO_UTF8(*DefaultComp->ClassName);

    // ... 中间还有 mjs_findDefault / UE_LOG 等语句 ...


    def = mjs_addDefault(Spec, ClassName, parentDef);   // ClassName 已经悬垂
}
```

`TCHAR_TO_UTF8` 在 UE4.26 中的定义（`Engine/Source/Runtime/Core/Public/Containers/StringConv.h:1189`）：

```cpp
#define TCHAR_TO_UTF8(str) (ANSICHAR*)FTCHARToUTF8((const TCHAR*)str).Get()
```

它构造一个临时的 `FTCHARToUTF8` 对象并返回其内部缓冲区指针。临时对象只存活到**当前完整表达式（分号）结束**：

1. 声明 `ClassName` 的那一行执行完，临时 `FTCHARToUTF8` 析构，其缓冲区生命周期结束；
2. 后面 `mjs_findDefault`、`UE_LOG` 等调用继续使用栈，原缓冲区内容被覆盖；
3. 到 `mjs_addDefault(Spec, ClassName, parentDef)` 时，`ClassName` 已经是悬垂指针，读取属于未定义行为（use-after-free）；
4. MuJoCo 因此把 default class 注册成了错误/空名称，后续 `mjs_findDefault("ur5e")` / `mjs_findDefault("gripper_2f85")` 找不到父类，`size3 -> ur5e`、`gripper_* -> gripper_2f85` 等继承链全部断开；
5. 依赖 default 继承的 geom 参数缺失，最终 `size=0` 导致整个 `AMjManager` 编译失败。

UE 的头文件注释也明确警告过这种用法（`StringConv.h`）：

```cpp
// const char* SomePointer = TCHAR_TO_ANSI(SomeUnicodeString); <--- Bad!!!
```

### 3.3 为什么其他 `TCHAR_TO_UTF8` 调用不用改

`MjSpecWrapper.cpp` 里还有多处 `TCHAR_TO_UTF8`，例如：

```cpp
mjs_setName(NewBody->element, TCHAR_TO_UTF8(*Name));
mjs_findBody(Spec, TCHAR_TO_UTF8(*ParentName));
```

它们都是把转换结果**直接作为函数实参**传入：临时 `FTCHARToUTF8` 的生命周期覆盖整个函数调用，调用返回后才析构，因此是安全的。风险只出现在把 `TCHAR_TO_UTF8(...)` 的返回值保存到 `const char*` 变量、并在**后续语句**中继续使用的情况。

### 3.4 定位过程（可复用）

1. 先看到 `size 0 must be positive in geom`，向前查同一时间段的 `LogURLabWrapper`，找到更早的根因日志 `[AddDefault] Could not find Parent Class 'ur5e' / 'gripper_2f85'`；
2. 在源码中搜索日志文本，定位到 `FMujocoSpecWrapper::AddDefault()`；
3. 检查 `Default` 处理顺序：`MjArticulation::Setup` 已经按父类先于子类处理，排除“注册顺序”问题；
4. 检查 UE 的 `TCHAR_TO_UTF8` 宏定义，确认它返回临时 `FTCHARToUTF8` 对象的缓冲区指针，而 `ClassName` 被保存到后续语句中使用；
5. 改为局部 `FTCHARToUTF8` 保活后重新打包，日志中 `ur5e` / `gripper_2f85` 全部出现 `Linked Class ... to Parent ...`，ROV 和 G1 同时编译通过。

---

## 4. 解决方案

修改 `Unreal/CarlaUE4/Plugins/UnrealRoboticsLab/Source/URLab/Private/MuJoCo/Core/Spec/MjSpecWrapper.cpp` 的 `FMujocoSpecWrapper::AddDefault()`：用局部 `FTCHARToUTF8` 对象保活转换缓冲区，再把 `.Get()` 传给 MuJoCo C API。

```diff
 void FMujocoSpecWrapper::AddDefault(UMjDefault* DefaultComp)
 {
     if (!DefaultComp) return;
 
-    const char* ClassName = DefaultComp->ClassName.IsEmpty() ? nullptr : TCHAR_TO_UTF8(*DefaultComp->ClassName);
-  
+    FTCHARToUTF8 ClassNameConv(*DefaultComp->ClassName);
+    const char* ClassName = DefaultComp->ClassName.IsEmpty() ? nullptr : ClassNameConv.Get();
+
     mjsDefault* parentDef = nullptr;
     if (!DefaultComp->ParentClassName.IsEmpty())
     {
-        parentDef = mjs_findDefault(Spec, TCHAR_TO_UTF8(*DefaultComp->ParentClassName));
+        FTCHARToUTF8 ParentNameConv(*DefaultComp->ParentClassName);
+        parentDef = mjs_findDefault(Spec, ParentNameConv.Get());
         if (parentDef)
         {
              UE_LOG(LogURLabWrapper, Log, TEXT("[AddDefault] Linked Class '%s' to Parent '%s'"), *DefaultComp->ClassName, *DefaultComp->ParentClassName);
```

修改要点：

- `ClassNameConv` 在函数作用域内保持存活，直到 `mjs_addDefault(Spec, ClassName, parentDef)` 及整个函数返回后才析构，`ClassName` 始终有效；
- `ParentNameConv` 在 `if` 作用域内保活，覆盖 `mjs_findDefault` 调用；虽然直接把 `TCHAR_TO_UTF8(...)` 放进实参本身是安全的，改成显式局部对象后语义更清晰，也避免后续有人在两条语句之间复用该指针；
- 空字符串和 `main` 分支的判断逻辑保持不变，只改变转换缓冲区的生命周期，不改变 default 的层次结构或导出顺序。

考虑点：
- **排查范围**：只改跨语句保存 `TCHAR_TO_UTF8` 结果的写法；直接作为函数实参的调用无需改动。仓库中其他同类模式（例如 `MjTendon.cpp` 中把 `TCHAR_TO_UTF8(*Wrap.SideSite)` 存入 `SideSiteStr` 后再调用 `mjs_wrapGeom`）也应按同样原则检查。

---

## 5. 总结

打包版 Town10HD 中的 `BP_UnderwaterROV` 因 `FMujocoSpecWrapper::AddDefault()` 中 `TCHAR_TO_UTF8` 临时对象悬垂而丢失 default 继承，`UnderwaterROV_gripper_left_pad1` 的 `size` 变为 0，导致 `AMjManager` 编译失败、`RunMuJoCoAsync` 被跳过。日志直接记录的是 Town10HD 中 ROV 单独的编译失败（当时地图还没有 G1）；由于 G1 测试要求放在默认 Town10HD。

修复方式是在 `AddDefault` 中使用局部 `FTCHARToUTF8` 对象（`ClassNameConv` / `ParentNameConv`）让 UTF-8 缓冲区活到调用结束，再通过 `.Get()` 传给 `mjs_findDefault` / `mjs_addDefault`。重新编译打包后，Town10HD 中的 `UnderwaterROV` 和 G1 可以同时完成 MuJoCo 编译和运行，G1 自动 PD 正常创建并稳定站立（`base_z=0.811`），不再需要删除 `BP_UnderwaterROV`。
