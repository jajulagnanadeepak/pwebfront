// Runs one build step.
//
// Standard input starts with one line of JSON, {"argv": [...], "env": {...}}. The rest of
// standard input is passed to the program. Environment values, including secrets, travel this
// way so that they never appear in a command line, a file, or the container's configuration.
//
// The program gets its own pipes, which Node.js copies to this process's output. It must not
// inherit them: Node.js makes its standard streams non-blocking, and a program writing to an
// inherited non-blocking pipe fails with EAGAIN when the pipe is full (tar would lose data).
import { spawn } from "node:child_process"
import { constants } from "node:os"

const MAX_HEADER = 8 * 1024 * 1024

function readHeader() {
  return new Promise((resolve, reject) => {
    let buffered = Buffer.alloc(0)
    const onData = (chunk) => {
      buffered = Buffer.concat([buffered, chunk])
      const end = buffered.indexOf(10)
      if (end === -1) {
        if (buffered.length > MAX_HEADER) reject(new Error("step header is too large"))
        return
      }
      process.stdin.off("data", onData)
      process.stdin.off("end", onEnd)
      process.stdin.pause()
      resolve([buffered.subarray(0, end), buffered.subarray(end + 1)])
    }
    const onEnd = () => reject(new Error("no step header on standard input"))
    process.stdin.on("data", onData)
    process.stdin.on("end", onEnd)
  })
}

let header
try {
  const [head, rest] = await readHeader()
  header = { ...JSON.parse(head.toString("utf8")), rest }
} catch (error) {
  process.stderr.write(`pweb: ${error.message}\n`)
  process.exitCode = 126
}

if (header) {
  const { argv, env = {}, rest } = header
  if (!Array.isArray(argv) || argv.length === 0 || argv.some((a) => typeof a !== "string")) {
    process.stderr.write("pweb: the step header has no command\n")
    process.exitCode = 126
  } else {
    const child = spawn(argv[0], argv.slice(1), {
      env: { ...process.env, ...env },
      stdio: ["pipe", "pipe", "pipe"],
    })
    child.stdin.on("error", () => {})
    if (rest.length) child.stdin.write(rest)
    process.stdin.pipe(child.stdin)
    process.stdin.resume()
    child.stdout.pipe(process.stdout)
    child.stderr.pipe(process.stderr)

    for (const signal of ["SIGTERM", "SIGINT", "SIGHUP"]) {
      process.on(signal, () => child.kill(signal))
    }
    child.on("error", (error) => {
      process.stderr.write(`pweb: could not start ${argv[0]}: ${error.message}\n`)
      process.exitCode = 127
      process.stdin.destroy()
    })
    // "close" comes after the program's output has been read to the end. Setting exitCode
    // instead of calling process.exit() lets the last of it reach our own output first.
    child.on("close", (code, signal) => {
      process.exitCode = code ?? 128 + (constants.signals[signal] ?? 1)
      process.stdin.destroy()
    })
  }
}
