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
const replaced = new Set();
const memberWrites = new Map();

function symbolAt(node) {
  const symbol = checker.getSymbolAtLocation(node);
  if (!(symbol?.flags & ts.SymbolFlags.Alias)) return symbol;
  const original = checker.getAliasedSymbol(symbol);
  return original.getDeclarations()?.length ? original : symbol;
}

function binding(node) {
  if (ts.isIdentifier(node)) return symbolAt(node);
  return ts.isPropertyAccessExpression(node) ? symbolAt(node.name) : undefined;
}

function receiverBindings(node) {
  const seen = new Set();
  let symbol = binding(node);
  while (symbol && !seen.has(symbol)) {
    seen.add(symbol);
    const declaration = symbol.valueDeclaration;
    if (!declaration || !ts.isVariableDeclaration(declaration) ||
        !declaration.initializer || !(declaration.parent.flags & ts.NodeFlags.Const)) break;
    symbol = binding(declaration.initializer);
  }
  return seen;
}

function memberName(node) {
  return ts.isStringLiteralLike(node) || ts.isNumericLiteral(node) ? node.text : undefined;
}

function recordMemberWrite(receiver, name) {
  const property = name === undefined ? undefined :
    checker.getPropertyOfType(checker.getTypeAtLocation(receiver), name);
  if (property) replaced.add(property);
  for (const symbol of receiverBindings(receiver)) {
    if (!memberWrites.has(symbol)) memberWrites.set(symbol, new Set());
    memberWrites.get(symbol).add(name);
  }
}

function recordWrite(node) {
  node = ts.skipOuterExpressions(node);
  if (ts.isPropertyAccessExpression(node)) {
    recordMemberWrite(node.expression, node.name.text);
  } else if (ts.isElementAccessExpression(node)) {
    recordMemberWrite(node.expression, memberName(node.argumentExpression));
  } else if (ts.isIdentifier(node)) {
    const symbol = binding(node);
    if (symbol) replaced.add(symbol);
  } else if (ts.isArrayLiteralExpression(node) || ts.isObjectLiteralExpression(node)) {
    for (const element of ts.isArrayLiteralExpression(node) ? node.elements : node.properties) {
      if (ts.isPropertyAssignment(element)) recordWrite(element.initializer);
      else if (ts.isShorthandPropertyAssignment(element)) {
        const symbol = checker.getShorthandAssignmentValueSymbol(element);
        if (symbol) replaced.add(symbol);
      } else if (ts.isSpreadElement(element) || ts.isSpreadAssignment(element)) recordWrite(element.expression);
      else recordWrite(element);
    }
  }
}

function observeWrites(node) {
  if (ts.isBinaryExpression(node) && ts.isAssignmentOperator(node.operatorToken.kind)) {
    recordWrite(node.left);
  } else if (ts.isDeleteExpression(node)) {
    recordWrite(node.expression);
  } else if ((ts.isPrefixUnaryExpression(node) || ts.isPostfixUnaryExpression(node)) &&
      [ts.SyntaxKind.PlusPlus, ts.SyntaxKind.MinusMinus].includes(node.operator)) {
    recordWrite(node.operand);
  } else if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression) && node.arguments.length) {
    const api = node.expression.expression.getText();
    const method = node.expression.name.text;
    if ((api === "Object" && ["assign", "defineProperties", "setPrototypeOf"].includes(method)) ||
        (api === "Reflect" && method === "setPrototypeOf")) {
      recordMemberWrite(node.arguments[0], undefined);
    } else if ((api === "Object" && method === "defineProperty") ||
        (api === "Reflect" && ["set", "defineProperty", "deleteProperty"].includes(method))) {
      recordMemberWrite(node.arguments[0], node.arguments[1] ? memberName(node.arguments[1]) : undefined);
    }
  }
  ts.forEachChild(node, observeWrites);
}

function memberMayChange(access) {
  for (const symbol of receiverBindings(access.expression)) {
    const writes = memberWrites.get(symbol);
    if (replaced.has(symbol) || writes?.has(undefined) || writes?.has(access.name.text)) return true;
  }
  return replaced.has(symbolAt(access.name));
}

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
  if (memberMayChange(access)) return ["unresolved", null, "observed_mutation"];
  const receiver = checker.getTypeAtLocation(access.expression);
  if (receiver.isUnionOrIntersection()) return ["ambiguous", null];
  if (receiver.flags & (ts.TypeFlags.Any | ts.TypeFlags.Unknown)) return ["unresolved", null];
  const symbol = symbolAt(access.name);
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
  if (!ts.isIdentifier(access.expression) || memberMayChange(access)) return null;
  const symbol = binding(access.expression);
  const declarations = symbol?.getDeclarations() ?? [];
  if (declarations.length !== 1) return null;
  const [declaration] = declarations;
  const file = declaration.getSourceFile();
  const source = files.get(file.fileName);
  if (!source) return null;
  return { path: source.path, checksum: source.checksum, span: span(file, declaration) };
}

for (const filename of files.keys()) {
  const file = program.getSourceFile(filename);
  if (!file) throw Error("missing program source");
  observeWrites(file);
}

for (const [filename, source] of files) {
  const actual = "sha256:" + createHash("sha256").update(source.text, "utf8").digest("hex");
  if (actual !== source.checksum) throw Error("source checksum mismatch");
  const file = program.getSourceFile(filename);
  if (!file) throw Error("missing program source");
  function visit(node) {
    const parent = node.parent;
    if (parent && ts.isCallExpression(parent) &&
        (ts.isPropertyAccessExpression(node) || ts.isIdentifier(node))) {
      const call = ts.isPropertyAccessExpression(node) && parent.expression === node;
      const reference = parent.arguments.includes(node);
      const expression = node.getText(file);
      if ((call || reference) && expression.length <= 240) {
        let fact;
        if (ts.isPropertyAccessExpression(node)) {
          fact = targetProof(file, node);
        } else {
          const symbol = symbolAt(node);
          const declarations = symbol?.getDeclarations() ?? [];
          const proof = declarations.length === 1 ? declarationProof(declarations[0]) : null;
          if (proof) fact = replaced.has(symbol) ?
            ["unresolved", null, "observed_mutation"] : ["exact-unique", proof];
        }
        if (fact) {
          if (relations.length >= 50000) throw Error("semantic relation budget exceeded");
          const [resolution, target, reason] = fact;
          relations.push({
            path: source.path,
            checksum: source.checksum,
            span: span(file, node),
            expression,
            kind: call ? "calls" : "references",
            resolution,
            target,
            reason,
            receiver: call ? receiverProof(node) : null,
          });
        }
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
