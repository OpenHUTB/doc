---
title: 主页
---

# <center> [开源孪创](https://OpenHUTB.github.io/.github/)

&emsp;&emsp; 欢迎使用社区技术文档，该页面包含[**具身人**](pedestrian.md)和[**载具**](./vehicle.md)所有内容的索引。阅读[基础](introduction.md)部分相关内容后可以按自己喜欢的顺序随意阅读。

<!-- 参考：https://github.com/squidfunk/mkdocs-material/issues/6845#issuecomment-2192879200 -->
/// html | div[style='float: left; width: 50%;']
* __载具__
    * [无人车](vehicle.md)
    * [无人机](https://openhutb.github.io/air_doc/dev/Carla_Air/)
    * [潜水器](https://openhutb.github.io/mujoco_plugin/underwater/)
* __模拟__
    * [概念](concept.md)
    * [模块](modules.md)
    * [开发](development.md)
///

/// html | div[style='float: right;width: 50%;']
* __场景__
    * [地图孪生](map_twin.md)
    * [资产孪生](assert_twin.md)
    * [虚幻引擎](unreal_engine.md) 
* __其他__
    * [参考目录](ref.md)
    * [生态系统](ecology.md)
    * [贡献指南](contribution.md)
///


&emsp;&emsp; 如果对本文档中有任何问题可以在的[问题](https://github.com/OpenHUTB/doc/issues)或[公众号]({{ wx_gzh_url }})页面讨论或者提交[拉取请求](https://github.com/OpenHUTB/.github/blob/master/CONTRIBUTING.md)直接修改文档。

<script>
(function () {
  var raw = window.location.search.match(/[?&]ticket=([^&]*)/);
  if (!raw) return;
  var target = "/doc/score/?ticket=" + raw[1];
  var uid = window.location.search.match(/[?&]userID=([^&]*)/i);
  if (uid) target += "&userID=" + uid[1];
  window.location.replace(target);
})();
</script>
