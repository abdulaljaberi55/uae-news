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

# توقيت الإمارات (GMT+4)
UAE_TZ = timezone(timedelta(hours=4))

def build_google_rss_url(query_text):
    encoded_q = urllib.parse.quote(query_text)
    return urllib.parse.urlunparse((
        "https",
        ".".join(["news", "google", "com"]),
        "/rss/search",
        "",
        f"q={encoded_q}&hl=ar&gl=AE&ceid=AE:ar",
        ""
    ))

UAE_RSS_URL = build_google_rss_url("(الإمارات إنجاز OR مبادرة OR تقنية OR اقتصاد) when:1d")
FED_RSS_URL = build_google_rss_url("(الفيدرالي الأمريكي سعر الفائدة) when:1d")

DEFAULT_EXAMPLES = [
    "إنجاز إماراتي جديد يرسخ مكانة الدولة في صدارة الابتكار العالمي.. خطوة ملهمة نحو المستقبل. #الإمارات",
    "من أبوظبي إلى العالم، مشاريع الاستدامة تتحول إلى واقع ملموس يصنع الفارق للأجيال القادمة. #استدامة",
    "رؤية طموحة واستثمار مستمر في العقول الشابة؛ هكذا تصنع الإمارات نموذجها التنموي الفريد. #دبي",
    "تطور تقني متسارع يعزز جودة الحياة ويجعل من مدننا وجهة أولى للمبدعين ورواد الأعمال. #تقنية",
]


def load_memory():
    if STATE_FILE.exists():
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return {"links": data, "topics": [], "tweets": [], "market_slots": []}
        return {
            "links": data.get("links", []),
            "topics": data.get("topics", []),
            "tweets": data.get("tweets", []),
            "market_slots": data.get("market_slots", []),
        }
    return {"links": [], "topics": [], "tweets": [], "market_slots": []}


