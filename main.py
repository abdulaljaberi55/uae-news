import base64
import html
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

GEMINI_KEY = os.environ["UAE_NEWS_AGEN"].strip()
BUFFER_KEY = os.environ["BUFFER_API_KEY"].strip()
BUFFER_X_ID = os.environ["BUFFER_X_CHANNEL_ID"].strip()
STATE_FILE = Path("posted.json")

RSS_QUERY = urllib.parse.quote("(الإمارات إنجاز OR مبادرة OR تقنية OR اقتصاد) when:1d")
RSS_URL = urllib.parse.urlunparse((
    "https",
    ".".join(["news", "google", "com"]),
    "/rss/search",
    "",
    f"q={RSS_QUERY}&hl=ar&gl=AE&ceid=AE:ar",
    ""
))

DEFAULT_EXAMPLES = [
    "إنجاز إماراتي جديد يرسخ مكانة الدولة في صدارة الابتكار العالمي.. خطوة ملهمة نحو المستقبل. #الإمارات",
    "من أبوظبي إلى العالم، مشاريع الاستدامة تتحول إلى واقع ملموس يصنع الفارق للأجيال القادمة. #استدامة",
    "رؤية طموحة واستثمار مستمر في العقول الشابة؛ هكذا تصنع الإمارات نموذجها التنموي الفريد. #دبي",
    "تطور تقني متسارع يعزز جودة الحياة ويجعل من مدننا وجهة أولى للمبدعين ورواد الأعمال. #تقنية",
    "كل مبادرة جديدة هي رسالة أمل وعمل دؤوب نحو الريادة والتميز في شتى القطاعات. #إنجاز",
]


def load_memory():
    if STATE_FILE.exists():
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return {"links": data, "topics": [], "tweets": []}
        return {
            "links": data.get("links", []),
            "topics": data.get("topics", []),
            "tweets": data.get("tweets", []),
        }
    return {"links": [], "topics": [], "tweets": []}


