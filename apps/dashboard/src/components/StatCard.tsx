import { Card, CardContent } from '@/components/ui/card';

export type StatDeltaTone = 'positive' | 'negative' | 'neutral';

interface StatCardProps {
  label: string;
  value: string | number;
  subtext: string;
  delta?: string;
  tone?: StatDeltaTone;
}

export default function StatCard({
  label,
  value,
  subtext,
  delta,
  tone = 'neutral',
}: StatCardProps) {
  const pillClass =
    tone === 'positive'
      ? 'border-emerald-500/25 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400'
      : tone === 'negative'
        ? 'border-rose-500/25 bg-rose-500/10 text-rose-600 dark:text-rose-400'
        : 'border-border bg-muted/60 text-muted-foreground';

  return (
    <Card className="border-border shadow-none rounded-xl">
      <CardContent className="p-5">
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-medium text-muted-foreground truncate">{label}</span>
          {delta && (
            <span
              className={`inline-flex items-center gap-0.5 rounded-md border px-1.5 py-0.5 text-[11px] font-semibold tabular-nums shrink-0 ${pillClass}`}
            >
              {delta}
            </span>
          )}
        </div>
        <div className="mt-2.5 text-2xl font-bold tracking-tight text-foreground tabular-nums truncate">
          {value}
        </div>
        <p className="mt-1 text-xs text-muted-foreground truncate">{subtext}</p>
      </CardContent>
    </Card>
  );
}
