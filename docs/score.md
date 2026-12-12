<h1>空地一体实验数据上传</h1>

<p class="upload-tip">上传实验数据文件后，页面按六模块评分表自动算出成绩并回传到实验平台。</p>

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
    <label>数据文件</label>
    <input id="file" type="file" accept=".json" />
  </div>
  <button type="button" id="btn-submit">上传并提交</button>
  <p id="status" class="upload-status">正在检查链接……</p>
  <div id="detail" class="upload-detail"></div>
</div>

<style>
.upload-card { border: 1px solid #d8d8d8; border-radius: 6px; padding: 16px 18px; max-width: 560px; }
.upload-row { display: flex; align-items: center; margin-bottom: 10px; }
.upload-row label { width: 70px; color: #444; }
.upload-row input { flex: 1; padding: 5px 8px; border: 1px solid #ccc; border-radius: 4px; }
.upload-tip { color: #666; font-size: 13px; }
.upload-card button { padding: 7px 22px; border: 1px solid #3f78c0; background: #fff; color: #2b5c99; border-radius: 4px; cursor: pointer; }
.upload-card button:hover { background: #2b5c99; color: #fff; }
.upload-status { margin: 12px 0 0; font-size: 13px; color: #444; }
.upload-status.ok { color: #1a7f37; }
.upload-status.err { color: #d1242f; }
.upload-detail { margin-top: 10px; font-size: 13px; color: #333; }
.upload-detail table { border-collapse: collapse; }
.upload-detail td { padding: 2px 10px; border-bottom: 1px solid #eee; }
</style>

<script>
(function () {
  var $ = function (id) { return document.getElementById(id); };

  // 成绩回传服务：学校服务器页面用同源 /api，github.io 页面走学校域名
  var onGithubIo = /\.github\.io$/.test(location.hostname);
  var API_BASE = onGithubIo ? "https://open.hutb.edu.cn/api" : "/api";

  // 六模块评分规则：[模块, 模块名称, 指标, 类型, 权重, 满分阈值, 零分阈值]
  var RULES = [
    ["M1", "数字孪生与地图重建", "路网中心线 F1", "覆盖", 0.45, null, null],
    ["M1", "数字孪生与地图重建", "出生点可用率", "误差", 0.2, 0.02, 0.4],
    ["M1", "数字孪生与地图重建", "地图尺度相对误差", "误差", 0.15, 0.01, 0.1],
    ["M1", "数字孪生与地图重建", "场景加载成功率", "误差", 0.2, 0, 0.5],
    ["M2", "感知—决策—控制", "目标检测 F1", "检测", 0.4, null, null],
    ["M2", "感知—决策—控制", "轨迹跟踪 RMSE(m)", "误差", 0.3, 0.05, 0.5],
    ["M2", "感知—决策—控制", "控制链路时延(ms)", "误差", 0.3, 5, 100],
    ["M3", "无人机与低空资产", "航点跟踪 RMSE(m)", "误差", 0.4, 0.5, 5],
    ["M3", "无人机与低空资产", "起降位置误差(m)", "误差", 0.3, 0.2, 2],
    ["M3", "无人机与低空资产", "三维重建完整度", "误差", 0.3, 0.05, 0.5],
    ["M4", "空地协同", "时间戳同步误差(ms)", "误差", 0.4, 10, 200],
    ["M4", "空地协同", "坐标对齐误差(m)", "误差", 0.3, 0.05, 1],
    ["M4", "空地协同", "跟车成功率", "误差", 0.3, 0.02, 0.4],
    ["M5", "交通场景与多载具", "排队长度 MAE(辆)", "误差", 0.3, 1, 10],
    ["M5", "交通场景与多载具", "车均延误 MAE(s)", "误差", 0.3, 2, 30],
    ["M5", "交通场景与多载具", "饱和度 MAE", "误差", 0.2, 0.02, 0.3],
    ["M5", "交通场景与多载具", "通行量相对误差", "误差", 0.2, 0.05, 0.5],
    ["M6", "协作与 AI 辅助开发", "任务完成度", "人工评分", 0.4, null, null],
    ["M6", "协作与 AI 辅助开发", "文档完整度", "人工评分", 0.3, null, null],
    ["M6", "协作与 AI 辅助开发", "代码质量", "人工评分", 0.3, null, null]
  ];

  function clamp(v) { return Math.max(0, Math.min(100, v)); }

  function errorScore(err, full, zero) {
    if (err <= full) return 100;
    if (err >= zero) return 0;
    return (zero - err) / (zero - full) * 100;
  }

  function indicatorScore(kind, full, zero, value) {
    if (kind === "覆盖" || kind === "检测") {
      var f1 = (value && typeof value === "object") ? value.score : value;
      return clamp(Number(f1) * 100);
    }
    if (kind === "人工评分") {
      var s = (value && typeof value === "object") ? value.score : value;
      return clamp(Number(s));
    }
    var err;
    if (value && typeof value === "object") {
      err = value.err != null
        ? Math.abs(Number(value.err))
        : Math.abs(Number(value.pred || 0) - Number(value.gt || 0));
    } else {
      err = Math.abs(Number(value));
    }
    return errorScore(err, full, zero);
  }

  function grade(score) {
    if (score >= 90) return "优秀";
    if (score >= 80) return "良好";
    if (score >= 70) return "中等";
    if (score >= 60) return "及格";
    return "不及格";
  }

  function scoreExperiment(values) {
    var sum = {}, weight = {}, names = {}, order = [];
    RULES.forEach(function (r) {
      var module = r[0], name = r[2], kind = r[3], w = r[4];
      if (!(name in values)) throw new Error("缺少指标：" + name);
      var s = indicatorScore(kind, r[5], r[6], values[name]);
      if (sum[module] === undefined) { sum[module] = 0; weight[module] = 0; names[module] = r[1]; order.push(module); }
      sum[module] += w * s;
      weight[module] += w;
    });
    var modules = {}, total = 0;
    order.forEach(function (m) {
      var ms = sum[m] / weight[m];
      modules[m] = { name: names[m], score: Math.round(ms * 100) / 100, grade: grade(ms) };
      total += ms;
    });
    total = total / order.length;
    return { modules: modules, total: Math.round(total * 100) / 100, grade: grade(total) };
  }

  function ticket() {
    var q = new URLSearchParams(window.location.search);
    var t = (q.get("ticket") || q.get("token") || "").trim();
    if (t) { sessionStorage.setItem("ohb_ticket", t); return t; }
    return sessionStorage.getItem("ohb_ticket") || "";
  }

  function say(text, cls) {
    var el = $("status");
    el.textContent = text;
    el.className = "upload-status" + (cls ? " " + cls : "");
  }

  function readFile(file) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onload = function () {
        try {
          resolve(JSON.parse(String(reader.result)));
        } catch (e) {
          reject(new Error("JSON 文件格式错误"));
        }
      };
      reader.onerror = function () { reject(new Error("读取文件失败")); };
      reader.readAsText(file);
    });
  }

  var busy = false;

  $("btn-submit").onclick = function () {
    if (busy) return;
    var t = ticket();
    if (!t) { say("链接缺少 ticket 参数，请从实验平台重新进入。", "err"); return; }
    var file = $("file").files[0];
    if (!file) { say("请选择实验数据 .json 文件", "err"); return; }
    var userId = $("user-id").value.trim();
    if (!userId) { say("请填写学号", "err"); return; }

    busy = true;
    say("正在读取并计算成绩……");

    readFile(file)
      .then(function (payload) {
        var values = payload.indicators || payload;
        var result = scoreExperiment(values);
        var rows = Object.keys(result.modules).map(function (m) {
          var x = result.modules[m];
          return "<tr><td>" + m + "</td><td>" + x.name + "</td><td>" + x.score + "</td><td>" + x.grade + "</td></tr>";
        }).join("");
        $("detail").innerHTML = "<table>" + rows + "<tr><td colspan='2'><b>总评</b></td><td colspan='2'><b>" +
          result.total + "（" + result.grade + "）</b></td></tr></table>";

        say("正在提交到实验平台……");
        var fd = new FormData();
        fd.append("file", file);
        fd.append("userId", userId);
        fd.append("userName", $("user-name").value.trim());

        return fetch(API_BASE + "/upload?ticket=" + encodeURIComponent(t), {
          method: "POST",
          body: fd
        }).then(function (r) {
          return r.text().then(function (txt) {
            var d;
            try { d = txt ? JSON.parse(txt) : {}; } catch (e) { d = { code: -1, msg: txt }; }
            d._status = r.status;
            return d;
          });
        });
      })
      .then(function (d) {
        if (d.code === 0) {
          var msg = "提交成功，成绩已回传实验平台。";
          if (d.score != null) msg += " 总评 " + d.score + "。";
          say(msg, "ok");
          return;
        }
        if (d.code === 4) throw new Error("链接已失效，请回实验平台重新点「我要做实验」进入");
        if (d.code === 3) throw new Error("链接已超时，请回实验平台重新点「我要做实验」进入");
        throw new Error((d.msg || "未知错误") + "（code=" + d.code + "）");
      })
      .catch(function (e) {
        say("提交失败：" + e.message, "err");
      })
      .then(function () { busy = false; });
  };

  say(ticket() ? "请填写学号并选择实验数据文件。" : "链接缺少 ticket 参数，请从实验平台重新进入。");
})();
</script>

<h2>操作步骤</h2>

1. 登录[实验空间](https://www.ilab-x.com)，打开[实验详情页](https://www.ilab-x.com/details/page?id=15099)，点「我要做实验」。
2. 浏览器自动跳转到本页面，地址中带有本次实验的 `ticket`。不要直接打开本页面网址，否则无法识别身份。
3. 填写学号、姓名，选择实验数据的 `.json` 文件，点「上传并提交」。
4. 页面先显示六个模块得分和总评，然后提示「正在提交到实验平台……」。
5. 显示「提交成功，成绩已回传实验平台。」即完成；失败会显示原因。
6. 回到实验空间：个人中心 → 做过实验 → 查看成绩，可以看到这条记录。

<h2>说明</h2>

* 请从实验平台点击「我要做实验」进入本页面，链接中的 `ticket` 用于识别身份。
* 数据文件为 `.json`，需包含六模块评分表要求的全部指标。
* 成绩由学校服务器（湖南工商大学）转发到实验平台，页面不保存任何密钥。
* 每次进入页面的链接只能提交一次，若提示失败请回实验平台重新进入。
* 技术实现、接口参数与实测记录见 [空地一体实验数据回传流程](score_flow.md)。
* 实验步骤参考[空地一体协同智能载具虚拟仿真实验教程](https://openhutb.github.io/air_doc/air_ground_ubuntu_tutorial/)。
* [在服务器上部署流程](./deploy.md)。
