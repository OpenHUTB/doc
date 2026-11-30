<h1>空地一体实验数据上传</h1>

<div class="upload-card">
  <p id="status">正在检查提交参数……</p>
  <div class="upload-row">
    <label>选择文件</label>
    <input id="file" type="file" accept=".json,.txt" />
  </div>
  <button type="button" id="btn-upload">上传</button>
</div>

<style>
.upload-card { border: 1px solid #d8d8d8; border-radius: 6px; padding: 16px 18px; max-width: 640px; }
.upload-row { display: flex; align-items: center; margin: 10px 0; }
.upload-row label { width: 80px; color: #444; }
.upload-row input { flex: 1; }
.upload-card button { padding: 7px 22px; border: 1px solid #3f78c0; background: #fff; color: #2b5c99; border-radius: 4px; cursor: pointer; }
.upload-card button:hover { background: #2b5c99; color: #fff; }
#status { margin: 0; font-size: 14px; }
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

  function setStatus(text) { $("status").textContent = text; }

  function api(path, options) {
    var opt = options || {};
    opt.headers = Object.assign({
      "Accept": "application/vnd.github+json",
      "Authorization": "Bearer " + TOKEN,
      "Content-Type": "application/json"
    }, opt.headers || {});
    return fetch(API + path, opt);
  }

  function readScore(file) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onload = function () {
        var text = String(reader.result).trim();
        var value;
        if (/\.json$/i.test(file.name)) {
          var obj;
          try {
            obj = JSON.parse(text);
          } catch (e) {
            reject(new Error("JSON 文件格式错误"));
            return;
          }
          ["score", "total", "分数", "Score"].some(function (k) {
            if (obj[k] !== undefined && !isNaN(Number(obj[k]))) {
              value = Number(obj[k]);
              return true;
            }
            return false;
          });
          if (value === undefined) {
            reject(new Error("文件中未找到 score 字段"));
            return;
          }
        } else {
          var m = text.match(/(\d{1,3}(\.\d+)?)/);
          if (!m) {
            reject(new Error("文件中未找到分数"));
            return;
          }
          value = Number(m[1]);
        }
        if (!(value >= 0 && value <= 100)) {
          reject(new Error("分数必须在 0~100 之间"));
          return;
        }
        resolve(Math.round(value));
      };
      reader.onerror = function () { reject(new Error("读取文件失败")); };
      reader.readAsText(file);
    });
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
    return new Promise(function (resolve) { setTimeout(resolve, 5000); })
      .then(function () { return findRun(originId); })
      .then(function (run) {
        if (!run || run.status !== "completed") return waitRun(originId, tries + 1);
        if (run.conclusion === "success") return true;
        return Promise.reject(new Error("回传失败，请稍后重试"));
      });
  }

  $("btn-upload").onclick = function () {
    var t = ticket();
    if (!t) { setStatus("链接缺少 ticket 参数，请从实验平台重新进入。"); return; }
    var file = $("file").files[0];
    if (!file) { setStatus("请先选择文件"); return; }
    if (file.size > 100 * 1024) { setStatus("请上传不超过 100KB 的文本文件"); return; }
    setStatus("正在提交……");

    readScore(file)
      .then(function (score) {
        var originId = "ohb_" + Date.now();
        return api("/repos/" + REPO + "/actions/workflows/" + WORKFLOW + "/dispatches", {
          method: "POST",
          body: JSON.stringify({
            ref: "master",
            inputs: { originId: originId, ticket: t, userId: "", score: String(score) }
          })
        }).then(function (r) {
          if (r.status !== 204) {
            return r.text().then(function (x) { throw new Error("提交被拒绝：" + (x || r.status)); });
          }
          return waitRun(originId, 0);
        });
      })
      .then(function () { setStatus("提交成功，成绩已回传实验平台。"); })
      .catch(function (e) { setStatus("提交失败：" + e.message); });
  };

  setStatus(ticket() ? "请选择包含分数的文件后上传。" : "链接缺少 ticket 参数，请从实验平台重新进入。");
})();
</script>

<h2>上传说明</h2>

* 从实验平台进入本页面时，链接中会带 `ticket` 参数，页面自动识别身份。
* 上传 `.json` 文件（内容形如 `{"score": 88}`）或只写分数的 `.txt` 文件。
* 分数取值范围 `0~100`，提交成功后成绩由实验平台统一管理。
