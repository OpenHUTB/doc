# 空地一体实验数据上传

本页面用于把**空地一体虚拟仿真实验**的实验数据和实验报告上传到实验空间（[www.ilab-x.com](https://www.ilab-x.com)）。

> 实验空间接口不支持网页 JavaScript 直接调用（接口没有开放跨域，且 SECRET 不能放在网页里），
> 所以需要先在本机或服务器上启动一个转发服务，再由本页面把数据交给它上传。

## 一、启动转发服务

只需 Python 3，不需要安装其他依赖。在仓库的 `upload_server` 目录下执行：

```bat
set ILAB_APPID=111264
set ILAB_SECRET=你的正式密钥
python server.py
```

服务默认地址为 `http://127.0.0.1:5000`。
正式密钥在实验空间【申报管理】—【接口管理】里获取；不设置 `ILAB_APPID` / `ILAB_SECRET` 时只能使用测试环境。

## 二、上传窗口

<div class="upload-card" id="upload-card">
  <div class="upload-row">
    <label>环境</label>
    <select id="env">
      <option value="test" selected>测试环境（39.105.173.29，公用密钥）</option>
      <option value="prod">正式环境（www.ilab-x.com）</option>
    </select>
  </div>
  <div class="upload-row">
    <label>服务地址</label>
    <input id="server" type="text" value="http://127.0.0.1:5000" />
  </div>
  <div class="upload-row">
    <label>ticket</label>
    <input id="ticket" type="text" placeholder="登录实验空间点“我要做实验”后跳转链接里的 ticket（测试环境可用测试账号获取）" />
  </div>
  <div class="upload-row">
    <label>access_token</label>
    <input id="token" type="text" placeholder="已有 access_token 时可直接填写，与 ticket 二选一" />
  </div>
  <p class="upload-tip">ticket 和 access_token 填一个即可；ticket 只能使用一次，access_token 有效期为 24 小时。</p>
  <button type="button" id="btn-health">测试服务连接</button>

  <h3>上传实验数据</h3>
  <textarea id="data-json" rows="12" spellcheck="false"></textarea>
  <div class="upload-actions">
    <button type="button" id="btn-data">上传实验数据</button>
  </div>

  <h3>上传实验报告</h3>
  <div class="upload-row">
    <label>originId</label>
    <input id="report-origin" type="text" placeholder="与上面实验数据里的 originId 保持一致，如：ohb_20261130_01" />
  </div>
  <div class="upload-row">
    <label>报告名称</label>
    <input id="report-title" type="text" placeholder="不填则使用文件名" />
  </div>
  <div class="upload-row">
    <label>报告文件</label>
    <input id="report-file" type="file" accept=".pdf,.doc,.docx,.zip,.txt" />
  </div>
  <div class="upload-actions">
    <button type="button" id="btn-report">上传实验报告</button>
  </div>
  <p class="upload-tip">先上传实验数据，再上传实验报告；文件不超过 5MB，同一个 originId 的实验报告只能上传一次。</p>

  <h3>返回结果</h3>
  <pre id="result">等待操作……</pre>
</div>

<style>
.upload-card { border: 1px solid #d8d8d8; border-radius: 6px; padding: 16px 18px; max-width: 760px; }
.upload-row { display: flex; align-items: center; margin-bottom: 10px; }
.upload-row label { width: 96px; color: #444; }
.upload-row input, .upload-row select { flex: 1; padding: 5px 8px; border: 1px solid #ccc; border-radius: 4px; }
.upload-tip { color: #888; font-size: 13px; margin: 4px 0 12px; }
.upload-actions { margin: 8px 0 18px; }
.upload-card button { padding: 6px 16px; border: 1px solid #3f78c0; background: #fff; color: #2b5c99; border-radius: 4px; cursor: pointer; }
.upload-card button:hover { background: #2b5c99; color: #fff; }
.upload-card textarea { width: 100%; box-sizing: border-box; font-family: Consolas, monospace; font-size: 13px; border: 1px solid #ccc; border-radius: 4px; padding: 8px; }
#result { background: #f6f8fa; border: 1px solid #e2e2e2; padding: 10px; min-height: 48px; white-space: pre-wrap; font-size: 13px; }
</style>

<script>
(function () {
  var example = {
    username: "test",
    title: "空地一体虚拟仿真实验",
    childProjectTitle: "空地协同模块",
    status: 1,
    score: 95,
    startTime: Date.now() - 300000,
    endTime: Date.now(),
    timeUsed: 300,
    originId: "ohb_" + Date.now(),
    ext_data: { module: "air-ground" },
    steps: []
  };
  for (var i = 1; i <= 10; i++) {
    example.steps.push({
      seq: i,
      title: "实验步骤" + i,
      startTime: example.startTime + (i - 1) * 25000,
      endTime: example.startTime + (i - 1) * 25000 + 20000,
      timeUsed: 20,
      expectTime: 25,
      maxScore: 10,
      score: 9,
      repeatCount: 1,
      evaluation: "操作规范",
      scoringModel: "按步骤完成度赋分",
      remarks: "空地一体实验数据",
      ext_data: { step: i }
    });
  }

  var $ = function (id) { return document.getElementById(id); };
  var dataBox = $("data-json");
  dataBox.value = JSON.stringify(example, null, 2);

  function show(text) { $("result").textContent = typeof text === "string" ? text : JSON.stringify(text, null, 2); }
  function base() { return ($("server").value || "").replace(/\/+$/, ""); }
  function common() {
    return {
      env: $("env").value,
      ticket: $("ticket").value.trim(),
      access_token: $("token").value.trim()
    };
  }

  $("btn-health").onclick = function () {
    show("连接中……");
    fetch(base() + "/api/health").then(function (r) { return r.json(); })
      .then(function (d) { show(d); })
      .catch(function (e) { show("连接失败：" + e.message + "，请确认转发服务已启动"); });
  };

  $("btn-data").onclick = function () {
    var payload = common();
    try { payload.data = JSON.parse(dataBox.value); }
    catch (e) { show("JSON 格式错误：" + e.message); return; }
    show("上传中……");
    fetch(base() + "/api/data_upload", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    }).then(function (r) { return r.json(); })
      .then(function (d) {
        if (d && d.code === 0 && payload.data.originId && !$("report-origin").value) {
          $("report-origin").value = payload.data.originId;
        }
        show(d);
      })
      .catch(function (e) { show("上传失败：" + e.message); });
  };

  $("btn-report").onclick = function () {
    var file = $("report-file").files[0];
    if (!file) { show("请先选择报告文件"); return; }
    var form = new FormData();
    form.append("env", $("env").value);
    form.append("ticket", $("ticket").value.trim());
    form.append("access_token", $("token").value.trim());
    form.append("originId", $("report-origin").value.trim());
    form.append("title", $("report-title").value.trim());
    form.append("file", file);
    show("上传中……");
    fetch(base() + "/api/report_upload", { method: "POST", body: form })
      .then(function (r) { return r.json(); })
      .then(function (d) { show(d); })
      .catch(function (e) { show("上传失败：" + e.message); });
  };
})();
</script>

## 三、接口说明

| 项目 | 测试环境 | 正式环境 |
| --- | --- | --- |
| 接口地址 | `http://39.105.173.29` | `https://www.ilab-x.com` |
| APPID / SECRET | 公用密钥 `10000`（已内置） | 申报管理—接口管理获取 |
| 测试账号 | test / test1 / test2 / test3 / test4，密码 `Test8888` | 实验空间账号 |

对接流程：用 ticket 换取 access_token → 上传实验结果数据（`/open/api/v2/data_upload`）→ 上传实验报告（`/open/api/v2/attachment_upload`）→ 在测试平台按 originId 查询回传记录。

注意事项：

1. 测试环境与正式环境不互通，测试时请不要调用正式接口。
2. 实验步骤至少 10 步；步骤里的 `ext_data` 是对象，不能传空对象 `{}`，否则返回 `实验步骤数据错误：SEQ为[x]的步骤中ext_data格式不正确`。
3. 同一个 originId 的实验报告只能上传一次，重复上传返回“重复上传实验报告”。
