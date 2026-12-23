"use client"

import { useDeferredValue, useState } from "react"

import { SimpleSelect } from "@/components/forms/simple-select"
import { Pager } from "@/components/pager"
import { EmptyState, LoadingRows, Panel, QueryView } from "@/components/states"
import { Time } from "@/components/time"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { useAuditEvents } from "@/lib/queries"

const PAGE_SIZE = 25
const ALL = "all"

/** Audit actions are "area.verb"; filtering by area uses the prefix. */
export const AUDIT_AREAS = [
  { value: ALL, label: "Every event" },
  { value: "login.", label: "Sign-ins" },
  { value: "account.", label: "Accounts" },
  { value: "user.", label: "People (administration)" },
  { value: "project.", label: "Projects" },
  { value: "repository.", label: "Repositories" },
  { value: "deployment.", label: "Deployments" },
  { value: "hosting.", label: "Hosting" },
  { value: "variable.", label: "Variables" },
  { value: "domain.", label: "Domains" },
  { value: "github.", label: "GitHub" },
  { value: "platform.", label: "Platform" },
]

export function AuditLog() {
  const [area, setArea] = useState(ALL)
  const [search, setSearch] = useState("")
  const [offset, setOffset] = useState(0)
  // Typing does not send a request per key press: the query follows the deferred value.
  const deferred = useDeferredValue(search)
  const query = useAuditEvents({
    action: area === ALL ? "" : area,
    search: deferred,
    offset,
    limit: PAGE_SIZE,
  })
  const filtered = area !== ALL || search.trim() !== ""

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-3">
        <SimpleSelect
          aria-label="Kind of event"
          className="w-56"
          value={area}
          onChange={(value) => {
            setArea(value)
            setOffset(0)
          }}
          options={AUDIT_AREAS}
        />
        <Input
          type="search"
          aria-label="Search the audit trail"
          placeholder="Search by text, email or address"
          className="max-w-xs"
          value={search}
          onChange={(event) => {
            setSearch(event.target.value)
            setOffset(0)
          }}
        />
      </div>
      <QueryView query={query} loading={<LoadingRows rows={5} label="Loading the audit trail" />}>
        {({ items, total }) =>
          items.length === 0 ? (
            <EmptyState
              title={filtered ? "No events match" : "No events yet"}
              action={
                filtered && (
                  <Button
                    variant="outline"
                    onClick={() => {
                      setArea(ALL)
                      setSearch("")
                      setOffset(0)
                    }}
                  >
                    Clear filters
                  </Button>
                )
              }
            >
              {filtered
                ? "Try another kind of event, or fewer words."
                : "Sign-ins and every change people make are recorded here."}
            </EmptyState>
          ) : (
            <div className="space-y-4">
              <Panel className="overflow-x-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="pl-4">Event</TableHead>
                      <TableHead>Person</TableHead>
                      <TableHead>Address</TableHead>
                      <TableHead className="pr-4 text-right">When</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {items.map((event) => (
                      <TableRow key={event.id}>
                        <TableCell className="max-w-md py-3 pl-4 whitespace-normal">
                          <span className="block break-words">{event.summary}</span>
                          <span className="font-mono text-xs text-muted-foreground">
                            {event.action}
                          </span>
                        </TableCell>
                        <TableCell className="text-sm">
                          {event.user_email ?? (
                            <span className="text-muted-foreground">No account</span>
                          )}
                        </TableCell>
                        <TableCell className="font-mono text-xs text-muted-foreground">
                          {event.ip_address ?? "—"}
                        </TableCell>
                        <TableCell className="pr-4 text-right text-sm text-muted-foreground">
                          <Time iso={event.created_at} />
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </Panel>
              <Pager
                offset={offset}
                shown={items.length}
                total={total}
                pageSize={PAGE_SIZE}
                onChange={setOffset}
              />
            </div>
          )
        }
      </QueryView>
    </div>
  )
}
