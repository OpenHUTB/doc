<h1>空地一体实验数据上传</h1>

本页面用于提交空地一体虚拟仿真实验的实验文件和实验报告，提交后由平台评分。

<div class="upload-card">
  <div class="upload-row">
    <label>选择文件</label>
    <input id="file" type="file" accept=".json,.pdf,.doc,.docx,.zip,.txt" />
  </div>
  <button type="button" id="btn-upload">上传</button>
  <p class="upload-tip">实验数据请上传 .json 文件，实验报告请上传 .pdf / .docx / .zip 等文件。</p>
  <h4>上传结果</h4>
  <pre id="result">等待上传……</pre>
</div>

<style>
.upload-card { border: 1px solid #d8d8d8; border-radius: 6px; padding: 16px 18px; max-width: 640px; }
.upload-row { display: flex; align-items: center; margin-bottom: 10px; }
.upload-row label { width: 80px; color: #444; }
.upload-row input { flex: 1; }
.upload-tip { color: #888; font-size: 13px; margin: 8px 0 14px; }
.upload-card button { padding: 7px 22px; border: 1px solid #3f78c0; background: #fff; color: #2b5c99; border-radius: 4px; cursor: pointer; }
.upload-card button:hover { background: #2b5c99; color: #fff; }
#result { background: #f6f8fa; border: 1px solid #e2e2e2; padding: 10px; min-height: 48px; white-space: pre-wrap; font-size: 13px; }
</style>

<script>
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var SERVER = "{{ score_api }}".replace(/\/+$/, "") || "http://127.0.0.1:5000";

  $("btn-upload").onclick = function () {
    var file = $("file").files[0];
    if (!file) { $("result").textContent = "请先选择文件"; return; }
    if (file.size > 5 * 1024 * 1024) { $("result").textContent = "文件不能超过 5MB"; return; }
    var form = new FormData();
    form.append("file", file);
    $("result").textContent = "上传中……";
    fetch(SERVER + "/api/upload", { method: "POST", body: form })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (d && d.code === 0) {
          $("result").textContent = "上传成功";
        } else {
          $("result").textContent = "上传失败：" + (d && d.msg ? d.msg : JSON.stringify(d));
        }
      })
      .catch(function (e) {
        $("result").textContent = "上传失败：" + e.message + "\n请确认上传服务已启动";
      });
  };
})();
</script>

<h2>上传说明</h2>

* 实验数据使用 `.json` 文件，内容需包含实验步骤等字段。
* 实验报告支持 `.pdf`、`.docx`、`.zip` 等格式，单个文件不超过 `5MB`。
* 同一份实验记录只能上传一次实验报告。

<h2>常见问题</h2>

| 返回结果 | 说明 |
| --- | --- |
| 文件不能超过 5MB | 请压缩或拆分文件 |
| 实验步骤数据错误 | 检查 `.json` 中的步骤数量与字段 |
| 重复上传实验报告 | 同一份记录已经提交过报告 |
