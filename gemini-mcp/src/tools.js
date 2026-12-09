import { GoogleGenAI } from "@google/genai";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import fs from "node:fs/promises";
import path from "node:path";
import os from "node:os";

// Model IDs change often — override with env vars, verify with the list_models tool.
const TEXT_MODEL = process.env.GEMINI_TEXT_MODEL || "gemini-3.1-pro-preview";
const IMAGE_MODEL = process.env.GEMINI_IMAGE_MODEL || "gemini-3.1-flash-image";
const IMAGE_MODEL_PRO = process.env.GEMINI_IMAGE_MODEL_PRO || "gemini-3-pro-image";

const MIME = {
  ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
  ".gif": "image/gif", ".heic": "image/heic", ".pdf": "application/pdf", ".txt": "text/plain",
  ".md": "text/markdown", ".html": "text/html", ".csv": "text/csv",
  ".mp3": "audio/mpeg", ".wav": "audio/wav", ".mp4": "video/mp4",
};

/** @param {{ mode: "local" | "remote" }} opts */
export function createServer({ mode }) {
  const apiKey = process.env.GEMINI_API_KEY;
  if (!apiKey) throw new Error("GEMINI_API_KEY is not set");
  const ai = new GoogleGenAI({ apiKey });
  const local = mode === "local";
  const outDir = process.env.GEMINI_OUTPUT_DIR || path.join(os.homedir(), "Pictures", "gemini-mcp");

  const server = new McpServer({ name: "gemini", version: "1.0.0" });

  // ---- helpers ----
  async function loadSource(src) {
    // Accepts: http(s) URL, data: URI, or (local mode only) a file path.
    if (src.startsWith("data:")) {
      const [, mimeType, data] = src.match(/^data:([^;]+);base64,(.*)$/s) || [];
      if (!data) throw new Error("Invalid data URI");
      return { mimeType, data: Buffer.from(data, "base64") };
    }
    if (/^https?:\/\//.test(src)) {
      const r = await fetch(src);
      if (!r.ok) throw new Error(`Fetch failed ${r.status}: ${src}`);
      const mimeType = (r.headers.get("content-type") || "").split(";")[0] ||
        MIME[path.extname(new URL(src).pathname).toLowerCase()] || "application/octet-stream";
      return { mimeType, data: Buffer.from(await r.arrayBuffer()) };
    }
    if (!local) throw new Error("Remote mode accepts only URLs or data: URIs, not file paths");
    const p = src.replace(/^~(?=$|\/)/, os.homedir());
    const mimeType = MIME[path.extname(p).toLowerCase()];
    if (!mimeType) throw new Error(`Unknown file type: ${p}`);
    return { mimeType, data: await fs.readFile(p) };
  }

  // Small files inline; >15 MB via the Files API (handles long PDFs, up to 2 GB).
  async function toPart({ mimeType, data }) {
    if (data.length < 15 * 1024 * 1024) {
      return { inlineData: { mimeType, data: data.toString("base64") } };
    }
    const file = await ai.files.upload({ file: new Blob([data], { type: mimeType }), config: { mimeType } });
    let f = file;
    while (f.state === "PROCESSING") {
      await new Promise((r) => setTimeout(r, 2000));
      f = await ai.files.get({ name: file.name });
    }
    if (f.state === "FAILED") throw new Error("Gemini file processing failed");
    return { fileData: { fileUri: f.uri, mimeType } };
  }

  function textOf(res) {
    return res.candidates?.[0]?.content?.parts?.filter((p) => p.text && !p.thought).map((p) => p.text).join("\n") || "";
  }

  async function imageResult(res, filenameHint) {
    const parts = res.candidates?.[0]?.content?.parts || [];
    const content = [];
    const saved = [];
    for (const p of parts) {
      if (p.thought) continue;
      if (p.inlineData?.data) {
        content.push({ type: "image", data: p.inlineData.data, mimeType: p.inlineData.mimeType || "image/png" });
        if (local) {
          await fs.mkdir(outDir, { recursive: true });
          const ext = (p.inlineData.mimeType || "image/png").split("/")[1].replace("jpeg", "jpg");
          const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
          const slug = (filenameHint || "image").replace(/[^\p{L}\p{N}]+/gu, "-").slice(0, 40);
          const file = path.join(outDir, `${stamp}_${slug}_${saved.length + 1}.${ext}`);
          await fs.writeFile(file, Buffer.from(p.inlineData.data, "base64"));
          saved.push(file);
        }
      } else if (p.text) {
        content.push({ type: "text", text: p.text });
      }
    }
    if (!content.some((c) => c.type === "image")) {
      const reason = res.candidates?.[0]?.finishReason || res.promptFeedback?.blockReason || "unknown";
      return { isError: true, content: [{ type: "text", text: `No image returned (reason: ${reason}). ${textOf(res)}` }] };
    }
    if (saved.length) content.push({ type: "text", text: `Saved:\n${saved.join("\n")}` });
    return { content };
  }

  const wrap = (fn) => async (args) => {
    try { return await fn(args); }
    catch (e) { return { isError: true, content: [{ type: "text", text: `Error: ${e.message}` }] }; }
  };

  const imageOpts = {
    aspect_ratio: z.enum(["1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9"]).optional()
      .describe("Output aspect ratio. Default 1:1 for generation; edits keep the input's ratio."),
    image_size: z.enum(["1K", "2K", "4K"]).optional().describe("Resolution. Default 1K. 4K may be too large for remote mode."),
    pro: z.boolean().optional().describe("Use Nano Banana Pro (slower, pricier; better text rendering and complex scenes)."),
  };
  const imageConfig = ({ aspect_ratio, image_size }) => {
    const c = {};
    if (aspect_ratio) c.aspectRatio = aspect_ratio;
    if (image_size) c.imageSize = image_size;
    return Object.keys(c).length ? c : undefined;
  };
  const srcDesc = local
    ? "Absolute file path, http(s) URL, or data: URI"
    : "http(s) URL or data:<mime>;base64,<data> URI";

  // ---- tools ----
  server.registerTool("gemini_ask", {
    title: "Ask Gemini",
    description: "Send a prompt to Gemini and get its answer. Use for second opinions / cross-checking, or questions that benefit from Google Search grounding.",
    inputSchema: {
      prompt: z.string(),
      system: z.string().optional().describe("System instruction"),
      google_search: z.boolean().optional().describe("Ground the answer in Google Search and return sources"),
      model: z.string().optional().describe(`Override model. Default ${TEXT_MODEL}`),
    },
  }, wrap(async ({ prompt, system, google_search, model }) => {
    const res = await ai.models.generateContent({
      model: model || TEXT_MODEL,
      contents: prompt,
      config: {
        ...(system && { systemInstruction: system }),
        ...(google_search && { tools: [{ googleSearch: {} }] }),
      },
    });
    let text = textOf(res);
    const chunks = res.candidates?.[0]?.groundingMetadata?.groundingChunks || [];
    if (chunks.length) {
      text += "\n\nSources:\n" + chunks.map((c, i) => `[${i + 1}] ${c.web?.title || ""} ${c.web?.uri || ""}`).join("\n");
    }
    return { content: [{ type: "text", text: text || "(empty response)" }] };
  }));

  server.registerTool("gemini_analyze_file", {
    title: "Analyze file with Gemini",
    description: "Have Gemini read one or more files (PDF, images, audio, video, text) and answer a prompt about them. Good for long documents thanks to Gemini's large context.",
    inputSchema: {
      files: z.array(z.string()).min(1).describe(srcDesc),
      prompt: z.string().describe("What to do with the files, e.g. 'Summarize the methods and results'"),
      model: z.string().optional().describe(`Override model. Default ${TEXT_MODEL}`),
    },
  }, wrap(async ({ files, prompt, model }) => {
    const parts = [];
    for (const f of files) parts.push(await toPart(await loadSource(f)));
    parts.push({ text: prompt });
    const res = await ai.models.generateContent({ model: model || TEXT_MODEL, contents: [{ role: "user", parts }] });
    return { content: [{ type: "text", text: textOf(res) || "(empty response)" }] };
  }));

  server.registerTool("generate_image", {
    title: "Generate image (Nano Banana)",
    description: `Generate an image from a text prompt with Nano Banana. Write a descriptive scene, not keywords.${local ? ` Images are saved to ${outDir}.` : ""}`,
    inputSchema: { prompt: z.string(), ...imageOpts },
  }, wrap(async (a) => {
    const res = await ai.models.generateContent({
      model: a.pro ? IMAGE_MODEL_PRO : IMAGE_MODEL,
      contents: a.prompt,
      config: { responseModalities: ["TEXT", "IMAGE"], imageConfig: imageConfig({ aspect_ratio: a.aspect_ratio || "1:1", ...a }) },
    });
    return imageResult(res, a.prompt);
  }));

  server.registerTool("edit_image", {
    title: "Edit image (Nano Banana)",
    description: "Edit or combine existing images with a text instruction (remove background, change style, merge several images, add/remove objects).",
    inputSchema: {
      images: z.array(z.string()).min(1).max(14).describe(srcDesc),
      prompt: z.string().describe("Edit instruction"),
      ...imageOpts,
    },
  }, wrap(async (a) => {
    const parts = [];
    for (const img of a.images) parts.push(await toPart(await loadSource(img)));
    parts.push({ text: a.prompt });
    const res = await ai.models.generateContent({
      model: a.pro ? IMAGE_MODEL_PRO : IMAGE_MODEL,
      contents: [{ role: "user", parts }],
      config: { responseModalities: ["TEXT", "IMAGE"], imageConfig: imageConfig(a) },
    });
    return imageResult(res, a.prompt);
  }));

  server.registerTool("list_models", {
    title: "List Gemini models",
    description: "List model IDs available to this API key (to pick a model or fix a 'model not found' error).",
    inputSchema: { filter: z.string().optional().describe("Substring filter, e.g. 'image'") },
  }, wrap(async ({ filter }) => {
    const names = [];
    for await (const m of await ai.models.list({ config: { pageSize: 100 } })) {
      const id = m.name.replace(/^models\//, "");
      if (!filter || id.includes(filter)) names.push(id);
    }
    return { content: [{ type: "text", text: `Defaults: text=${TEXT_MODEL}, image=${IMAGE_MODEL}, image_pro=${IMAGE_MODEL_PRO}\n\n${names.join("\n")}` }] };
  }));

  return server;
}
