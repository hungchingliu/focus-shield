import { copyFile, mkdir } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, "..");
const distDir = path.join(rootDir, "dist");

await mkdir(distDir, { recursive: true });

await build({
  entryPoints: [
    path.join(rootDir, "src", "background.ts"),
    path.join(rootDir, "src", "popup.ts"),
  ],
  outdir: distDir,
  bundle: true,
  format: "esm",
  target: "chrome120",
  sourcemap: false,
});

await copyFile(
  path.join(rootDir, "public", "manifest.json"),
  path.join(distDir, "manifest.json")
);
await copyFile(
  path.join(rootDir, "src", "popup.html"),
  path.join(distDir, "popup.html")
);
