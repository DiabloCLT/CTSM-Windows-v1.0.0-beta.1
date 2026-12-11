import { animate, motion, useMotionValue, useReducedMotion, useTransform } from "motion/react"
import { memo, useEffect } from "react"
import { unknown } from "./lib"

export const quick = { duration: 0.14, ease: [0.16, 1, 0.3, 1] } as const
export const spring = { type: "spring", visualDuration: 0.27, bounce: 0.08 } as const
export const dropdownSpring = { ...spring, visualDuration: 0.19, bounce: 0 } as const
export const panel = {
  initial: { opacity: 0, y: 7 },
  animate: { opacity: 1, y: 0 },
  exit: { opacity: 0, transition: quick },
  transition: { opacity: quick, y: spring },
}
export const cardMotion = (index: number) => ({
  ...panel,
  transition: { ...panel.transition, opacity: { ...quick, delay: Math.min(index, 5) * 0.021 } },
})

const decimal = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 2 })

export const Count = memo(function Count({ value, suffix = "" }: { value?: number | null; suffix?: string }) {
  const reduce = useReducedMotion()
  const current = useMotionValue(value ?? 0)
  const display = useTransform(() => decimal.format(current.get()) + suffix)
  const available = value != null && Number.isFinite(value)
  useEffect(() => {
    if (!available) return
    if (reduce) { current.jump(value!); return }
    const animation = animate(current, value!, { duration: 0.24, ease: quick.ease })
    return () => animation.stop()
  }, [available, current, reduce, value])
  return available ? <span className="tabular-nums">
    <span className="sr-only">{decimal.format(value!) + suffix}</span>
    <motion.span aria-hidden>{display}</motion.span>
  </span> : unknown
})
