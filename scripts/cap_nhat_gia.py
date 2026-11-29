"""Cập nhật dự phòng giá cà phê, hồ tiêu từ Sở Công Thương Đắk Lắk vào data.json.

Chạy mỗi sáng bằng GitHub Actions, không cần Claude. Chỉ ghi khi:
- bảng giá của Sở có ngày mới hơn dữ liệu đang có, và
- giá đọc được nằm trong khoảng ±25% so với giá gần nhất (tránh đọc sai).
"""
import json, re, sys, unicodedata, datetime as dt
import requests
from bs4 import BeautifulSoup

LIST_URL = "https://socongthuong.daklak.gov.vn/vi/news/thong-tin-gia-ca-thi-truong/"
VN = dt.timezone(dt.timedelta(hours=7))
UA = {"User-Agent": "Mozilla/5.0 (gia-nong-san updater; +https://github.com/tram20042001-stack/gia-nong-san)"}

def norm(s):
    return unicodedata.normalize("NFC", s)

def num(s):
    s = s.replace(".", "").replace(",", "").strip()
    return int(s) if s.isdigit() else None

def latest_article():
    html = requests.get(LIST_URL, headers=UA, timeout=30).text
    soup = BeautifulSoup(html, "html.parser")
    best = None
    for a in soup.find_all("a", href=True):
        t = norm(a.get_text(" ", strip=True))
        m = re.search(r"[Bb]ảng giá nông sản.*?(\d{1,2})/(\d{1,2})/(\d{4})", t)
        if not m:
            continue
        d, mo, y = map(int, m.groups())
        try:
            date = dt.date(y, mo, d)
        except ValueError:
            continue
        href = a["href"]
        if href.startswith("/"):
            href = "https://socongthuong.daklak.gov.vn" + href
        if not best or date > best[0]:
            best = (date, href)
    return best

PEPPER = [("Đắk Lắk", r"Đắk\s*L[ắăa]k"), ("Gia Lai", r"Gia\s*Lai"), ("Đắk Nông (Lâm Đồng)", r"Đắk\s*Nông"),
          ("Bà Rịa – Vũng Tàu (TP.HCM)", r"Bà\s*Rịa"), ("Bình Phước (Đồng Nai)", r"Bình\s*Phước")]
COFFEE = [("Đắk Lắk", r"Đắk\s*L[ắăa]k"), ("Gia Lai", r"Gia\s*Lai"), ("Đắk Nông cũ (Lâm Đồng)", r"Đắk\s*Nông"),
          ("Lâm Đồng", r"(?<!\()Lâm\s*Đồng(?!\))")]

def section(text, start_pat, stop_pats):
    m = re.search(start_pat, text, re.I)
    if not m:
        return ""
    rest = text[m.end():]
    end = len(rest)
    for p in stop_pats:
        n = re.search(p, rest, re.I)
        if n and n.start() < end:
            end = n.start()
    return rest[:end]

def read_rows(seg, regions):
    out = []
    lines = [l.strip() for l in seg.split("\n") if l.strip()]
    for name, pat in regions:
        for i, l in enumerate(lines):
            if re.match(pat, l):
                nums = [x for x in (re.fullmatch(r"[+-−]?\s*[\d.,]+", y) and y for y in lines[i + 1:i + 3]) if x]
                if not nums:
                    break
                v = num(nums[0].lstrip("+-− "))
                ch = None
                if len(nums) > 1:
                    sgn = -1 if nums[1].strip().startswith(("-", "−")) else 1
                    c = num(nums[1].lstrip("+-− "))
                    ch = sgn * c if c is not None else None
                if v:
                    out.append({"n": name, "v": v, "ch": ch})
                break
    return out

def update(item, date, regions, url, label):
    if not regions:
        return False, f"{item['id']}: không đọc được bảng"
    v = round(sum(r["v"] for r in regions) / len(regions) / 100) * 100
    last = item.get("cur", {}).get("v")
    if last and not (0.75 * last <= v <= 1.25 * last):
        return False, f"{item['id']}: bỏ qua, giá {v} lệch quá xa giá cũ {last}"
    if str(item.get("cur", {}).get("date", "")) >= date:
        return False, f"{item['id']}: đã có dữ liệu ngày {date}"
    vals = [r["v"] for r in regions]
    item["cur"] = {"v": v, "lo": min(vals), "hi": max(vals), "date": date}
    hist = [h for h in item.get("hist", []) if h.get("d") != date] + [{"d": date, "v": v}]
    item["hist"] = sorted(hist, key=lambda h: h["d"])[-400:]
    item["regions"] = regions
    item["note"] = "Cập nhật tự động từ bảng giá của Sở Công Thương Đắk Lắk."
    item["links"] = [{"t": f"Sở Công Thương Đắk Lắk – {label}", "u": url}]
    return True, f"{item['id']}: {v} ({date})"

def main(path="data.json"):
    data = json.load(open(path, encoding="utf-8"))
    art = latest_article()
    if not art:
        print("Không tìm thấy bài bảng giá mới."); return 0
    date, url = art
    print("Bài mới nhất:", date, url)
    html = requests.get(url, headers=UA, timeout=30).text
    text = norm(BeautifulSoup(html, "html.parser").get_text("\n"))
    label = f"Bảng giá nông sản ngày {date:%d/%m/%Y}"
    stops = [r"cà\s*phê", r"hồ\s*tiêu", r"điều", r"cao\s*su", r"sầu\s*riêng", r"thị\s*trường\s*thế\s*giới", r"tỷ\s*giá", r"bơ\b", r"mắc\s*ca", r"ca\s*cao"]
    pepper = read_rows(section(text, r"hồ\s*tiêu", [s for s in stops if "tiêu" not in s]), PEPPER)
    coffee = read_rows(section(text, r"cà\s*phê\s*nhân\s*xô", [s for s in stops if "phê" not in s]), COFFEE)
    by = {i["id"]: i for i in data["items"]}
    changed = False
    for iid, regs in (("ho-tieu", pepper), ("ca-phe", coffee)):
        if iid in by:
            ok, msg = update(by[iid], date.isoformat(), regs, url, label)
            print(msg)
            changed |= ok
    if changed:
        data["updatedAt"] = dt.datetime.now(VN).isoformat(timespec="seconds")
        json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
        print("Đã ghi data.json")
    return 0

if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
