import { ask } from "@tauri-apps/plugin-dialog"
import { invoke } from "@tauri-apps/api/core"
import { clsx, type ClassValue } from "clsx"
import { twMerge } from "tailwind-merge"

export const cn = (...inputs: ClassValue[]) => twMerge(clsx(inputs))
export const call = <T = unknown>(action: string, data: Record<string, unknown> = {}) =>
  invoke<T>("call", { action, data })
export const confirm = (message: string) => ask(message, { title: "Confirmar operação" })
export async function openProfile() {
  await invoke("open_profile")
}
export const unknown = "Indisponível"

export function bytes(value?: number | null) {
  if (value == null) return unknown
  const units = ["B", "KiB", "MiB", "GiB", "TiB"]
  const i = Math.min(units.length - 1, value < 1024 ? 0 : Math.floor(Math.log(value) / Math.log(1024)))
  return `${(value / 1024 ** i).toLocaleString("pt-BR", { maximumFractionDigits: 1 })} ${units[i]}`
}

export const date = (value: number | null) => value == null ? "Em andamento" : new Date(value * 1000).toLocaleString("pt-BR")

export type Snapshot = {
  state: string; pid: number | null; stream: string; managed: boolean; backup: boolean
  player_admin?: boolean
  backup_issue?: string | null
  lines: [number, string][]; events: string[]; players: string[] | null; uptime: number | null
  player_metrics?: Record<string, { ping?: string; dimension?: string }>
  version: string | null; loader: string | null; tps: number | null; mspt: number | null
  agent: string; playit_addresses: string[]; playit_logs: string[]; playit_error: string | null
  chunky: string | null; external_status?: { count?: number; sample?: string[] }
}
export type Sample = {
  time: number; cpu: number; ram: number; gpu?: number; used: number; available: number
  cores: number[]; temperatures: Record<string, number>; mhz: number | null
  read: number | null; write: number | null; rx: number | null; tx: number | null
  swap: number; swap_total: number; disk: number
  server?: { cpu: number | null; ram: number; identity?: string; heap_initial?: number | null
    heap_max?: number | null; heap_committed?: number | null } | null
  client?: { cpu: number | null; ram: number } | null
  identity?: string; gap?: boolean
  vram?: number; vram_total?: number; gpu_temp?: number
  tps?: number | null; mspt?: number | null
}
export type Diagnostic = {
  category: string; severity: string; description: string; evidence: string; cause: string; fix: string
}
export type Preferences = { notifications: string[]; delivery: "native" | "interface"; history_limit: number
  pause_schedules: boolean; reduce_motion: boolean; minimize_on_launch: boolean }
export type Notice = { message: string; severity: "info" | "warning" | "error" }
export type Poll = { root: string; name: string; snapshot: Snapshot; sample: Sample | null
  interval?: number; notices?: Notice[]; preferences?: Preferences
  address: string; identity?: string; telemetry_error?: string | null; diagnostics?: Diagnostic[] }
export type Notify = (message: string, error?: boolean) => void
export type Run = (action: string, data?: Record<string, unknown>) => Promise<boolean>
export const states: Record<string, string> = {
  online: "On-line", offline: "Desligado", iniciando: "Iniciando", desligando: "Desligando",
  externo: "Processo externo", erro: "Falha",
}
