import os
import re
from datetime import datetime, timedelta, timezone
from collections import Counter
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from bs4 import BeautifulSoup
from flask import Flask, request, jsonify, render_template_string

app = Flask(__name__)

URL_DRAW = "https://lotto.auzo.tw/bingobingo.php"
URL_STATS = "https://lotto.auzo.tw/RI.php"
URL_PILIO_FALLBACK = "https://www.pilio.idv.tw/bingo/list.asp"

TW_TZ = timezone(timedelta(hours=8))

def now_tw():
    return datetime.now(TW_TZ)

def make_session():
    s = requests.Session()
    retries = Retry(total=3, backoff_factor=0.6, status_forcelist=[429, 500, 502, 503, 504])
    s.mount("https://", HTTPAdapter(max_retries=retries))
    s.mount("http://", HTTPAdapter(max_retries=retries))
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
        "Referer": "https://lotto.auzo.tw/",
        "Connection": "keep-alive"
    })
    return s

def fetch_soup(session, url):
    resp = session.get(url, timeout=20)
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "utf-8"
    return BeautifulSoup(resp.text, "html.parser"), resp.status_code

def extract_draws_from_soup(soup, limit=203):
    draws = []
    seen_periods = set()
    for tr in soup.find_all("tr"):
        row_full = tr.get_text(" ", strip=True)
        period_match = re.search(r"\b(\d{9})\b", row_full)
        if not period_match:
            continue
        period = period_match.group(1)
        if period in seen_periods:
            continue

        time_match = re.search(r"\b(\d{2}:\d{2})\b", row_full)
        draw_time = time_match.group(1) if time_match else "--:--"

        cleaned = re.sub(r"\b\d{9}\b", " ", row_full)
        cleaned = re.sub(r"\b\d{2}:\d{2}\b", " ", cleaned)
        nums = [int(n) for n in re.findall(r"\b(0[1-9]|[1-7][0-9]|80)\b", cleaned)]

        if len(nums) >= 20:
            seen_periods.add(period)
            ball_20 = nums[:20]
            big_cnt = sum(1 for n in ball_20 if n >= 41)
            odd_cnt = sum(1 for n in ball_20 if n % 2 == 1)
            draws.append({
                "period": period,
                "time": draw_time,
                "numbers": ball_20,
                "super": ball_20[-1],
                "big_cnt": big_cnt,
                "odd_cnt": odd_cnt,
                "bs": "大" if big_cnt >= 13 else ("小" if (20 - big_cnt) >= 13 else "和"),
                "oe": "單" if odd_cnt >= 13 else ("雙" if (20 - odd_cnt) >= 13 else "和")
            })
        if len(draws) >= limit:
            break
    return draws

def parse_draws_with_fallback(session, limit=203):
    source_mode = "LIVE"
    draws = []

    try:
        soup, _ = fetch_soup(session, URL_DRAW)
        draws = extract_draws_from_soup(soup, limit=limit)
    except Exception:
        draws = []

    if not draws:
        try:
            soup_fb, _ = fetch_soup(session, URL_PILIO_FALLBACK)
            draws = extract_draws_from_soup(soup_fb, limit=limit)
            if draws:
                source_mode = "FALLBACK_RECENT"
        except Exception:
            pass

    return draws, source_mode

def parse_frequency_stats(session, fallback_draws, source_mode):
    stats = {}
    if source_mode == "LIVE":
        try:
            soup, _ = fetch_soup(session, URL_STATS)
            for tr in soup.find_all("tr"):
                cells = [td.get_text(strip=True) for td in tr.find_all(["td", "th"]) if td.get_text(strip=True)]
                if len(cells) >= 3 and cells[0].isdigit() and cells[1].isdigit() and cells[2].isdigit():
                    ball = int(cells[0])
                    if 1 <= ball <= 80 and ball not in stats:
                        stats[ball] = {"hits": int(cells[1]), "miss": int(cells[2])}
        except Exception:
            pass

    if len(stats) < 80 and fallback_draws:
        for b in range(1, 81):
            hits = sum(1 for d in fallback_draws if b in d["numbers"])
            miss = 0
            for d in fallback_draws:
                if b in d["numbers"]:
                    break
                miss += 1
            stats[b] = {"hits": hits, "miss": miss}

    return stats

