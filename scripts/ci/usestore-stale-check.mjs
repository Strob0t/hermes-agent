#!/usr/bin/env node
/**
 * Flags a bare `useStore($x)` statement (its value thrown away) in a component
 * or hook whose render code calls a helper that reads store state out of the
 * React Compiler's view: a `$store.get()` (directly or through imported
 * helpers), or a method of a class that bumps a store on mutation (the
 * registry and `$registryVersion`). The compiler keys its memo only on values
 * it sees, so the subscription re-renders but the memoized read stays stale.
 * Fix: keep the `useStore` value and pass it into the computation as an
 * argument, so it is part of the memo key (see `use-routed-session-id.ts`).
 *
 * A site that is known safe takes `// usestore-stale-allow: <reason>` on the
 * line above; the comment covers the run of bare `useStore` lines it heads.
 *
 * Stores are found by the repo convention: identifiers start with `$`.
 *
 * Usage: node scripts/ci/usestore-stale-check.mjs [--project <tsconfig.json>] [files...]
 * Without arguments it reads `tsconfig.json` of the current directory.
 */

import path from 'node:path'
import { pathToFileURL } from 'node:url'

import ts from 'typescript'

const ALLOW_RE = /usestore-stale-allow:\s*\S/
const HOOK_RE = /^use[A-Z0-9]/
const COMPONENT_OR_HOOK_RE = /^(use[A-Z0-9]|[A-Z])/
const MAX_DEPTH = 12

const FALLBACK_OPTIONS = {
  jsx: ts.JsxEmit.ReactJSX,
  module: ts.ModuleKind.ESNext,
  moduleResolution: ts.ModuleResolutionKind.Bundler,
  noEmit: true,
  skipLibCheck: true,
  strict: true,
  target: ts.ScriptTarget.ES2023
}

function createProgram({ files, project }) {
  if (files.length > 0) {
    return { program: ts.createProgram(files.map(f => path.resolve(f)), FALLBACK_OPTIONS), root: process.cwd() }
  }

  const configPath = path.resolve(project ?? 'tsconfig.json')
  const parsed = ts.getParsedCommandLineOfConfigFile(configPath, {}, { ...ts.sys, onUnRecoverableConfigFileDiagnostic: () => {} })

  if (!parsed) {
    throw new Error(`cannot read ${configPath}`)
  }

  return { program: ts.createProgram(parsed.fileNames, parsed.options), root: path.dirname(configPath) }
}

const isStoreName = name => name.startsWith('$')

function storeNameOf(expr) {
  if (ts.isIdentifier(expr)) {
    return expr.text
  }

  if (ts.isPropertyAccessExpression(expr)) {
    return expr.name.text
  }

  return null
}

/** `$x.get()` */
function isStoreGet(call) {
  const callee = call.expression

  if (!ts.isPropertyAccessExpression(callee) || callee.name.text !== 'get' || call.arguments.length > 0) {
    return false
  }

  const name = storeNameOf(callee.expression)

  return name !== null && isStoreName(name)
}

/** `$x.set(...)` / `$x.setKey(...)` */
function isStoreWrite(call) {
  const callee = call.expression

  if (!ts.isPropertyAccessExpression(callee) || !['set', 'setKey'].includes(callee.name.text)) {
    return false
  }

  const name = storeNameOf(callee.expression)

  return name !== null && isStoreName(name)
}

function calleeName(call) {
  const callee = call.expression

  if (ts.isIdentifier(callee)) {
    return callee.text
  }

  if (ts.isPropertyAccessExpression(callee)) {
    return callee.name.text
  }

  return null
}

function isProjectDeclaration(decl) {
  const file = decl.getSourceFile()

  return !file.isDeclarationFile && !file.fileName.includes('/node_modules/')
}

function functionBodyOf(decl) {
  if (ts.isFunctionDeclaration(decl) || ts.isMethodDeclaration(decl) || ts.isFunctionExpression(decl) || ts.isArrowFunction(decl)) {
    return decl
  }

  if ((ts.isVariableDeclaration(decl) || ts.isPropertyDeclaration(decl)) && decl.initializer) {
    const init = decl.initializer

    if (ts.isArrowFunction(init) || ts.isFunctionExpression(init)) {
      return init
    }
  }

  return null
}

function classWritesStore(classNode) {
  let writes = false

  const visit = node => {
    if (writes) {
      return
    }

    if (ts.isCallExpression(node) && isStoreWrite(node)) {
      writes = true

      return
    }

    ts.forEachChild(node, visit)
  }

  visit(classNode)

  return writes
}

