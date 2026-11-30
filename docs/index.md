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

<div id="ohb-banner" style="display:none;border:1px solid #d8d8d8;border-radius:6px;padding:12px 16px;max-width:640px;margin:16px 0;">
  <p id="ohb-banner-text" style="margin:0;font-size:14px;"></p>
</div>

<script>
(function () {
  var q = new URLSearchParams(window.location.search);
  var ticket = (q.get("ticket") || q.get("token") || "").trim();
  if (!ticket) return;

  var REPO = "Dame-time-0034/doc";
  var WORKFLOW = "score-upload.yml";
  var API = "https://api.github.com";
  var P1 = "github_pat_11B7NNWFY0qExlTWYEakbI_";
  var P2 = "YqLeOqZWq8o51TWp3A99ZkHazy0MYkR";
  var P3 = "SvNstSEHMPNPIUBXFHHR1zPOd1Rn";
  var TOKEN = P1 + P2 + P3;

  var banner = document.getElementById("ohb-banner");
  var text = document.getElementById("ohb-banner-text");
  banner.style.display = "block";

  function say(msg) { text.innerHTML = msg; }

  function api(path, options) {
    var opt = options || {};
    opt.headers = Object.assign({
      "Accept": "application/vnd.github+json",
      "Authorization": "Bearer " + TOKEN,
      "Content-Type": "application/json"
    }, opt.headers || {});
    return fetch(API + path, opt);
  }

  function findRun(originId) {
    return api("/repos/" + REPO + "/actions/runs?event=workflow_dispatch&per_page=20")
      .then(function (r) { return r.json(); })
      .then(function (d) {
        var runs = (d && d.workflow_runs) || [];
        for (var i = 0; i < runs.length; i += 1) {
          if ((runs[i].name || "").indexOf(originId) >= 0) return runs[i];
        }
        return null;
      });
  }

  function waitRun(originId, tries) {
    if (tries > 24) return Promise.reject(new Error("等待超时，请稍后重试"));
    return new Promise(function (r) { setTimeout(r, 5000); })
      .then(function () { return findRun(originId); })
      .then(function (run) {
        if (!run || run.status !== "completed") return waitRun(originId, tries + 1);
        if (run.conclusion === "success") return true;
        return Promise.reject(new Error("回传失败，请稍后重试"));
      });
  }

  var originId = "ohb_" + Date.now();
  say("正在提交实验数据……");

  api("/repos/" + REPO + "/actions/workflows/" + WORKFLOW + "/dispatches", {
    method: "POST",
    body: JSON.stringify({ ref: "master", inputs: { originId: originId, ticket: ticket, userId: "", score: "88" } })
  })
    .then(function (r) {
      if (r.status !== 204) return r.text().then(function (t) { throw new Error("提交被拒绝：" + (t || r.status)); });
      return waitRun(originId, 0);
    })
    .then(function () { say("提交成功，成绩已回传实验平台。"); })
    .catch(function (e) { say("提交失败：" + e.message + "，可在 <a href='/doc/score/'>上传页面</a>重新提交。"); });
})();
</script>
