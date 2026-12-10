import { apiFetch } from '../lib/api';
import { useEffect, useRef, useState } from 'react';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { API_BASE_URL, type WSMessage } from '../types';
import type { DateRange } from './DateRangePicker';

interface WordCount {
  text: string;
  count: number;
}

interface WordCloudResponse {
  words: WordCount[];
  message_count: number;
  token_count: number;
  start_date: string | null;
  end_date: string | null;
}

interface PlacedWord {
  text: string;
  count: number;
  left: number;
  top: number;
  fontSize: number;
  color: string;
  vertical: boolean;
}

interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

const NAVY = ['#172554', '#1e3a8a', '#1e40af', '#1d4ed8', '#312e81'];

function dateQuery(dateRange?: DateRange | null): string {
  if (!dateRange) return '';
  const params = new URLSearchParams();
  const start = new Date(dateRange.from.getFullYear(), dateRange.from.getMonth(), dateRange.from.getDate());
  const end = new Date(
    dateRange.to.getFullYear(),
    dateRange.to.getMonth(),
    dateRange.to.getDate(),
    23,
    59,
    59,
    999,
  );
  params.set('start_date', start.toISOString());
  params.set('end_date', end.toISOString());
  return `?${params.toString()}`;
}

function overlaps(a: Box, b: Box, gap: number): boolean {
  return a.x < b.x + b.w + gap && a.x + a.w + gap > b.x && a.y < b.y + b.h + gap && a.y + a.h + gap > b.y;
}

function insideOval(box: Box, cx: number, cy: number, rx: number, ry: number): boolean {
  const corners: Array<[number, number]> = [
    [box.x, box.y],
    [box.x + box.w, box.y],
    [box.x, box.y + box.h],
    [box.x + box.w, box.y + box.h],
  ];
  return corners.every(([x, y]) => {
    const dx = (x - cx) / rx;
    const dy = (y - cy) / ry;
    return dx * dx + dy * dy <= 1;
  });
}

function packWords(words: WordCount[], width: number, height: number): PlacedWord[] {
  const ctx = document.createElement('canvas').getContext('2d');
  if (!ctx || width < 80 || height < 80 || words.length === 0) return [];

  const maxCount = Math.max(words[0]?.count ?? 1, 1);
  const cx = width / 2;
  const cy = height / 2 + 8;
  const rx = width * 0.47;
  const ry = height * 0.43;
  const boxes: Box[] = [];
  const placed: PlacedWord[] = [];
  const maxFont = Math.min(92, Math.max(42, width * 0.2));

  const measure = (text: string, fontSize: number) => {
    ctx.font = `700 ${fontSize}px Inter, system-ui, sans-serif`;
    return ctx.measureText(text).width;
  };

  words.forEach((word, index) => {
    const weight = Math.pow(word.count / maxCount, 1.05);
    const baseSize = Math.round(12 + weight * (maxFont - 12));
    const orientations = index > 5 && index % 5 === 0 && word.text.length <= 12 ? [true, false] : [false];
    let chosen: { box: Box; word: PlacedWord } | null = null;

    for (const vertical of orientations) {
      let fontSize = baseSize;
      for (let shrink = 0; shrink < 4 && !chosen; shrink += 1) {
        const textWidth = measure(word.text, fontSize);
        const textHeight = fontSize * 0.9;
        const boxW = vertical ? textHeight : textWidth;
        const boxH = vertical ? textWidth : textHeight;
        if (boxW > rx * 1.65 || boxH > ry * 1.65) {
          fontSize = Math.max(11, Math.round(fontSize * 0.84));
          continue;
        }
        for (let step = 0; step < 1100; step += 1) {
          const theta = step * 0.38;
          const reach = step / 1100;
          const x = cx + Math.cos(theta) * rx * reach - boxW / 2;
          const y = cy + Math.sin(theta) * ry * reach - boxH / 2;
          const box = { x, y, w: boxW, h: boxH };
          if (!insideOval(box, cx, cy, rx, ry)) continue;
          if (boxes.some((other) => overlaps(box, other, 4))) continue;
          chosen = {
            box,
            word: {
              text: word.text,
              count: word.count,
              left: vertical ? x + (boxW - textWidth) / 2 : x,
              top: vertical ? y + (boxH - textHeight) / 2 : y,
              fontSize,
              color: weight > 0.62 ? NAVY[0] : NAVY[Math.min(NAVY.length - 1, 1 + (index % 4))],
              vertical,
            },
          };
          break;
        }
        if (!chosen) fontSize = Math.max(11, Math.round(fontSize * 0.84));
      }
      if (chosen) break;
    }

    if (chosen) {
      boxes.push(chosen.box);
      placed.push(chosen.word);
    }
  });

  return placed;
}

interface WordCloudChartProps {
  dateRange?: DateRange | null;
  inbox: WSMessage[];
}

export default function WordCloudChart({ dateRange, inbox }: WordCloudChartProps) {
  const [data, setData] = useState<WordCloudResponse | null>(null);
  const [placed, setPlaced] = useState<PlacedWord[]>([]);
  const hostRef = useRef<HTMLDivElement>(null);
  const query = dateQuery(dateRange);
  const incomingStamp = inbox.reduce((stamp, message) => {
    if (message.type !== 'new_event' || !message.data || Array.isArray(message.data)) return stamp;
    return String(message.data.message_id ?? message.data.timestamp ?? stamp);
  }, '');

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const res = await apiFetch(`${API_BASE_URL}/api/analytics/wordcloud${query}`);
        if (!res.ok || cancelled) return;
        setData(await res.json());
      } catch {
        // Bỏ qua lỗi mạng tạm thời; lần làm mới sau sẽ vẽ lại.
      }
    };
    load();
    return () => {
      cancelled = true;
    };
  }, [query, incomingStamp]);

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const draw = () => {
      setPlaced(packWords(data?.words ?? [], host.clientWidth, host.clientHeight));
    };
    draw();
    const observer = new ResizeObserver(draw);
    observer.observe(host);
    return () => observer.disconnect();
  }, [data]);

  const messageCount = data?.message_count ?? 0;

  return (
    <Card className="border-border shadow-sm">
      <CardHeader className="pb-3">
        <CardTitle className="text-base font-semibold">Từ khán giả gửi nhiều nhất</CardTitle>
        <CardDescription className="text-xs">
          {data
            ? `${messageCount.toLocaleString('vi-VN')} tin nhắn trong khoảng đang chọn · chữ lớn là từ xuất hiện nhiều hơn`
            : 'Đang đếm từ trong tin nhắn đã nhận'}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <div ref={hostRef} className="relative h-[440px] overflow-hidden rounded-xl bg-white">
          <p className="pointer-events-none absolute left-3 top-2 z-10 text-[11px] text-slate-400">
            Tin nhắn nhận được
          </p>
          {placed.map((word) => (
            <span
              key={word.text}
              title={`${word.text}: ${word.count.toLocaleString('vi-VN')}`}
              className="absolute select-none whitespace-nowrap font-bold leading-none tracking-tight"
              style={{
                left: word.left,
                top: word.top,
                fontSize: word.fontSize,
                color: word.color,
                fontFamily: 'Inter, system-ui, sans-serif',
                transform: word.vertical ? 'rotate(-90deg)' : undefined,
              }}
            >
              {word.text}
            </span>
          ))}
          {data && data.words.length === 0 && (
            <p className="absolute inset-0 flex items-center justify-center text-xs text-slate-400">
              Chưa có từ nào trong khoảng thời gian này.
            </p>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
