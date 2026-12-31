import ts from "typescript";
import fs from "node:fs";
const directory = new URL("../src/locales/", import.meta.url);
const en = JSON.parse(fs.readFileSync(new URL("en.json", directory), "utf8"));
let failed = false;
const tokens = (value) =>
  [...String(value).matchAll(/\{\{\s*([^}]+)\s*\}\}/g)]
    .map((match) => match[1])
    .sort()
    .join(",");
for (const filename of fs
  .readdirSync(directory)
  .filter((name) => name.endsWith(".json"))) {
  const catalog = JSON.parse(
    fs.readFileSync(new URL(filename, directory), "utf8"),
  );
  for (const [key, value] of Object.entries(en)) {
    if (typeof catalog[key] !== "string" || !catalog[key].trim()) {
      console.error(`${filename}: missing ${key}`);
      failed = true;
    } else if (tokens(value) !== tokens(catalog[key])) {
      console.error(`${filename}: interpolation mismatch ${key}`);
      failed = true;
    }
  }
  for (const key of Object.keys(catalog)) {
    if (
      !(key in en) &&
      !["zero", "two", "few", "many"].some(
        (suffix) =>
          key.endsWith("_" + suffix) &&
          key.replace(new RegExp("_" + suffix + "$"), "_other") in en,
      )
    ) {
      console.error(`${filename}: unknown ${key}`);
      failed = true;
    }
  }
}
const sourceRoot = new URL("../src/", import.meta.url);
for (const file of fs
  .readdirSync(sourceRoot, { recursive: true })
  .filter(
    (file) =>
      /\.tsx?$/.test(file) &&
      !file.includes(".test.") &&
      !file.startsWith("test/"),
  )) {
  const source = fs.readFileSync(new URL(file, sourceRoot), "utf8");
  const ast = ts.createSourceFile(
    file,
    source,
    ts.ScriptTarget.Latest,
    true,
    file.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  );
  function visit(node) {
    if (
      ts.isCallExpression(node) &&
      ts.isIdentifier(node.expression) &&
      ["t", "tr"].includes(node.expression.text) &&
      node.arguments[0] &&
      ts.isStringLiteral(node.arguments[0])
    ) {
      const key = node.arguments[0].text;
      if (!(key in en) && !(key + "_one" in en) && !(key + "_other" in en)) {
        console.error(`${file}: unknown translation key ${key}`);
        failed = true;
      }
    }
    ts.forEachChild(node, visit);
  }
  visit(ast);
}
if (failed) process.exit(1);
console.log(`Complete locale catalogs: ${Object.keys(en).length} source keys.`);
