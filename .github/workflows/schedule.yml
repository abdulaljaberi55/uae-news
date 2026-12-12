name: UAE Positive News Bot

on:
  schedule:
    - cron: '0 */3 * * *'
  workflow_dispatch:

permissions:
  contents: write

jobs:
  run-bot:
    runs-on: ubuntu-latest
    steps:
      - name: سحب ملفات المستودع
        uses: actions/checkout@v4

      - name: إعداد بيئة بايثون
        uses: actions/setup-python@v5
        with:
          python-version: '3.11'

      - name: تشغيل البوت ونشر الأخبار
        env:
          UAE_NEWS_AGEN: ${{ secrets.UAE_NEWS_AGEN }}
          BUFFER_API_KEY: ${{ secrets.BUFFER_API_KEY }}
          BUFFER_X_CHANNEL_ID: ${{ secrets.BUFFER_X_CHANNEL_ID }}
        run: python main.py

      - name: حفظ سجل الأخبار المنشورة
        run: |
          git config user.name "github-actions[bot]"
          git config user.email "github-actions[bot]@https://github.com"
          git add posted.json
          git diff --staged --quiet || git commit -m "تحديث سجل الأخبار المنشورة"
          git push
