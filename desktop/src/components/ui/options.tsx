import { ChevronDown } from "lucide-react"
import { AnimatePresence, motion, useIsPresent, useReducedMotion } from "motion/react"
import { useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react"
import { createPortal } from "react-dom"
import { dropdownSpring, quick } from "../../animation"
import { cn } from "../../lib"

export type Option = { value: string; label: string }

export function useOptions<T extends HTMLInputElement | HTMLButtonElement>(options: Option[], onSelect: (value: string) => void, selected = -1) {
  const id = useId()
  const anchor = useRef<T>(null)
  const [open, setOpen] = useState(false)
  const [index, setIndex] = useState(-1)
  const search = useRef({ text: "", time: 0 })
  const expanded = open && options.length > 0
  const active = expanded && index < options.length ? index : -1

  function choose(value: string) {
    setOpen(false)
    onSelect(value)
  }

  useLayoutEffect(() => {
    const list = document.getElementById(id)
    const option = document.getElementById(`${id}-${active}`)
    if (!list || !option) return
    const bottom = option.offsetTop + option.offsetHeight
    if (option.offsetTop < list.scrollTop) list.scrollTop = option.offsetTop
    else if (bottom > list.scrollTop + list.clientHeight) list.scrollTop = bottom - list.clientHeight
  }, [id, active])

  useEffect(() => {
    if (!expanded) return
    function dismiss(event: PointerEvent) {
      const target = event.target as Node
      if (!anchor.current?.contains(target) && !document.getElementById(id)?.contains(target)) setOpen(false)
    }
    function onScroll(event: Event) {
      if (event.target !== document.getElementById(id)) setOpen(false)
    }
    const close = () => setOpen(false)
    document.addEventListener("pointerdown", dismiss)
    window.addEventListener("scroll", onScroll, true)
    window.addEventListener("resize", close)
    return () => {
      document.removeEventListener("pointerdown", dismiss)
      window.removeEventListener("scroll", onScroll, true)
      window.removeEventListener("resize", close)
    }
  }, [expanded, id])

  function show(start = selected) {
    setIndex(start)
    setOpen(true)
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement | HTMLButtonElement>) {
    const { key } = event
    const editable = event.currentTarget instanceof HTMLInputElement
    if (event.nativeEvent.isComposing || !options.length) return

    if (key === "Escape" && expanded) {
      event.preventDefault()
      event.stopPropagation()
      setOpen(false)
    } else if ((key === "Enter" || (!editable && key === " ")) && expanded && active >= 0) {
      event.preventDefault()
      choose(options[active].value)
    } else if (key === "ArrowDown" || key === "ArrowUp") {
      event.preventDefault()
      const direction = key === "ArrowDown" ? 1 : -1
      const edge = direction === 1 ? 0 : options.length - 1
      show(expanded && active >= 0 ? Math.max(0, Math.min(options.length - 1, active + direction)) : selected >= 0 ? selected : edge)
    } else if (!editable && expanded && (key === "Home" || key === "End")) {
      event.preventDefault()
      setIndex(key === "Home" ? 0 : options.length - 1)
    } else if (!editable && key.length === 1 && key !== " " && !event.ctrlKey && !event.metaKey && !event.altKey) {
      const now = Date.now()
      const letter = key.toLocaleLowerCase()
      const text = now - search.current.time < 500 ? search.current.text + letter : letter
      search.current = { text, time: now }
      const prefix = [...text].every(char => char === letter) ? letter : text
      const start = prefix.length === 1 ? (expanded ? active : selected) + 1 : 0
      const offset = options.findIndex((_, i) =>
        options[(i + start) % options.length].label.toLocaleLowerCase().startsWith(prefix))
      if (offset >= 0) show((offset + start) % options.length)
    }
  }

  return {
    anchor, show, close: () => setOpen(false),
    bindings: {
      role: "combobox" as const, "aria-expanded": expanded,
      "aria-controls": expanded ? id : undefined,
      "aria-activedescendant": active >= 0 ? `${id}-${active}` : undefined,
      onBlur: () => setOpen(false), onKeyDown,
    },
    popup: <AnimatePresence>{expanded && <OptionsPopup key={id} id={id} anchor={anchor.current!}
      options={options} active={active} selected={selected} onChoose={choose} />}</AnimatePresence>,
  }
}

function OptionsPopup({ id, anchor, options, active, selected, onChoose }: {
  id: string; anchor: HTMLInputElement | HTMLButtonElement; options: Option[]; active: number; selected: number; onChoose: (value: string) => void
}) {
  const reduce = useReducedMotion()
  const present = useIsPresent()
  const ref = useRef<HTMLDivElement>(null)
  const rect = anchor.getBoundingClientRect()
  const below = window.innerHeight - rect.bottom - 8
  const above = rect.top - 8
  const up = below < Math.min(240, options.length * 34) && above > below
  const hidden = { opacity: 0, scale: reduce ? 1 : 0.98, y: reduce ? 0 : up ? 5 : -5 }
  const width = Math.min(rect.width, window.innerWidth - 16)
  const left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8))
  const portal = anchor.closest("dialog") ?? document.body

  useLayoutEffect(() => {
    const popup = ref.current!
    popup.showPopover?.()
  }, [])

  return createPortal(<motion.div ref={ref} id={id} popover="manual" role="listbox"
    aria-label={anchor.getAttribute("aria-label") ?? undefined}
    aria-hidden={!present} inert={!present}
    className="fixed z-50 m-0 w-max overflow-y-auto overscroll-contain rounded-[.6rem] border border-border bg-card text-sm text-foreground"
    style={{
      inset: "auto", left,
      top: up ? undefined : rect.bottom + 4, bottom: up ? window.innerHeight - rect.top + 4 : undefined,
      minWidth: width,
      maxWidth: window.innerWidth - left - 8,
      maxHeight: Math.max(0, Math.min(280, up ? above : below)),
      transformOrigin: up ? "bottom left" : "top left",
    }}
    initial={hidden} animate={{ opacity: 1, scale: 1, y: 0 }} exit={{ ...hidden, transition: quick }}
    transition={{ ...dropdownSpring, opacity: quick }}>
    {options.map(({ label, value }, i) => <div role="option" id={`${id}-${i}`} key={i}
      aria-selected={selected === i}
      className={cn("flex cursor-default items-center gap-2 px-3 py-2 wrap-anywhere hover:bg-muted", active === i && "bg-muted")}
      onMouseDown={event => event.preventDefault()} onClick={() => onChoose(value)}>
      <span aria-hidden className="w-4 shrink-0">{selected === i && "✓"}</span>
      {i < 8 && !reduce ? <motion.span initial={{ opacity: 0, y: -3 }} animate={{ opacity: 1, y: 0 }}
        transition={{ ...dropdownSpring, delay: i * 0.009, opacity: { ...quick, delay: i * 0.009 } }}>{label}</motion.span> : label}
    </div>)}
  </motion.div>, portal)
}

export function Select({ options, value, onChange, className, "aria-label": label }: {
  options: Option[]; value: string | number; onChange: (value: string) => void; className?: string; "aria-label": string
}) {
  const selected = options.findIndex(option => option.value === String(value))
  const { anchor, bindings, show, close, popup } = useOptions<HTMLButtonElement>(options, next => {
    if (next !== String(value)) onChange(next)
  }, selected)
  return <>
    <button ref={anchor} type="button" aria-label={label} {...bindings}
      className={cn("input inline-flex items-center justify-between gap-2 text-left", className)}
      onClick={() => bindings["aria-expanded"] ? close() : show()}>
      <span className="truncate">{(options[selected] ?? options[0])?.label}</span>
      <DisclosureArrow open={bindings["aria-expanded"]} />
    </button>
    {popup}
  </>
}

export function DisclosureArrow({ open }: { open: boolean }) {
  const reduce = useReducedMotion()
  return <motion.span aria-hidden className="inline-flex shrink-0" initial={false}
    animate={{ rotate: open ? 180 : 0 }} transition={reduce ? { duration: 0 } : dropdownSpring}><ChevronDown className="size-3.5" /></motion.span>
}
