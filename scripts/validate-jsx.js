#!/usr/bin/env node
/**
 * Pre-deploy JSX validation. Run before scp to catch syntax errors
 * that would crash the in-browser Babel transformer.
 *
 * Usage: node scripts/validate-jsx.js
 * Exit code 0 = valid, 1 = errors found
 */
const fs = require('fs');
const { parse } = require('@babel/parser');

const html = fs.readFileSync('templates/index.html', 'utf8');
const matches = html.matchAll(/<script\s+type=['"]text\/babel['"]>([\s\S]*?)<\/script>/g);

let errors = 0;
let blockNum = 0;

/**
 * Every <Component> referenced must be defined somewhere in the block.
 *
 * Babel parses `<Nope />` happily; the page then white-screens at render with
 * "Nope is not defined". A typo or a component moved out of scope is invisible
 * to a syntax check, and this file is the only gate before deploy.
 */
function checkComponentRefs(ast, jsx) {
  const defined = new Set([
    // provided by the page, not declared in the block
    'React', 'ReactDOM', 'Fragment',
  ]);
  const used = new Map();

  const walk = (node, cb) => {
    if (!node || typeof node !== 'object') return;
    if (Array.isArray(node)) return node.forEach(n => walk(n, cb));
    if (typeof node.type === 'string') cb(node);
    for (const key of Object.keys(node)) {
      if (key === 'loc' || key === 'leadingComments' || key === 'trailingComments') continue;
      walk(node[key], cb);
    }
  };

  const declarePattern = (id) => {
    if (!id) return;
    if (id.type === 'Identifier') defined.add(id.name);
    else if (id.type === 'ObjectPattern') id.properties.forEach(p => declarePattern(p.value || p.argument));
    else if (id.type === 'ArrayPattern') id.elements.forEach(declarePattern);
    else if (id.type === 'AssignmentPattern') declarePattern(id.left);
    else if (id.type === 'RestElement') declarePattern(id.argument);
  };

  walk(ast, node => {
    if (node.type === 'FunctionDeclaration' && node.id) defined.add(node.id.name);
    else if (node.type === 'ClassDeclaration' && node.id) defined.add(node.id.name);
    else if (node.type === 'VariableDeclarator') declarePattern(node.id);
    else if (node.type === 'FunctionExpression' && node.id) defined.add(node.id.name);
    else if (node.type === 'ImportDefaultSpecifier' || node.type === 'ImportSpecifier') {
      defined.add(node.local.name);
    } else if (node.type === 'JSXOpeningElement') {
      let n = node.name;
      while (n && n.type === 'JSXMemberExpression') n = n.object;   // <Foo.Bar/> -> Foo
      if (n && n.type === 'JSXIdentifier' && /^[A-Z]/.test(n.name) && !used.has(n.name)) {
        used.set(n.name, node.loc && node.loc.start ? node.loc.start.line : 0);
      }
    }
  });

  const missing = [...used.entries()].filter(([name]) => !defined.has(name));
  return missing;
}

for (const match of matches) {
  blockNum++;
  const jsx = match[1];
  // The block's content starts on the same line as the <script> tag, so a node
  // at JSX line 1 sits on this file line - hence the -1.
  const offset = html.substring(0, match.index).split('\n').length - 1;

  try {
    const ast = parse(jsx, {
      sourceType: 'module',
      plugins: ['jsx'],
      errorRecovery: false,
    });
    const missing = checkComponentRefs(ast, jsx);
    if (missing.length) {
      errors++;
      console.error(`Block ${blockNum}: ${missing.length} undefined component(s)`);
      for (const [name, line] of missing) {
        console.error(`  <${name}> used at line ${line + offset} but never defined`);
      }
    } else {
      console.log(`Block ${blockNum}: OK (${jsx.length} chars, all components defined)`);
    }
  } catch (e) {
    errors++;
    const line = (e.loc ? e.loc.line + offset : '?');
    console.error(`Block ${blockNum}: ERROR at line ${line}`);
    console.error(`  ${e.message}`);
    // Show context
    if (e.loc) {
      const lines = jsx.split('\n');
      const errLine = e.loc.line - 1;
      for (let i = Math.max(0, errLine - 1); i <= Math.min(lines.length - 1, errLine + 1); i++) {
        const marker = i === errLine ? '> ' : '  ';
        console.error(`  ${marker}${i + offset + 1}: ${lines[i]}`);
      }
    }
  }
}

if (errors > 0) {
  console.error(`\n${errors} JSX block(s) have syntax errors. Fix before deploying.`);
  process.exit(1);
} else {
  console.log(`\nAll ${blockNum} JSX block(s) valid.`);
}
