interface TooltipEntry {
  name?: string;
  value?: number | string;
  dataKey?: string;
  color?: string;
}

interface ChartTooltipProps {
  active?: boolean;
  label?: string;
  payload?: TooltipEntry[];
  labelMap?: Record<string, string>;
  extraRow?: (payload: TooltipEntry[]) => { label: string; value: string } | null;
}

export default function ChartTooltip({
  active,
  label,
  payload,
  labelMap,
  extraRow,
}: ChartTooltipProps) {
  if (!active || !payload || payload.length === 0) return null;

  const extra = extraRow ? extraRow(payload) : null;

  return (
    <div className="min-w-[180px] rounded-xl border border-zinc-800 bg-zinc-950 px-3.5 py-2.5 text-xs text-zinc-50 shadow-xl">
      {label && <p className="mb-2 font-semibold text-white">{label}</p>}
      <div className="space-y-1.5">
        {payload.map((entry, idx) => {
          const rawKey = String(entry.dataKey || entry.name || idx);
          const displayLabel = (labelMap && labelMap[rawKey]) || entry.name || rawKey;
          return (
            <div key={`${rawKey}-${idx}`} className="flex items-center justify-between gap-5">
              <span className="text-zinc-400">{displayLabel}</span>
              <span className="font-semibold text-white tabular-nums">
                {typeof entry.value === 'number'
                  ? entry.value.toLocaleString('vi-VN')
                  : entry.value ?? 0}
              </span>
            </div>
          );
        })}
      </div>
      {extra && (
        <>
          <div className="my-2 border-t border-zinc-800" />
          <div className="flex items-center justify-between gap-5">
            <span className="text-zinc-400">{extra.label}</span>
            <span className="font-semibold text-emerald-400 tabular-nums">{extra.value}</span>
          </div>
        </>
      )}
    </div>
  );
}
