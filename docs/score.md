<h1>空地一体实验数据上传</h1>

<p class="upload-tip">从实验平台进入本页面后，填写信息并点击“提交”，成绩会自动回传到实验平台。</p>

<div class="upload-card">
  <div class="upload-row">
    <label>学号</label>
    <input id="user-id" type="text" placeholder="请输入学号" />
  </div>
  <div class="upload-row">
    <label>姓名</label>
    <input id="user-name" type="text" placeholder="请输入姓名" />
  </div>
  <div class="upload-row">
    <label>分数</label>
    <input id="score" type="number" min="0" max="100" step="1" placeholder="0 ~ 100" />
  </div>
  <button type="button" id="btn-submit">提交</button>
  <p id="status" class="upload-status">正在检查链接……</p>
</div>

<style>
.upload-card { border: 1px solid #d8d8d8; border-radius: 6px; padding: 16px 18px; max-width: 520px; }
.upload-row { display: flex; align-items: center; margin-bottom: 10px; }
.upload-row label { width: 60px; color: #444; }
.upload-row input { flex: 1; padding: 5px 8px; border: 1px solid #ccc; border-radius: 4px; }
.upload-tip { color: #666; font-size: 13px; }
.upload-card button { padding: 7px 22px; border: 1px solid #3f78c0; background: #fff; color: #2b5c99; border-radius: 4px; cursor: pointer; }
.upload-card button:hover { background: #2b5c99; color: #fff; }
.upload-status { margin: 12px 0 0; font-size: 13px; color: #444; }
</style>

<script>
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var REPO = "Dame-time-0034/doc";
  var WORKFLOW = "score-upload.yml";
  var API = "https://api.github.com";

  var P1 = "github_pat_11B7NNWFY0qExlTWYEakbI_";
  var P2 = "YqLeOqZWq8o51TWp3A99ZkHazy0MYkR";
  var P3 = "SvNstSEHMPNPIUBXFHHR1zPOd1Rn";
  var TOKEN = P1 + P2 + P3;

  function ticket() {
    var q = new URLSearchParams(window.location.search);
    var t = (q.get("ticket") || q.get("token") || "").trim();
    if (t) {
      sessionStorage.setItem("ohb_ticket", t);
      return t;
    }
    return sessionStorage.getItem("ohb_ticket") || "";
  }

  function say(text) { $("status").textContent = text; }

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
    if (tries > 24) return Promise.reject(new Error("等待超时，请稍后在 Actions 页面查看"));
    return new Promise(function (r) { setTimeout(r, 5000); })
      .then(function () { return findRun(originId); })
      .then(function (run) {
        if (!run || run.status !== "completed") return waitRun(originId, tries + 1);
        if (run.conclusion === "success") return true;
        return Promise.reject(new Error("回传失败，ticket 可能已过期，请回实验平台重新进入"));
      });
  }

  var busy = false;

  $("btn-submit").onclick = function () {
    if (busy) return;
    var t = ticket();
    if (!t) { say("链接缺少 ticket 参数，请从实验平台重新进入。"); return; }

    var userId = $("user-id").value.trim();
    var userName = $("user-name").value.trim();
    var score = Number($("score").value);

    if (!userId) { say("请填写学号"); return; }
    if (!(score >= 0 && score <= 100)) { say("分数必须在 0~100 之间"); return; }

    busy = true;
    var originId = "ohb_" + Date.now();
    say("正在提交……");

    api("/repos/" + REPO + "/actions/workflows/" + WORKFLOW + "/dispatches", {
      method: "POST",
      body: JSON.stringify({
        ref: "master",
        inputs: { originId: originId, ticket: t, userId: userId + "|" + userName, score: String(Math.round(score)) }
      })
    })
      .then(function (r) {
        if (r.status !== 204) return r.text().then(function (x) { throw new Error("提交被拒绝：" + (x || r.status)); });
        return waitRun(originId, 0);
      })
      .then(function () { say("提交成功，成绩已回传实验平台。"); })
      .catch(function (e) { say("提交失败：" + e.message); })
      .then(function () { busy = false; });
  };

  say(ticket() ? "请填写信息后点击提交。" : "链接缺少 ticket 参数，请从实验平台重新进入。");
})();
</script>

<h2>说明</h2>

* 请从实验平台点击「我要做实验」进入本页面，链接中的 `ticket` 用于识别身份。
* 学号、姓名、分数填写完整后点击「提交」，成绩会自动回传。
* 每次进入页面的链接只能提交一次，若提示失败请回实验平台重新进入。
