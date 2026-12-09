
import type { HTMLAttributes } from 'react'

import { cn } from '@/utils/cn'

export type StatusTone =
  | 'neutral'
  | 'sage'
  | 'warning'
  | 'critical'
  | 'accent'

const tones: Record<StatusTone, string> = {
  neutral:
    'border-border bg-surface-elevated text-muted-foreground',

  sage:
    'border-sage/25 bg-sage/10 text-sage',

  warning:
    'border-warning/25 bg-warning/10 text-warning',

  critical:
    'border-critical/25 bg-critical/10 text-critical',

  accent:
    'border-ai-accent/25 bg-ai-accent/10 text-ai-accent',
}

export function StatusBadge({
  tone = 'neutral',
  className,
  ...props
}: HTMLAttributes<HTMLSpanElement> & {
  tone?: StatusTone
}) {
  return (
    <span
      className={cn(
        'inline-flex min-h-6 items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium leading-4 transition-colors duration-200',
        tones[tone],
        className,
      )}
      {...props}
    />
  )
}
