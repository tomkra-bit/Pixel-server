<div dir="rtl" align="right">

# gemini-mcp

שרת MCP שמחבר את Claude ל-Gemini ול-Nano Banana. קוד אחד, שני מצבים: מקומי (stdio) ומרוחק (HTTP על Vercel).

## כלים

| כלי | מה עושה |
|---|---|
| `gemini_ask` | שאלה ל-Gemini, אופציונלית עם Google Search ומקורות |
| `gemini_analyze_file` | PDF/תמונה/אודיו/וידאו → תשובה. מעל 15MB עובר דרך Files API |
| `generate_image` | טקסט → תמונה (Nano Banana; `pro: true` ל-Pro) |
| `edit_image` | עריכה/שילוב של עד 14 תמונות לפי הוראה |
| `list_models` | מזהי המודלים הזמינים למפתח שלך |

במצב מקומי תמונות נשמרות ב-`~/Pictures/gemini-mcp` (או `GEMINI_OUTPUT_DIR`), וקבצים מתקבלים כנתיב. במצב מרוחק — רק URL או data URI, והתמונה חוזרת inline.

## משתני סביבה

| משתנה | ברירת מחדל |
|---|---|
| `GEMINI_API_KEY` | חובה |
| `GEMINI_TEXT_MODEL` | `gemini-3.1-pro-preview` |
| `GEMINI_IMAGE_MODEL` | `gemini-3.1-flash-image` |
| `GEMINI_IMAGE_MODEL_PRO` | `gemini-3-pro-image` |
| `MCP_AUTH_TOKEN` | חובה במצב מרוחק, 24+ תווים |

## התקנה מקומית

</div>

```bash
cd gemini-mcp && npm install
# Claude Code:
claude mcp add gemini --scope user -e GEMINI_API_KEY=YOUR_KEY -- node /ABS/PATH/gemini-mcp/src/stdio.js
```

<div dir="rtl" align="right">

Claude Desktop — להוסיף ל-`claude_desktop_config.json`:

</div>

```json
{
  "mcpServers": {
    "gemini": {
      "command": "node",
      "args": ["/ABS/PATH/gemini-mcp/src/stdio.js"],
      "env": { "GEMINI_API_KEY": "YOUR_KEY" }
    }
  }
}
```

<div dir="rtl" align="right">

## מרוחק (claude.ai + נייד)

1. Deploy ל-Vercel, ולהגדיר בפרויקט `GEMINI_API_KEY` ו-`MCP_AUTH_TOKEN` (ליצור: `openssl rand -hex 24`).
2. ב-claude.ai: Settings → Connectors → Add custom connector, עם הכתובת:
   `https://<project>.vercel.app/mcp?key=<MCP_AUTH_TOKEN>`

הטוקן ב-URL הוא ההגנה היחידה — מי שמחזיק בכתובת משתמש במכסת ה-Gemini שלך. לא לשתף.

</div>
