import json
import re
import datetime
import requests
from bs4 import BeautifulSoup

URLS = [
    "https://lotto.auzo.tw/bingobingo.php",
    "https://www.pilio.idv.tw/bingo/list.asp"
]

def parse_html(html_text):
    soup = BeautifulSoup(html_text, "html.parser")
    draws = []
    seen = set()
    for tr in soup.find_all("tr"):
        row_full = tr.get_text(" ", strip=True)
        period_match = re.search(r"\b(\d{9})\b", row_full)
        if not period_match:
            continue
        period = period_match.group(1)
        if period in seen:
            continue

        time_match = re.search(r"\b(\d{2}:\d{2})\b", row_full)
        draw_time = time_match.group(1) if time_match else "--:--"

        cleaned = re.sub(r"\b\d{9}\b", " ", row_full)
        cleaned = re.sub(r"\b\d{2}:\d{2}\b", " ", cleaned)
        nums = [int(n) for n in re.findall(r"\b(0[1-9]|[1-7][0-9]|80)\b", cleaned)]

        if len(nums) >= 20:
            seen.add(period)
            ball_20 = nums[:20]
            draws.append({
                "period": period,
                "time": draw_time,
                "numbers": sorted(ball_20),
                "raw_numbers": ball_20,
                "super": ball_20[-1]
            })
    return sorted(draws, key=lambda x: x["period"], reverse=True)

def main():
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    }
    unique_draws = []
    for url in URLS:
        try:
            resp = requests.get(url, headers=headers, timeout=20)
            resp.encoding = resp.apparent_encoding or "utf-8"
            unique_draws = parse_html(resp.text)
            if len(unique_draws) > 0:
                print(f"成功從 {url} 取得 {len(unique_draws)} 期資料")
                break
        except Exception as e:
            print(f"來源 {url} 失敗：{e}")

    if not unique_draws:
        raise RuntimeError("所有來源皆無法取得開獎資料")

    tz_tw = datetime.timezone(datetime.timedelta(hours=8))
    now_str = datetime.datetime.now(tz_tw).strftime("%Y-%m-%d %H:%M:%S")

    output = {
        "updated_at": now_str,
        "count": len(unique_draws),
        "draws": unique_draws[:203]
    }

    with open("bingo_data.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

if __name__ == "__main__":
    main()
