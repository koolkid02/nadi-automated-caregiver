// Parse every file argument as an ES module. Plain `node --check` does not catch
// module syntax errors in .js files. Run with: node --experimental-vm-modules scripts/check_js.mjs files...
import { readFileSync } from "node:fs";
import vm from "node:vm";

let failed = 0;
for (const file of process.argv.slice(2)) {
  try {
    new vm.SourceTextModule(readFileSync(file, "utf8"), { identifier: file });
  } catch (err) {
    failed += 1;
    console.error(`SYNTAX ${file}: ${err.message}`);
  }
}
process.exit(failed ? 1 : 0);
