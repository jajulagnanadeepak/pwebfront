"use client"

import { useEffect, useReducer } from "react"

import type { DeploymentStatus, LogLine } from "@/lib/api"

/**
 * The build log as it happens, from the server-sent event stream at
 * /api/deployments/{id}/logs/stream. The server sends every stored line first, then new ones
 * as the worker writes them, and ends the stream once the deployment has finished. If the
 * connection drops, the browser reconnects and the server resumes after the last line seen.
 */
export interface LogStreamState {
  lines: LogLine[]
  status: DeploymentStatus | null
  errorMessage: string | null
  durationSeconds: number | null
  cancelRequested: boolean
  connection: "connecting" | "live" | "reconnecting" | "ended"
}

export type LogStreamAction =
  | { type: "open" }
  | { type: "lines"; lines: LogLine[] }
  | {
      type: "status"
      status: DeploymentStatus
      error_message: string | null
      duration_seconds: number | null
      cancel_requested: boolean
    }
  | { type: "reconnecting" }
  | { type: "end" }

export const initialLogStream: LogStreamState = {
  lines: [],
  status: null,
  errorMessage: null,
  durationSeconds: null,
  cancelRequested: false,
  connection: "connecting",
}

export function reduceLogStream(state: LogStreamState, action: LogStreamAction): LogStreamState {
  switch (action.type) {
    case "open":
      return { ...state, connection: "live" }
    case "lines": {
      // A reconnect resumes after the last line, but never show a line twice regardless.
      const last = state.lines.at(-1)?.sequence ?? -1
      const fresh = action.lines.filter((line) => line.sequence > last)
      return fresh.length ? { ...state, lines: [...state.lines, ...fresh] } : state
    }
    case "status":
      return {
        ...state,
        status: action.status,
        errorMessage: action.error_message,
        durationSeconds: action.duration_seconds,
        cancelRequested: action.cancel_requested,
      }
    case "reconnecting":
      return state.connection === "ended" ? state : { ...state, connection: "reconnecting" }
    case "end":
      return { ...state, connection: "ended" }
  }
}

/** Lines are added in batches, so a 10,000-line backlog does not re-render 10,000 times. */
const BATCH_MS = 60

export function useLogStream(deploymentId: string): LogStreamState {
  const [state, dispatch] = useReducer(reduceLogStream, initialLogStream)

  useEffect(() => {
    const source = new EventSource(
      `/api/deployments/${encodeURIComponent(deploymentId)}/logs/stream`,
    )
    let buffer: LogLine[] = []
    let timer: ReturnType<typeof setTimeout> | null = null
    const flush = () => {
      if (timer) clearTimeout(timer)
      timer = null
      if (buffer.length) dispatch({ type: "lines", lines: buffer })
      buffer = []
    }

    source.onopen = () => dispatch({ type: "open" })
    source.addEventListener("log", (event) => {
      buffer.push(JSON.parse((event as MessageEvent<string>).data) as LogLine)
      timer ??= setTimeout(flush, BATCH_MS)
    })
    source.addEventListener("status", (event) => {
      flush()
      dispatch({ type: "status", ...JSON.parse((event as MessageEvent<string>).data) })
    })
    source.addEventListener("end", () => {
      flush()
      source.close()
      dispatch({ type: "end" })
    })
    source.onerror = () => dispatch({ type: "reconnecting" })

    return () => {
      source.close()
      if (timer) clearTimeout(timer)
    }
  }, [deploymentId])

  return state
}
