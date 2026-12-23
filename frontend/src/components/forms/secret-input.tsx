"use client"

import { Eye, EyeOff } from "lucide-react"
import { useState, type ComponentProps } from "react"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"

/** An input whose text is hidden until the person asks to see what they typed. */
export function SecretInput(props: ComponentProps<typeof Input>) {
  const [visible, setVisible] = useState(false)
  const Icon = visible ? EyeOff : Eye
  return (
    <div className="relative">
      <Input {...props} type={visible ? "text" : "password"} className="pr-10" />
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        className="absolute top-0.5 right-0.5"
        aria-label={visible ? "Hide text" : "Show text"}
        aria-pressed={visible}
        onClick={() => setVisible(!visible)}
      >
        <Icon />
      </Button>
    </div>
  )
}
