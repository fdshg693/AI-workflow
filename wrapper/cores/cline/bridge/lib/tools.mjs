// エージェントに渡すファイルツール。作業ディレクトリの外と保護パスは、ツールのエラー（throw）で拒否する。
// cline-wrapper/lib/repo-tools.mjs（read_file / list_files / grep_search）の移植に、書き込みツールを足したもの。
// 純 Node（createTool と zod 以外の依存なし）なので、SDK を呼ばずに単体テストできる。

import { existsSync, mkdirSync, readFileSync, readdirSync, realpathSync, statSync, writeFileSync } from "node:fs"
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from "node:path"
import { createTool } from "@cline/agents"
import { z } from "zod"

export const SKIP_DIRS = new Set([
  "node_modules", ".git", ".hg", ".svn", "dist", "build", ".next", ".turbo",
  ".vercel", "coverage", ".cache", "__pycache__", ".venv", "venv", ".tox",
])
export const MAX_GREP_MATCHES = 60
export const MAX_LINE_PREVIEW = 240
export const MAX_GREP_FILES = 4000
export const MAX_READ_BYTES = 60_000
export const MAX_LIST_FILES = 800

export const READ_TOOL_NAMES = ["read_file", "list_files", "grep_search"]
export const WRITE_TOOL_NAMES = ["write_file", "replace_in_file"]

// macOS / Windows のファイルシステムは既定で大文字小文字を区別しないので、保護パスの比較は casefold で行う
const fold = (p) => p.toLowerCase()

/** 存在しない末尾を残したまま、存在する祖先を realpath で解決する（シンボリックリンク経由の脱出を見抜くため）。 */
export function realpathLoose(target) {
  const rest = []
  let current = target
  while (!existsSync(current)) {
    const parent = dirname(current)
    if (parent === current) break
    rest.unshift(basename(current))
    current = parent
  }
  let base
  try {
    base = realpathSync.native(current)
  } catch {
    base = current
  }
  return rest.length ? join(base, ...rest) : base
}

export function isInside(root, target) {
  return target === root || target.startsWith(root.endsWith(sep) ? root : root + sep)
}

export function isTextFile(path) {
  try {
    return !readFileSync(path).includes(0) // NUL バイトがあればバイナリ
  } catch {
    return false
  }
}

export function globToRegex(glob) {
  if (!glob) return null
  const escaped = glob.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*").replace(/\?/g, ".")
  return new RegExp(`(^|[\\\\/])${escaped}$`)
}

/**
 * @param {{ workdir: string, protectedPaths?: string[], allowWrite: boolean }} options
 * @returns {{ tools: import("@cline/agents").AgentTool[], policy: ReturnType<typeof makePolicy> }}
 */
export function makeTools({ workdir, protectedPaths = [], allowWrite }) {
  const policy = makePolicy(workdir, protectedPaths)
  const tools = [readFileTool(policy), listFilesTool(policy), grepSearchTool(policy)]
  if (allowWrite) tools.push(writeFileTool(policy), replaceInFileTool(policy))
  return { tools, policy }
}

export function makePolicy(workdir, protectedPaths) {
  const root = realpathLoose(resolve(workdir))
  const protectedSet = new Set(protectedPaths.map((p) => fold(realpathLoose(resolve(root, p)))))
  const isProtected = (abs) => protectedSet.has(fold(abs))
  const display = (abs) => relative(root, abs).split(sep).join("/") || "."

  /** 作業ディレクトリ内・保護外の実パスにする。違反は throw（ツールのエラー結果になる）。 */
  function resolvePath(raw) {
    const input = raw == null || raw === "" ? "." : String(raw)
    const target = realpathLoose(isAbsolute(input) ? resolve(input) : resolve(root, input))
    if (!isInside(root, target)) throw new Error(`path outside the working directory: ${input}`)
    if (isProtected(target)) throw new Error(`access to this file is not allowed: ${input}`)
    return target
  }

  /** ディレクトリを辿り、保護ファイルとシンボリックリンク経由の外部ファイルを除いて onFile に渡す。 */
  function walkFiles(base, onFile, maxFiles) {
    const stack = [base]
    let count = 0
    while (stack.length) {
      const dir = stack.pop()
      let entries
      try {
        entries = readdirSync(dir, { withFileTypes: true })
      } catch {
        continue
      }
      for (const e of entries) {
        if (count >= maxFiles) return
        const full = join(dir, e.name)
        if (e.isDirectory()) {
          if (!SKIP_DIRS.has(e.name)) stack.push(full)
        } else if (e.isFile() || e.isSymbolicLink()) {
          let real
          try {
            real = realpathSync.native(full)
            if (!statSync(real).isFile()) continue
          } catch {
            continue
          }
          if (!isInside(root, real) || isProtected(real) || isProtected(full)) continue
          count++
          onFile(full)
        }
      }
    }
  }

  return { root, resolvePath, walkFiles, display, isProtected }
}

