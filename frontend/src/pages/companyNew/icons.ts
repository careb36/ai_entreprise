// The wizard's icons, from the same set as the rest of the app (lucide), keyed
// by the values in ./constants: an autonomy level.
import { Bot, UserCheck, Zap, type LucideIcon } from 'lucide-react'

export const AUTONOMY_ICONS: Record<number, LucideIcon> = { 1: UserCheck, 2: Zap, 3: Bot }
