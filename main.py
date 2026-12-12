import json
import os
from pathlib import Path
import xml.etree.ElementTree as ET
import urllib.parse
import urllib.request

GEMINI_KEY = os.environ["UAE_NEWS_AGEN"]
BUFFER_KEY = os.environ["BUFFER_API_KEY"]
BUFFER_X_ID = os.environ["BUFFER_X_CHANNEL_ID"]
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
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    for m in data.get("models", []):
        methods = m.get("supportedGenerationMethods", [])
        name = m.get("name", "")
        if "generateContent" in methods and ("flash" in name or "gemma" in name):
            return name
    return "models/gemini-2.0-flash"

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
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))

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
    with urllib.request.urlopen(req, timeout=30) as resp:
        result = json.loads(resp.read().decode("utf-8"))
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
        break

if __name__ == "__main__":
    main()
