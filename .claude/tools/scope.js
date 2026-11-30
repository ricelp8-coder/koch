const fs = require("fs");
const lp = require("luaparse");
const file = process.argv[2];
const src = fs.readFileSync(file, "utf8");
const ast = lp.parse(src, { luaVersion: "5.3", locations: true, comments: false });
const G = new Set(("game workspace script shared _G _VERSION assert collectgarbage error getmetatable ipairs load loadstring newproxy next pairs pcall xpcall print rawequal rawget rawset select setmetatable tonumber tostring type typeof unpack warn spawn delay wait tick time " +
  "math string table os debug coroutine utf8 bit32 task Instance Enum Vector3 Vector2 CFrame Color3 UDim2 UDim BrickColor Random TweenInfo RaycastParams Rect Region3 NumberRange NumberSequence ColorSequence ColorSequenceKeypoint NumberSequenceKeypoint Ray OverlapParams " +
  "require tostring getgenv getrenv getsenv getfenv setfenv hookmetamethod hookfunction getnamecallmethod setnamecallmethod checkcaller newcclosure cloneref isfile isfolder readfile writefile listfiles delfile makefolder appendfile setclipboard toclipboard Clipboard queue_on_teleport syn fluxus http request http_request setfpscap gethui identifyexecutor getexecutorname getconnections fireclickdetector firetouchinterest getgc getloadedmodules clonefunction DrawingImmediate Drawing " +
  "Font Faces Axes PhysicalProperties Vector3int16 Vector2int16 DateTime Path2DControlPoint Content SharedTable").split(/\s+/));
const problems = [];
function loc(n) { return n.loc ? n.loc.start.line + ":" + n.loc.start.column : "?"; }
class Scope {
  constructor(parent, fn) { this.parent = parent; this.vars = new Set(); this.fn = fn; }
  has(n) { for (let s = this; s; s = s.parent) if (s.vars.has(n)) return true; return false; }
}
const fnStats = [];
function newFn(node) { const o = { node, locals: 0 }; fnStats.push(o); return o; }
function declare(scope, name) { scope.vars.add(name); scope.fn.locals++; }
function useName(scope, id) {
  if (!scope.has(id.name) && !G.has(id.name)) problems.push(`undefined: ${id.name} @${loc(id)}`);
}
function walkBlock(body, scope) { for (const st of body) walk(st, scope); }
function walkFnBody(node, scope) {
  const fnScope = new Scope(scope, newFn(node));
  if (node.identifier && node.identifier.type === "MemberExpression" && node.identifier.indexer === ":") declare(fnScope, "self");
  for (const p of node.parameters) { if (p.type === "Identifier") declare(fnScope, p.name); }
  walkBlock(node.body, fnScope);
}
function walk(n, scope) {
  if (!n) return;
  switch (n.type) {
    case "LocalStatement": {
      for (const e of n.init) walk(e, scope);
      for (const v of n.variables) declare(scope, v.name);
      break;
    }
    case "AssignmentStatement":
      for (const e of n.init) walk(e, scope);
      for (const v of n.variables) walk(v, scope);
      break;
    case "CallStatement": walk(n.expression, scope); break;
    case "FunctionDeclaration": {
      if (n.identifier) {
        if (n.isLocal) { declare(scope, n.identifier.name); }
        else walk(n.identifier, scope);
      }
      walkFnBody(n, scope);
      break;
    }
    case "IfStatement":
      for (const c of n.clauses) {
        if (c.condition) walk(c.condition, scope);
        walkBlock(c.body, new Scope(scope, scope.fn));
      }
      break;
    case "WhileStatement": walk(n.condition, scope); walkBlock(n.body, new Scope(scope, scope.fn)); break;
    case "DoStatement": walkBlock(n.body, new Scope(scope, scope.fn)); break;
    case "RepeatStatement": {
      const s = new Scope(scope, scope.fn);
      walkBlock(n.body, s); walk(n.condition, s); break;
    }
    case "ForNumericStatement": {
      walk(n.start, scope); walk(n.end, scope); walk(n.step, scope);
      const s = new Scope(scope, scope.fn); declare(s, n.variable.name); walkBlock(n.body, s); break;
    }
    case "ForGenericStatement": {
      for (const e of n.iterators) walk(e, scope);
      const s = new Scope(scope, scope.fn);
      for (const v of n.variables) declare(s, v.name);
      walkBlock(n.body, s); break;
    }
    case "ReturnStatement": for (const a of n.arguments) walk(a, scope); break;
    case "Identifier": useName(scope, n); break;
    case "MemberExpression": walk(n.base, scope); break;
    case "IndexExpression": walk(n.base, scope); walk(n.index, scope); break;
    case "CallExpression": walk(n.base, scope); for (const a of n.arguments) walk(a, scope); break;
    case "TableCallExpression": walk(n.base, scope); walk(n.arguments, scope); break;
    case "StringCallExpression": walk(n.base, scope); break;
    case "TableConstructorExpression":
      for (const f of n.fields) {
        if (f.type === "TableKey") { walk(f.key, scope); walk(f.value, scope); }
        else if (f.type === "TableKeyString") { walk(f.value, scope); }
        else walk(f.value, scope);
      }
      break;
    case "BinaryExpression": case "LogicalExpression": walk(n.left, scope); walk(n.right, scope); break;
    case "UnaryExpression": walk(n.argument, scope); break;
    case "ParenthesizedExpression": walk(n.expression, scope); break;
    default: break;
  }
}
const top = new Scope(null, newFn(ast));
walkBlock(ast.body, top);
// report
const seen = new Set();
for (const p of problems) { if (!seen.has(p)) { seen.add(p); console.log(p); } }
const big = fnStats.filter(f => f.locals > 150).map(f => `${f.locals} locals in fn @${loc(f.node)}`);
console.log(big.length ? "HIGH LOCAL COUNTS:\n" + big.join("\n") : "locals ok");
console.log(problems.length ? `${seen.size} problems` : "no undefined names");
