import { apiFetch } from '../lib/api';
import { useEffect, useRef, useState } from 'react';
import { ArrowRight, Search } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { formatAction, formatPlatformName, formatTopic } from '@/lib/formatters';
import { useTitleCatalog } from '@/lib/catalog';
import { API_BASE_URL, type ActionType, type MessageItem, type WSMessage } from '../types';
import type { DateRange } from './DateRangePicker';
import ExportMenu from './ExportMenu';
import PlatformLogo from './PlatformLogo';

const PAGE_SIZE = 20;

type StreamAction = 'all' | ActionType;
type ActionCounts = { all: number; reply: number; ignore: number; escalate: number };

const EMPTY_COUNTS: ActionCounts = { all: 0, reply: 0, ignore: 0, escalate: 0 };

interface AudienceStreamProps {
  inbox: WSMessage[];
  dateRange?: DateRange | null;
  onNavigateTab: (tab: 'live' | 'conversations' | 'escalate' | 'logs' | 'demo') => void;
  platformFilter: 'all' | 'youtube' | 'facebook' | 'tiktok';
  sentimentFilter: 'all' | 'positive' | 'neutral' | 'negative';
  filmFilter: string;
  episodeFilter: string;
}

interface StreamPage {
  items: MessageItem[];
  total: number;
  page: number;
  limit: number;
  counts: ActionCounts;
}

function selectedBounds(dateRange?: DateRange | null): { start: Date; end: Date } | null {
  if (!dateRange) return null;
  return {
    start: new Date(dateRange.from.getFullYear(), dateRange.from.getMonth(), dateRange.from.getDate()),
    end: new Date(dateRange.to.getFullYear(), dateRange.to.getMonth(), dateRange.to.getDate(), 23, 59, 59, 999),
  };
}

