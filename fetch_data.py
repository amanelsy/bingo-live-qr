import json
import re
import datetime
import requests
from bs4 import BeautifulSoup

def main():
    url = "https://lotto.auzo.tw/bingobingo.php"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    resp = requests.get(url, headers=headers, timeout=20)
    resp.encoding = "utf-8"
    soup = BeautifulSoup(resp.text, "html.parser")

    draws = []
    # 解析開獎表格列
    for tr in soup.find_all("tr"):
        tds = [td.get_text(" ", strip=True) for td in tr.find_all(["td", "th"])]
        if len(tds) < 2:
            continue
        # 尋找 9 碼期號（例如 115071234）
        period_match = re.search(r"\b(\d{9})\b", tds[0])
        if not period_match:
            continue
        period = period_match.group(1)

        # 尋找時間（HH:MM）
        time_match = re.search(r"\b(\d{2}:\d{2})\b", " ".join(tds[:3]))
        draw_time = time_match.group(1) if time_match else ""

        # 提取 01~80 的 20 顆開獎號碼
        nums = []
        for token in re.findall(r"\b\d{1,2}\b", " ".join(tds[1:])):
            n = int(token)
            if 1 <= n <= 80 and n not in nums:
                nums.append(n)
            if len(nums) == 20:
                break

        if len(nums) == 20:
            # 尋找超級獎號（若有）
            super_num = None
            full_text = " ".join(tds)
            sp_match = re.search(r"超級[^\d]*(\d{1,2})", full_text)
            if sp_match:
                super_num = int(sp_match.group(1))
            else:
                super_num = nums[-1]

            draws.append({
                "period": period,
                "time": draw_time,
                "numbers": sorted(nums),
                "raw_numbers": nums,
                "super": super_num
            })

    # 依期號由新到舊排序並去重
    seen = set()
    unique_draws = []
    for d in sorted(draws, key=lambda x: x["period"], reverse=True):
        if d["period"] not in seen:
            seen.add(d["period"])
            unique_draws.append(d)

    tz_tw = datetime.timezone(datetime.timedelta(hours=8))
    now_str = datetime.datetime.now(tz_tw).strftime("%Y-%m-%d %H:%M:%S")

    output = {
        "updated_at": now_str,
        "count": len(unique_draws),
        "draws": unique_draws
    }

    with open("bingo_data.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"成功更新 {len(unique_draws)} 期資料，更新時間：{now_str}")

if __name__ == "__main__":
    main()ㄌ
