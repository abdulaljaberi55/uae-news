import html
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

GEMINI_KEY = os.environ["UAE_NEWS_AGEN"].strip()
BUFFER_KEY = os.environ["BUFFER_API_KEY"].strip()
BUFFER_X_ID = os.environ["BUFFER_X_CHANNEL_ID"].strip()
BUFFER_THREADS_ID = os.environ.get("BUFFER_THREADS_CHANNEL_ID", "").strip()
STATE_FILE = Path("posted.json")
UAE_TZ = timezone(timedelta(hours=4))

def rss_url(q):
    return urllib.parse.urlunparse((
        "https",
        ".".join(["news", "google", "com"]),
        "/rss/search",
        "",
        f"q={urllib.parse.quote(q)}&hl=ar&gl=AE&ceid=AE:ar",
        ""
    ))

UAE_RSS = rss_url("(الإمارات إنجاز OR مبادرة OR تقنية OR اقتصاد) when:1d")
FED_RSS = rss_url("(الفيدرالي الأمريكي سعر الفائدة) when:1d")

EXAMPLES = [
    "إنجاز إماراتي جديد يرسخ مكانة الدولة في صدارة الابتكار العالمي.. خطوة ملهمة نحو المستقبل. #الإمارات",
    "من أبوظبي إلى العالم، مشاريع الاستدامة تتحول إلى واقع ملموس يصنع الفارق للأجيال القادمة. #استدامة",
    "رؤية طموحة واستثمار مستمر في العقول الشابة؛ هكذا تصنع الإمارات نموذجها التنموي الفريد. #دبي",
]

def load_mem():
    if STATE_FILE.exists():
        d = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if isinstance(d, list):
            return {"links": d, "topics": [], "tweets": [], "market_slots": []}
        return {k: d.get(k, []) for k in ("links", "topics", "tweets", "market_slots")}
    return {"links": [], "topics": [], "tweets": [], "market_slots": []}

def save_mem(m):
    clean = {
        "links": m["links"][-300:],
        "topics": m["topics"][-40:],
        "tweets": m["tweets"][-10:],
        "market_slots": m["market_slots"][-14:],
    }
    STATE_FILE.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")

def get_price(symbol):
    url = urllib.parse.urlunparse((
        "https",
        ".".join(["query1", "finance", "yahoo", "com"]),
        f"/v8/finance/chart/{symbol}",
        "",
        "interval=1d&range=1d",
        ""
    ))
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return float(json.loads(r.read().decode("utf-8"))["chart"]["result"][0]["meta"]["regularMarketPrice"])

def get_market():
    try:
        gold_oz = get_price("GC=F")
        brent = get_price("BZ=F")
        g24 = (gold_oz / 31.1035) * 3.6725
        return {"g21": round(g24 * 21 / 24, 2), "g18": round(g24 * 18 / 24, 2), "brent": round(brent, 2)}
    except Exception as e:
        print(f"خطأ أسعار السوق: {e}")
        return None

def fetch_rss(url, limit=12):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        root = ET.fromstring(r.read())
    items, now = [], datetime.now(timezone.utc)
    for item in root.findall("./channel/item")[:limit]:
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        desc = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(item.findtext("description") or ""))).strip()
        pub = (item.findtext("pubDate") or "").strip()
        dt = datetime.min.replace(tzinfo=timezone.utc)
        if pub:
            try:
                dt = parsedate_to_datetime(pub)
                if (now - dt).total_seconds() > 86400:
                    continue
            except Exception:
                pass
        if title and link:
            items.append((dt, title, desc, link))
    items.sort(key=lambda x: x[0], reverse=True)
    return [{"title": t, "summary": s, "link": l} for _, t, s, l in items]

def ask_gemini(prompt):
    url = urllib.parse.urlunparse((
        "https",
        ".".join(["generativelanguage", "googleapis", "com"]),
        "/v1beta/models/gemini-3.5-flash-lite:generateContent",
        "",
        "",
        ""
    ))
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "x-goog-api-key": GEMINI_KEY})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            txt = json.loads(r.read().decode("utf-8"))["candidates"][0]["content"]["parts"][0]["text"].strip()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Gemini Error: {e.read().decode('utf-8')}")
    return json.loads(re.sub(r"^```json\s*|\s*```$", "", txt).strip())

def send_buffer(text, channel_id, max_len=275):
    q = "mutation($t:String!,$c:ChannelId!){createPost(input:{text:$t,channelId:$c,schedulingType:automatic,mode:addToQueue}){... on PostActionSuccess{post{id}}... on MutationError{message}}}"
    body = json.dumps({"query": q, "variables": {"t": text[:max_len], "c": channel_id}}).encode("utf-8")
    url = urllib.parse.urlunparse(("https", ".".join(["api", "buffer", "com"]), "/graphql", "", "", ""))
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "Authorization": f"Bearer {BUFFER_KEY}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            res = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Buffer Error: {e.read().decode('utf-8')}")
    if "errors" in res:
        raise RuntimeError(res["errors"])
    if "message" in res["data"]["createPost"]:
        raise RuntimeError(res["data"]["createPost"]["message"])

