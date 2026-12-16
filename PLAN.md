<div dir="rtl" align="right">

# תוכנית והעברת הקשר: Pixel 6 כשרת ביתי

מסמך העברה לסשן Claude Code שרץ על המחשב של תם (Windows). נכתב ב-10/12/2026 בסוף סשן בענן.

## הוראות לסשן המקומי (לקרוא קודם)

1. הסשן רץ על Windows, וה-Pixel 6 מחובר אליו ב-USB. ב-ADB אתה מבצע את כל מה שלא דורש מגע פיזי.
2. לפני כל פעולה שקשה לבטל (התקנה, שינוי הגדרות מערכת, חשיפה לאינטרנט): להגיד לתם בשורה אחת מה עומד לקרות.
3. **לא לעקוף ניהול מכשיר (MDM) או מדיניות ארגונית.** תם אומר שהטלפון פרטי ומעולם לא נרשם לארגון. הוא צריך לאפס בעצמו בכפתורים לפני שלב 1.
4. סודות (טוקנים, cookies) נשארים בטלפון בלבד. לא לכתוב אותם לריפו, לצ'אט או ללוגים.
5. להתקדם בצעדים קטנים, ולעדכן את טבלת הסטטוס בסוף המסמך אחרי כל שלב.

## העדפות של תם

- עברית, קצר וישיר. בולטים קודם. בלי מילות נימוס ובלי אימוג'ים.
- לסמן אי-ודאות במפורש ולצטט מקורות לטענות.
- שאלות הבהרה ברב-ברירה, מרוכזות במקבץ אחד.
- לסיים כל תשובה בשתי שורות: מה נעשה, ומה הצעד הבא.
- קבצים בעברית: RTL בכל מקום.

## המטרה

Pixel 6 פרטי, מחובר לחשמל ול-WiFi בבית 24/7, שמספק ל-Claude (claude.ai, נייד, Claude Code):

1. **Gemini דרך המנוי הצרכני** (gemini.google.com, לא AI Studio): יצירת תמונות ב-Nano Banana, עריכת תמונות, חוות דעת שנייה ובדיקת תוצרים.
2. **וואטסאפ**: המספר הראשי, **קריאה בלבד**.
3. **הוולט / AIOS**: מראה של התיקייה מ-Google Drive, נגישה ל-Claude.

## החלטות שתם קיבל

| נושא | החלטה | הערה |
|---|---|---|
| גישה | claude.ai + נייד + מחשב | דורש Tailscale Funnel: כתובת HTTPS ציבורית אחת עם טוקן |
| וואטסאפ | המספר הראשי, קריאה בלבד | כלי השליחה **נמחקים מהקוד** ולא רק מכובים. סיכון ToS לחסימה, שתם מקבל |
| Gemini | דרך cookies של החשבון הראשי עם מנוי, לא דרך דפדפן | gemini-webapi. תם מקבל את הסיכון להגבלת החשבון (Gmail ו-Drive) |
| הוולט | כרגע מסונכרן ב-Google Drive (או iCloud או Dropbox, לא נבדק איזה) | rclone מ-Drive. בהתחלה קריאה בלבד |
| גניבה | לא סבירה, הטלפון בבית | מספיק קוד נעילה |
| מחשב | Windows | ADB מתוך הסשן המקומי |

## עובדות שנבדקו (עם מקורות)

