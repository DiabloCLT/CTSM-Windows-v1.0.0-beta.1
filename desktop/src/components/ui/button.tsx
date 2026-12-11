import { Slot } from "@radix-ui/react-slot"
import { cva, type VariantProps } from "class-variance-authority"
import type { ComponentProps } from "react"
import { motion } from "motion/react"
import { quick } from "../../animation"
import { cn } from "../../lib"

// shadcn/ui Button pattern with the desktop surface tokens.
const buttonVariants = cva(
  "inline-flex min-h-9 items-center justify-center gap-2 rounded-md px-3 text-sm font-medium transition-colors duration-(--ui-fast) focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:pointer-events-none disabled:opacity-45 [&_svg]:size-4 [&_svg]:shrink-0",
  { variants: { variant: {
    default: "bg-primary text-primary-foreground hover:bg-[#b8ccff]",
    outline: "border border-border bg-secondary text-foreground hover:bg-muted",
    ghost: "text-muted-foreground hover:bg-muted hover:text-foreground",
    destructive: "border border-border bg-secondary text-[#f1a7aa] hover:bg-[#40262d]",
  } }, defaultVariants: { variant: "outline" } },
)

export function Button({ asChild, variant, className, type = "button", ...props }:
  ComponentProps<"button"> & VariantProps<typeof buttonVariants> & { asChild?: boolean }) {
  const style = cn(buttonVariants({ variant }), className)
  if (asChild) return <Slot className={style} {...props} />
  const { onAnimationStart, onDrag, onDragStart, onDragEnd, ...buttonProps } = props
  return <motion.button type={type} className={style} whileTap={props.disabled ? undefined : { scale: 0.97 }}
    transition={quick} {...buttonProps} />
}
