import { readFileSync, readdirSync, mkdirSync, writeFileSync } from "node:fs";
import { resolve, join } from "node:path";
const root = resolve(import.meta.dirname, "..");
const lock = JSON.parse(readFileSync(join(root, "package-lock.json"), "utf8"));
const output = join(root, "public/licenses");
mkdirSync(output, { recursive: true });
const notices = ["CIRA frontend — third-party license files", ""];
for (const [folder, metadata] of Object.entries(lock.packages)) {
  if (!folder || metadata.dev) continue;
  const path = join(root, folder);
  for (const name of readdirSync(path).filter((name) =>
    /^(license|copying|notice)(\.|$)/i.test(name),
  )) {
    const filename =
      folder.replace(/^node_modules\//, "").replaceAll("/", "-") +
      "-" +
      name +
      ".txt";
    writeFileSync(join(output, filename), readFileSync(join(path, name)));
    notices.push(filename);
  }
}
writeFileSync(
  join(output, "THIRD_PARTY_NOTICES.txt"),
  notices.join("\n") + "\n",
);
