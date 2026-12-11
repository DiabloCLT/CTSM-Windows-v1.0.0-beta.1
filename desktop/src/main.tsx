import { createRoot } from "react-dom/client"
import { MotionConfig } from "motion/react"
import { spring } from "./animation"
import { App } from "./app"
import "./styles.css"

createRoot(document.getElementById("root")!).render(
  <MotionConfig reducedMotion="user" transition={spring}>
    <App />
  </MotionConfig>,
)