function readFileTool(policy) {
  return createTool({
    name: "read_file",
    description:
      "Read a text file in the working directory, returning its content with 1-based line numbers. " +
      "Optionally limit to a line range with startLine/endLine. Output is capped to keep context small.",
    inputSchema: z.object({
      path: z.string().min(1).describe("File path relative to the working directory."),
      startLine: z.number().int().min(1).optional().describe("1-based start line (inclusive)."),
      endLine: z.number().int().min(1).optional().describe("1-based end line (inclusive)."),
    }),
    async execute(input) {
      const target = policy.resolvePath(input.path)
      const content = readFileSync(target, "utf-8")
      const lines = content.split(/\r?\n/)
      const start = Math.max(1, input.startLine ?? 1)
      const end = Math.min(lines.length, input.endLine ?? lines.length)
      const slice = lines.slice(start - 1, end)
      let numbered = ""
      let bytes = 0
      for (let i = 0; i < slice.length; i++) {
        const row = `${String(start + i).padStart(6)}| ${slice[i]}`
        bytes += row.length + 1
        if (bytes > MAX_READ_BYTES) {
          numbered += `... (truncated at ${MAX_READ_BYTES} bytes; use startLine/endLine to read further)\n`
          break
        }
        numbered += row + "\n"
      }
      return {
        path: policy.display(target),
        totalLines: lines.length,
        shownRange: [start, start + slice.length - 1],
        content: numbered,
      }
    },
  })
}

function listFilesTool(policy) {
  return createTool({
    name: "list_files",
    description:
      "List files under a directory of the working directory (recursive). Skips dependency/build folders.",
    inputSchema: z.object({
      path: z.string().optional().describe("Directory relative to the working directory. Defaults to '.'."),
      glob: z.string().optional().describe("Optional file name filter like '*.ts'."),
    }),
    async execute(input) {
      const base = policy.resolvePath(input.path)
      if (!statSync(base).isDirectory()) throw new Error(`not a directory: ${input.path ?? "."}`)
      const globRe = globToRegex(input.glob)
      const files = []
      policy.walkFiles(base, (f) => {
        if (!globRe || globRe.test(f)) files.push(policy.display(f))
      }, MAX_LIST_FILES)
      files.sort()
      return { truncated: files.length >= MAX_LIST_FILES, files }
    },
  })
}

function grepSearchTool(policy) {
  return createTool({
    name: "grep_search",
    description:
      "Search files in the working directory with a regular expression (tested per line, case-insensitive by default). " +
      "Returns matching files, line numbers, and a short preview of each match. Glob filter is optional (e.g. '*.py').",
    inputSchema: z.object({
      pattern: z.string().min(1).describe("Regular expression to match per line."),
      path: z.string().optional().describe("File or directory relative to the working directory. Defaults to '.'."),
      glob: z.string().optional().describe("Optional file name filter like '*.py'."),
      caseSensitive: z.boolean().optional().describe("Case-sensitive match. Defaults to false."),
    }),
    async execute(input) {
      let re
      try {
        re = new RegExp(input.pattern, input.caseSensitive ? "u" : "iu")
      } catch (err) {
        throw new Error(`invalid regex: ${err.message}`)
      }
      const base = policy.resolvePath(input.path)
      const globRe = globToRegex(input.glob)
      const files = []
      const collect = (f) => {
        if (!globRe || globRe.test(f)) files.push(f)
      }
      if (statSync(base).isFile()) collect(base)
      else policy.walkFiles(base, collect, MAX_GREP_FILES)
      const matches = []
      let scanned = 0
      for (const file of files) {
        if (matches.length >= MAX_GREP_MATCHES) break
        if (!isTextFile(file)) continue
        scanned++
        const lines = readFileSync(file, "utf-8").split(/\r?\n/)
        for (let i = 0; i < lines.length && matches.length < MAX_GREP_MATCHES; i++) {
          if (re.test(lines[i])) {
            matches.push({ path: policy.display(file), line: i + 1, preview: lines[i].slice(0, MAX_LINE_PREVIEW) })
          }
        }
      }
      return { filesScanned: scanned, truncated: matches.length >= MAX_GREP_MATCHES, matches }
    },
  })
}

function writeFileTool(policy) {
  return createTool({
    name: "write_file",
    description:
      "Create a file in the working directory, or overwrite it with the given content. Parent directories are created.",
    inputSchema: z.object({
      path: z.string().min(1).describe("File path relative to the working directory."),
      content: z.string().describe("The full new content of the file."),
    }),
    async execute(input) {
      const target = policy.resolvePath(input.path)
      if (existsSync(target) && statSync(target).isDirectory()) throw new Error(`is a directory: ${input.path}`)
      const created = !existsSync(target)
      mkdirSync(dirname(target), { recursive: true })
      writeFileSync(target, input.content, "utf-8")
      return { path: policy.display(target), created, bytes: Buffer.byteLength(input.content) }
    },
  })
}

function replaceInFileTool(policy) {
  return createTool({
    name: "replace_in_file",
    description:
      "Replace an exact string in an existing file of the working directory. oldString must occur exactly once " +
      "unless replaceAll is true. Read the file first to copy the exact text, including indentation.",
    inputSchema: z.object({
      path: z.string().min(1).describe("File path relative to the working directory."),
      oldString: z.string().min(1).describe("Exact text to replace."),
      newString: z.string().describe("Replacement text."),
      replaceAll: z.boolean().optional().describe("Replace every occurrence. Defaults to false."),
    }),
    async execute(input) {
      const target = policy.resolvePath(input.path)
      const content = readFileSync(target, "utf-8")
      const count = content.split(input.oldString).length - 1
      if (count === 0) throw new Error(`oldString not found in ${input.path}`)
      if (count > 1 && !input.replaceAll) {
        throw new Error(`oldString occurs ${count} times in ${input.path}; add context or set replaceAll`)
      }
      const next = input.replaceAll
        ? content.split(input.oldString).join(input.newString)
        : content.replace(input.oldString, () => input.newString)
      writeFileSync(target, next, "utf-8")
      return { path: policy.display(target), replacements: input.replaceAll ? count : 1 }
    },
  })
}