def get_threads_channel_id():
    q = "query { account { organizations { channels { id service name } } } }"
    url = urllib.parse.urlunparse(("https", ".".join(["api", "buffer", "com"]), "/graphql", "", "", ""))
    req = urllib.request.Request(
        url,
        data=json.dumps({"query": q}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {BUFFER_KEY}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode("utf-8"))
        for org in data.get("data", {}).get("account", {}).get("organizations", []):
            for ch in org.get("channels", []):
                if "thread" in (ch.get("service") or "").lower():
                    return ch["id"]
    except Exception as e:
        print(f"تعذر البحث التلقائي عن قناة Threads: {e}")
    return BUFFER_THREADS_ID

def publish_all(text):
    send_buffer(text, BUFFER_X_ID, max_len=275)
    print("تم الإرسال إلى X بنجاح.")

    threads_id = get_threads_channel_id()
    if threads_id:
        try:
            send_buffer(text, threads_id, max_len=490)
            print("تم الإرسال إلى Threads بنجاح.")
        except Exception as e:
            print(f"تنبيه: تعذر الإرسال إلى Threads ({e}) - سيستمر حفظ الذاكرة.")

def main():
    mem = load_mem()
    now_uae = datetime.now(UAE_TZ)
    today = now_uae.strftime("%Y-%m-%d")
    hr = now_uae.hour

    slot, label = None, None
    if 8 <= hr < 11:
        slot, label = f"{today}_AM", "الصباحية"
    elif 20 <= hr < 23:
        slot, label = f"{today}_PM", "المسائية"

    if slot and slot not in mem["market_slots"]:
        mkt = get_market()
        if mkt:
            fed = "\n".join(f"- {x['title']}" for x in fetch_rss(FED_RSS, 4)) or "لا جديد"
            p = f"اكتب تغريدة عربية جذابة ومختصرة (أقل من 250 حرفاً) بعنوان '📊 النشرة الاقتصادية {label} | الإمارات' تتضمن: الذهب عيار 21: {mkt['g21']} درهم، الذهب عيار 18: {mkt['g18']} درهم، خام برنت: {mkt['brent']} دولار. راجع أخبار الفيدرالي التالية وأضفها في سطر مختصر فقط إذا كان هناك قرار رسمي برفع أو خفض الفائدة وإلا تجاهلها: {fed}. أضف #الإمارات #الذهب. أجب بـ JSON فقط: {{\"post\":\"...\"}}"
            post = ask_gemini(p).get("post", "").strip()
            if post:
                publish_all(post)
                mem["market_slots"].append(slot)
                mem["tweets"].append(post[:275])
                save_mem(mem)
                print(f"تم نشر النشرة الاقتصادية {label} بنجاح على المنصتين!")
                return

    seen = set(mem["links"])
    cands = [x for x in fetch_rss(UAE_RSS, 15) if x["link"] not in seen]
    if not cands:
        print("لا توجد أخبار جديدة.")
        return

    ex_txt = "\n".join(mem["tweets"][-5:] if len(mem["tweets"]) >= 3 else EXAMPLES)
    top_txt = "\n".join(mem["topics"][-25:]) or "لا يوجد"
    news_txt = "\n".join(f"[{i}] {x['title']} | {x['summary']}" for i, x in enumerate(cands))
    p = f"اختر أهم خبر إماراتي إيجابي غير مكرر من القائمة (تجنب الحوادث والأزمات والمواضيع السابقة: {top_txt}) وصغ تغريدة جذابة أقل من 240 حرفاً بدون روابط بأسلوب: {ex_txt}.\nالأخبار:\n{news_txt}\nأجب بـ JSON فقط: {{\"idx\":0,\"tweet\":\"...\"}} أو idx:-1 إذا لم يناسب."
    res = ask_gemini(p)
    idx, tweet = res.get("idx", -1), res.get("tweet", "").strip()
    if idx < 0 or idx >= len(cands) or not tweet:
        print("لم يتم العثور على خبر مناسب في هذه الدورة.")
        return

    chosen = cands[idx]
    publish_all(tweet)
    mem["links"].append(chosen["link"])
    mem["topics"].append(chosen["title"])
    mem["tweets"].append(tweet[:275])
    save_mem(mem)
    print(f"تم نشر الخبر بنجاح على المنصتين: {chosen['title']}")

if __name__ == "__main__":
    main()
