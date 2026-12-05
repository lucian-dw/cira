import { defineConfig } from "vite";
import brand from "../src/cira/resources/brand.json" with { type: "json" };

const entities: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" };
const htmlName = brand.displayName.replace(/[&<>"]/g, (character) => entities[character]);
export default defineConfig({
  base: "/app/",
  plugins: [
    {
      name: "product-brand",
      transformIndexHtml(html) {
        return html.replaceAll("%PRODUCT_NAME%", () => htmlName);
      },
    },
    {
      // Modern WebView2, WKWebView, and QtWebEngine all natively support woff2;
      // drop redundant legacy woff/ttf fallbacks from KaTeX CSS to save ~800 KiB.
      name: "katex-woff2-only",
      enforce: "pre",
      transform(code, id) {
        if (!id.replaceAll("\\", "/").endsWith("/katex/dist/katex.min.css")) return null;
        return {
          code: code.replace(/,url\(fonts\/KaTeX_[^)]+\.(?:woff|ttf)\) format\("[^"]+"\)/g, ""),
          map: null,
        };
      },
    },
  ],
  build: { outDir: "../src/cira/web/app", emptyOutDir: true },
  server: {
    fs: { allow: [".", "../src/cira/resources/brand.json"] },
    proxy: {
      "/api": "http://127.0.0.1:8798",
      "/assets": "http://127.0.0.1:8798",
    },
  },
});
