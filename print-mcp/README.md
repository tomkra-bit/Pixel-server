<div dir="rtl" align="right">

# print-mcp

שרת MCP שמדפיס על מדפסת הלייזר בבית (Xerox Phaser 3020) דרך ה-Wi-Fi. רץ ב-Termux על ה-Pixel, ונגיש ל-claude.ai, לנייד ול-Claude Code.

## איך זה עובד

- המדפסת מחוברת ל-Wi-Fi הביתי ותומכת ב-AirPrint, כלומר מקבלת עבודות IPP בפורמט Apple URF.
- Claude שולח PDF או תמונה. Ghostscript הופך אותם לתמונה בגווני אפור, והשרת שולח אותה למדפסת ב-IPP.
- לא צריך CUPS ולא צריך את הדרייבר של Xerox. השרת תמיד אורז את ה-URF בעצמו (sGray 8-bit), כי ה-URF של Ghostscript מסמן "device gray" והמדפסת דוחה אותו עם `URF ERROR - StImageInfo.ubColorSpace < 2` (קוד 11-1114).
- `printer_status` מציג גם את גרסת השרת ואת הפורמט שהוא שולח, כדי לוודא שהגרסה המעודכנת רצה.

## כלים

| כלי | מה עושה |
|---|---|
| `print_file` | מדפיס PDF או תמונה (URL, data URI או נתיב בטלפון). אפשר לבחור עמודים (`"1-3,5"`) ועותקים (1 עד 10) |
| `printer_status` | מצב המדפסת, תקלות (נייר, חסימה, טונר), רמת טונר והעבודות האחרונות |
| `cancel_job` | ביטול עבודה שעוד לא הסתיימה |

- A4, שחור-לבן, צד אחד. Word, מצגות ודפי אינטרנט: Claude ממיר קודם ל-PDF.
- מגבלה: עד 30 דפים לקריאה (עמודים כפול עותקים). משנים ב-`MAX_PAGES` ב-`~/.print-mcp.env`.
- Claude מדפיס רק כשתם מבקש.

## מה נבדק

- נבדק בקונטיינר Linux מול מדפסת IPP מדומה (cupsd): PDF, תמונה, בחירת עמודים, עותקים, מגבלת דפים, שגיאה כשהמדפסת כבויה, טוקן, ונתיב `/print/mcp`.
- קובץ ה-URF שהשרת אורז בעצמו נבדק מול הפענוח שלו, פיקסל אחר פיקסל.
- **לא נבדק מול ה-Phaser 3020 האמיתית ולא על הטלפון.** הבדיקה הראשונה שם: `server.py --check`.

## התקנה (לסשן Claude Code במחשב)

הסדר חשוב. כל צעד שמשנה משהו במכשיר: להגיד לתם בשורה אחת לפני.

### 1. המדפסת ל-Wi-Fi

- הכי קל מהמחשב של נטלי, שהמדפסת מחוברת אליו ב-USB: Xerox Easy Wireless Setup מאתר התמיכה של Xerox ל-Phaser 3020. התוכנה מבקשת חיבור USB זמני.
- או WPS: לוחצים WPS בראוטר, ותוך 2 דקות WPS במדפסת.
- המדפסת תומכת ב-Wi-Fi 2.4GHz בלבד (מודול "2.4 GHz Wireless LAN" במדריך).
- להדפיס דף תצורה (Configuration Report) מהמדפסת כדי לקבל כתובת IP. כדאי לקבע אותה בראוטר (DHCP reservation). את זה תם עושה, כי זה הראוטר שלו.
- לבדוק מהמחשב: `http://<ip>` פותח את CentreWare. ב-Properties ← Protocols לוודא ש-IPP ו-AirPrint פעילים.
- **המחשב של נטלי:** להוסיף את המדפסת כמדפסת רשת (Settings ← Printers ← Add device), כדי שנטלי תמשיך להדפיס. לפי המדריך ייתכן שה-USB לא עובד יחד עם ה-Wi-Fi.

### 2. גישה ל-Termux ב-Pixel

לבדוק מה זמין מהמחשב הזה, לפי הסדר:
- `ssh` לפורט 8022 של ה-Pixel דרך Tailscale, אם Tailscale מותקן במחשב.
- `adb` עם הטלפון מחובר ב-USB (`winget install Google.PlatformTools`).
- אם אין אף אחד: תם מריץ את הפקודות ב-Termux בטלפון, ו-Claude מכתיב.

### 3. התקנה ב-Termux

</div>

```bash
cd ~/pixel-server 2>/dev/null || git clone https://github.com/tomkra-bit/pixel-server ~/pixel-server && cd ~/pixel-server
git fetch origin && git checkout print-mcp   # until the PR is merged into main
~/pixel-server/print-mcp/termux-install.sh <printer-ip>
cd ~/pixel-server/print-mcp && (. ~/.print-mcp.env && .venv/bin/python server.py --check)
```

<div dir="rtl" align="right">

- `--check` מדבר עם המדפסת ולא מדפיס. אמור להחזיר את הדגם, את המצב ו-`image/urf`.
- אם `pick_format` נכשל: להעתיק את רשימת הפורמטים מהשגיאה. לבדוק ב-CentreWare ש-AirPrint פעיל, ולבדוק אם יש עדכון קושחה.
- דף ניסיון אחד, רק אחרי שתם אומר שאפשר:

</div>

```bash
(. ~/.print-mcp.env && .venv/bin/python -c "import server; print(server.print_file('/path/to/test.pdf'))")
```

<div dir="rtl" align="right">

### 4. חשיפה דרך Funnel

- השרת מאזין ב-`127.0.0.1:8766`, עם טוקן משלו ב-`~/.print-mcp.env`.
- **לבדוק קודם איך הוואטסאפ חשוף היום** (הוא עובד ב-claude.ai), ולהוסיף את `/print` באותה דרך. לא להחליף או לשבור את הנתיבים הקיימים.
- השרת מקבל גם `/mcp` וגם `/print/mcp`, כך שזה עובד בין אם Funnel מוריד את הקידומת ובין אם לא.
- לבדוק: בלי `key` מקבלים 401, ועם `key` מקבלים את שלושת הכלים.

### 5. חיבור ל-Claude

- claude.ai ← Settings ← Connectors ← Add custom connector.
- הכתובת: `https://<pixel>.<tailnet>.ts.net/print/mcp?key=<MCP_AUTH_TOKEN>`. את הטוקן תם מעתיק מהטלפון. לא לכתוב אותו בצ'אט, בריפו או בלוגים.
- הפעלה מחדש של הטלפון, ולבדוק ש-`printer_status` עדיין עונה (Termux:Boot).

</div>
