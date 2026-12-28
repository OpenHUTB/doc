# OpenHUTB 动作场景批量录制

这套脚本可以在 OpenHUTB 中批量录制预先定义的动作场景，例如行人行走、跑步和车辆行驶，并保存视频、原始 RGB 帧和采集信息。采集过程中会检查完全重复的画面，标记疑似近重复的片段，方便后续人工查看。

## 脚本组成

- [hutb_motion_main.py](hutb_motion_main.py) 是录制入口，负责生成采集计划、控制相机、检查并保存数据。
- [motion_actions.py](motion_actions.py) 定义动作类别及其在模拟器中的执行方式。

使用时请将两个文件放在同一目录。它们是从项目现有采集代码复制的独立副本。

## 运行准备

1. 启动 OpenHUTB 并加载地图，确保模拟器可通过客户端连接。采集器会自行控制同步模式，启动时场景中不能已有车辆或行人，也不能已有其他客户端控制同步模式。
2. 准备与模拟器版本匹配的 Python `carla` 客户端，并安装 `numpy` 和 `opencv-python`。OpenHUTB 客户端的安装方式请参照所用模拟器版本的说明。
3. 在 PowerShell 中进入本目录，再查看已定义的动作和脚本参数。

```powershell
cd D:\mujoco_structure_bias\docs
python .\hutb_motion_main.py --list-actions
python .\hutb_motion_main.py --help
```

`--list-actions` 显示已注册的动作。普通 `--category all` 默认录制原有的 15 类地面动作。其他动作方案可以通过 `--class-set` 选择。无人机动作还需要 `airsim` Python 包，以及运行了 `airsim.drone` 的空地一体场景。

## 批量录制

下面的示例使用新目录，每类录制 3 段，分别进入 `search`、`validation` 和 `test`。这是用于检查运行流程的小规模试采。

```powershell
python -u .\hutb_motion_main.py `
    --output .\dataset_example `
    --category all --count 3 --regions 3 --keep-going
```

脚本默认连接 `127.0.0.1:2000`，可以用 `--host` 和 `--port` 修改。`--count` 是每类的片段数量，至少为 3。`--regions` 是采集区域数量，须在 3 和每类片段数之间。`--keep-going` 让脚本在某个样本重试次数耗尽后继续采集其他样本，失败样本仍需补采。

也可以只录制指定动作，例如：

```powershell
python -u .\hutb_motion_main.py `
    --output .\dataset_selected `
    --category walking running --count 3 --regions 3 --keep-going
```

这个命令在默认的 15 类地面动作计划中只采集 `walking` 和 `running`。之后可以在相同目录、相同采集配置下指定其他类别继续采集。录制中断后也可以使用原命令继续，脚本会读取计划并跳过已完成的样本。

## 如何检查重复画面

每个新片段都会与当前数据集中已经保存的片段比较。

1. 脚本对完整的原始 RGB 帧序列计算 SHA-256。如果与已保存片段的哈希一致，该样本会被拒绝并重新尝试。
2. 脚本从片段中抽取 5 帧，分别计算整幅画面和主体区域的感知哈希。当两项差异均达到脚本设定的近似条件时，将对应的已有样本编号写入该片段元数据的 `quality.near_duplicate_samples` 字段，供人工复核。疑似近重复不会自动拒绝。
3. 完整数据集录制完成后，执行下面的离线检查。脚本会重新读取 NPZ 原始帧，检查签名和完全重复内容，并核对清单及各类别数量。

```powershell
python .\hutb_motion_main.py --validate-only --output .\dataset_example
```

离线检查不需要连接模拟器。`--validate-only` 要求整个采集计划的所有类别均已完成，因此只录了部分指定类别时，先继续采完计划，再运行该命令。

哈希一致用于识别完全相同的帧序列。感知哈希只是筛查可能相似的画面，不能保证发现所有近重复。建议打开 `preview` 中的视频，结合元数据检查主体、动作和背景是否符合需要。

## 输出内容

```text
dataset_example/
├── collection_plan.json    采集计划
├── manifest.csv            已完成样本清单
├── metadata/               每段视频的采集信息和重复检查结果
├── npz/                    原始 RGB 帧，按划分和类别存放
└── preview/                MP4 预览视频，按划分和类别存放
```

默认每段视频为 40 帧、20 FPS、640 × 480 像素。NPZ 保存原始 RGB 帧，MP4 用于快速预览。
