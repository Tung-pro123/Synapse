import { useEffect, useState } from 'react';
import {
  Bar,
  BarChart,
  Cell,
  ResponsiveContainer,
  Tooltip as RechartsTooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { ArrowRight, Radio, Search } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { formatAction, formatPlatformName, formatTopic } from '@/lib/formatters';
import { API_BASE_URL, type ActionType, type DashboardStats, type MessageItem, type WSMessage } from '../types';
import type { DateRange } from './DateRangePicker';
import ExportMenu from './ExportMenu';
import PlatformLogo from './PlatformLogo';

interface LiveMetricsProps {
  lastMessage: WSMessage | null;
  dateRange?: DateRange;
  onNavigateTab: (tab: 'live' | 'conversations' | 'escalate' | 'logs' | 'demo') => void;
  onStatsChange?: (stats: DashboardStats) => void;
}

interface WssStatus {
  total_raw_events: number;
  analyzed_only_count: number;
  duplicate_ignored: number;
  unique_processed: number;
  latest_sequence_number: number;
}

const EMPTY_STATS: DashboardStats = {
  total_messages: 0,
  reply_count: 0,
  ignore_count: 0,
  escalate_count: 0,
  guardrail_blocked: 0,
  avg_latency_ms: 0,
  p95_latency_ms: 0,
  sent_count: 0,
  retrying_count: 0,
  dlq_count: 0,
  pending_escalations: 0,
};

export default function LiveMetrics({ lastMessage, dateRange, onNavigateTab, onStatsChange }: LiveMetricsProps) {
  const [stats, setStats] = useState<DashboardStats>(EMPTY_STATS);
  const [wssStatus, setWssStatus] = useState<WssStatus>({
    total_raw_events: 0,
    analyzed_only_count: 0,
    duplicate_ignored: 0,
    unique_processed: 0,
    latest_sequence_number: 0,
  });
  const [messages, setMessages] = useState<MessageItem[]>([]);
  const [filterText, setFilterText] = useState('');
  const [actionFilter, setActionFilter] = useState<'all' | ActionType>('all');

  useEffect(() => {
    const fetchInitialData = async () => {
      try {
        const params = new URLSearchParams();
        if (dateRange) {
          const start = new Date(dateRange.from.getFullYear(), dateRange.from.getMonth(), dateRange.from.getDate());
          const end = new Date(dateRange.to.getFullYear(), dateRange.to.getMonth(), dateRange.to.getDate(), 23, 59, 59, 999);
          params.set('start_date', start.toISOString());
          params.set('end_date', end.toISOString());
        }
        const qs = params.toString() ? `?${params.toString()}` : '';
        const msgQs = params.toString() ? `?limit=50&${params.toString()}` : '?limit=50';

        const [statsRes, msgRes, wssRes] = await Promise.all([
          fetch(`${API_BASE_URL}/api/stats${qs}`),
          fetch(`${API_BASE_URL}/api/messages${msgQs}`),
          fetch(`${API_BASE_URL}/api/wss/status`),
        ]);
        if (statsRes.ok) {
          const s = await statsRes.json();
          setStats(s);
          onStatsChange?.(s);
        }
        if (msgRes.ok) setMessages(await msgRes.json());
        if (wssRes.ok) setWssStatus(await wssRes.json());
      } catch (err) {
        console.error('Failed to fetch live monitor data:', err);
      }
    };
    fetchInitialData();
  }, [dateRange]);

  useEffect(() => {
    if (!lastMessage) return;

    if (lastMessage.type === 'new_event' && lastMessage.data) {
      const evt: MessageItem = lastMessage.data;
      setMessages((prev) => [evt, ...prev].slice(0, 50));
      setStats((prev) => {
        const next: DashboardStats = {
          ...prev,
          total_messages: prev.total_messages + 1,
          reply_count: prev.reply_count + (evt.action === 'reply' ? 1 : 0),
          ignore_count: prev.ignore_count + (evt.action === 'ignore' ? 1 : 0),
          escalate_count: prev.escalate_count + (evt.action === 'escalate' ? 1 : 0),
          guardrail_blocked: prev.guardrail_blocked + (!evt.guardrail_passed ? 1 : 0),
          pending_escalations: prev.pending_escalations + (evt.action === 'escalate' ? 1 : 0),
        };
        onStatsChange?.(next);
        return next;
      });
    } else if (lastMessage.type === 'escalation_resolved') {
      setStats((prev) => {
        const next = { ...prev, pending_escalations: Math.max(0, prev.pending_escalations - 1) };
        onStatsChange?.(next);
        return next;
      });
    }
  }, [lastMessage]);

  const total = Math.max(stats.total_messages, 1);
  const replyPct = Math.round((stats.reply_count / total) * 100);
  const ignorePct = Math.round((stats.ignore_count / total) * 100);
  const escalatePct = Math.round((stats.escalate_count / total) * 100);

  const renderSegmentedBar = (pct: number, colorClass: string) => {
    const filled = Math.round((pct / 100) * 20);
    return (
      <div className="flex gap-1 mt-3">
        {Array.from({ length: 20 }).map((_, idx) => (
          <span
            key={idx}
            className={`h-2.5 flex-1 rounded-full ${idx < filled ? colorClass : 'bg-muted'}`}
          />
        ))}
      </div>
    );
  };

  const topicCounts = messages.reduce<Record<string, number>>((acc, m) => {
    const key = formatTopic(m.intent);
    acc[key] = (acc[key] || 0) + 1;
    return acc;
  }, {});
  const topicData = Object.entries(topicCounts)
    .map(([topic, count]) => ({ topic, count }))
    .sort((a, b) => b.count - a.count)
    .slice(0, 6);

  const filteredMessages = messages
    .filter((m) => {
      if (actionFilter !== 'all' && m.action !== actionFilter) return false;
      if (filterText) {
        const q = filterText.toLowerCase();
        return (
          (m.raw_text || m.text || '').toLowerCase().includes(q) ||
          formatPlatformName(m.channel).toLowerCase().includes(q) ||
          formatTopic(m.intent).toLowerCase().includes(q) ||
          (m.metadata?.film_id || '').toLowerCase().includes(q)
        );
      }
      return true;
    })
    .slice(0, 15);

  return (
    <div className="space-y-5">
      {/* WSS Production Status Strip */}
      <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 rounded-xl border border-border bg-card">
        <div className="flex items-center gap-2.5 text-xs">
          <Radio size={15} className="text-emerald-500" />
          <span className="font-semibold">Luồng WebSocket LumaPlay: Đang kết nối</span>
          <span className="font-mono text-muted-foreground">
            • Số thứ tự mới nhất #{wssStatus.latest_sequence_number}
          </span>
        </div>
        <div className="flex items-center gap-4 text-xs text-muted-foreground font-mono">
          <span>Bản tin gốc: {wssStatus.total_raw_events}</span>
          <span>Đã xử lý: {wssStatus.unique_processed}</span>
          <span>Chặn trùng lặp: {wssStatus.duplicate_ignored}</span>
        </div>
      </div>

      {/* 4 LumaPlay KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <Card className="border-border shadow-sm">
          <CardHeader className="pb-1">
            <CardDescription className="text-xs font-medium">Tổng tương tác</CardDescription>
            <CardTitle className="text-2xl font-bold font-mono">{stats.total_messages}</CardTitle>
          </CardHeader>
          <CardContent>{renderSegmentedBar(100, 'bg-blue-500')}</CardContent>
        </Card>

        <Card className="border-border shadow-sm">
          <CardHeader className="pb-1">
            <CardDescription className="text-xs font-medium">Tự động trả lời (≥80%)</CardDescription>
            <CardTitle className="text-2xl font-bold font-mono">
              {stats.reply_count}{' '}
              <span className="text-xs font-normal text-muted-foreground">({replyPct}%)</span>
            </CardTitle>
          </CardHeader>
          <CardContent>{renderSegmentedBar(replyPct, 'bg-emerald-500')}</CardContent>
        </Card>

        <Card className="border-border shadow-sm">
          <CardHeader className="pb-1">
            <CardDescription className="text-xs font-medium">Tin rác đã bỏ qua</CardDescription>
            <CardTitle className="text-2xl font-bold font-mono">
              {stats.ignore_count}{' '}
              <span className="text-xs font-normal text-muted-foreground">({ignorePct}%)</span>
            </CardTitle>
          </CardHeader>
          <CardContent>{renderSegmentedBar(ignorePct, 'bg-zinc-500')}</CardContent>
        </Card>

        <Card className="border-border shadow-sm">
          <CardHeader className="pb-1">
            <CardDescription className="text-xs font-medium">Chuyển người hỗ trợ</CardDescription>
            <CardTitle className="text-2xl font-bold font-mono">
              {stats.escalate_count}{' '}
              <span className="text-xs font-normal text-muted-foreground">
                ({stats.pending_escalations} chờ duyệt)
              </span>
            </CardTitle>
          </CardHeader>
          <CardContent>{renderSegmentedBar(escalatePct, 'bg-amber-500')}</CardContent>
        </Card>
      </div>

      {/* Topic Breakdown + Live Events Table */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <Card className="lg:col-span-4 border-border shadow-sm flex flex-col">
          <CardHeader className="pb-2">
            <CardTitle className="text-base font-semibold">Phân bổ theo chủ đề</CardTitle>
            <CardDescription className="text-xs">
              Khuyến mãi, lịch phát sóng, giá gói, hoàn tiền
            </CardDescription>
          </CardHeader>
          <CardContent className="flex-1 min-h-[240px]">
            {topicData.length === 0 ? (
              <div className="h-full flex items-center justify-center text-xs text-muted-foreground">
                Chưa có dữ liệu chủ đề
              </div>
            ) : (
              <ResponsiveContainer width="100%" height={240}>
                <BarChart data={topicData} layout="vertical" margin={{ left: 10, right: 16 }}>
                  <XAxis type="number" hide />
                  <YAxis
                    type="category"
                    dataKey="topic"
                    width={120}
                    tick={{ fontSize: 11 }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <RechartsTooltip
                    contentStyle={{
                      backgroundColor: 'hsl(var(--card))',
                      borderColor: 'hsl(var(--border))',
                      fontSize: '12px',
                      borderRadius: '8px',
                    }}
                  />
                  <Bar dataKey="count" radius={[0, 4, 4, 0]}>
                    {topicData.map((_, idx) => (
                      <Cell key={idx} fill={idx === 0 ? 'hsl(var(--foreground))' : '#a1a1aa'} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            )}
          </CardContent>
        </Card>

        <Card className="lg:col-span-8 border-border shadow-sm">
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
                    onClick={() => setActionFilter(act.id)}
                    className={`px-2 py-1 rounded text-[11px] font-medium transition ${
                      actionFilter === act.id
                        ? 'bg-background text-foreground shadow-sm'
                        : 'text-muted-foreground hover:text-foreground'
                    }`}
                  >
                    {act.label}
                  </button>
                ))}
              </div>
              <div className="relative w-40">
                <Search className="absolute left-2.5 top-2 text-muted-foreground" size={13} />
                <Input
                  value={filterText}
                  onChange={(e) => setFilterText(e.target.value)}
                  placeholder="Tìm kiếm..."
                  className="h-8 pl-7 text-xs"
                />
              </div>
              <ExportMenu
                filenamePrefix="lumaplay-events"
                label="Xuất"
                getRows={() =>
                  filteredMessages.map((m) => ({
                    message_id: m.message_id,
                    platform: formatPlatformName(m.channel),
                    created_at: m.metadata?.created_at || m.created_at || '',
                    film_id: m.metadata?.film_id || '',
                    topic: formatTopic(m.intent),
                    content: m.raw_text || m.text || '',
                    sources: m.rag_sources.join(', '),
                    confidence: m.confidence,
                    action: formatAction(m.action),
                  }))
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
                {filteredMessages.map((m) => {
                  const confPct = Math.round((m.confidence || 0) * 100);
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
                          {m.metadata?.film_id ? ` • Phim ${m.metadata.film_id}` : ''}
                        </p>
                      </TableCell>
                      <TableCell className="font-mono text-[11px] text-blue-600 dark:text-blue-400">
                        {m.rag_sources.length > 0 ? m.rag_sources.join(', ') : '—'}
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
                              m.action === 'reply'
                                ? 'bg-emerald-500'
                                : m.action === 'escalate'
                                  ? 'bg-amber-500'
                                  : 'bg-zinc-400'
                            }`}
                          />
                          {formatAction(m.action)}
                        </span>
                      </TableCell>
                    </TableRow>
                  );
                })}
                {filteredMessages.length === 0 && (
                  <TableRow>
                    <TableCell colSpan={5} className="py-8 text-center text-xs text-muted-foreground">
                      Chưa có tương tác nào khớp bộ lọc.
                    </TableCell>
                  </TableRow>
                )}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