def analyze_burst_events(draws):
    total = len(draws)
    head_burst = []
    tail_burst = []

    for h in range(8):
        ge5, ge6, next_avg = [], [], []
        for idx, d in enumerate(draws):
            c = sum(1 for n in d["numbers"] if (n // 10 if n < 80 else 7) == h)
            if c >= 5:
                ge5.append(idx)
            if c >= 6:
                ge6.append(idx)
                if idx > 0:
                    nxt = sum(1 for n in draws[idx - 1]["numbers"] if (n // 10 if n < 80 else 7) == h)
                    next_avg.append(nxt)
        head_burst.append({
            "digit": h,
            "c5": len(ge5),
            "gap5": ge5[0] if ge5 else None,
            "c6": len(ge6),
            "gap6": ge6[0] if ge6 else None,
            "next_avg": round(sum(next_avg) / len(next_avg), 1) if next_avg else None
        })

    for t in range(10):
        ge5, ge6, next_avg = [], [], []
        for idx, d in enumerate(draws):
            c = sum(1 for n in d["numbers"] if n % 10 == t)
            if c >= 5:
                ge5.append(idx)
            if c >= 6:
                ge6.append(idx)
                if idx > 0:
                    nxt = sum(1 for n in draws[idx - 1]["numbers"] if n % 10 == t)
                    next_avg.append(nxt)
        tail_burst.append({
            "digit": t,
            "c5": len(ge5),
            "gap5": ge5[0] if ge5 else None,
            "c6": len(ge6),
            "gap6": ge6[0] if ge6 else None,
            "next_avg": round(sum(next_avg) / len(next_avg), 1) if next_avg else None
        })

    return head_burst, tail_burst, total

@app.route("/api/live")
def api_live():
    try:
        win_x = max(3, min(50, int(request.args.get("x", 10))))
        sess = make_session()
        draws, source_mode = parse_draws_with_fallback(sess, limit=203)
        if not draws:
            return jsonify({
                "ok": False,
                "error": "目前為台彩休盤時段（00:00~07:05）且備援來源暫無回應，請於 07:05 開盤後再試。"
            })

        stats = parse_frequency_stats(sess, draws, source_mode)
        latest = draws[0]
        recent_x = draws[:min(win_x, len(draws))]

        streaks = []
        for ball in sorted(latest["numbers"]):
            st = 0
            for d in draws[:15]:
                if ball in d["numbers"]:
                    st += 1
                else:
                    break
            if st >= 2:
                streaks.append({"ball": ball, "streak": st, "hits": stats.get(ball, {}).get("hits", 0)})
        streaks.sort(key=lambda x: (-x["streak"], -x["hits"]))

        sorted_hits = sorted(stats.items(), key=lambda x: (-x[1]["hits"], x[0]))[:8]
        sorted_miss = sorted(stats.items(), key=lambda x: (-x[1]["miss"], -x[1]["hits"]))[:8]

        recent_nums = [n for d in recent_x for n in d["numbers"]]
        h_cnts = Counter(n // 10 if n < 80 else 7 for n in recent_nums)
        t_cnts = Counter(n % 10 for n in recent_nums)

        heads_detail = []
        for h in range(8):
            balls = list(range(1, 10) if h == 0 else (range(70, 81) if h == 7 else range(h * 10, (h + 1) * 10)))
            heads_detail.append({
                "digit": h,
                "recent_count": h_cnts[h],
                "balls": [{"b": b, "hits": stats[b]["hits"], "miss": stats[b]["miss"]} for b in balls if b in stats]
            })

        tails_detail = []
        for t in range(10):
            balls = [b for b in range(1, 81) if b % 10 == t and b in stats]
            tails_detail.append({
                "digit": t,
                "recent_count": t_cnts[t],
                "balls": [{"b": b, "hits": stats[b]["hits"], "miss": stats[b]["miss"]} for b in balls]
            })

        head_burst, tail_burst, total_p = analyze_burst_events(draws)

        return jsonify({
            "ok": True,
            "source_mode": source_mode,
            "updated_at": now_tw().strftime("%H:%M:%S"),
            "total_periods": total_p,
            "win_x": len(recent_x),
            "latest": {
                "period": latest["period"],
                "time": latest["time"],
                "numbers": sorted(latest["numbers"]),
                "super": latest["super"],
                "bs": f"大{latest['big_cnt']}:小{20-latest['big_cnt']} ({latest['bs']})",
                "oe": f"單{latest['odd_cnt']}:雙{20-latest['odd_cnt']} ({latest['oe']})"
            },
            "streaks": streaks,
            "top_hits": [{"b": b, "hits": d["hits"], "miss": d["miss"]} for b, d in sorted_hits],
            "top_miss": [{"b": b, "hits": d["hits"], "miss": d["miss"]} for b, d in sorted_miss],
            "heads_detail": heads_detail,
            "tails_detail": tails_detail,
            "head_burst": head_burst,
            "tail_burst": tail_burst,
            "stats_map": {str(k): v for k, v in stats.items()}
        })
    except Exception as e:
        return jsonify({"ok": False, "error": f"連線或解析異常：{str(e)}"})

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<title>賓果盤中分析 ＆ QR產生器</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/qrcodejs/1.0.0/qrcode.min.js"></script>
<style>
:root{--bg:#0f1115;--card:#181c23;--bd:#2a303c;--tx:#f1f5f9;--mu:#94a3b8;--gold:#f59e0b;--red:#ef4444;--green:#10b981;--blue:#3b82f6}
*{box-sizing:border-box;margin:0;padding:0;font-family:-apple-system,BlinkMacSystemFont,"PingFang TC",sans-serif;-webkit-tap-highlight-color:transparent}
body{background:var(--bg);color:var(--tx);padding:env(safe-area-inset-top,8px) 10px 30px;max-width:540px;margin:0 auto;font-size:14px}
.hdr{display:flex;justify-content:space-between;align-items:center;padding:8px 0 10px;border-bottom:1px solid var(--bd);margin-bottom:10px}
.hdr h1{font-size:17px;color:var(--gold);letter-spacing:0.5px}
.btn-refresh{background:var(--gold);color:#000;border:none;border-radius:8px;padding:8px 12px;font-weight:bold;font-size:13px;cursor:pointer}
.btn-refresh:disabled{opacity:0.5}
.tabs{display:flex;background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:3px;margin-bottom:10px;gap:4px}
.tab{flex:1;padding:9px 4px;border:none;background:transparent;color:var(--mu);font-weight:bold;border-radius:7px;font-size:13px;cursor:pointer}
.tab.on{background:var(--blue);color:#fff}
.card{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:11px;margin-bottom:10px}
.card h2{font-size:14px;color:var(--gold);margin-bottom:8px;display:flex;justify-content:space-between;align-items:center}
.balls{display:flex;flex-wrap:wrap;gap:5px}
.ball{width:30px;height:30px;border-radius:50%;background:#252b36;border:1px solid #3b4252;display:flex;align-items:center;justify-content:center;font-weight:bold;font-size:13px}
.ball.sup{background:var(--red);color:#fff;border-color:var(--red)}
.ball.hot{border-color:var(--gold);color:var(--gold)}
.tag-list{display:flex;flex-wrap:wrap;gap:6px}
.tag{background:#222733;border:1px solid var(--bd);padding:4px 8px;border-radius:6px;font-size:12px}
.tag b{color:var(--gold)}
.tag.cold b{color:#38bdf8}
.row-ctrl{display:flex;align-items:center;gap:6px;margin-bottom:8px;flex-wrap:wrap}
select,input,textarea{background:#11141a;color:var(--tx);border:1px solid var(--bd);border-radius:8px;padding:7px 9px;font-size:13px}
.grid-btns{display:grid;grid-template-columns:repeat(5,1fr);gap:6px;margin-bottom:8px}
.qbtn{background:#222733;border:1px solid var(--bd);color:var(--tx);padding:9px 0;border-radius:8px;font-weight:bold;font-size:13px;cursor:pointer}
.qbtn.on{background:var(--gold);color:#000;border-color:var(--gold)}
.table-wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:12px;white-space:nowrap}
th,td{padding:5px 6px;border-bottom:1px solid var(--bd);text-align:left}
th{color:var(--mu)}
.hi{color:var(--red);font-weight:bold}
.combo-item{background:#12151c;border:1px solid var(--bd);border-radius:8px;padding:8px 10px;margin-bottom:6px;display:flex;justify-content:space-between;align-items:center}
.qr-grid{display:grid;grid-template-columns:repeat(2,1fr);gap:10px;margin-top:10px}
.qr-box{background:#fff;color:#000;border-radius:10px;padding:10px;text-align:center}
.qr-box canvas,.qr-box img{margin:0 auto!important;max-width:100%}
.qr-label{font-size:12px;font-weight:bold;margin-top:6px;color:#111}
.qr-sub{font-size:11px;color:#555}
.mu{color:var(--mu);font-size:12px}
.btn-pri{width:100%;background:var(--green);color:#000;border:none;border-radius:9px;padding:11px;font-weight:bold;font-size:14px;cursor:pointer;margin-top:6px}
.hidden{display:none}
</style>
</head>
<body>

<div class="hdr">
  <h1>🎯 賓果盤中 ＆ QR產生器</h1>
  <button class="btn-refresh" id="btnRef" onclick="loadLive()">🔄 抓取最新盤中</button>
</div>

<div class="tabs">
  <button class="tab on" id="tab1" onclick="swTab(1)">📊 即時盤中</button>
  <button class="tab" id="tab2" onclick="swTab(2)">💥 頭尾爆發</button>
  <button class="tab" id="tab3" onclick="swTab(3)">🎰 交疊 ＆ QR</button>
</div>

<div id="statusBar" class="mu" style="margin-bottom:8px;text-align:center;line-height:1.4">點擊右上角「抓取最新盤中」載入即時數據</div>

<div id="p1">
  <div class="card" id="cardLatest" style="display:none">
    <h2><span id="latTitle">最新期數</span><span class="mu" id="latMeta"></span></h2>
    <div class="balls" id="latBalls"></div>
    <div class="mu" style="margin-top:8px" id="latTrend"></div>
  </div>

  <div class="card" id="cardHotCold" style="display:none">
    <h2>🔥 連莊 / 全日熱門 / 高遺漏</h2>
    <div class="mu" style="margin-bottom:4px">尾盤連莊（≥2期）：</div>
    <div class="tag-list" id="streakList" style="margin-bottom:8px"></div>
    <div class="mu" style="margin-bottom:4px">全日熱門 TOP 8（開出/遺漏）：</div>
    <div class="tag-list" id="hotList" style="margin-bottom:8px"></div>
    <div class="mu" style="margin-bottom:4px">高遺漏回補 TOP 8（遺漏/開出）：</div>
    <div class="tag-list" id="missList"></div>
  </div>

  <div class="card" id="cardIntervals" style="display:none">
    <h2>
      <span>📊 近 X 期頭尾明細 (開出/遺漏)</span>
      <select id="selWinX" onchange="loadLive()">
        <option value="5">近 5 期</option>
        <option value="10" selected>近 10 期</option>
        <option value="20">近 20 期</option>
      </select>
    </h2>
    <div class="table-wrap" id="headTable"></div>
    <hr style="border:0;border-top:1px dashed var(--bd);margin:10px 0">
    <div class="table-wrap" id="tailTable"></div>
  </div>
</div>

<div id="p2" class="hidden">
  <div class="card">
    <h2>💥 單期同頭 ≥5 顆(次高) ＆ ≥6 顆(極端爆發)</h2>
    <p class="mu" style="margin-bottom:8px">掃描全開獎期數，統計各頭號單期群聚爆發次數、距今遺漏期數及爆後下期平均留球數。</p>
    <div class="table-wrap" id="burstHeadTable"><div class="mu">請先抓取盤中數據</div></div>
  </div>
  <div class="card">
    <h2>💥 單期同尾 ≥5 顆(次高) ＆ ≥6 顆(極端爆發)</h2>
    <div class="table-wrap" id="burstTailTable"><div class="mu">請先抓取盤中數據</div></div>
  </div>
</div>

<div id="p3" class="hidden">
  <div class="card">
    <h2>🎰 點選頭號或尾號 ➔ 自動冷熱加權交疊</h2>
    <div class="row-ctrl">
      <span class="mu">每組星數：</span>
      <select id="starSize" onchange="regenIfSelected()">
        <option value="4">4 星</option>
        <option value="5">5 星</option>
        <option value="6" selected>6 星 (推薦交疊)</option>
        <option value="7">7 星</option>
      </select>
      <span class="mu" style="margin-left:auto">規則：冷號最少、熱號高頻重疊</span>
    </div>

    <div class="mu" style="margin-bottom:4px">點選頭號區間（0頭～7頭）：</div>
    <div class="grid-btns" id="headBtns"></div>

    <div class="mu" style="margin-bottom:4px">點選尾號區間（0尾～9尾）：</div>
    <div class="grid-btns" id="tailBtns"></div>

    <div id="overlapMeta" class="mu" style="margin:6px 0;line-height:1.5"></div>
    <div id="comboList"></div>
  </div>

  <div class="card">
    <h2>📲 批次 QR Code 產生器（可直接供彩券行掃描）</h2>
    <div class="row-ctrl">
      <span class="mu">投注期數：</span>
      <select id="betPeriods">
        <option value="1" selected>1 期</option>
        <option value="2">2 期</option>
        <option value="3">3 期</option>
        <option value="5">5 期</option>
        <option value="10">10 期</option>
      </select>
      <span class="mu">倍數：</span>
      <select id="betMult">
        <option value="1" selected>1 倍 ($25)</option>
        <option value="2">2 倍 ($50)</option>
        <option value="4">4 倍 ($100)</option>
      </select>
    </div>
    <textarea id="manualCombos" rows="4" style="width:100%;margin-bottom:6px" placeholder="點選上方頭號/尾號將自動填入交疊組合，亦可手動輸入（每行一組，例如：60,61,62,65,68,69）"></textarea>
    <button class="btn-pri" onclick="renderQRCodes()">✨ 立即批次生成投注 QR Code</button>
    <div class="qr-grid" id="qrContainer"></div>
  </div>
</div>

<script>
let LIVE = null;
let curType = null, curDigit = null;

function swTab(n){
  [1,2,3].forEach(i=>{
    document.getElementById('p'+i).classList.toggle('hidden', i!==n);
    document.getElementById('tab'+i).classList.toggle('on', i===n);
  });
}

function initQuickButtons(){
  const hb = document.getElementById('headBtns');
  hb.innerHTML = [0,1,2,3,4,5,6,7].map(h=>`<button class="qbtn" id="hb_${h}" onclick="selectOverlap('HEAD',${h})">${h}頭</button>`).join('');
  const tb = document.getElementById('tailBtns');
  tb.innerHTML = [0,1,2,3,4,5,6,7,8,9].map(t=>`<button class="qbtn" id="tb_${t}" onclick="selectOverlap('TAIL',${t})">${t}尾</button>`).join('');
}

async function loadLive(){
  const btn = document.getElementById('btnRef');
  const st = document.getElementById('statusBar');
  const winX = document.getElementById('selWinX').value;
  btn.disabled = true;
  st.innerText = '⏳ 正在連線抓取最新開獎數據...';
  try{
    const res = await fetch('/api/live?x=' + winX);
    const data = await res.json();
    if(!data.ok){ st.innerText = '⚠️ ' + data.error; btn.disabled = false; return; }
    LIVE = data;
    if(data.source_mode === 'FALLBACK_RECENT'){
      st.innerHTML = `🌙 <b>休盤時段(00:00~07:05)</b>｜已自動載入前一日完整 <b>${data.total_periods} 期</b> 數據供研究`;
    }else{
      st.innerText = `✅ 已更新 (${data.updated_at}) ｜ 今日累計樣本：${data.total_periods} 期`;
    }
    renderAll();
    if(curType !== null) selectOverlap(curType, curDigit);
  }catch(e){
    st.innerText = '⚠️ 連線異常：' + e.message;
  }
  btn.disabled = false;
}

function pad2(n){ return String(n).padStart(2,'0'); }

function renderAll(){
  const d = LIVE;
  document.getElementById('cardLatest').style.display = 'block';
  document.getElementById('cardHotCold').style.display = 'block';
  document.getElementById('cardIntervals').style.display = 'block';

  document.getElementById('latTitle').innerText = `📌 第 ${d.latest.period} 期 (${d.latest.time})`;
  document.getElementById('latMeta').innerText = `超級號：${pad2(d.latest.super)}`;
  const hotSet = new Set(d.top_hits.map(x=>x.b));
  document.getElementById('latBalls').innerHTML = d.latest.numbers.map(n=>{
    const cls = n===d.latest.super ? 'ball sup' : (hotSet.has(n) ? 'ball hot' : 'ball');
    return `<div class="${cls}">${pad2(n)}</div>`;
  }).join('');
  document.getElementById('latTrend').innerText = `盤面結構：${d.latest.bs} ｜ ${d.latest.oe}（紅球為第20顆超級號，金框為熱門球）`;

  document.getElementById('streakList').innerHTML = d.streaks.length
    ? d.streaks.map(x=>`<span class="tag"><b>${pad2(x.ball)}</b> 連${x.streak}期 (開${x.hits})</span>`).join('')
    : '<span class="mu">最新一期無連續 ≥2 期之連莊球</span>';

  document.getElementById('hotList').innerHTML = d.top_hits.map(x=>`<span class="tag"><b>${pad2(x.b)}</b> (${x.hits}/${x.miss})</span>`).join('');
  document.getElementById('missList').innerHTML = d.top_miss.map(x=>`<span class="tag cold"><b>${pad2(x.b)}</b> (漏${x.miss}/開${x.hits})</span>`).join('');

  document.getElementById('headTable').innerHTML = `<table><tr><th>頭數</th><th>近${d.win_x}期</th><th>單球明細 (區間開出次數 / 當前遺漏期數)</th></tr>` +
    d.heads_detail.map(r=>`<tr><td><b>${r.digit}頭</b></td><td>${r.recent_count}顆</td><td>${r.balls.map(x=>`${pad2(x.b)}(${x.hits}/${x.miss})`).join(' ')}</td></tr>`).join('') + `</table>`;

  document.getElementById('tailTable').innerHTML = `<table><tr><th>尾數</th><th>近${d.win_x}期</th><th>單球明細 (區間開出次數 / 當前遺漏期數)</th></tr>` +
    d.tails_detail.map(r=>`<tr><td><b>${r.digit}尾</b></td><td>${r.recent_count}顆</td><td>${r.balls.map(x=>`${pad2(x.b)}(${x.hits}/${x.miss})`).join(' ')}</td></tr>`).join('') + `</table>`;

  const mkBurstTbl = (rows, unit) => `<table><tr><th>區間</th><th>≥5顆(次高)</th><th>≥6顆(極端)</th><th>距今遺漏(≥6)</th><th>爆後下期均開</th></tr>` +
    rows.map(r=>{
      const g6 = r.gap6 !== null ? `<span class="${r.gap6>=65?'hi':''}">${r.gap6} 期</span>` : `<span class="hi">樣本未出</span>`;
      const nxt = r.next_avg !== null ? `${r.next_avg} 顆` : '-';
      return `<tr><td><b>${r.digit}${unit}</b></td><td>${r.c5} 次</td><td class="${r.c6>0?'hi':''}">${r.c6} 次</td><td>${g6}</td><td>${nxt}</td></tr>`;
    }).join('') + `</table>`;

  document.getElementById('burstHeadTable').innerHTML = mkBurstTbl(d.head_burst, '頭');
  document.getElementById('burstTailTable').innerHTML = mkBurstTbl(d.tail_burst, '尾');
}

function regenIfSelected(){
  if(curType !== null) selectOverlap(curType, curDigit);
}

function selectOverlap(type, digit){
  curType = type; curDigit = digit;
  document.querySelectorAll('.qbtn').forEach(b=>b.classList.remove('on'));
  const btnId = (type==='HEAD'?'hb_':'tb_') + digit;
  const el = document.getElementById(btnId);
  if(el) el.classList.add('on');

  let pool = [];
  if(type==='HEAD'){
    if(digit===0) pool = [1,2,3,4,5,6,7,8,9];
    else if(digit===7) pool = [70,71,72,73,74,75,76,77,78,79,80];
    else for(let i=digit*10; i<(digit+1)*10; i++) pool.push(i);
  }else{
    for(let i=1; i<=80; i++) if(i%10===digit) pool.push(i);
  }

  const statsMap = LIVE ? LIVE.stats_map : {};
  const coldToHot = [...pool].sort((a,b)=>{
    const sa = statsMap[String(a)] || {hits:0, miss:0};
    const sb = statsMap[String(b)] || {hits:0, miss:0};
    if(sa.hits !== sb.hits) return sa.hits - sb.hits;
    if(sa.miss !== sb.miss) return sb.miss - sa.miss;
    return a - b;
  });

  const star = parseInt(document.getElementById('starSize').value);
  const combos = [];
  if(coldToHot.length <= star){
    combos.push([...coldToHot].sort((a,b)=>a-b));
  }else{
    const c1 = [...coldToHot.slice(0,2), ...coldToHot.slice(-(star-2))].sort((a,b)=>a-b);
    combos.push(c1);
    const active = coldToHot.slice(2);
    const m = active.length;
    if(m <= star){
      combos.push([...active].sort((a,b)=>a-b));
    }else{
      const step = m >= 8 ? 2 : 1;
      for(let s=0; s<m; s+=step){
        const win = [];
        for(let k=0; k<star; k++) win.push(active[(s+k)%m]);
        win.sort((a,b)=>a-b);
        const key = win.join(',');
        if(!combos.some(x=>x.join(',')===key)) combos.push(win);
      }
      const topHot = [...active.slice(-star)].sort((a,b)=>a-b);
      if(!combos.some(x=>x.join(',')===topHot.join(','))) combos.push(topHot);
    }
  }

  const freq = {};
  combos.forEach(c=>c.forEach(n=>{ freq[n] = (freq[n]||0) + 1; }));

  const label = `${digit}${type==='HEAD'?'頭':'尾'}`;
  const sortDesc = coldToHot.map(b=>{
    const h = statsMap[String(b)] ? statsMap[String(b)].hits : '-';
    return `${pad2(b)}(開${h}/組現${freq[b]||0}次)`;
  }).join(' → ');

  document.getElementById('overlapMeta').innerHTML =
    `<b>【${label} 冷→熱交疊分析】</b>${LIVE?'':'(尚未抓取盤中，暫依號序排列)'}<br>${sortDesc}`;

  document.getElementById('comboList').innerHTML = combos.map((c,idx)=>
    `<div class="combo-item"><span><b>第 ${idx+1} 組</b>：${c.map(pad2).join(' , ')}</span><span class="mu">${star}星</span></div>`
  ).join('');

  document.getElementById('manualCombos').value = combos.map(c=>c.map(pad2).join(',')).join('\n');
  renderQRCodes();
}

function renderQRCodes(){
  const raw = document.getElementById('manualCombos').value.trim();
  const box = document.getElementById('qrContainer');
  box.innerHTML = '';
  if(!raw) return;

  const periods = document.getElementById('betPeriods').value;
  const mult = document.getElementById('betMult').value;
  const lines = raw.split(/\n+/).map(l=>l.trim()).filter(Boolean);

  lines.forEach((line, idx)=>{
    const nums = line.split(/[\s,，、/]+/).map(x=>parseInt(x,10)).filter(n=>n>=1 && n<=80);
    const uniq = [...new Set(nums)].sort((a,b)=>a-b);
    if(uniq.length === 0) return;

    const star = uniq.length;
    const numStr = uniq.map(pad2).join(',');
    const qrPayload = `BINGO|S${star}|P${periods}|M${mult}|${numStr}`;

    const item = document.createElement('div');
    item.className = 'qr-box';
    const qrDiv = document.createElement('div');
    item.appendChild(qrDiv);

    const lbl = document.createElement('div');
    lbl.className = 'qr-label';
    lbl.innerText = `第 ${idx+1} 組｜${star}星 (${periods}期/${mult}倍)`;
    item.appendChild(lbl);

    const sub = document.createElement('div');
    sub.className = 'qr-sub';
    sub.innerText = uniq.map(pad2).join(' ');
    item.appendChild(sub);

    box.appendChild(item);
    new QRCode(qrDiv, { text: qrPayload, width: 135, height: 135, correctLevel: QRCode.CorrectLevel.M });
  });
}

initQuickButtons();
window.addEventListener('DOMContentLoaded', loadLive);
</script>
</body>
</html>
"""

with open("app-v3.py", "w", encoding="utf-8") as f:
    f.write(app_v3_code)

print("FILE_GENERATED: app-v3.py")
