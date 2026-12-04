"use strict";

const { createHash } = require("node:crypto");
const { readFileSync } = require("node:fs");
const path = require("node:path").posix;

// All project input is supplied over stdin. Only the operator's trusted compiler
// is loaded as code. The host exposes no project filesystem, config or plugins.
const ts = require(process.argv[2]);
const request = JSON.parse(readFileSync(0, "utf8"));
if (ts.version !== request.compilerVersion) throw Error("unexpected compiler version");

const root = "/repository";
const files = new Map(request.sources.map(source => [root + "/" + source.path, source]));
const dirs = new Set([root]);
for (const file of files.keys()) {
  for (let dir = path.dirname(file); !dirs.has(dir); dir = path.dirname(dir)) dirs.add(dir);
}
const settings = {
  allowJs: true,
  checkJs: true,
  noLib: true,
  types: [],
  target: ts.ScriptTarget.ES2022,
  module: ts.ModuleKind.CommonJS,
  moduleResolution: ts.ModuleResolutionKind.Node10,
};
const read = file => files.get(file)?.text;
const service = ts.createLanguageService({
  getScriptFileNames: () => [...files.keys()],
  getScriptVersion: () => "0",
  getScriptSnapshot: file => files.has(file) ? ts.ScriptSnapshot.fromString(read(file)) : undefined,
  getCurrentDirectory: () => root,
  getCompilationSettings: () => settings,
  getDefaultLibFileName: ts.getDefaultLibFilePath,
  readFile: read,
  fileExists: file => files.has(file),
  directoryExists: dir => dirs.has(dir),
  useCaseSensitiveFileNames: () => true,
  resolveModuleNames: (names, containingFile) => names.map(name => {
    if (!name.startsWith("./") && !name.startsWith("../")) return undefined;
    return ts.resolveModuleName(name, containingFile, settings, {
      fileExists: file => files.has(file),
      readFile: read,
      directoryExists: dir => dirs.has(dir),
    }).resolvedModule;
  }),
});
const program = service.getProgram();
const checker = program.getTypeChecker();
const relations = [];

function span(file, node) {
  const start = file.getLineAndCharacterOfPosition(node.getStart(file));
  const end = file.getLineAndCharacterOfPosition(node.end);
  return [start.line + 1, start.character, end.line + 1, end.character];
}

function declarationProof(declaration) {
  if (!declaration?.name || !ts.isIdentifier(declaration.name)) return null;
  const method = ts.isMethodDeclaration(declaration);
  const functionDeclaration = ts.isFunctionDeclaration(declaration) && declaration.body;
  const assignedFunction = ts.isVariableDeclaration(declaration) &&
    (declaration.parent.flags & ts.NodeFlags.Const) && declaration.initializer &&
    (ts.isArrowFunction(declaration.initializer) || ts.isFunctionExpression(declaration.initializer));
  if (!(method && declaration.body) && !functionDeclaration && !assignedFunction) return null;
  const file = declaration.getSourceFile();
  const source = files.get(file.fileName);
  if (!source) return null;
  let container = null;
  if (method && ts.isObjectLiteralExpression(declaration.parent)) {
    const variable = declaration.parent.parent;
    if (!ts.isVariableDeclaration(variable) || !ts.isIdentifier(variable.name)) return null;
    container = variable.name.text;
  }
  return {
    path: source.path,
    checksum: source.checksum,
    name: declaration.name.text,
    span: span(file, declaration),
    kind: method ? "method" : "function",
    container,
  };
}

function targetProof(sourceFile, access) {
  const receiver = checker.getTypeAtLocation(access.expression);
  if (receiver.isUnionOrIntersection()) return ["ambiguous", null];
  if (receiver.flags & (ts.TypeFlags.Any | ts.TypeFlags.Unknown)) return ["unresolved", null];
  let symbol = checker.getSymbolAtLocation(access.name);
  if (symbol?.flags & ts.SymbolFlags.Alias) symbol = checker.getAliasedSymbol(symbol);
  const declarations = symbol?.getDeclarations() ?? [];
  const definitions = service.getDefinitionAtPosition(sourceFile.fileName, access.name.getStart());
  if (declarations.length > 1 || definitions?.length > 1) return ["ambiguous", null];
  if (declarations.length !== 1 || definitions?.length !== 1) return ["unresolved", null];
  const [declaration] = declarations;
  const [definition] = definitions;
  if (definition.fileName !== declaration.getSourceFile().fileName ||
      definition.textSpan.start !== declaration.name?.getStart()) return ["unsupported", null];
  const proof = declarationProof(declaration);
  return proof ? ["exact-unique", proof] : ["unsupported", null];
}

function receiverProof(access) {
  if (!ts.isIdentifier(access.expression)) return null;
  let symbol = checker.getSymbolAtLocation(access.expression);
  if (symbol?.flags & ts.SymbolFlags.Alias) symbol = checker.getAliasedSymbol(symbol);
  const declarations = symbol?.getDeclarations() ?? [];
  if (declarations.length !== 1) return null;
  const [declaration] = declarations;
  const file = declaration.getSourceFile();
  const source = files.get(file.fileName);
  if (!source) return null;
  return { path: source.path, checksum: source.checksum, span: span(file, declaration) };
}

for (const [filename, source] of files) {
  const actual = "sha256:" + createHash("sha256").update(source.text, "utf8").digest("hex");
  if (actual !== source.checksum) throw Error("source checksum mismatch");
  const file = program.getSourceFile(filename);
  if (!file) throw Error("missing program source");
  function visit(node) {
    if (ts.isPropertyAccessExpression(node)) {
      const parent = node.parent;
      const call = (ts.isCallExpression(parent) && parent.expression === node);
      const reference = ts.isCallExpression(parent) && parent.arguments.includes(node);
      const expression = node.getText(file);
      if ((call || reference) && expression.length <= 240) {
        if (relations.length >= 50000) throw Error("semantic relation budget exceeded");
        const [resolution, target] = targetProof(file, node);
        relations.push({
          path: source.path,
          checksum: source.checksum,
          span: span(file, node),
          expression,
          kind: call ? "calls" : "references",
          resolution,
          target,
          receiver: call ? receiverProof(node) : null,
        });
      }
    }
    ts.forEachChild(node, visit);
  }
  visit(file);
}

service.dispose();
process.stdout.write(JSON.stringify({
  protocol: 1,
  repository: request.repository,
  revision: request.revision,
  compilerVersion: ts.version,
  relations,
}));
