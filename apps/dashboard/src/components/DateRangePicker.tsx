import { useEffect, useRef, useState } from 'react';
import { Calendar as CalendarIcon, ChevronLeft, ChevronRight } from 'lucide-react';
import { Button } from '@/components/ui/button';

export interface DateRange {
  from: Date;
  to: Date;
  label: string;
}

interface DateRangePickerProps {
  value: DateRange | null;
  onChange: (range: DateRange | null) => void;
}

const PRESETS: { id: string; label: string; getRange: (now: Date) => { from: Date; to: Date } }[] = [
  {
    id: 'today',
    label: 'Hôm nay',
    getRange: (now) => {
      const d = new Date(now.getFullYear(), now.getMonth(), now.getDate());
      return { from: d, to: d };
    },
  },
  {
    id: 'last_7',
    label: '7 ngày qua',
    getRange: (now) => ({
      from: new Date(now.getFullYear(), now.getMonth(), now.getDate() - 6),
      to: new Date(now.getFullYear(), now.getMonth(), now.getDate()),
    }),
  },
  {
    id: 'last_28',
    label: '28 ngày qua',
    getRange: (now) => ({
      from: new Date(now.getFullYear(), now.getMonth(), now.getDate() - 27),
      to: new Date(now.getFullYear(), now.getMonth(), now.getDate()),
    }),
  },
  {
    id: 'this_month',
    label: 'Tháng này',
    getRange: (now) => ({
      from: new Date(now.getFullYear(), now.getMonth(), 1),
      to: new Date(now.getFullYear(), now.getMonth(), now.getDate()),
    }),
  },
];

const MONTHS = [
  'Tháng 1', 'Tháng 2', 'Tháng 3', 'Tháng 4', 'Tháng 5', 'Tháng 6',
  'Tháng 7', 'Tháng 8', 'Tháng 9', 'Tháng 10', 'Tháng 11', 'Tháng 12',
];

function formatShortDate(d: Date): string {
  return d.toLocaleDateString('vi-VN', { day: '2-digit', month: '2-digit', year: 'numeric' });
}

function sameDay(a: Date, b: Date): boolean {
  return (
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  );
}

export default function DateRangePicker({ value, onChange }: DateRangePickerProps) {
  const [open, setOpen] = useState(false);
  const [viewDate, setViewDate] = useState(() => {
    const anchor = value?.to ?? new Date();
    return new Date(anchor.getFullYear(), anchor.getMonth(), 1);
  });
  const [selectingStart, setSelectingStart] = useState<Date | null>(null);
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handleOutside = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', handleOutside);
    return () => document.removeEventListener('mousedown', handleOutside);
  }, []);

  const year = viewDate.getFullYear();
  const month = viewDate.getMonth();
  const firstDayOffset = new Date(year, month, 1).getDay();
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const prevMonthDays = new Date(year, month, 0).getDate();

  const calendarCells: { date: Date; outside: boolean }[] = [];
  for (let i = firstDayOffset - 1; i >= 0; i--) {
    calendarCells.push({ date: new Date(year, month - 1, prevMonthDays - i), outside: true });
  }
  for (let d = 1; d <= daysInMonth; d++) {
    calendarCells.push({ date: new Date(year, month, d), outside: false });
  }
  while (calendarCells.length % 7 !== 0) {
    const nextDay = calendarCells.length - (firstDayOffset + daysInMonth) + 1;
    calendarCells.push({ date: new Date(year, month + 1, nextDay), outside: true });
  }

  const handleDayClick = (clicked: Date) => {
    if (!selectingStart) {
      setSelectingStart(clicked);
      onChange({ from: clicked, to: clicked, label: 'Custom' });
    } else {
      const from = clicked < selectingStart ? clicked : selectingStart;
      const to = clicked < selectingStart ? selectingStart : clicked;
      setSelectingStart(null);
      onChange({ from, to, label: 'Custom' });
      setOpen(false);
    }
  };

  return (
    <div ref={containerRef} className="relative">
      <Button
        type="button"
        variant="outline"
        size="sm"
        onClick={() => setOpen((v) => !v)}
        className="h-8 text-xs gap-2 font-normal"
      >
        <CalendarIcon size={14} className="text-muted-foreground" />
        <span>
          {value ? `${formatShortDate(value.from)} - ${formatShortDate(value.to)}` : 'Tất cả'}
        </span>
      </Button>

      {open && (
        <div className="absolute right-0 mt-2 z-50 flex rounded-xl border border-border bg-popover text-popover-foreground shadow-xl overflow-hidden">
          {/* Presets Column */}
          <div className="w-36 border-r border-border p-2 space-y-0.5 bg-background">
            <button
              type="button"
              onClick={() => {
                setSelectingStart(null);
                onChange(null);
                setOpen(false);
              }}
              className={`w-full text-left px-3 py-1.5 rounded-md text-xs transition-colors ${
                value === null
                  ? 'bg-muted font-medium text-foreground'
                  : 'text-muted-foreground hover:bg-muted/50 hover:text-foreground'
              }`}
            >
              Tất cả
            </button>
            {PRESETS.map((preset) => {
              const active = value?.label === preset.label;
              return (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => {
                    const range = preset.getRange(new Date());
                    setSelectingStart(null);
                    setViewDate(new Date(range.to.getFullYear(), range.to.getMonth(), 1));
                    onChange({ ...range, label: preset.label });
                    setOpen(false);
                  }}
                  className={`w-full text-left px-3 py-1.5 rounded-md text-xs transition-colors ${
                    active
                      ? 'bg-muted font-medium text-foreground'
                      : 'text-muted-foreground hover:bg-muted/50 hover:text-foreground'
                  }`}
                >
                  {preset.label}
                </button>
              );
            })}
          </div>

          {/* Calendar Grid */}
          <div className="p-3.5 w-64 bg-popover">
            <div className="flex items-center justify-between mb-3">
              <button
                type="button"
                onClick={() => setViewDate(new Date(year, month - 1, 1))}
                className="p-1 rounded-md hover:bg-muted text-muted-foreground hover:text-foreground"
              >
                <ChevronLeft size={15} />
              </button>
              <span className="text-xs font-semibold">
                {MONTHS[month]} {year}
              </span>
              <button
                type="button"
                onClick={() => setViewDate(new Date(year, month + 1, 1))}
                className="p-1 rounded-md hover:bg-muted text-muted-foreground hover:text-foreground"
              >
                <ChevronRight size={15} />
              </button>
            </div>

            <div className="grid grid-cols-7 text-center text-[11px] text-muted-foreground mb-1">
              {['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa'].map((day) => (
                <span key={day} className="py-1">
                  {day}
                </span>
              ))}
            </div>

            <div className="grid grid-cols-7 gap-y-1 text-center text-xs">
              {calendarCells.map(({ date, outside }, idx) => {
                const isStart = value ? sameDay(date, value.from) : false;
                const isEnd = value ? sameDay(date, value.to) : false;
                const inRange = value ? date > value.from && date < value.to : false;

                return (
                  <button
                    key={idx}
                    type="button"
                    onClick={() => handleDayClick(date)}
                    className={`h-7 w-full flex items-center justify-center text-xs transition-colors ${
                      isStart || isEnd
                        ? 'bg-primary text-primary-foreground rounded-md font-medium'
                        : inRange
                          ? 'bg-muted text-foreground'
                          : outside
                            ? 'text-muted-foreground/40 hover:bg-muted/40 rounded-md'
                            : 'text-foreground hover:bg-muted rounded-md'
                    }`}
                  >
                    {date.getDate()}
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