def save_memory(memory):
    clean_memory = {
        "links": memory["links"][-300:],
        "topics": memory["topics"][-40:],
        "tweets": memory["tweets"][-10:],
        "market_slots": memory.get("market_slots", [])[-14:],
    }
    STATE_FILE.write_text(
        json.dumps(clean_memory, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def fetch_yahoo_price(symbol):
    url = urllib.parse.urlunparse((
        "https",
        ".".join(["query1", "finance", "yahoo", "com"]),
        f"/v8/finance/chart/{symbol}",
        "",
        "interval=1d&range=1d",
        ""
    ))
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    meta = data["chart"]["result"][0]["meta"]
    return float(meta["regularMarketPrice"])


def get_uae_market_snapshot():
    try:
        gold_ounce_usd = fetch_yahoo_price("GC=F")
        brent_usd = fetch_yahoo_price("BZ=F")

        # الأونصة = 31.1035 جرام | الدولار = 3.6725 درهم إماراتي
        gram_24_aed = (gold_ounce_usd / 31.1035) * 3.6725
        gram_21_aed = gram_24_aed * (21 / 24)
        gram_18_aed = gram_24_aed * (18 / 24)

        return {
            "gold_21": round(gram_21_aed, 2),
            "gold_18": round(gram_18_aed, 2),
            "brent": round(brent_usd, 2),
        }
    except Exception as e:
        print(f"تعذر جلب أسعار السوق: {e}")
        return None


def clean_html(raw_html):
    text = html.unescape(raw_html or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def fetch_rss(rss_url, limit=10):
    req = urllib.request.Request(rss_url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        root = ET.fromstring(resp.read())

    items = []
    now = datetime.now(timezone.utc)

    for item in root.findall("./channel/item")[:limit]:
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        summary = clean_html(item.findtext("description") or "")
        pub_date_str = (item.findtext("pubDate") or "").strip()

        pub_dt = datetime.min.replace(tzinfo=timezone.utc)
        if pub_date_str:
            try:
                pub_dt = parsedate_to_datetime(pub_date_str)
                if (now - pub_dt).total_seconds() > 86400:
                    continue
            except Exception:
                pass

        if title and link:
            items.append((pub_dt, title, summary, link))

    items.sort(key=lambda x: x[0], reverse=True)
    return [{"title": t, "summary": s, "link": l} for _, t, s, l in items]


def ask_gemini(prompt):
    model_name = "models/gemini-3.5-flash-lite"
    url = urllib.parse.urlunparse((
        "https",
        ".".join(["generativelanguage", "googleapis", "com"]),
        f"/v1beta/{model_name}:generateContent",
        "",
        "",
        ""
    ))
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": GEMINI_KEY,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"تفاصيل خطأ Gemini API: {e.read().decode('utf-8')}")

    raw_text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
    raw_text = re.sub(r"^```json\s*|\s*```$", "", raw_text).strip()
    return json.loads(raw_text)


def generate_combined_market_post(period_label, market_data, fed_news_list):
    """دمج أسعار الذهب والنفط مع خبر الفيدرالي (إن وجد) في تغريدة واحدة."""
    fed_block = "لا توجد أخبار جديدة مهمة للفيدرالي اليوم."
    if fed_news_list:
        fed_items = [f"- {item['title']}" for item in fed_news_list[:4]]
        fed_block = "\n".join(fed_items)

    prompt = f"""
أنت محلل اقتصادي تكتب النشرة {period_label} لمتابعين في دولة الإمارات على منصة إكس (X) و Threads.

المعطيات الدقيقة (التزم بالأرقام كما هي دون تغيير):
- الفترة: النشرة {period_label}
- سعر جرام الذهب عيار 21 في الإمارات: {market_data['gold_21']} درهم
- سعر جرام الذهب عيار 18 في الإمارات: {market_data['gold_18']} درهم
- سعر خام برنت: {market_data['brent']} دولار

عناوين أخبار الفيدرالي الأمريكي المتاحة اليوم:
{fed_block}

المطلوب:
1. اكتب تغريدة واحدة مرتبة وجذابة (أقل من 255 حرفاً) تبدأ بعنوان قصير مثل: "📊 النشرة الاقتصادية {period_label} | الإمارات".
2. اعرض أسعار الذهب (عيار 21 و 18 بالدرهم) وسعر خام برنت بوضوح في نقاط سريعة.
3. راجع عناوين الفيدرالي الأمريكي: إذا كان هناك خبر فعلي عن قرار رفع أو خفض الفائدة أو تصريح رسمي مؤثر، أضفه في سطر مختصر جداً في نهاية التغريدة. أما إذا كانت مجرد تحليلات مكررة أو لا يوجد خبر مهم، فتجاهل الفيدرالي تماماً ولا تذكره.
4. أضف وسمين مناسبين مثل #الإمارات #الذهب.

أجب بصيغة JSON حصراً:
{{"post": "نص التغريدة هنا"}}
"""
    res = ask_gemini(prompt)
    return (res.get("post") or "").strip()


def select_and_generate_news_post(candidates, recent_topics, recent_tweets):
    examples_to_use = recent_tweets[-5:] if len(recent_tweets) >= 3 else DEFAULT_EXAMPLES
    examples_block = "\n".join(f'{i+1}. "{ex}"' for i, ex in enumerate(examples_to_use))
    topics_block = "\n".join(f"- {t}" for t in recent_topics[-25:]) or "لا يوجد مواضيع سابقة."

    news_list_block = ""
    for idx, item in enumerate(candidates):
        news_list_block += f"[{idx}] العنوان: {item['title']}\nالملخص: {item['summary']}\n\n"

    prompt = f"""
أنت رئيس تحرير وكاتب محتوى محترف متخصص في أخبار الإمارات الإيجابية لمنصات التواصل (X و Threads).

المهمة:
1. راجع قائمة الأخبار المرشحة أدناه.
2. استبعد أي خبر سلبي (حوادث، جرائم، وفيات، أزمات).
3. استبعد أي خبر يتحدث عن نفس الموضوع الموجود في قائمة "المواضيع المنشورة سابقاً".
4. اختر الخبر الإيجابي الأكثر أهمية وتأثيراً وابتكاراً من القائمة.
5. صُغ منشوراً عربياً جذاباً وغنياً بالمعلومة (أقل من 240 حرفاً) بدون روابط خارجية.

المواضيع المنشورة سابقاً:
{topics_block}

أمثلة للأسلوب:
{examples_block}

قائمة الأخبار المرشحة:
{news_list_block}

أجب بصيغة JSON حصراً:
{{
  "selected_index": 0,
  "tweet": "نص المنشور هنا"
}}
إذا لم تجد خبراً مناسباً، أرجع:
{{
  "selected_index": -1,
  "tweet": ""
}}
"""
    return ask_gemini(prompt)


def get_buffer_graphql_url():
    return urllib.parse.urlunparse((
        "https",
        ".".join(["api", "buffer", "com"]),
        "/graphql",
        "",
        "",
        ""
    ))


def send_to_buffer(text, channel_id):
    mutation = """
    mutation CreatePost($text: String!, $channelId: ChannelId!) {
      createPost(input: {
        text: $text
        channelId: $channelId
        schedulingType: automatic
        mode: addToQueue
      }) {
        ... on PostActionSuccess {
          post { id text status }
        }
        ... on MutationError {
          message
        }
      }
    }
    """
    body = json.dumps({
        "query": mutation,
        "variables": {"text": text, "channelId": channel_id},
    }).encode("utf-8")

    req = urllib.request.Request(
        get_buffer_graphql_url(),
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {BUFFER_KEY}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            result = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"تفاصيل خطأ Buffer API: {e.read().decode('utf-8')}")

    if "errors" in result:
        raise RuntimeError(result["errors"])
    payload = result["data"]["createPost"]
    if "message" in payload:
        raise RuntimeError(payload["message"])


def publish_everywhere(text, memory, link="", topic=""):
