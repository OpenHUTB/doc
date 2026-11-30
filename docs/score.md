# 空地一体实验数据上传

学生在这里选择文件并上传即可，不需要填写密钥。密钥保存在转发服务里，网页上不会出现。

<div class="upload-card">
  <div class="upload-row">
    <label>选择文件</label>
    <input id="file" type="file" accept=".json,.pdf,.doc,.docx,.zip,.txt" />
  </div>
  <button type="button" id="btn-upload">上传</button>
  <p class="upload-tip">实验数据用 .json 文件，实验报告用 .pdf / .docx / .zip 等文件，单个文件不超过 5MB。</p>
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
  var SERVER = "http://127.0.0.1:5000";

  $("result").textContent = "等待上传……";

  $("btn-upload").onclick = function () {
    var file = $("file").files[0];
    if (!file) { $("result").textContent = "请先选择文件"; return; }
    if (file.size > 5 * 1024 * 1024) { $("result").textContent = "文件不能超过 5MB"; return; }
    var form = new FormData();
    form.append("file", file);
    $("result").textContent = "上传中……";
    fetch(SERVER + "/api/upload", { method: "POST", body: form })
      .then(function (r) { return r.json(); })
      .then(function (d) { $("result").textContent = JSON.stringify(d, null, 2); })
      .catch(function (e) {
        $("result").textContent = "上传失败：" + e.message + "\n请确认上传服务已启动";
      });
  };
})();
</script>

## 管理员：启动上传服务

学生页面上传的文件由本机（或服务器）上的转发服务提交到实验空间。只需要 Python 3，不需要安装第三方库：

```bat
cd upload_server
set ILAB_ACCESS_TOKEN=从实验空间获取的 access_token
python server.py
```

正式环境还需要设置：

```bat
set ILAB_ENV=prod
set ILAB_APPID=111264
set ILAB_SECRET=正式密钥
```

服务启动后地址是 `http://127.0.0.1:5000`，页面里的服务地址写在 `score.md` 的 `SERVER` 变量中，部署到服务器时改成实际地址。

## 对接说明

| 项目 | 测试环境 | 正式环境 |
| --- | --- | --- |
| 接口地址 | `http://39.105.173.29` | `https://www.ilab-x.com` |
| APPID / SECRET | 公用密钥 `10000`（已内置） | 申报管理—接口管理获取 |

上传流程：转发服务用密钥换取 access_token → 上传实验结果数据（`/open/api/v2/data_upload`）→ 上传实验报告（`/open/api/v2/attachment_upload`）。

注意：

1. 上传 `.json` 文件时按文件内容回传实验数据；上传其他文件时，服务会先回传一份实验数据，再把该文件作为实验报告上传。
2. 实验步骤至少 10 步，步骤里的 `ext_data` 不能是空对象，否则会返回“实验步骤数据错误：SEQ为[x]的步骤中ext_data格式不正确”。
3. 同一个 originId 的实验报告只能上传一次。
