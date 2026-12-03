const fs = require("fs");
const path = require("path");

const root = path.resolve(__dirname, "..");
const standalone = path.join(root, ".next", "standalone");

function copyDirectory(source, destination) {
  fs.mkdirSync(destination, { recursive: true });
  for (const entry of fs.readdirSync(source, { withFileTypes: true })) {
    const from = path.join(source, entry.name);
    const to = path.join(destination, entry.name);
    if (entry.isDirectory()) copyDirectory(from, to);
    else fs.copyFileSync(from, to);
  }
}

copyDirectory(path.join(root, ".next", "static"), path.join(standalone, ".next", "static"));

const publicDirectory = path.join(root, "public");
if (fs.existsSync(publicDirectory)) {
  copyDirectory(publicDirectory, path.join(standalone, "public"));
}

console.log("Prepared Next.js standalone files for Electron packaging.");