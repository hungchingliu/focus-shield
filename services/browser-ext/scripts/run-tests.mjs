import { execFileSync } from "node:child_process";
import { mkdir, rm } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, "..");
const outDir = path.join(rootDir, ".test-dist");

await rm(outDir, { recursive: true, force: true });
await mkdir(outDir, { recursive: true });

try {
  await build({
    entryPoints: [path.join(rootDir, "tests", "domain.test.ts")],
    outfile: path.join(outDir, "domain.test.mjs"),
    bundle: true,
    format: "esm",
    platform: "node",
    target: "node20",
  });

  execFileSync(process.execPath, ["--test", path.join(outDir, "domain.test.mjs")], {
    stdio: "inherit",
  });
} finally {
  await rm(outDir, { recursive: true, force: true });
}