function eventDate(evt: MessageItem): Date | null {
  const raw = evt.metadata?.created_at || evt.timestamp || evt.created_at;
  if (!raw) return null;
  const parsed = new Date(raw);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

function inSelectedWindow(evt: MessageItem, dateRange?: DateRange | null): boolean {
  const bounds = selectedBounds(dateRange);
  if (!bounds) return true;
  const when = eventDate(evt);
  if (!when) return false;
  return when >= bounds.start && when <= bounds.end;
}

function matchesStreamFilters(
  evt: MessageItem,
  opts: {
    action: StreamAction;
    query: string;
    dateRange?: DateRange | null;
    platformFilter: AudienceStreamProps['platformFilter'];
    sentimentFilter: AudienceStreamProps['sentimentFilter'];
    filmFilter: string;
    episodeFilter: string;
    filmTitle: string;
  },
): boolean {
  if (!inSelectedWindow(evt, opts.dateRange)) return false;
  if (opts.action !== 'all' && evt.action !== opts.action) return false;
  if (opts.platformFilter !== 'all' && !(evt.channel || '').toLowerCase().includes(opts.platformFilter)) return false;
  if (opts.sentimentFilter !== 'all' && (evt.sentiment || 'neutral').toLowerCase() !== opts.sentimentFilter) return false;
  if (opts.filmFilter.trim()) {
    const needle = opts.filmFilter.trim().toLowerCase();
    const filmId = (evt.metadata?.film_id || '').toLowerCase();
    if (!filmId.includes(needle) && !opts.filmTitle.toLowerCase().includes(needle)) return false;
  }
  const episodeText = opts.episodeFilter.trim();
  if (episodeText) {
    const wanted = episodeText.match(/\d{1,3}/);
    if (!wanted) return false;
    const found = (evt.raw_text || evt.text || '').match(/(?:\btập|\btap|\bep\.?)\s*(\d{1,3})\b/i);
    if (!found || Number(found[1]) !== Number(wanted[0])) return false;
  }
  const needle = opts.query.trim().toLowerCase();
  if (!needle) return true;
  const hay = [evt.raw_text, evt.text, evt.message_id, evt.conversation_id, evt.metadata?.film_id, opts.filmTitle]
    .filter(Boolean)
    .join(' ')
    .toLowerCase();
  return hay.includes(needle);
}

export default function AudienceStream({
  inbox,
  dateRange,
  onNavigateTab,
  platformFilter,
  sentimentFilter,
  filmFilter,
  episodeFilter,
}: AudienceStreamProps) {
  const { catalog, resolveFilmTitle, resolveSourceTitle } = useTitleCatalog();
  const [query, setQuery] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');
  const [action, setAction] = useState<StreamAction>('all');
  const [page, setPage] = useState(1);
  const [items, setItems] = useState<MessageItem[]>([]);
  const [total, setTotal] = useState(0);
  const [counts, setCounts] = useState<ActionCounts>(EMPTY_COUNTS);
  const [loaded, setLoaded] = useState(false);
  const seenSocket = useRef<number | null>(null);
  const seenIds = useRef(new Set<string>());
  const itemsRef = useRef<MessageItem[]>([]);
  itemsRef.current = items;
  const liveExtras = useRef<MessageItem[]>([]);
  const requestId = useRef(0);

  const rangeKey = dateRange ? `${dateRange.from.getTime()}-${dateRange.to.getTime()}` : '';
  const filterKey = [debouncedQuery, action, rangeKey, platformFilter, sentimentFilter, filmFilter, episodeFilter].join('\u0000');
  const [appliedFilter, setAppliedFilter] = useState(filterKey);
  if (filterKey !== appliedFilter) {
    setAppliedFilter(filterKey);
    if (page !== 1) setPage(1);
  }
  const requestPage = filterKey === appliedFilter ? page : 1;

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQuery(query.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [query]);

  const buildParams = (pageNumber: number, includePage: boolean) => {
    const params = new URLSearchParams();
    if (includePage) {
      params.set('page', String(pageNumber));
      params.set('limit', String(PAGE_SIZE));
    }
    const bounds = selectedBounds(dateRange);
    if (bounds) {
      params.set('start_date', bounds.start.toISOString());
      params.set('end_date', bounds.end.toISOString());
    }
    if (action !== 'all') params.set('action', action);
    if (debouncedQuery) params.set('q', debouncedQuery);
    if (platformFilter !== 'all') params.set('platform', platformFilter);
    if (sentimentFilter !== 'all') params.set('sentiment', sentimentFilter);
    if (filmFilter.trim()) params.set('film', filmFilter.trim());
    if (episodeFilter.trim()) params.set('episode', episodeFilter.trim());
    return params;
  };

  useEffect(() => {
    const id = ++requestId.current;
    const controller = new AbortController();
    liveExtras.current = [];
    const params = buildParams(requestPage, true);
    apiFetch(`${API_BASE_URL}/api/messages?${params.toString()}`, { signal: controller.signal })
      .then(async (res) => {
        if (!res.ok || id !== requestId.current) return null;
        return (await res.json()) as StreamPage;
      })
      .then((body) => {
        if (!body || id !== requestId.current || !Array.isArray(body.items)) return;
        const serverIds = new Set(body.items.map((item) => item.message_id));
        const extras =
          requestPage === 1
            ? liveExtras.current.filter((item) => item.message_id && !serverIds.has(item.message_id))
            : [];
        for (const item of body.items) {
          if (item.message_id) seenIds.current.add(item.message_id);
        }
        setItems([...extras, ...body.items].slice(0, PAGE_SIZE));
        setTotal((body.total ?? 0) + extras.length);
        setCounts(body.counts ?? EMPTY_COUNTS);
        setLoaded(true);
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === 'AbortError') return;
        if (id === requestId.current) setLoaded(true);
      });
    return () => controller.abort();
  }, [requestPage, filterKey, dateRange, action, debouncedQuery, platformFilter, sentimentFilter, filmFilter, episodeFilter]);

  useEffect(() => {
    if (seenSocket.current === null || inbox.length < seenSocket.current) {
      seenSocket.current = inbox.length;
      return;
    }
    const fresh = inbox.slice(seenSocket.current);
    seenSocket.current = inbox.length;
    if (!fresh.length) return;

    const events: MessageItem[] = [];
    for (const message of fresh) {
      if (message.type === 'new_event' && message.data && !Array.isArray(message.data)) {
        const evt = message.data as MessageItem;
        if (evt.message_id) events.push(evt);
      }
    }
    if (!events.length) return;

    const seen = new Set(seenIds.current);
    let next = itemsRef.current;
    let delta = 0;
    for (const evt of events) {
      const filmId = (evt.metadata?.film_id || '').trim().toUpperCase();
      const matches = matchesStreamFilters(evt, {
        action,
        query: debouncedQuery,
        dateRange,
        platformFilter,
        sentimentFilter,
        filmFilter,
        episodeFilter,
        filmTitle: (filmId && catalog.films[filmId]) || '',
      });
      const onPage = next.some((row) => row.message_id === evt.message_id);
      if (seen.has(evt.message_id)) {
        if (!onPage) continue;
        if (!matches) {
          next = next.filter((row) => row.message_id !== evt.message_id);
          delta -= 1;
          continue;
        }
        next = next.map((row) =>
          row.message_id === evt.message_id ? { ...row, ...evt, rag_sources: evt.rag_sources ?? row.rag_sources } : row,
        );
        continue;
      }
      seen.add(evt.message_id);
      if (!matches) continue;
      delta += 1;
      if (requestPage !== 1) continue;
      liveExtras.current = [evt, ...liveExtras.current.filter((row) => row.message_id !== evt.message_id)];
      next = [evt, ...next.filter((row) => row.message_id !== evt.message_id)].slice(0, PAGE_SIZE);
    }
    seenIds.current = seen;
    if (next !== itemsRef.current) {
      itemsRef.current = next;
      setItems(next);
    }
    if (delta !== 0) setTotal((current) => Math.max(0, current + delta));
  }, [inbox, action, debouncedQuery, dateRange, platformFilter, sentimentFilter, filmFilter, episodeFilter, requestPage, catalog]);

  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const safePage = Math.min(requestPage, pageCount);
  const exportParams = buildParams(1, false);
  exportParams.set('exclude_staff_replies', 'true');
  const exportQs = exportParams.toString();

  return (
    <Card className="border-border shadow-sm">
      <CardHeader className="flex flex-wrap flex-row items-center justify-between gap-3 pb-3">
        <div>
          <CardTitle className="text-base font-semibold">Luồng tương tác khán giả</CardTitle>
          <CardDescription className="text-xs">
            Cập nhật trực tiếp kèm nguồn trích dẫn và độ tin cậy
          </CardDescription>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex rounded-md border border-border bg-muted/40 p-0.5">
            {(
              [
                { id: 'all', label: 'Tất cả' },
                { id: 'reply', label: 'Tự trả lời' },
                { id: 'ignore', label: 'Bỏ qua' },
                { id: 'escalate', label: 'Chờ hỗ trợ' },
              ] as const
            ).map((act) => (
              <button
                key={act.id}
                type="button"
                onClick={() => setAction(act.id)}
                className={`px-2 py-1 rounded text-[11px] font-medium transition ${
                  action === act.id
                    ? 'bg-background text-foreground shadow-sm'
                    : 'text-muted-foreground hover:text-foreground'
                }`}
              >
                {act.label}
                <span className="ml-1 font-mono text-[10px] tabular-nums opacity-70">
                  {counts[act.id].toLocaleString('vi-VN')}
                </span>
              </button>
            ))}
          </div>
          <div className="relative w-40">
            <Search className="absolute left-2.5 top-2 text-muted-foreground" size={13} />
            <Input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Tìm kiếm..."
              className="h-8 pl-7 text-xs"
            />
          </div>
          <ExportMenu
            filenamePrefix="lumaplay-events"
            label="Xuất báo cáo"
            serverUrl={(fmt) =>
              `${API_BASE_URL}/api/reports/export?format=${fmt}&report=messages${exportQs ? `&${exportQs}` : ''}`
            }
          />
          <Button size="sm" variant="outline" className="h-8 text-xs" onClick={() => onNavigateTab('conversations')}>
            Hội thoại <ArrowRight size={13} className="ml-1" />
          </Button>
        </div>
      </CardHeader>
      <CardContent>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="text-xs">Kênh &amp; Thời điểm</TableHead>
              <TableHead className="text-xs">Câu hỏi &amp; Chủ đề</TableHead>
              <TableHead className="text-xs">Nguồn</TableHead>
              <TableHead className="text-xs">Tin cậy</TableHead>
              <TableHead className="text-xs">Xử lý</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((m) => {
              const confPct = Math.round((m.confidence || 0) * 100);
              const sources = Array.isArray(m.rag_sources) ? m.rag_sources : [];
              return (
                <TableRow key={m.message_id}>
                  <TableCell className="text-xs whitespace-nowrap">
                    <div className="flex items-center gap-2">
                      <PlatformLogo channel={m.channel} size="sm" />
                      <div>
                        <div className="font-medium text-foreground">{formatPlatformName(m.channel)}</div>
                        <div className="text-[10px] font-mono text-muted-foreground">
                          {(m.metadata?.created_at || m.created_at || '').slice(0, 19).replace('T', ' ')}
                        </div>
                      </div>
                    </div>
                  </TableCell>
                  <TableCell className="max-w-xs">
                    <p className="text-xs font-medium truncate">{m.raw_text || m.text}</p>
                    <p className="text-[11px] text-muted-foreground">
                      {formatTopic(m.intent)}
                      {m.metadata?.film_id ? ` • ${resolveFilmTitle(m.metadata.film_id)}` : ''}
                    </p>
                  </TableCell>
                  <TableCell className="text-[11px] text-blue-600 dark:text-blue-400">
                    <div>{sources.length > 0 ? sources.map((src) => resolveSourceTitle(src)).join(', ') : '—'}</div>
                    {m.track?.transport?.mode === 'kafka' && (
                      <div className="text-[10px] text-muted-foreground">
                        Kafka P{m.track.transport.partition}·#{m.track.transport.offset}
                      </div>
                    )}
                  </TableCell>
                  <TableCell>
                    <span
                      className={`font-mono text-xs font-semibold ${
                        confPct >= 80 ? 'text-emerald-600 dark:text-emerald-400' : 'text-rose-600 dark:text-rose-400'
                      }`}
                    >
                      {confPct}%
                    </span>
                  </TableCell>
                  <TableCell className="text-xs whitespace-nowrap">
                    <span className="inline-flex items-center gap-1.5 font-medium">
                      <span
                        className={`w-1.5 h-1.5 rounded-full ${
                          m.action === 'reply' ? 'bg-emerald-500' : m.action === 'escalate' ? 'bg-amber-500' : 'bg-zinc-400'
                        }`}
                      />
                      {formatAction(m.action)}
                    </span>
                  </TableCell>
                </TableRow>
              );
            })}
            {loaded && items.length === 0 && (
              <TableRow>
                <TableCell colSpan={5} className="py-8 text-center text-xs text-muted-foreground">
                  Chưa có tương tác nào khớp bộ lọc.
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
          <span>
            Trang {safePage.toLocaleString('vi-VN')} / {pageCount.toLocaleString('vi-VN')}
            {' · '}
            {total.toLocaleString('vi-VN')} tương tác
          </span>
          <div className="flex items-center gap-1">
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-7 text-xs"
              disabled={safePage <= 1}
              onClick={() => setPage((current) => Math.max(1, current - 1))}
            >
              Trước
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-7 text-xs"
              disabled={safePage >= pageCount}
              onClick={() => setPage((current) => current + 1)}
            >
              Sau
            </Button>
          </div>
        </div>
      </CardContent>
    </Card>
  );
}
