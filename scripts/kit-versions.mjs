#!/usr/bin/env node
/**
 * Hold the workspace's packages to the UI kit's versions.
 *
 * packages/ui is the copy of Initiative's UI kit, and its src/ui/refresh.mjs
 * writes Initiative's version of each package the kit imports into its
 * package.json. Every other package here that names one of those, as a
 * dependency, a dev dependency or a peer, takes the same version: an app with
 * two copies of i18next or react-i18next has two instances, and the kit's
 * words go missing.
 *
 *   node scripts/kit-versions.mjs           write packages/ui's versions into the others
 *   node scripts/kit-versions.mjs --check   fail when one differs
 */
import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";

const SECTIONS = ["dependencies", "devDependencies", "peerDependencies"];
const UI = "packages/ui/package.json";

const read = (file) => JSON.parse(readFileSync(file, "utf8"));
const ui = read(UI);
const kit = { ...ui.devDependencies, ...ui.dependencies };
const check = process.argv.includes("--check");
const files = execFileSync("git", ["ls-files", "package.json", "*/package.json"], {
  encoding: "utf8",
})
  .split("\n")
  .filter((file) => file && file !== UI);

let differs = 0;
for (const file of files) {
  const manifest = read(file);
  let moved = false;
  for (const section of SECTIONS) {
    for (const [name, version] of Object.entries(manifest[section] ?? {})) {
      if (!(name in kit) || version === kit[name]) continue;
      console.log(`${file} ${section}: ${name} ${version}, packages/ui ${kit[name]}`);
      manifest[section][name] = kit[name];
      moved = true;
      differs += 1;
    }
  }
  if (moved && !check) writeFileSync(file, `${JSON.stringify(manifest, null, 2)}\n`);
}
if (check && differs > 0) {
  console.error("Run node scripts/kit-versions.mjs to take packages/ui's versions.");
  process.exitCode = 1;
}
