import json
import os
from pathlib import Path
import xml.etree.ElementTree as ET
import urllib.parse
import urllib.request
import urllib.error

GEMINI_KEY = os.environ["UAE_NEWS_AGEN"].strip()
BUFFER_KEY = os.environ["BUFFER_API_KEY"].strip()
BUFFER_X_ID = os.environ["BUFFER_X_CHANNEL_ID"].strip()
STATE_FILE = Path("posted.json")

RSS_QUERY = urllib.parse.quote("الإمارات إنجاز OR مبادرة OR تقنية OR اقتصاد")
RSS_URL = urllib.parse.urlunparse((
    "https",
    ".".join(["news", "google", "com"]),
    "/rss/search",
    "",
    f"q={RSS_QUERY}&hl=ar&gl=AE&ceid=AE:ar",
    ""
))

def load_posted():
    if STATE_FILE.exists():
        return set(json.loads(STATE_FILE.read_text(encoding="utf-8")))
    return set()

def save_posted(links):
    STATE_FILE.write_text(
        json.dumps(sorted(links)[-300:], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

def fetch_news():
    req = urllib.request.Request(RSS_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        root = ET.fromstring(resp.read())
    items = []
    for item in root.findall("./channel/item")[:10]:
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        if title and link:
            items.append((title, link))
    return items

def get_available_model():
    models_url = urllib.parse.urlunparse((
        "https",
        ".".join(["generativelanguage", "googleapis", "com"]),
        "/v1beta/models",
        "",
        "",
        ""
    ))
    req = urllib.request.Request(models_url, headers={"x-goog-api-key": GEMINI_KEY})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"خطأ في مفتاح Gemini: {e.read().decode('utf-8')}")

    available = [
        m.get("name", "")
        for m in data.get("models", [])
        if "generateContent" in m.get("supportedGenerationMethods", [])
    ]
    preferred = [
        "models/gemini-2.5-flash",
        "models/gemini-2.0-flash",
        "models/gemini-2.0-flash-lite",
        "models/gemini-1.5-flash",
    ]
    for p in preferred:
        if p in available:
            return p
    for name in available:
        if "flash" in name and "audio" not in name and "image" not in name and "tts" not in name:
            return name
    return available[0]

def generate_x_post(title):
    prompt = f"""
أنت كاتب محتوى محترف متخصص في أخبار الإمارات الإيجابية لمنصة إكس (X).
إذا كان الخبر سلبياً (حادث، جريمة، وفاة، أزمة)، أرجع الكلمة SKIP فقط دون أي نص آخر.
إذا كان إيجابياً، اكتب تغريدة عربية جذابة ومختصرة (أقل من 240 حرفاً) بدون روابط خارجية، وبنفس أسلوب الأمثلة المرفقة:

أمثلة على الأسلوب المطلوب:
1. "إنجاز إماراتي جديد يرسخ مكانة الدولة في صدارة الابتكار العالمي.. خطوة ملهمة نحو المستقبل. #الإمارات"
2. "من أبوظبي إلى العالم، مشاريع الاستدامة تتحول إلى واقع ملموس يصنع الفارق للأجيال القادمة. #استدامة"
3. "رؤية طموحة واستثمار مستمر في العقول الشابة؛ هكذا تصنع الإمارات نموذجها التنموي الفريد. #دبي"
4. "تطور تقني متسارع يعزز جودة الحياة ويجعل من مدننا وجهة أولى للمبدعين ورواد الأعمال. #تقنية"
5. "كل مبادرة جديدة هي رسالة أمل وعمل دؤوب نحو الريادة والتميز في شتى القطاعات. #إنجاز"

الخبر: {title}
"""
    model_name = get_available_model()
    print(f"النموذج المستخدم: {model_name}")
    url = urllib.parse.urlunparse((
        "https",
        ".".join(["generativelanguage", "googleapis", "com"]),
        f"/v1beta/{model_name}:generateContent",
        "",
        "",
        ""
    ))
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}]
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

    text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
    if text.upper() == "SKIP" or not text:
        return None
    return text

def send_to_buffer(text, channel_id):
    mutation = """
    mutation CreatePost($text: String!, $channelId: ID!) {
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
    body = json.dumps(
        {
            "query": mutation,
            "variables": {"text": text, "channelId": channel_id},
        }
    ).encode("utf-8")
    buffer_api = urllib.parse.urlunparse((
        "https",
        ".".join(["api", "buffer", "com"]),
        "/graphql",
        "",
        "",
        ""
    ))
    req = urllib.request.Request(
        buffer_api,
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
    posted = load_posted()
    for title, link in fetch_news():
        if link in posted:
            continue
        tweet = generate_x_post(title)
        posted.add(link)
        save_posted(posted)
        if not tweet:
            continue
        send_to_buffer(tweet[:275], BUFFER_X_ID)
        print("تم إرسال التغريدة بنجاح إلى Buffer!")
        break

if __name__ == "__main__":
    main()
