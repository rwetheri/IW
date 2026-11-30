// Copy the browser files into www/, the folder Capacitor bundles into the iPhone app.
// Only the same public files the Python server serves are copied.
import { cpSync, mkdirSync, rmSync } from "node:fs";

const files = ["index.html", "app.js", "app_helpers.js", "app_ui.js", "haptics.js", "live.js", "quiz.js", "styles.css"];
rmSync("www", { recursive: true, force: true });
mkdirSync("www");
for (const file of files) cpSync(file, `www/${file}`);
// Atkinson Hyperlegible, the Braille Institute's typeface for low-vision readers (SIL Open Font License).
cpSync("fonts", "www/fonts", { recursive: true });
console.log(`Copied ${files.length} files to www/`);