function createAnalyzer(checker) {
  const hiddenByDecl = new Map()
  const classCache = new Map()

  function resolveDeclarations(call) {
    let symbol = checker.getSymbolAtLocation(
      ts.isPropertyAccessExpression(call.expression) ? call.expression.name : call.expression
    )

    if (symbol && symbol.flags & ts.SymbolFlags.Alias) {
      symbol = checker.getAliasedSymbol(symbol)
    }

    return (symbol?.declarations ?? []).filter(isProjectDeclaration)
  }

  function declReadsHidden(decl, depth) {
    if (hiddenByDecl.has(decl)) {
      return hiddenByDecl.get(decl)
    }

    hiddenByDecl.set(decl, false)

    let result = false

    if (ts.isMethodDeclaration(decl) && ts.isClassLike(decl.parent)) {
      if (!classCache.has(decl.parent)) {
        classCache.set(decl.parent, classWritesStore(decl.parent))
      }

      result = classCache.get(decl.parent)
    }

    const fn = functionBodyOf(decl)

    if (!result && fn) {
      result = scopeReadsHidden(fn, depth + 1, true) !== null
    }

    hiddenByDecl.set(decl, result)

    return result
  }

  function callReadsHidden(call, depth) {
    if (isStoreGet(call)) {
      return true
    }

    if (depth > MAX_DEPTH) {
      return false
    }

    return resolveDeclarations(call).some(decl => declReadsHidden(decl, depth))
  }

  /** The first call in `fn` that reads hidden store state, or null. Render scope
   *  (`deep` false) skips nested functions: effects and handlers run later. */
  function scopeReadsHidden(fn, depth, deep) {
    let found = null

    const visit = node => {
      if (found) {
        return
      }

      if (!deep && node !== fn && ts.isFunctionLike(node)) {
        return
      }

      if (ts.isCallExpression(node)) {
        const name = calleeName(node)

        if (!(name && HOOK_RE.test(name)) && callReadsHidden(node, depth)) {
          found = node

          return
        }
      }

      ts.forEachChild(node, visit)
    }

    ts.forEachChild(fn, visit)

    return found
  }

  return { scopeReadsHidden }
}

function isBareUseStore(statement) {
  return (
    ts.isExpressionStatement(statement) &&
    ts.isCallExpression(statement.expression) &&
    ts.isIdentifier(statement.expression.expression) &&
    statement.expression.expression.text === 'useStore'
  )
}

function hasAllowComment(statement, sourceText) {
  const ranges = ts.getLeadingCommentRanges(sourceText, statement.getFullStart()) ?? []

  return ranges.some(range => ALLOW_RE.test(sourceText.slice(range.pos, range.end)))
}

function functionNameOf(fn) {
  if (fn.name && ts.isIdentifier(fn.name)) {
    return fn.name.text
  }

  let parent = fn.parent

  while (parent && (ts.isCallExpression(parent) || ts.isParenthesizedExpression(parent) || ts.isAsExpression(parent))) {
    parent = parent.parent
  }

  if (parent && ts.isVariableDeclaration(parent) && ts.isIdentifier(parent.name)) {
    return parent.name.text
  }

  return null
}

export function findStaleUseStore({ files = [], project } = {}) {
  const { program, root } = createProgram({ files, project })
  const checker = program.getTypeChecker()
  const { scopeReadsHidden } = createAnalyzer(checker)
  const hits = []

  for (const sourceFile of program.getSourceFiles()) {
    if (sourceFile.isDeclarationFile || sourceFile.fileName.includes('/node_modules/')) {
      continue
    }

    if (files.length === 0 && /\.test\.tsx?$/.test(sourceFile.fileName)) {
      continue
    }

    const text = sourceFile.text

    const visitBlock = block => {
      let allowed = false

      for (const statement of block.statements) {
        if (!isBareUseStore(statement)) {
          allowed = false
          continue
        }

        allowed = allowed || hasAllowComment(statement, text)

        if (allowed) {
          continue
        }

        const fn = block.parent

        if (!fn || !ts.isFunctionLike(fn)) {
          continue
        }

        const name = functionNameOf(fn)

        if (!name || !COMPONENT_OR_HOOK_RE.test(name)) {
          continue
        }

        const reader = scopeReadsHidden(fn, 0, false)

        if (reader) {
          const { line } = sourceFile.getLineAndCharacterOfPosition(statement.getStart(sourceFile))
          const readerLine = sourceFile.getLineAndCharacterOfPosition(reader.getStart(sourceFile)).line + 1

          hits.push({
            file: path.relative(root, sourceFile.fileName).split(path.sep).join('/'),
            line: line + 1,
            store: statement.expression.arguments[0]?.getText(sourceFile) ?? '',
            fn: name,
            reader: `${calleeName(reader) ?? '?'}():${readerLine}`
          })
        }
      }
    }

    const visit = node => {
      if (ts.isBlock(node)) {
        visitBlock(node)
      }

      ts.forEachChild(node, visit)
    }

    visit(sourceFile)
  }

  return hits
}

function main(argv) {
  const files = []
  let project

  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--project') {
      project = argv[++i]
    } else {
      files.push(argv[i])
    }
  }

  const hits = findStaleUseStore({ files, project })

  for (const hit of hits) {
    console.log(
      `HIT: ${hit.file}:${hit.line} useStore(${hit.store}) value is unused, but ${hit.fn} reads store state through ${hit.reader}; pass the useStore value into that computation`
    )
  }

  console.log(`usestore-stale-check: ${hits.length} hit(s)`)

  return hits.length > 0 ? 1 : 0
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? '').href) {
  process.exitCode = main(process.argv.slice(2))
}