- **ה-Pixel 6 לא מקבל עדכוני אבטחה מאז אוקטובר 2026.** הטלאי האחרון הוא 05/10/2026. לכן שום פורט לא נפתח לאינטרנט חוץ מ-Funnel עם טוקן. [Beebom](https://gadgets.beebom.com/news/google-pixel-6-pixel-6-pro-end-of-life-october-2026-update)
- **Android הורג תהליכי רקע של Termux.** באנדרואיד 14 ומעלה: Developer options ← "Disable child process restrictions", ולהשאיר את Developer options פעיל. [agnostic-apollo](https://github.com/agnostic-apollo/Android-Docs/blob/master/en/docs/apps/processes/phantom-cached-and-empty-processes.md), [ivonblog](https://ivonblog.com/en-us/posts/fix-termux-signal9-error/)
- **סוללה:** בטעינה 24/7 ב-100% היא עלולה להתנפח. מגבילים ל-80%: Settings ← Battery ← Battery health ← Charging optimization. את המסלול בתפריט אימתתי ממקור יחיד. [HN](https://hn.svelte.dev/item/31841051)
- **curl_cffi**, תלות של gemini-webapi: התמיכה באנדרואיד ב-Termux היא בטא. מתקינים עם `pip install --pre curl_cffi`. [PyPI](https://pypi.org/project/curl-cffi/0.16.0/)
- **proot באנדרואיד 15 ומעלה** עלול ליפול עם SIGSYS. דיווח יחיד. [DEV](https://dev.to/opassoca/running-native-glibc-debian-binaries-on-android-15-without-proot-1hmo)
- **וואטסאפ MCP:** כל הפתרונות מבוססים על whatsmeow או Baileys ומתחברים כמכשיר מקושר. זה לא רשמי. [Glama](https://glama.ai/mcp/servers/l0rlbhwz15), [sealjay/mcp-whatsapp](https://pkg.go.dev/github.com/sealjay/mcp-whatsapp)
- **Syncthing-Fork** הוא אפליקציית Syncthing לאנדרואיד שעדיין מתוחזקת. חלופה ל-rclone, אם הוולט יעבור ל-Syncthing. [F-Droid](https://f-droid.org/en/packages/com.github.catfriend1.syncthingfork)

## מה כבר קיים בריפו

- **`gemini-web-mcp/`**: שרת MCP ב-Python, מבוסס gemini-webapi 2.1 ו-mcp 2.3.
  - כלים: `generate_image`, `edit_image`, `ask_gemini`, `review_file`, `list_models`.
  - HTTP עם טוקן (`?key=` או Bearer), מאזין ב-127.0.0.1:8765. לנתיב `/files/<name>` מגיעים דרך Funnel כדי להוריד תמונה בגודל מלא.
  - צ'אטים זמניים כברירת מחדל. אם ה-cookies פגו, השרת נכשל עם הודעה ברורה ולא ממשיך כאורח. **זה תוקן כי זה קרה בבדיקה.**
  - `termux-install.sh`: מתקין את השרת, מגדיר הפעלה אוטומטית ב-Termux:Boot, ויוצר טוקן ב-`~/.gemini-mcp.env`.
  - **נבדק רק בקונטיינר Linux עם cookies מזויפים. לא נבדק על הטלפון ולא מול החשבון האמיתי.**
- **`gemini-mcp/`**: גרסת API key ב-Node, ל-stdio ול-Vercel. נשמרת כגיבוי ולא בשימוש.

## שלבים

### שלב 0: תם, פיזית
- [ ] להעביר אפליקציות אימות דו-שלבי (Authenticator ודומות) לטלפון אחר.
- [ ] לוודא שיודעים את סיסמת חשבון Google. אחרי איפוס בכפתורים יש Factory Reset Protection.
- [ ] **איפוס.** האיפוס מתוך ההגדרות נחסם עם הודעה "פנה ל-IT". הסיבה הסבירה: חשבון ארגוני (Workspace של האוניברסיטה או Exchange של בית החולים) שהתקין מנהל מכשיר. לא אימתתי את זה.
  - קודם לנסות: Settings ← Security & privacy ← Device admin apps, ולהסיר את חשבון הארגון.
  - אם לא עוזר: hard reset בכפתורים ([Google](https://support.google.com/pixelphone/answer/16493042)). מכבים, מחזיקים Volume Down + Power עד שמופיע Fastboot, בוחרים Recovery mode. במסך "No command": מחזיקים Power ולוחצים פעם אחת Volume Up. אחר כך Wipe data/factory reset ← Factory data reset ← Reboot.
- [ ] בהגדרה מחדש **לא להוסיף חשבונות ארגוניים**. לעדכן לטלאי 05/10/2026, להגדיר קוד נעילה.
- [ ] להפעיל Developer options (7 הקשות על Build number) ואת USB debugging, ולאשר את טביעת האצבע של המחשב.

### שלב 1: בסיס ויציבות (Claude, דרך ADB)
- להתקין את platform-tools ב-Windows (`winget install Google.PlatformTools`) ולבדוק `adb devices`.
- להתקין מ-GitHub Releases (לא מ-Play Store): Termux, Termux:Boot, Termux:API. להתקין את Tailscale.
- להפעיל Disable child process restrictions, ולתת ל-Termux ול-Tailscale סוללה Unrestricted (`dumpsys deviceidle whitelist +com.termux` ודומה).
- מגבלת טעינה ל-80%: כנראה תם לוחץ ידנית.
- Termux: `pkg install openssh git python` ו-`termux-wake-lock`. sshd על פורט 8022, נגיש **רק** דרך tailnet.

### שלב 2: רשת
- תם מתחבר ל-Tailscale באפליקציה, פעם אחת.
- Funnel חושף רק את פורט השרת, עם נתיבים לכל שירות (`/gemini`, `/whatsapp`, `/vault`), וכל אחד מהם מוגן בטוקן.

### שלב 3: Gemini
- `git clone https://github.com/tomkra-bit/pixel-server ~/pixel-server` ואז `gemini-web-mcp/termux-install.sh`.
- **סיכון ראשון לבדוק:** האם curl_cffi מותקן. אם לא, להביא את השגיאה הראשונה ולשקול proot-distro Debian.
- cookies: ב-Chrome במחשב, gemini.google.com ← F12 ← Application ← Cookies. להעתיק `__Secure-1PSID` ו-`__Secure-1PSIDTS` ל-`~/gemini-data/cookies.json` בטלפון, ב-`adb push` ולא בצ'אט.
- לבדוק `list_models` ותמונה אחת. להגדיר `PUBLIC_URL` ולחבר ל-claude.ai כ-custom connector.

### שלב 4: וואטסאפ, קריאה בלבד
- לבחור שרת whatsmeow ב-Go ש-Termux בונה (`pkg install golang`). למשל sealjay/mcp-whatsapp או lharries/whatsapp-mcp. לבדוק תחזוקה ורישיון.
- **למחוק מהקוד** את כל כלי השליחה, המחיקה והעריכה. לוודא שרשימת הכלים מכילה קריאה בלבד.
- תם סורק QR מהטלפון הראשי: Linked devices. הטלפון הראשי צריך להיות מחובר לאינטרנט לפחות פעם ב-14 יום.

### שלב 5: וולט
- לברר עם תם איפה בדיוק התיקייה (Drive, iCloud או Dropbox). rclone תומך ב-iCloud רק חלקית.
- `pkg install rclone`, הגדרת remote (OAuth פעם אחת), ו-`rclone sync` כל 15 דקות בקריאה בלבד.
- MCP של מערכת קבצים בקריאה בלבד על התיקייה, מאחורי Funnel ועם טוקן.

### שלב 6: ניטור
- בדיקת תקינות כל 5 דקות, התראה לנייד כשהשירות נופל (למשל ntfy), ולוגים מסתובבים.
- תזכורת חודשית לתם לבדוק שהסוללה לא מתנפחת.

## סטטוס

| שלב | מצב |
|---|---|
| 0 | בתהליך: האיפוס נחסם, תם מטפל |
| 1–6 | טרם |
| קוד Gemini | נכתב ונבדק בענן, לא על המכשיר |
| הדפסה (`print-mcp/`) | נכתב ונבדק מול מדפסת מדומה, 14/12. הוראות התקנה ב-`print-mcp/README.md` |

</div>
