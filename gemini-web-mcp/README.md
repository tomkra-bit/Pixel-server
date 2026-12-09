<div dir="rtl" align="right">

# gemini-web-mcp

שרת MCP ל-Gemini דרך **המנוי הצרכני** (gemini.google.com), עם ה-cookies של החשבון. רץ 24/7 על ה-Pixel ב-Termux, ונגיש ל-claude.ai, לנייד ול-Claude Code.

## כלים

| כלי | מה עושה |
|---|---|
| `generate_image` | Nano Banana: טקסט → תמונה. יחס מימדים וסגנון כותבים בתוך הפרומפט |
| `edit_image` | עריכה/שילוב של תמונות (URL, data URI או נתיב בטלפון) |
| `ask_gemini` | חוות דעת שנייה. `deep_think` לחשיבה מורחבת |
| `review_file` | Gemini בודק תוצר (PDF/תמונה/טקסט) ומחזיר רשימת תיקונים |
| `list_models` | המודלים הזמינים במנוי |

- צ'אטים זמניים כברירת מחדל: לא מופיעים בהיסטוריה של Gemini. ב-`keep_in_history` אפשר לשמור.
- תמונות מגיעות ל-Claude בתצוגה מוקטנת. המקור המלא נשמר ב-`~/gemini-data/images`, ויש קישור להורדה.
- אם ה-cookies פגו, השרת נכשל עם הודעה ברורה. הוא לא ממשיך כאורח.

## התקנה ב-Termux

</div>

```bash
git clone https://github.com/tomkra-bit/pixel-server ~/pixel-server && ~/pixel-server/gemini-web-mcp/termux-install.sh
```

<div dir="rtl" align="right">

## Cookies

ב-Chrome במחשב: gemini.google.com → F12 → Application → Cookies → `https://gemini.google.com`. מעתיקים את `__Secure-1PSID` ואת `__Secure-1PSIDTS` לקובץ `~/gemini-data/cookies.json`:

</div>

```json
{"__Secure-1PSID": "...", "__Secure-1PSIDTS": "..."}
```

<div dir="rtl" align="right">

הספרייה מחדשת את `1PSIDTS` לבד. **לא להתנתק מ-Google ב-Chrome**, כי ההתנתקות מבטלת גם את ה-cookies האלה.

## חיבור ל-Claude

הכתובת: `https://<pixel>.<tailnet>.ts.net/mcp?key=<MCP_AUTH_TOKEN>`, דרך Tailscale Funnel. ב-claude.ai: Settings → Connectors → Add custom connector.

## סיכונים

- גישה אוטומטית לא רשמית לשירות צרכני. החשבון הראשי עלול להיות מוגבל, כולל Gmail ו-Drive.
- ה-cookies שקולים לסיסמה. הם נשמרים רק בטלפון.
- התמיכה של curl_cffi באנדרואיד היא בטא. אם ההתקנה נכשלת: proot-distro Debian.

</div>
