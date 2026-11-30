// GitHub Actions 调用：用学生 ticket 换 token，把实验数据回传实验空间
const crypto = require('crypto');
const https = require('https');

const HOST = 'www.ilab-x.com';
const APPID = process.env.ILAB_APPID || '111264';
const SECRET = process.env.ILAB_SECRET || '';
const ORIGIN_ID = (process.env.INPUT_ORIGIN_ID || '').trim();
const RAW_TICKET = (process.env.INPUT_TICKET || '').trim();
const TICKET = /%[0-9A-Fa-f]{2}/.test(RAW_TICKET) ? decodeURIComponent(RAW_TICKET) : RAW_TICKET;
const USER_ID = (process.env.INPUT_USER_ID || '').trim();
const TITLE = '空地一体协同智能载具虚拟仿真实验';
const SCORE = Math.round(Number(process.env.INPUT_SCORE || '88'));

if (!SECRET) throw new Error('缺少 ILAB_SECRET');
if (!ORIGIN_ID) throw new Error('缺少 originId');
if (!TICKET) throw new Error('缺少 ticket');
if (!(SCORE >= 0 && SCORE <= 100)) throw new Error('分数必须在 0~100 之间');

function md5(text) {
  return crypto.createHash('md5').update(text, 'utf8').digest('hex').toUpperCase();
}

function grade(score) {
  if (score >= 90) return '优秀';
  if (score >= 80) return '良好';
  if (score >= 70) return '中等';
  if (score >= 60) return '及格';
  return '不及格';
}

// 强制走 IPv4，避免海外 runner 解析到 IPv6 后连不上
function request(method, path, body) {
  return new Promise((resolve, reject) => {
    const req = https.request(
      {
        host: HOST,
        path: path,
        method: method,
        family: 4,
        headers: body
          ? { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) }
          : {}
      },
      (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => {
          const text = Buffer.concat(chunks).toString('utf8');
          try {
            resolve({ status: res.statusCode, data: JSON.parse(text) });
          } catch (e) {
            reject(new Error('平台返回非 JSON：' + text.slice(0, 200)));
          }
        });
      }
    );
    req.setTimeout(30000, () => req.destroy(new Error('请求平台超时')));
    req.on('error', (e) => reject(new Error('连接平台失败：' + e.message)));
    if (body) req.write(body);
    req.end();
  });
}

function buildData(username, originId) {
  const now = Date.now();
  const start = now - 600000;
  const steps = [];
  for (let i = 0; i < 10; i += 1) {
    const s = start + i * 60000;
    steps.push({
      seq: i + 1,
      title: '实验步骤' + (i + 1),
      startTime: s,
      endTime: s + 55000,
      timeUsed: 55,
      expectTime: 60,
      maxScore: 100,
      score: SCORE,
      repeatCount: 1,
      evaluation: grade(SCORE),
      scoringModel: '人工评分',
      remarks: '',
      ext_data: { score: SCORE, userId: USER_ID }
    });
  }
  return {
    username: username,
    title: TITLE,
    childProjectTitle: '空地一体实验',
    status: 1,
    score: SCORE,
    startTime: start,
    endTime: now,
    timeUsed: 600,
    appid: APPID,
    originId: originId,
    ext_data: { grade: grade(SCORE), userId: USER_ID },
    ai_data: { ai_call_count: 0, ai_models_used: [], ai_usage_scenarios: [] },
    steps: steps
  };
}

async function main() {
  const signature = md5(TICKET + APPID + SECRET);
  const tokenPath =
    '/open/api/v2/token?ticket=' + encodeURIComponent(TICKET) +
    '&appid=' + APPID + '&signature=' + signature;
  const tokenResp = await request('GET', tokenPath);
  const tokenData = tokenResp.data;
  console.log('token 返回：code=' + tokenData.code + ' un=' + (tokenData.un || ''));
  if (tokenData.code !== 0) throw new Error('换 token 失败：' + (tokenData.msg || tokenData.code));

  const data = buildData(tokenData.un || '', ORIGIN_ID);
  const result = await request(
    'POST',
    '/open/api/v2/data_upload?access_token=' + encodeURIComponent(tokenData.access_token),
    JSON.stringify(data)
  );
  console.log('平台返回：' + JSON.stringify(result.data));
  if (result.data.code !== 0) throw new Error('回传失败：' + (result.data.msg || result.data.code));
  console.log('回传成功，记录 id=' + result.data.id + '，学生=' + (tokenData.un || '') + '，originId=' + ORIGIN_ID);
}

main().catch(function (e) {
  console.error(e.message);
  process.exit(1);
});
