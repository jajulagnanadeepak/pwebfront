// Prints facts for framework detection as one line of JSON.
// Argument: the app folder, relative to the repository.
//
// Reads only the file names listed in PWEB_APP_FILES and PWEB_ROOT_FILES, never follows a
// symbolic link, and refuses an app folder that resolves outside the repository.
import { lstatSync, readdirSync, readFileSync, realpathSync } from "node:fs"
import { join, sep } from "node:path"

const MAX_TEXT = 256 * 1024
const MAX_ENTRIES = 2000
const appFiles = JSON.parse(process.env.PWEB_APP_FILES ?? "[]")
const rootFiles = JSON.parse(process.env.PWEB_ROOT_FILES ?? "[]")

function done(result) {
  process.stdout.write(JSON.stringify(result) + "\n")
  process.exit(0)
}

function listing(dir) {
  return readdirSync(dir, { withFileTypes: true })
    .slice(0, MAX_ENTRIES)
    .map((entry) => (entry.isDirectory() ? `${entry.name}/` : entry.name))
}

function texts(dir, names) {
  const found = {}
  for (const name of names) {
    let stat
    try {
      stat = lstatSync(join(dir, name))
    } catch {
      continue
    }
    // lstat: a symbolic link is not a file here, so it is never read.
    if (!stat.isFile() || stat.size > MAX_TEXT) continue
    found[name] = readFileSync(join(dir, name), "utf8")
  }
  return found
}

const source = realpathSync("/workspace/src")
let app
try {
  app = realpathSync(join(source, process.argv[2] ?? "."))
} catch {
  done({ error: "missing_root" })
}
if (app !== source && !app.startsWith(source + sep)) done({ error: "root_escapes" })
if (!lstatSync(app).isDirectory()) done({ error: "root_not_dir" })

done({
  app_files: listing(app),
  app_text: texts(app, appFiles),
  root_files: listing(source),
  root_text: texts(source, rootFiles),
})
