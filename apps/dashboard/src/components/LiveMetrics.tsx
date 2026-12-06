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
import { ArrowRight, Cpu, KeyRound, Plus, Search, Send, Server } from 'lucide-react';
import { toast } from 'sonner';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { API_BASE_URL, type ActionType, type AIProvider, type DashboardStats, type MessageItem, type WSMessage } from '../types';
import type { DateRange } from './DateRangePicker';
import ExportMenu from './ExportMenu';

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
  const [selectedProvider, setSelectedProvider] = useState<AIProvider>('openai');
  const [quickModel, setQuickModel] = useState('gpt-4o-mini');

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

        const [statsRes, msgRes] = await Promise.all([
          fetch(`${API_BASE_URL}/api/stats${qs}`),
          fetch(`${API_BASE_URL}/api/messages${msgQs}`),
        ]);
        if (statsRes.ok) {
          const s = await statsRes.json();
          setStats(s);
          onStatsChange?.(s);
        }
        if (msgRes.ok) setMessages(await msgRes.json());
      } catch (err) {
        console.error('Failed to fetch initial metrics:', err);
      }
    };
    fetchInitialData();
  }, [dateRange]);

  useEffect(() => {
    if (!lastMessage) return;

    if (lastMessage.type === 'new_event' && lastMessage.data) {
      const evt: MessageItem = lastMessage.data;
      setMessages((prev) => [evt, ...prev].slice(0, 30));
      setStats((prev) => {
        const next: DashboardStats = {
          ...prev,
          total_messages: prev.total_messages + 1,
          reply_count: prev.reply_count + (evt.action === 'reply' ? 1 : 0),
          ignore_count: prev.ignore_count + (evt.action === 'ignore' ? 1 : 0),
          escalate_count: prev.escalate_count + (evt.action === 'escalate' ? 1 : 0),
          guardrail_blocked: prev.guardrail_blocked + (!evt.guardrail_passed ? 1 : 0),
          pending_escalations: prev.pending_escalations + (evt.action === 'escalate' ? 1 : 0),
          dlq_count: prev.dlq_count + (evt.delivery_status === 'dlq' ? 1 : 0),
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

  const handleQuickSend = async () => {
    if (!chatDraft.trim()) return;
    const text = chatDraft.trim();
    setChatDraft('');
    const isAngry = /hoàn tiền|lừa đảo|tức|😡/i.test(text);
    const res = await fetch(`${API_BASE_URL}/mock/event`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        channel: 'facebook_comment',
        text,
        action: isAngry ? 'escalate' : 'reply',
        intent: isAngry ? 'complaint_refund' : 'general_inquiry',
        sentiment: isAngry ? 'negative' : 'neutral',
        confidence: isAngry ? 0.68 : 0.94,
        reply_text: isAngry ? '' : `Dạ em đã tiếp nhận câu hỏi "${text.slice(0, 30)}" và phản hồi ngay ạ.`,
        guardrail_passed: !isAngry,
        latency_ms: 240,
      }),
    });
    if (res.ok) {
      toast.success('Đã gửi tin nhắn test qua pipeline!');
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
            baseline: Math.round(stats.avg_latency_ms || 500),
          }))
      : [
          { label: 'Mon', latency: 240, baseline: 380 },
          { label: 'Tue', latency: 180, baseline: 320 },
          { label: 'Wed', latency: 410, baseline: 260 },
          { label: 'Thu', latency: 390, baseline: 290 },
          { label: 'Fri', latency: 480, baseline: 230 },
          { label: 'Sat', latency: 370, baseline: 250 },
          { label: 'Sun', latency: 400, baseline: 340 },
        ];

  const latestMsg = messages[0];
  const filteredMessages = messages
    .filter((m) => {
      if (actionFilter !== 'all' && m.action !== actionFilter) return false;
      if (dateRange) {
        const rawTs = m.created_at || m.timestamp;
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
            <div className="space-y-2.5 py-2">
              <div className="max-w-[85%] rounded-2xl rounded-tl-sm bg-muted px-3.5 py-2 text-xs text-foreground">
                {latestMsg?.raw_text || latestMsg?.text || 'Đơn #12345 giao chưa shop ơi, 3 ngày rồi'}
              </div>
              <div className="ml-auto max-w-[85%] rounded-2xl rounded-tr-sm bg-primary px-3.5 py-2 text-xs text-primary-foreground">
                {latestMsg?.reply_text ||
                  'Dạ em đang kiểm tra mã đơn #12345 và cập nhật cho anh/chị ngay ạ.'}
              </div>
              <div className="max-w-[85%] rounded-2xl rounded-tl-sm bg-muted px-3.5 py-2 text-xs text-muted-foreground">
                Intent: <span className="font-mono">{latestMsg?.intent || 'order_inquiry'}</span> •{' '}
                Action: <span className="font-mono font-semibold">{latestMsg?.action || 'reply'}</span>
              </div>
            </div>

            <div className="flex items-center gap-2 pt-2">
              <Input
                value={chatDraft}
                onChange={(e) => setChatDraft(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && handleQuickSend()}
                placeholder="Nhập tin nhắn test nhanh (thử gõ 'hoàn tiền')..."
                className="h-9 text-xs"
              />
              <Button size="icon" className="h-9 w-9 shrink-0" onClick={handleQuickSend}>
                <Send size={14} />
              </Button>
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
                Các tương tác gần nhất từ Simulator / Kafka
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
                    <TableCell className="text-xs font-medium max-w-xs truncate">
                      {m.raw_text || m.text}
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
                      Chưa có tin nhắn nào. Bấm "Bơm dữ liệu Demo" ở sidebar bên trái.
                    </TableCell>
                  </TableRow>
                )}
              </TableBody>
            </Table>
          </CardContent>
        </Card>

        {/* Quick AI Provider / Key Switcher (Matching Payment Method card in reference) */}
        <Card className="lg:col-span-4 border-border shadow-sm">
          <CardHeader className="pb-3">
            <CardTitle className="text-base font-semibold">AI Engine Mode</CardTitle>
            <CardDescription className="text-xs">
              Chuyển nhanh Cloud API / Key Rotation / AI Local
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid grid-cols-3 gap-2.5">
              {[
                { id: 'openai' as AIProvider, label: 'OpenAI', icon: Cpu },
                { id: 'openrouter' as AIProvider, label: 'Jev / OR', icon: KeyRound },
                { id: 'ollama_local' as AIProvider, label: 'AI Local', icon: Server },
              ].map((item) => {
                const Icon = item.icon;
                const active = selectedProvider === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => {
                      setSelectedProvider(item.id);
                      setQuickModel(
                        item.id === 'ollama_local'
                          ? 'qwen2.5:7b'
                          : item.id === 'openrouter'
                            ? 'openai/gpt-4o-mini'
                            : 'gpt-4o-mini',
                      );
                    }}
                    className={`flex flex-col items-center justify-center gap-1.5 rounded-lg border p-3 text-xs font-medium transition ${
                      active
                        ? 'border-foreground bg-muted/60 text-foreground'
                        : 'border-border text-muted-foreground hover:bg-muted/30'
                    }`}
                  >
                    <Icon size={18} />
                    <span>{item.label}</span>
                  </button>
                );
              })}
            </div>

            <div className="space-y-1.5">
              <Label className="text-xs">Active Model</Label>
              <Input
                value={quickModel}
                onChange={(e) => setQuickModel(e.target.value)}
                className="h-8 text-xs font-mono"
              />
            </div>

            <Button
              size="sm"
              className="w-full text-xs"
              onClick={() => onNavigateTab('profile')}
            >
              Mở Profile & Xoay Key chi tiết
            </Button>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
