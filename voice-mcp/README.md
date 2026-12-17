<div dir="rtl" align="right">

# voice-mcp

תם מקליט לעצמו הודעה קולית בוואטסאפ, בצ'אט "הודעה לעצמי". השרת הזה ב-Pixel מוצא אותה, מתמלל אותה בעברית על הטלפון עצמו, ושומר רק את הטקסט. Claude קורא את התמלול והופך אותו למשימות שתם מאשר.

## איך זה עובד

- כל 2 דקות השרת שואל את ה-WhatsApp MCP שכבר רץ בבית (קריאה בלבד) אם יש הודעה קולית חדשה של תם בצ'אט שלו עם עצמו. הודעות של אחרים לא נקראות.
- ההקלטה יורדת דרך `download_media`, ffmpeg ממיר אותה, ו-whisper.cpp מתמלל עם [המודל העברי של ivrit.ai](https://huggingface.co/ivrit-ai/whisper-large-v3-turbo-ggml) (whisper-large-v3-turbo, Apache-2.0).
- **שום דבר לא יוצא מהבית.** אין שירות תמלול בענן. קובץ השמע נמחק אחרי התמלול, ונשאר רק הטקסט ב-`~/voice-data/voice.db`.
- התמלול רץ בעדיפות נמוכה (`nice`), כדי שהמדפסת ושאר השרתים לא יאטו.
- אפשר פוש "הקלטה אחת תומללה" דרך ntfy, בלי תוכן ההקלטה (עלולים להיות בה פרטי מטופלים), ולא בין 20:00 ל-07:00.

## כלים

| כלי | מה עושה |
|---|---|
| `voice_notes` | התמלולים: חדשים (ברירת מחדל), ממתינים או נכשלו, או כולם |
| `mark_voice_notes_handled` | מסמן הקלטות שכבר הפכו למשימות |
| `retry_voice_note` | מנסה שוב הקלטה שנכשלה |
| `voice_status` | בדיקה אחרונה, תור, שגיאות, מודל ומהירות התמלול |
| `check_voice_notes_now` | בודק עכשיו בלי לחכות 2 דקות |

## מה נבדק

- נבדק בקונטיינר Linux מול WhatsApp MCP מדומה, שמחקה את פורמט הטקסט של השרת האמיתי (נבדק מולו ב-17/12): מציאת הודעות קוליות, דילוג על טקסט, תמונות והודעות של אחרים, דפדוף, הורדה, המרה, שמירה, טוקן, נתיב `/voice/mcp`, שעות שקט ופוש.
- whisper.cpp v1.9.6 נבנה כאן ונבדקו הדגלים שלו. **התמלול עצמו לא נבדק עם המודל**, כי אי אפשר להוריד אותו לקונטיינר. **לא נבדק על הטלפון, ואין נתונים על המהירות ב-Pixel 6.** הבדיקה הראשונה שם: `--once`.

## התקנה (לסשן Claude Code שמחובר ל-Pixel)

כל צעד שמשנה משהו במכשיר: להגיד לתם בשורה אחת לפני. ההתקנה מורידה בערך 1.6GB, אז רק ב-Wi-Fi.

### 1. התקנה ב-Termux

</div>

```bash
cd ~/pixel-server && git status --short          # local edits? tell Tom before going on
git fetch origin voice-mcp && git checkout origin/voice-mcp -- voice-mcp   # adds only this folder; print-mcp keeps running
~/pixel-server/voice-mcp/termux-install.sh
```

<div dir="rtl" align="right">

- הפקודה מביאה רק את התיקייה `voice-mcp` ולא מחליפה branch, כדי לא לעצור את שרת המדפסת.
- בניית whisper.cpp לוקחת כמה דקות. אם היא נכשלת: להביא את השגיאה הראשונה.

### 2. חיבור ל-WhatsApp MCP

- למצוא איך ה-WhatsApp MCP רץ בטלפון: הכתובת המקומית שלו (למשל `http://127.0.0.1:<port>/mcp`) והטוקן שלו.
- לכתוב אותם ב-`~/.voice-mcp.env` (`WA_MCP_URL`, `WA_MCP_TOKEN`). את הטוקן אפשר לשים גם ב-URL כ-`?key=`. **לא בצ'אט, לא בריפו ולא בלוגים.**

### 3. בדיקה ראשונה

</div>

```bash
cd ~/pixel-server/voice-mcp
(. ~/.voice-mcp.env && .venv/bin/python server.py --check)
```

<div dir="rtl" align="right">

- `--check` לא מתמלל כלום. הוא מראה אם whisper, המודל ו-ffmpeg קיימים, ובאיזה צ'אט השרת מסתכל.
- תם שולח לעצמו הודעה קולית קצרה (10 עד 20 שניות), ואז:

</div>

```bash
(. ~/.voice-mcp.env && .venv/bin/python server.py --once)
```

<div dir="rtl" align="right">

- `--once` מוריד ומתמלל את ההקלטות החדשות, ומדפיס את הטקסט ואת המהירות ("Xs audio in Ys"). לשלוח לתם את המהירות, **בלי** לשלוח את הטקסט לשום מקום אחר.
- אם כתוב `0 voice note(s)`: למצוא את הצ'אט של תם עם עצמו ב-`list_chats` (ייתכן שהוא מופיע כ-`...@lid`), ולכתוב את ה-JID שלו ב-`VOICE_CHAT_JIDS`.
- **אם זה איטי מדי** (יותר מפי 3 מאורך ההקלטה): לנסות `WHISPER_THREADS=6`, או מודל מכווץ. את whisper-quantize בונים עם `cmake --build ~/whisper.cpp/build --target whisper-quantize`, ואז מריצים `whisper-quantize <model> <out> q5_0` ומעדכנים את `WHISPER_MODEL`. לשאול את תם לפני כל מעבר לענן.

### 4. הפעלה, Funnel וחיבור ל-Claude

- להפעיל עכשיו בלי reboot: `sh ~/.termux/boot/30-voice-mcp &`.
- השרת מאזין ב-`127.0.0.1:8768`, עם טוקן משלו ב-`~/.voice-mcp.env`. להוסיף ב-Funnel את `/voice` באותה דרך שבה חשופים `/whatsapp` ו-`/print`, בלי לשבור את הנתיבים הקיימים.
- לבדוק: בלי `key` מקבלים 401, ועם `key` מקבלים את חמשת הכלים.
- claude.ai ← Settings ← Connectors ← Add custom connector. הכתובת: `https://<pixel>.<tailnet>.ts.net/voice/mcp?key=<MCP_AUTH_TOKEN>`. את הטוקן תם מעתיק מהטלפון.

### 5. פוש (אחרי ש-ntfy רץ)

- אין מה להגדיר: השרת קורא את `NTFY_URL`, `NTFY_TOKEN` ו-`NTFY_TOPIC` מ-`~/.notify.env` של `notify/` בכל שליחה, כך שהטוקן לא מועתק. אחרי שה-ntfy עובד, להפעיל מחדש את השרת ולבדוק ש-`voice_status` מראה `Push: on`.

</div>
