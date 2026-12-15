import html
import json
import os
import re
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
BUFFER_THREADS_ID = os.environ.get("BUFFER_THREADS_CHANNEL_ID", "").strip()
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


def select_and_generate_post(candidates, recent_topics, recent_tweets):
    examples_to_use = recent_tweets[-5:] if len(recent_tweets) >= 3 else DEFAULT_EXAMPLES
    examples_block = "\n".join(f'{i+1}. "{ex}"' for i, ex in enumerate(examples_to_use))
    topics_block = "\n".join(f"- {t}" for t in recent_topics[-25:]) or "لا يوجد مواضيع سابقة."

    news_list_block = ""
    for idx, item in enumerate(candidates):
        news_list_block += f"[{idx}] العنوان: {item['title']}\nالملخص: {item['summary']}\n\n"

    prompt = f"""
أنت رئيس تحرير وكاتب محتوى محترف متخصص في أخبار الإمارات الإيجابية لمنصات التواصل الاجتماعي (X و Threads).

المهمة:
1. راجع قائمة الأخبار المرشحة أدناه.
2. استبعد أي خبر سلبي (حوادث، جرائم، وفيات، أزمات).
3. استبعد أي خبر يتحدث عن نفس الموضوع أو الحدث الموجود في قائمة "المواضيع المنشورة سابقاً" (حتى لو اختلفت صياغة العنوان أو الصحيفة).
4. اختر الخبر الإيجابي الأكثر أهمية وتأثيراً وابتكاراً من القائمة.
5. صُغ منشوراً عربياً جذاباً وغنياً بالمعلومة (أقل من 240 حرفاً) بدون روابط خارجية، وبنفس روح الأمثلة المرفقة.

المواضيع المنشورة سابقاً (تجنب تكرارها):
{topics_block}

أمثلة للأسلوب المطلوب:
{examples_block}

قائمة الأخبار المرشحة:
{news_list_block}

أجب بصيغة JSON حصراً دون أي نص إضافي خارج القوسين، بالشكل التالي:
{{
  "selected_index": 0,
  "tweet": "نص المنشور هنا"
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
    variables = {"text": text, "channelId": channel_id}
    body = json.dumps({"query": mutation, "variables": variables}).encode("utf-8")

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


def main():
    memory = load_memory()
    posted_links = set(memory["links"])

    candidates = [item for item in fetch_news() if item["link"] not in posted_links]
    if not candidates:
        print("لا توجد أخبار جديدة غير منشورة حالياً.")
        return

    decision = select_and_generate_post(candidates, memory["topics"], memory["tweets"])
    idx = decision.get("selected_index", -1)
    post_text = (decision.get("tweet") or "").strip()

    if idx < 0 or idx >= len(candidates) or not post_text:
        print("لم يجد الوكيل خبراً مناسباً أو غير مكرر في هذه الدورة.")
        return

    chosen = candidates[idx]
    print(f"تم اختيار الخبر الأبرز: {chosen['title']}")

    final_x_post = post_text[:275]
    send_to_buffer(final_x_post, BUFFER_X_ID)
    print("تم إرسال المنشور إلى X بنجاح.")

    if BUFFER_THREADS_ID:
        send_to_buffer(post_text[:490], BUFFER_THREADS_ID)
        print("تم إرسال المنشور إلى Threads بنجاح.")

    memory["links"].append(chosen["link"])
    memory["topics"].append(chosen["title"])
    memory["tweets"].append(final_x_post)
    save_memory(memory)

    print("تم تحديث الذاكرة بنجاح!")


if __name__ == "__main__":
    main()
