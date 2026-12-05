import { useEffect, useRef, useState } from 'react';
import { Calendar as CalendarIcon, ChevronLeft, ChevronRight } from 'lucide-react';
import { Button } from '@/components/ui/button';

export interface DateRange {
  from: Date;
  to: Date;
  label: string;
}

interface DateRangePickerProps {
  value: DateRange;
  onChange: (range: DateRange) => void;
}

const PRESETS: { id: string; label: string; getRange: (now: Date) => { from: Date; to: Date } }[] = [
  {
    id: 'today',
    label: 'Today',
    getRange: (now) => {
      const d = new Date(now.getFullYear(), now.getMonth(), now.getDate());
      return { from: d, to: d };
    },
  },
  {
    id: 'yesterday',
    label: 'Yesterday',
    getRange: (now) => {
      const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
      return { from: d, to: d };
    },
  },
  {
    id: 'this_week',
    label: 'This Week',
    getRange: (now) => {
      const day = now.getDay();
      const from = new Date(now.getFullYear(), now.getMonth(), now.getDate() - day);
      const to = new Date(now.getFullYear(), now.getMonth(), now.getDate());
      return { from, to };
    },
  },
  {
    id: 'last_7',
    label: 'Last 7 Days',
    getRange: (now) => ({
      from: new Date(now.getFullYear(), now.getMonth(), now.getDate() - 6),
      to: new Date(now.getFullYear(), now.getMonth(), now.getDate()),
    }),
  },
  {
    id: 'last_28',
    label: 'Last 28 Days',
    getRange: (now) => ({
      from: new Date(now.getFullYear(), now.getMonth(), now.getDate() - 27),
      to: new Date(now.getFullYear(), now.getMonth(), now.getDate()),
    }),
  },
  {
    id: 'this_month',
    label: 'This Month',
    getRange: (now) => ({
      from: new Date(now.getFullYear(), now.getMonth(), 1),
      to: new Date(now.getFullYear(), now.getMonth(), now.getDate()),
    }),
  },
  {
    id: 'last_month',
    label: 'Last Month',
    getRange: (now) => ({
      from: new Date(now.getFullYear(), now.getMonth() - 1, 1),
      to: new Date(now.getFullYear(), now.getMonth(), 0),
    }),
  },
  {
    id: 'this_year',
    label: 'This Year',
    getRange: (now) => ({
      from: new Date(now.getFullYear(), 0, 1),
      to: new Date(now.getFullYear(), now.getMonth(), now.getDate()),
    }),
  },
];

const MONTHS = [
  'January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December',
];

function formatShortDate(d: Date): string {
  return d.toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' });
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
  const [viewDate, setViewDate] = useState(() => new Date(value.to.getFullYear(), value.to.getMonth(), 1));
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
          {formatShortDate(value.from)} - {formatShortDate(value.to)}
        </span>
      </Button>

      {open && (
        <div className="absolute right-0 mt-2 z-50 flex rounded-xl border border-border bg-popover text-popover-foreground shadow-xl overflow-hidden">
          {/* Presets Column */}
          <div className="w-36 border-r border-border p-2 space-y-0.5 bg-background">
            {PRESETS.map((preset) => {
              const active = value.label === preset.label;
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
                const isStart = sameDay(date, value.from);
                const isEnd = sameDay(date, value.to);
                const inRange = date > value.from && date < value.to;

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
