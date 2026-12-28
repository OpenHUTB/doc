# 动作场景批量录制

OpenHUTB 支持通过 Python API 控制场景和相机。本文介绍如何使用动作采集脚本，批量录制预先定义的行人和车辆动作，并检查录制画面是否重复。  
## 适用情景  
或许你会需要大量的视频来进行网络的训练或者是其他的用途，同时这些视频又不能过于重复，这时如果要手动去逐个录制肯定是非常耗费时间和精力的，所以我们提供了下述方法来使用HUTB模拟器进行预定义场景的自动化批量录制。  
我们尽量让录制脚本通过自动调用不同的人物模型以及切换不同的录制角度和背景来不让多段同语义场景的视频重复。                                                                                                                    

## 脚本与运行环境

我们提供一个[简单的批量录制框架](https://github.com/OpenHUTB/doc/tree/master/src/motion)，你可以根据自己的需求来进行调整修改。`hutb_motion_main.py` 是采集入口，`motion_actions.py` 定义可录制的动作，运行时需要将两个文件放在同一目录。

1. 启动 OpenHUTB 并加载地图，确认 Python 客户端可以连接模拟器。采集脚本会控制同步模式，启动前请确认没有其他客户端控制同步模式，场景中也没有其他车辆或行人。
2. 在与模拟器版本匹配的 Python 环境中安装 `carla` 客户端、`numpy` 和 `opencv-python`。客户端安装可参考 [入门文档](introduction.md)。
3. 在 PowerShell 中进入克隆得到的仓库根目录，再进入脚本目录。

```powershell
cd .\src\motion
python .\hutb_motion_main.py --list-actions
python .\hutb_motion_main.py --help
```

第一条 Python 命令列出已注册的动作。默认方案的 `--category all` 采集动作，包含行走、跑步和车辆行驶等。其他动作方案可查看 `--class-set` 参数。无人机动作还需要 `airsim` Python 包和运行着 `airsim.drone` 的空地一体场景。

## 开始录制

以下命令在新目录中进行小规模试采，为每个默认动作录制 3 段视频。脚本将这 3 段分别分配到 `search`、`validation` 和 `test`。

```powershell
python -u .\hutb_motion_main.py `
    --output .\dataset_example `
    --category all --count 3 --regions 3 --keep-going
```

脚本默认连接 `127.0.0.1:2000`，可用 `--host` 和 `--port` 修改。主要参数如下。

| 参数 | 用途 |
| --- | --- |
| `--output` | 输出数据集的目录，新建数据集时使用新目录 |
| `--category` | 选择动作，`all` 表示当前计划中的全部类别 |
| `--count` | 每类录制的片段数，至少为 3 |
| `--regions` | 采集区域数，范围为 3 至每类的片段数 |
| `--keep-going` | 某个样本重试耗尽后继续采集其他样本，失败样本仍需补采 |

也可以指定动作名称，例如只录制行走和跑步。

```powershell
python -u .\hutb_motion_main.py `
    --output .\dataset_selected `
    --category walking running --count 3 --regions 3 --keep-going
```

这个例子会创建默认的 15 类地面动作计划，本次只录制其中两类。之后可在同一目录中沿用相同采集配置，指定其他类别继续录制。中断后使用原命令续采，脚本会读取已有计划并跳过已完成的样本。  
  
### 录制示例  
**车辆掉头**  
![type:video](img/motion_recording/vehicle_u_turn_search_001.mp4)  
![type:video](img/motion_recording/vehicle_u_turn_search_002.mp4)  

可以看到即使对同一个预定义的场景，我们的录制逻辑可以让同一种语义尽量的在不重复的背景以及录制角度下实现。  
**高抬腿**
![type:video](img/motion_recording/kicking_search_001.mp4)  
![type:video](img/motion_recording/kicking_search_004.mp4)

## 检查重复画面

采集时，每个新片段都会与当前数据集中已保存的片段比较。

1. 脚本计算完整原始 RGB 帧序列的 SHA-256。若与已保存片段的哈希一致，则拒绝该样本并重新尝试。
2. 脚本抽取片段中的 5 帧，分别比较整幅画面和主体区域的感知哈希。符合近似条件时，会将对应样本编号记录在逐样本元数据的 `quality.near_duplicate_samples` 中，供人工查看。

疑似近重复片段会被记录并保存。感知哈希用于筛查，无法保证发现所有相似画面，建议结合 `preview` 中的视频人工检查主体、动作和背景。

整个采集计划完成后，可以离线检查数据集。

```powershell
python .\hutb_motion_main.py --validate-only --output .\dataset_example
```

检查会读取 NPZ 原始帧并核对签名、完全重复内容、清单和各类别数量，无需连接模拟器。如果只录制了计划中的部分动作，需要先完成整个计划再运行该命令。
### 检查示例  
这里我们录制2种语义场景，10段视频，然后运行检验命令  
![数据集完整性检查结果](img/motion_recording/data_process.png)  
可以看到采集的数据在完整性上是否满足你的要求。

## 输出文件

```text
dataset_example/
├── collection_plan.json    采集计划
├── manifest.csv            已完成的样本清单
├── metadata/               采集信息和重复检查结果
├── npz/                    原始 RGB 帧
└── preview/                MP4 预览视频
```

默认每段视频为 40 帧、20 FPS、640 × 480 像素。NPZ 保存原始 RGB 帧，MP4 供预览使用。关于模拟时间和客户端同步的原理，可参考 [同步和时间步长](adv_synchrony_timestep.md)。
