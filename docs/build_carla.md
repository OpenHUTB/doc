# 从源代码构建 Carla

用户可以从源代码构建 Carla 以用于开发目的。如果您想要向 Carla 添加额外的特性或功能，或者想要使用虚幻编辑器创建资源或操作地图，则建议您这样做。

构建说明适用于 Linux 和 Windows。您还可以在 Docker 容器中构建 Carla，以便部署在 AWS、Azure 或 Google 云服务中。访问 [__Carla GitHub__](https://github.com/OpenHUTB/carla) 并克隆存储库。

* [__Linux 构建__](build_linux.md)  
* [__Windows 构建__](build_windows.md)
* [__Docker__](build_docker.md)
* [__带虚幻引擎的 Docker__](build_docker_unreal.md)  
* [__更新 Carla__](build_update.md)  
* [__构建系统__](build_system.md)
* [__在 Linux 上使用虚幻引擎 5.3 构建__](build_linux_ue5.md)  
* [__在 Windows 使用虚幻引擎 5.3 构建__](build_windows_ue5.md)

* [__常见问题__](build_faq.md)  
 

!!! 注意
    这些构建指南都是针对 Carla 的虚幻引擎 4.26 版，如果想要构建基于虚幻 5 的版本（尚不成熟），请访问 [该版本的正确构建指南](https://carla-ue5.readthedocs.io/en/latest/build_carla/) 。



## 其他特性

### [访问加速](https://openhutb.github.io/.github/internet/) <span id="internet"></span>



### [VScode C++开发调式环境配置](https://zhuanlan.zhihu.com/p/679355387)

1.下载`software/gcc/x86_64-8.1.0-release-win32-seh-rt_v6-rev0.7z`文件到本地并解压

2.将`mingw64/bin/`路径添加到PATH路径，使用命令`gcc -v`验证配置已生效；


### 带Carla插件的虚幻编辑器可执行版本

根据 [链接](https://pan.baidu.com/s/1n2fJvWff4pbtMe97GOqtvQ?pwd=hutb) ，CarlaUE4 下载 `software/car/carla_unreal_v1.1.zip`，CarlaUE5 下载 `software/car/CarlaUE5_v1.0.zip`，解压后运行 `launch_*.bat` 就可以启动带Carla插件的虚幻编辑器。

!!! 注意
    CarlaUE5编辑器正常运行至少需要 8GB 显存。


## CI/CD

- [CI/CD环境部署](dev/cicd.md)

- [Applied Intuition的解决方案](https://www.appliedintuition.com/blog/carla-orbis-basis) 

<!--
- 官方CI/CD [链接](http://158.109.8.172:8080/login?from=%2F) （西班牙 加泰罗尼亚的IP）。
-->

