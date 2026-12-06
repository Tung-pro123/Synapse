import { useEffect, useState } from 'react';
import {
  Bar,
  BarChart,
  Cell,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip as RechartsTooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { ArrowRight, Plus, Search, Send } from 'lucide-react';
import { toast } from 'sonner';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { API_BASE_URL, type ActionType, type DashboardStats, type MessageItem, type WSMessage } from '../types';
import type { DateRange } from './DateRangePicker';
import ExportMenu from './ExportMenu';
import TrackControls, { requestTrack } from './TrackControls';

interface LiveMetricsProps {
  lastMessage: WSMessage | null;
  dateRange?: DateRange;
  onNavigateTab: (tab: 'live' | 'escalate' | 'health' | 'profile') => void;
  onStatsChange?: (stats: DashboardStats) => void;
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

const TEAM_MEMBERS = [
  { name: 'Tùng', email: 'tung@synapse.ai', role: 'Streaming / Kafka', initials: 'T' },
  { name: 'Bình', email: 'binh@synapse.ai', role: 'AI Engine / RAG', initials: 'B' },
  { name: 'Nhật', email: 'nhat@synapse.ai', role: 'Dashboard / Eval', initials: 'N' },
];

export default function LiveMetrics({ lastMessage, dateRange, onNavigateTab, onStatsChange }: LiveMetricsProps) {
  const [stats, setStats] = useState<DashboardStats>(EMPTY_STATS);
  const [messages, setMessages] = useState<MessageItem[]>([]);
  const [filterText, setFilterText] = useState('');
  const [actionFilter, setActionFilter] = useState<'all' | ActionType>('all');
  const [chatDraft, setChatDraft] = useState('');
  const [selectedMessage, setSelectedMessage] = useState<string>();
  const [demoResult, setDemoResult] = useState<MessageItem>();
  const [testing, setTesting] = useState(false);
  const [rawEvent, setRawEvent] = useState<{ id: number; envelope: unknown }>();

  useEffect(() => {
    const controller = new AbortController();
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

        const [statsRes, msgRes] = await Promise.all([
          fetch(`${API_BASE_URL}/api/stats${qs}`, { signal: controller.signal }),
          fetch(`${API_BASE_URL}/api/messages${msgQs}`, { signal: controller.signal }),
        ]);
        if (statsRes.ok) {
          const s = await statsRes.json();
          setStats(s);
          onStatsChange?.(s);
        }
        if (msgRes.ok) setMessages(await msgRes.json());
      } catch (err) {
        if (!controller.signal.aborted) console.error('Failed to fetch metrics:', err);
      }
    };
    const timer = setTimeout(fetchInitialData, 200);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [dateRange, lastMessage]);

  const handleQuickSend = async () => {
    if (!chatDraft.trim() || testing) return;
    const text = chatDraft.trim();
    setTesting(true);
    setDemoResult(undefined);
    try {
      const payload = text.startsWith('{') ? JSON.parse(text) : { text };
      setDemoResult(await requestTrack<MessageItem>('respond', payload));
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Không gọi được AI Engine.');
    } finally {
      setTesting(false);
    }
  };

  const barData = [
    { name: 'Reply', count: stats.reply_count, active: true },
    { name: 'Ignore', count: stats.ignore_count, active: false },
    { name: 'Escalate', count: stats.escalate_count, active: false },
    { name: 'Pending', count: stats.pending_escalations, active: false },
    { name: 'Blocked', count: stats.guardrail_blocked, active: false },
    { name: 'DLQ', count: stats.dlq_count, active: false },
  ];

  const trendData =
    messages.length > 0
      ? messages
          .slice(0, 8)
          .reverse()
          .map((m, idx) => ({
            label: `#${idx + 1}`,
            latency: m.latency_ms,
            baseline: Math.round(stats.avg_latency_ms),
          }))
      : [];

  const latestMsg = messages.find((message) => message.message_id === selectedMessage) ?? messages[0];
  const filteredMessages = messages
    .filter((m) => {
      if (actionFilter !== 'all' && m.action !== actionFilter) return false;
      if (dateRange) {
        const rawTs = m.received_at || m.created_at || m.timestamp;
        if (rawTs) {
          const d = new Date(rawTs);
          const start = new Date(dateRange.from.getFullYear(), dateRange.from.getMonth(), dateRange.from.getDate());
          const end = new Date(dateRange.to.getFullYear(), dateRange.to.getMonth(), dateRange.to.getDate(), 23, 59, 59, 999);
          if (!Number.isNaN(d.getTime()) && (d < start || d > end)) return false;
        }
      }
      if (filterText) {
        const q = filterText.toLowerCase();
        return (
          (m.raw_text || m.text || '').toLowerCase().includes(q) ||
          m.channel.toLowerCase().includes(q) ||
          m.message_id.toLowerCase().includes(q) ||
          m.intent.toLowerCase().includes(q)
        );
      }
      return true;
    })
    .slice(0, 12);

  const total = Math.max(stats.total_messages, 1);
  const replyPct = Math.round((stats.reply_count / total) * 100);
  const escalatePct = Math.round((stats.escalate_count / total) * 100);
  const ignorePct = Math.round((stats.ignore_count / total) * 100);
  const safePct = Math.round(((total - stats.guardrail_blocked) / total) * 100);

  const renderSegmentedBar = (pct: number, colorClass: string) => {
    const filled = Math.round((pct / 100) * 20);
    return (
      <div className="flex gap-1 mt-3">
        {Array.from({ length: 20 }).map((_, idx) => (
          <span
            key={idx}
            className={`h-2.5 flex-1 rounded-full ${
              idx < filled ? colorClass : 'bg-muted'
            }`}
          />
        ))}
      </div>
    );
  };

  return (
    <div className="space-y-5">
      {/* Row 0: 4 AI Analytics KPI Cards with Segmented Pill Bars */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <Card className="border-border shadow-sm">
          <CardHeader className="pb-1">
            <CardDescription className="text-xs font-medium">Auto-Reply Volume</CardDescription>
            <CardTitle className="text-2xl font-bold font-mono">
              {stats.reply_count}{' '}
              <span className="text-xs font-normal text-muted-foreground">
                of {stats.total_messages}
              </span>
            </CardTitle>
          </CardHeader>
          <CardContent>{renderSegmentedBar(replyPct, 'bg-emerald-500')}</CardContent>
        </Card>

        <Card className="border-border shadow-sm">
          <CardHeader className="pb-1">
            <CardDescription className="text-xs font-medium">Escalation Activity</CardDescription>
            <CardTitle className="text-2xl font-bold font-mono">
              {stats.escalate_count}{' '}
              <span className="text-xs font-normal text-muted-foreground">
                ({stats.pending_escalations} pending)
              </span>
            </CardTitle>
          </CardHeader>
          <CardContent>{renderSegmentedBar(escalatePct, 'bg-amber-500')}</CardContent>
        </Card>

        <Card className="border-border shadow-sm">
          <CardHeader className="pb-1">
            <CardDescription className="text-xs font-medium">Early Ignore (Saved)</CardDescription>
            <CardTitle className="text-2xl font-bold font-mono">
              {stats.ignore_count}{' '}
              <span className="text-xs font-normal text-muted-foreground">
                ({ignorePct}% spam)
              </span>
            </CardTitle>
          </CardHeader>
          <CardContent>{renderSegmentedBar(ignorePct, 'bg-zinc-500')}</CardContent>
        </Card>

        <Card className="border-border shadow-sm">
          <CardHeader className="pb-1">
            <CardDescription className="text-xs font-medium">Guardrail Pass Rate</CardDescription>
            <CardTitle className="text-2xl font-bold font-mono">
              {safePct}%{' '}
              <span className="text-xs font-normal text-muted-foreground">
                P95 {stats.p95_latency_ms}ms
              </span>
            </CardTitle>
          </CardHeader>
          <CardContent>{renderSegmentedBar(safePct, 'bg-blue-500')}</CardContent>
        </Card>
      </div>

      {/* Row 1: 3 Cards */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        {/* Card 1: Team Members */}
        <Card className="border-border shadow-sm">
          <CardHeader className="flex flex-row items-start justify-between pb-3">
            <div>
              <CardTitle className="text-base font-semibold">Team Members</CardTitle>
              <CardDescription className="text-xs">3 members with access</CardDescription>
            </div>
            <Button
              size="sm"
              variant="outline"
              className="h-7 text-xs px-2.5"
              onClick={() => onNavigateTab('profile')}
            >
              <Plus size={12} className="mr-1" /> Config
            </Button>
          </CardHeader>
          <CardContent className="space-y-3.5">
            {TEAM_MEMBERS.map((member) => (
              <div key={member.name} className="flex items-center justify-between">
                <div className="flex items-center gap-3">
                  <div className="w-8 h-8 rounded-full bg-zinc-200 dark:bg-zinc-800 flex items-center justify-center text-xs font-semibold text-zinc-700 dark:text-zinc-200">
                    {member.initials}
                  </div>
                  <div>
                    <p className="text-sm font-medium leading-none">{member.name}</p>
                    <p className="text-xs text-muted-foreground mt-0.5">{member.email}</p>
                  </div>
                </div>
                <Badge variant="outline" className="text-[11px] font-normal text-muted-foreground">
                  {member.role}
                </Badge>
              </div>
            ))}
          </CardContent>
        </Card>

        {/* Card 2: Total Processed + Bar Chart */}
        <Card className="border-border shadow-sm">
          <CardHeader className="pb-2">
            <CardTitle className="text-base font-semibold">Processed Messages</CardTitle>
            <CardDescription className="text-xs">Tổng tin nhắn qua AI Engine</CardDescription>
          </CardHeader>
          <CardContent>
            <div className="mb-3">
              <p className="text-2xl font-bold font-mono tracking-tight">
                +{stats.total_messages}
              </p>
              <p className="text-xs text-emerald-600 dark:text-emerald-400 font-medium mt-0.5">
                {stats.reply_count} Auto-Reply • {stats.escalate_count} Escalate
              </p>
            </div>
            <div className="h-24 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={barData}>
                  <XAxis dataKey="name" hide />
                  <RechartsTooltip
                    contentStyle={{
                      backgroundColor: 'hsl(var(--card))',
                      borderColor: 'hsl(var(--border))',
                      fontSize: '12px',
                      borderRadius: '8px',
                    }}
                  />
                  <Bar dataKey="count" radius={[4, 4, 4, 4]}>
                    {barData.map((entry) => (
                      <Cell
                        key={entry.name}
                        fill={entry.active ? 'hsl(var(--foreground))' : 'hsl(var(--muted))'}
                      />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          </CardContent>
        </Card>

        {/* Card 3: Latency Metric + Smooth Line */}
        <Card className="border-border shadow-sm">
          <CardHeader className="pb-2">
            <CardTitle className="text-base font-semibold">P95 Latency</CardTitle>
            <CardDescription className="text-xs">Tốc độ phản hồi toàn pipeline</CardDescription>
          </CardHeader>
          <CardContent>
            <div className="mb-3">
              <p className="text-2xl font-bold font-mono tracking-tight">
                {stats.p95_latency_ms} ms
              </p>
              <p className="text-xs text-emerald-600 dark:text-emerald-400 font-medium mt-0.5">
                Avg {stats.avg_latency_ms} ms • DLQ {stats.dlq_count}
              </p>
            </div>
            <div className="h-24 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={trendData}>
                  <Line
                    type="monotone"
                    dataKey="latency"
                    stroke="hsl(var(--foreground))"
                    strokeWidth={2}
                    dot={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Row 2: 40% Live Chat Preview / 60% Dual Line Latency & Throughput */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        {/* Live Chat Bubble Preview */}
        <Card className="lg:col-span-5 border-border shadow-sm flex flex-col justify-between">
          <CardHeader className="flex flex-row items-center justify-between pb-3">
            <div className="flex items-center gap-3">
              <div className="w-9 h-9 rounded-full bg-zinc-200 dark:bg-zinc-800 flex items-center justify-center text-xs font-semibold">
                KH
              </div>
              <div>
                <CardTitle className="text-sm font-semibold">
                  {latestMsg?.user_id || 'Khách hàng Live'}
                </CardTitle>
                <CardDescription className="text-xs font-mono">
                  {latestMsg?.channel || 'facebook_comment'}
                </CardDescription>
              </div>
            </div>
            <Button
              size="icon"
              variant="outline"
              className="h-8 w-8 rounded-full"
              onClick={() => onNavigateTab('escalate')}
            >
              <Plus size={14} />
            </Button>
          </CardHeader>

          <CardContent className="space-y-3 flex-1 flex flex-col justify-between">
            {latestMsg ? (
              <div id="selected-live-message" className="space-y-2.5 py-2 text-xs">
                <p className="rounded-xl bg-muted px-3.5 py-2">{latestMsg.raw_text || latestMsg.text}</p>
                <p className="rounded-xl bg-primary px-3.5 py-2 text-primary-foreground">{latestMsg.reply_text || 'Chưa có nội dung phản hồi.'}</p>
                <p>{latestMsg.intent} · {latestMsg.action} · {Math.round(latestMsg.confidence * 100)}%</p>
                <p>Nguồn: {latestMsg.rag_sources.join(', ') || '—'}</p>
                {latestMsg.track?.transport && <p className="font-mono">
                  Kafka · {latestMsg.track.transport.topic} · partition {latestMsg.track.transport.partition} · offset {latestMsg.track.transport.offset}
                </p>}
                {latestMsg.track?.context_resolution && <p>Ngữ cảnh: {latestMsg.track.context_resolution}</p>}
                {latestMsg.track?.archive_row_id && <Button type="button" size="sm" variant="outline" onClick={async () => {
                  const id = latestMsg.track?.archive_row_id;
                  if (!id) return;
                  try {
                    setRawEvent(await requestTrack<{ id: number; envelope: unknown }>(`events/${id}`));
                  } catch {
                    toast.error('Không đọc được bản tin gốc.');
                  }
                }}>Xem JSON gốc</Button>}
                {rawEvent && rawEvent.id === latestMsg.track?.archive_row_id &&
                  <pre className="max-h-52 overflow-auto whitespace-pre-wrap rounded-md bg-muted p-2">{JSON.stringify(rawEvent.envelope, null, 2)}</pre>}
              </div>
            ) : <p className="text-xs text-muted-foreground">Chưa có kết quả từ luồng.</p>}

            <div className="space-y-2 pt-2">
              <Textarea value={chatDraft} onChange={(event) => setChatDraft(event.target.value)} placeholder="Nhập câu hỏi hoặc dán JSON event để thử" className="text-xs" />
              <Button size="sm" onClick={() => void handleQuickSend()} disabled={testing || !chatDraft.trim()}>
                <Send size={14} /> {testing ? 'Đang chạy AI…' : 'Thử AI Engine'}
              </Button>
              {demoResult && <div id="demo-engine-result" className="space-y-1 rounded-md border p-2 text-xs">
                <p>{demoResult.reply_text || 'AI đề xuất bỏ qua hoặc chuyển hỗ trợ.'}</p>
                <p>{demoResult.action} · Nguồn: {demoResult.rag_sources?.join(', ') || '—'}</p>
              </div>}
            </div>
          </CardContent>
        </Card>

        {/* Dual Line Chart */}
        <Card className="lg:col-span-7 border-border shadow-sm">
          <CardHeader className="flex flex-row items-start justify-between pb-2">
            <div>
              <CardTitle className="text-base font-semibold">Response Latency Trend</CardTitle>
              <CardDescription className="text-xs">
                So sánh độ trễ thực tế và ngưỡng trung bình (ms)
              </CardDescription>
              <div className="flex items-center gap-6 mt-3">
                <div>
                  <span className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                    <span className="w-2 h-2 rounded-full bg-foreground" /> Real-time
                  </span>
                  <p className="text-lg font-bold font-mono">
                    {stats.avg_latency_ms} <span className="text-xs font-normal">ms</span>
                  </p>
                </div>
                <div>
                  <span className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                    <span className="w-2 h-2 rounded-full bg-zinc-400" /> P95 Target
                  </span>
                  <p className="text-lg font-bold font-mono text-muted-foreground">
                    {stats.p95_latency_ms} <span className="text-xs font-normal">ms</span>
                  </p>
                </div>
              </div>
            </div>
            <Button size="sm" variant="outline" className="h-8 text-xs" onClick={() => onNavigateTab('health')}>
              System Health
            </Button>
          </CardHeader>
          <CardContent className="h-52 pt-2">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={trendData}>
                <XAxis dataKey="label" tick={{ fontSize: 11 }} stroke="#a1a1aa" tickLine={false} axisLine={false} />
                <YAxis tick={{ fontSize: 11 }} stroke="#a1a1aa" tickLine={false} axisLine={false} width={35} />
                <RechartsTooltip
                  contentStyle={{
                    backgroundColor: 'hsl(var(--card))',
                    borderColor: 'hsl(var(--border))',
                    fontSize: '12px',
                    borderRadius: '8px',
                  }}
                />
                <Line
                  type="monotone"
                  dataKey="latency"
                  stroke="hsl(var(--foreground))"
                  strokeWidth={2}
                  dot={false}
                />
                <Line
                  type="monotone"
                  dataKey="baseline"
                  stroke="#a1a1aa"
                  strokeWidth={1.5}
                  dot={false}
                />
              </LineChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>
      </div>

      {/* Row 3: 65% Latest Messages Table / 35% Quick AI Provider Switcher */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <Card className="lg:col-span-8 border-border shadow-sm">
          <CardHeader className="flex flex-wrap flex-row items-center justify-between gap-3 pb-3">
            <div>
              <CardTitle className="text-base font-semibold">Latest Messages</CardTitle>
              <CardDescription className="text-xs">
                Bản tin đã được AI xử lý từ WebSocket Track 2
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <div className="flex rounded-md border border-border bg-muted/40 p-0.5">
                {(['all', 'reply', 'ignore', 'escalate'] as const).map((act) => (
                  <button
                    key={act}
                    type="button"
                    onClick={() => setActionFilter(act)}
                    className={`px-2 py-1 rounded text-[11px] font-medium capitalize transition ${
                      actionFilter === act
                        ? 'bg-background text-foreground shadow-sm'
                        : 'text-muted-foreground hover:text-foreground'
                    }`}
                  >
                    {act}
                  </button>
                ))}
              </div>
              <div className="relative w-40">
                <Search className="absolute left-2.5 top-2 text-muted-foreground" size={13} />
                <Input
                  value={filterText}
                  onChange={(e) => setFilterText(e.target.value)}
                  placeholder="Filter..."
                  className="h-8 pl-7 text-xs"
                />
              </div>
              <ExportMenu
                filenamePrefix="synapse-messages"
                label="Export"
                getRows={() =>
                  filteredMessages.map((m) => ({
                    message_id: m.message_id,
                    channel: m.channel,
                    text: m.raw_text || m.text || '',
                    action: m.action,
                    intent: m.intent,
                    latency_ms: m.latency_ms,
                  }))
                }
              />
              <Button
                size="sm"
                variant="outline"
                className="h-8 text-xs"
                onClick={() => onNavigateTab('escalate')}
              >
                View all <ArrowRight size={13} className="ml-1" />
              </Button>
            </div>
          </CardHeader>
          <CardContent>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="text-xs">Kênh</TableHead>
                  <TableHead className="text-xs">Nội dung</TableHead>
                  <TableHead className="text-xs">Latency</TableHead>
                  <TableHead className="text-xs">Status</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {filteredMessages.map((m) => (
                  <TableRow key={m.message_id}>
                    <TableCell className="font-mono text-xs text-muted-foreground whitespace-nowrap">
                      {m.channel}
                    </TableCell>
                    <TableCell className="text-xs font-medium max-w-xs">
                      <button type="button" className="max-w-full truncate text-left hover:underline" onClick={() => setSelectedMessage(m.message_id)}>
                        {m.raw_text || m.text}
                      </button>
                    </TableCell>
                    <TableCell className="font-mono text-xs">{m.latency_ms} ms</TableCell>
                    <TableCell>
                      <Badge
                        variant="outline"
                        className="text-[11px] font-medium gap-1.5 bg-background"
                      >
                        <span
                          className={`w-1.5 h-1.5 rounded-full ${
                            m.delivery_status === 'dlq'
                              ? 'bg-rose-500'
                              : m.action === 'reply'
                                ? 'bg-emerald-500'
                                : m.action === 'escalate'
                                  ? 'bg-amber-500'
                                  : 'bg-zinc-400'
                          }`}
                        />
                        {m.delivery_status === 'dlq' ? 'DLQ' : m.action}
                      </Badge>
                    </TableCell>
                  </TableRow>
                ))}
                {filteredMessages.length === 0 && (
                  <TableRow>
                    <TableCell colSpan={4} className="py-8 text-center text-xs text-muted-foreground">
                      Chưa có kết quả khớp bộ lọc.
                    </TableCell>
                  </TableRow>
                )}
              </TableBody>
            </Table>
          </CardContent>
        </Card>

        <TrackControls />
      </div>
    </div>
  );
}
