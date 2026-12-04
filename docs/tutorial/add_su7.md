# 添加小米 SU7

为了应对国内**自动驾驶**、**空地一体**等场景在的高保真仿真需求，我们 OpenHUTB 社区创建了大量**国产车辆和地图**，以加速人工智能算法的研发和验证工作。已有的国产资产请见文末的[所有车辆目录](https://OpenHUTB.github.io/doc/catalogue_vehicles/)和[地图目录](https://OpenHUTB.github.io/doc/core_map/#non-layered-maps)。

![OpenHUTB 社区提供的部分国产车](../img/su7/gallery.png)

通过从源码构建 OpenHUTB，可以通过虚幻编辑器快速便捷地为它添加一款载具。

![小米 SU7](../img/su7/xiaomi_su7.png)

## 准备工作

为了将自定义的一款载具添加到 OpenHUTB 中，需要做好如下准备工作：

* 已经准备好的载具模型
* 一份从源码构建的 OpenHUTB 和虚幻编辑器（详见 https://OpenHUTB.github.io/doc/build_windows/ ）
* 安装好 OpenHUTB API 的 Python 环境
* 最新版本的 Blender

在本文中，将以小米 SU7 为例，将这款载具添加到 OpenHUTB 模拟器（兼容 Carla） 中，可以在 Sketchfab 中下载到所需要的资源：https://sketchfab.com/3d-models/xiaomi-su7-ca2cda599f5341068c992c9f44551bf9

![Sketchfab 的小米 SU7 资源](../img/su7/sketchfab.png)


## 准备要导入的载具

### 模型准备

首先将所需要的模型下载到本地并解压，在这里选择了 gltf 格式

![选择的模型格式](../img/su7/scene_gltf.png)


打开 Blender，选择file -> import -> gltf即可导入：

![Blender 导入 gltf 格式](../img/su7/import_gltf.png)


接下来开始检查并整理模型，打开 face orientation，检查所有面的内外朝向都没问题（确保没有面的外侧是红色的）

![](../img/su7/chek_face_orientation.png)


为了方便后续的骨骼绑定，强烈建议将模型划分为 4 个轮子和车身两个部分：

![模型划分](../img/su7/two_part.png)


接下来，将模型缩放到以米为单位，并且以 x 轴为正前方，z 轴朝上，并且车轮刚好接触地面：

![缩放模型](../img/su7/scale.png)




（可选）如果希望给载具更多细节，可以从官方下载车牌并置于车头和车尾（ https://carla-assets.s3.us-east-005.backblazeb2.com/fbx/LicensePlate.rar ）

![为载具添加车牌](../img/su7/license_plate.png)


### 骨架对齐

接下来，下载所需要的载具骨架（ https://carla-assets.s3.us-east-005.backblazeb2.com/fbx/VehicleSkeleton.rar ），选择 file -> import -> fbx 导入到 Blender 中


![Blender 导入 fbx](../img/su7/import_fbx.png)



5 个骨骼为：Vehicle_Base（车身），Wheel_Front_Left（左前轮），Wheel_Front_Right（右前轮），Wheel_Rear_Left（左后轮）以及 Wheel_Rear_Right（右后轮）

小心地将 4 个轮子的骨骼尾部对齐到车轮的中心

![轮子的骨骼尾部对齐到车轮中心的细节图](../img/su7/align.png)

![轮子的骨骼尾部对齐到车轮中心的宏观图 2](../img/su7/align_2.png)



接下来为 Base 和 Wheels 各添加一个 Modifier -> Deform -> Armature，object选择我们的骨架

![为车身添加 Armature](../img/su7/add_modifier.png)


### 顶点组绑定

接下来为每个轮子绑定到和 4 个骨骼同名的顶点组上：

![轮子绑定到和骨骼同名的顶点组](../img/su7/binding.png)


车身绑定为 Vehicle_Base:

![车身绑定](../img/su7/binding_vehicle_base.png)



做完这些工作之后，理论上就已经完成了骨骼绑定，可以通过在 Pose Mode 下进行摆布验证骨骼是否都被正确绑定了

![验证骨骼绑定](../img/su7/check_bone.gif)



### 材质命名

在导出之前，强烈建议按照 Carla 的材质命名标准（M_CarPart_CarName）进行重新命名：

![按照 Carla 标准重命名](../img/su7/rename.png)


### 导出模型

上述工作都就绪之后，可以导出模型，选择 file -> export -> fbx，按照图中的设置导出模型

![导入 fbx 模型](../img/su7/export_fbx.png)


# 导入虚幻编辑器
首先打开虚幻编辑器，进入 Content->Carla->Static->Car->4Wheeled 下新建一个文件夹命名为导入的载具，并将导出的 fbx 进行导入，在导入的时候选择材质继承 M_CarPaint_Master，并重载 Base Color。

![导入到虚幻编辑器](../img/su7/import_unreal.png)


导入完成之后，打开骨骼模型

![](../img/su7/open_bone.png)


但是看着好像和在 Blender 看到的模型不太一样

![查看模型](../img/su7/view_blender_model.png)


不用担心，接下来把车灯和车窗换成已经有的透明材质（这里为了直接使用了特斯拉现成的车灯材质，为了美观把车漆调成了小米 SU7 的经典配色）。

![调色](../img/su7/adjust_color.png)



### 创建物理资产

打开物理资产

![物理资产](../img/su7/open_physical_assert.png)



选择 4 个轮子，选择 sphere 后重新生成碰撞体

![重新生成碰撞体](../img/su7/re_generate_bodies.png)



再把物理类型调成 Kinematic

![调整物理类型](../img/su7/adjust_physical.png)


同理，vehicle_base 选择为 Single Convex Hull 之后再重新生成（这样的碰撞基本够用，如果还需要更精细的类型就需要自行创建模型），物理类型是 Default

![](../img/su7/single_convex_hull.png)



### 创建动画

首先右键新建一个动画蓝图

![新建动画蓝图](../img/su7/new_bp.png)


父类选择 VehicleAnimInstance，骨骼选择已经有的骨骼

![选择父类](../img/su7/vehile_anim_instance.png)



接下来，找到 Content->Carla->Static->Car->4Wheeled->Tesla->Tesla_Animation 并打开，复制蓝图中的所有节点

![复制已有特斯拉蓝图](../img/su7/copy_bp.png)


再见这些节点粘贴到刚才新建的动画蓝图中，完成连线并点击左上角的编译，保存并退出

![连线并编译](../img/su7/link_compile.png)


### 配置载具蓝图

打开 Content->Carla-Blueprints->Vehicles，创建一个新的文件夹并命名为导入的载具

右键选择新建蓝图，选择 VehicleWheel，分别为 BP_SU7_FrontWheel 和 BP_SU7_RearWheel

![新建小米 SU7 车轮蓝图](../img/su7/config_bp.png)



其中前轮（FrontWheel）如下配置：Collision Mesh 选择为 Wheel_Shape，Radius 和 Width 按照实际模型填写（这里因为和特斯拉的车辆尺寸差不多，这里直接使用特斯拉的尺寸），选择不被手刹影响，并且舵角为 70

![配置前轮](../img/su7/config_front_wheel.png)




后轮（RearWheel）也同理，只是勾选可以被手刹影响，并且舵角为 0

![配置后轮](../img/su7/config_rear_wheel.png)


保存并点击左上角编译之后，在原地右键新建一个蓝图，选择 BaseVehiclePawn

![新建生成蓝图](../img/su7/new_base_vehicle_pawn.png)


点击打开，分别在 Mesh 配置刚才准备好的动画、骨骼模型以及 VehicleMovement 中配置 4 个轮子的蓝图

![配置网格](../img/su7/config_mesh.png)

![配置 4 个轮子](../img/su7/config_mesh_2.png)

点击左上角编译并保存退出

### 注册载具

打开 Content->Carla-Blueprints->Vehicles->VehicleFactory，点开 Vehicles

![在载具工厂中注册](../img/su7/regist_vehicle.png)


新建一个元素，填入汽车厂商以及型号，并指定为我们刚才创建的载具蓝图，完成之后保存编译退出

![填入产商和型号](../img/su7/fill_in_factory.png)


## 测试载具

完成上述所有工作之后，点击右上角的 Launch，启动 OpenHUTB 模拟器

待 OpenHUTB 启动之后，打开控制台进入安装有 OpenHUTB API 的环境，找到 manual_control.py 脚本，增加参数 `--filter su7` 并启动

![命令行启动](../img/su7/launch.png)


接下来请通过轻推 `w` 键以享受驾驶之旅！

![手动驾驶](../img/su7/manual_control.png)

如果还想体验其他国产车的驾驶，请参考国产车目录：https://OpenHUTB.github.io/doc/catalogue_vehicles/

## 结语

本文讲述如何将一个三维模型作为载具添加到 OpenHUTB 模拟器中。如果不想操作这么麻烦，可以直接跳转之前的步骤，直接下载已经打包好的场景，按照上一步中的`测试载具`进行连接驾驶。
```shell
# Windows 系统的下载命令，运行 CarlaUE4.exe 启动模拟器
curl -fsSL -o dl.bat https://OpenHUTB.github.io/dl.bat && dl.bat

# Ubuntu 系统的下载命令，运行 CarlaUE4.sh 启动模拟器
curl -fsSL -o dl.sh https://OpenHUTB.github.io/dl.sh && chmod +x dl.sh && ./dl.sh
```


## 参考

* 所有车辆目录：https://OpenHUTB.github.io/doc/catalogue_vehicles/

* 所有地图目录： https://OpenHUTB.github.io/doc/core_map/#non-layered-maps

* 添加新车：https://OpenHUTB.github.io/doc/tuto_A_add_vehicle/

* 为 CarLA 添加一辆小米 SU7 Part I： https://www.cnblogs.com/uzuki/p/18810607

* 添加自定义车辆： https://github.com/carla-simulator/carla/issues/1779

* 小米 SU7 模型： https://sketchfab.com/3d-models/xiaomi-su7-ca2cda599f5341068c992c9f44551bf9