def save_memory(memory):
    clean_memory = {
        "links": memory["links"][-300:],
        "topics": memory["topics"][-40:],
        "tweets": memory["tweets"][-10:],
    }
    STATE_FILE.write_text(
        json.dumps(clean_memory, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def clean_html(raw_html):
    text = html.unescape(raw_html or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def fetch_news():
    req = urllib.request.Request(RSS_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        root = ET.fromstring(resp.read())

    items = []
    now = datetime.now(timezone.utc)

    for item in root.findall("./channel/item")[:15]:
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


def select_and_generate_tweet(candidates, recent_topics, recent_tweets):
    examples_to_use = recent_tweets[-5:] if len(recent_tweets) >= 3 else DEFAULT_EXAMPLES
    examples_block = "\n".join(f'{i+1}. "{ex}"' for i, ex in enumerate(examples_to_use))
    topics_block = "\n".join(f"- {t}" for t in recent_topics[-25:]) or "لا يوجد مواضيع سابقة."

    news_list_block = ""
    for idx, item in enumerate(candidates):
        news_list_block += f"[{idx}] العنوان: {item['title']}\nالملخص: {item['summary']}\n\n"

    prompt = f"""
أنت رئيس تحرير وكاتب محتوى محترف متخصص في أخبار الإمارات الإيجابية لمنصة إكس (X).

المهمة:
1. راجع قائمة الأخبار المرشحة أدناه.
2. استبعد أي خبر سلبي (حوادث، جرائم، وفيات، أزمات).
3. استبعد أي خبر يتحدث عن نفس الموضوع أو الحدث الموجود في قائمة "المواضيع المنشورة سابقاً" (حتى لو اختلفت صياغة العنوان أو الصحيفة).
4. اختر الخبر الإيجابي الأكثر أهمية وتأثيراً وابتكاراً من القائمة.
5. صُغ تغريدة عربية جذابة وغنية بالمعلومة (أقل من 240 حرفاً) بدون روابط خارجية، وبنفس روح الأمثلة المرفقة.

المواضيع المنشورة سابقاً (تجنب تكرارها):
{topics_block}

أمثلة للأسلوب المطلوب:
{examples_block}

قائمة الأخبار المرشحة:
{news_list_block}

أجب بصيغة JSON حصراً دون أي نص إضافي خارج القوسين، بالشكل التالي:
{{
  "selected_index": 0,
  "tweet": "نص التغريدة هنا"
}}
إذا لم تجد أي خبر مناسب أو كانت جميعها مكررة أو سلبية، أرجع:
{{
  "selected_index": -1,
  "tweet": ""
}}
"""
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


def decode_google_news_url(google_url):
    try:
        parsed = urllib.parse.urlparse(google_url)
        parts = parsed.path.split("/")
        if "articles" not in parts:
            return google_url
        token = parts[parts.index("articles") + 1]

        article_page_url = urllib.parse.urlunparse((
            "https",
            ".".join(["news", "google", "com"]),
            f"/rss/articles/{token}",
            "",
            "",
            ""
        ))
        req = urllib.request.Request(article_page_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            page_html = resp.read().decode("utf-8", errors="ignore")

        ts_match = re.search(r'data-n-a-ts="(\d+)"', page_html)
        sg_match = re.search(r'data-n-a-sg="([^"]+)"', page_html)
        if not ts_match or not sg_match:
            return google_url

        ts, sg = ts_match.group(1), sg_match.group(1)
        inner_req = json.dumps([
            "garturlreq",
            [["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1, None, None, None, None, None, 0, 1],
             "X", "X", 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0],
            token, int(ts), sg
        ])
        outer_req = json.dumps([[["Fbv4je", inner_req, None, "generic"]]])
        post_data = urllib.parse.urlencode({"f.req": outer_req}).encode("utf-8")

        batch_url = urllib.parse.urlunparse((
            "https",
            ".".join(["news", "google", "com"]),
            "/_/DotsSplashUi/data/batchexecute",
            "",
            "",
            ""
        ))
        batch_req = urllib.request.Request(
            batch_url,
            data=post_data,
            headers={
                "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
                "User-Agent": "Mozilla/5.0",
            },
        )
        with urllib.request.urlopen(batch_req, timeout=15) as resp:
            batch_text = resp.read().decode("utf-8", errors="ignore")

        url_match = re.search(r'https?://[^"\\]+', batch_text.split("garturlres")[1])
        if url_match:
            return url_match.group(0)
    except Exception:
        pass
    return google_url


def extract_article_image(google_news_link):
    try:
        real_url = decode_google_news_url(google_news_link)
        req = urllib.request.Request(
            real_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "text/html,application/xhtml+xml",
            },
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            page_html = resp.read(300000).decode("utf-8", errors="ignore")

        patterns = [
            r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
            r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']',
        ]
        for pattern in patterns:
            match = re.search(pattern, page_html, re.IGNORECASE)
            if match:
                img_url = html.unescape(match.group(1).strip())
                if img_url.startswith("//"):
                    img_url = "https:" + img_url
                if img_url.startswith("http") and not any(
                    bad in img_url.lower() for bad in ["logo", "default", "placeholder", "icon"]
                ):
                    return img_url
    except Exception as e:
        print(f"تعذر استخراج صورة الخبر: {e}")
    return None


def get_buffer_graphql_url():
    return urllib.parse.urlunparse((
        "https",
        ".".join(["api", "buffer", "com"]),
        "/graphql",
        "",
        "",
        ""
    ))


def get_buffer_org_id():
    query = "query { account { organizations { id } } }"
    req = urllib.request.Request(
        get_buffer_graphql_url(),
        data=json.dumps({"query": query}).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {BUFFER_KEY}",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    orgs = data.get("data", {}).get("account", {}).get("organizations", [])
