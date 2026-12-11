import { motion } from "motion/react"
import { useEffect, useId, useRef, type ReactNode } from "react"
import { cn } from "../../lib"
import { panel } from "../../animation"

export function Dialog({ title, wide, onClose, children }: { title: string; wide?: boolean; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null)
  const id = useId()
  useEffect(() => {
    const dialog = ref.current
    dialog?.showModal()
    return () => dialog?.close()
  }, [])
  return <motion.dialog ref={ref} {...panel} aria-labelledby={id} className={cn("app-dialog", wide && "app-dialog-wide")}
    onCancel={event => { event.preventDefault(); onClose() }}>
    <h2 id={id} className="text-lg font-semibold">{title}</h2>
    {children}
  </motion.dialog>
}
