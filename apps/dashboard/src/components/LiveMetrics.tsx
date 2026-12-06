import { useEffect, useRef, useState, type FormEvent } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip as RechartsTooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { ArrowRight, Loader2, Plug, PlugZap, Radio, Search } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { formatAction, formatPlatformName, formatTopic } from '@/lib/formatters';
import { useTitleCatalog } from '@/lib/catalog';
import {
  API_BASE_URL,
  type ActionType,
  type AnalyticsOverview,
  type DashboardStats,
  type MessageItem,
  type TrackStatus,
  type WSMessage,
} from '../types';
import type { DateRange } from './DateRangePicker';
import ChartTooltip from './ChartTooltip';
import ExportMenu from './ExportMenu';
import PlatformLogo from './PlatformLogo';
import StatCard from './StatCard';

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
  running?: boolean;
  connected?: boolean;
  wss_url?: string;
  last_error?: string | null;
  reconnect_attempts?: number;
  events_received_session?: number;
  track_status?: TrackStatus | null;
}

const DEFAULT_WSS_URL = 'wss://hackathon.devcare.io.vn/api/v1/ws/tracks/abb9378b-0c79-4cc0-a379-8c8ab8cf8ffe';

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
  const { resolveFilmTitle, resolveSourceTitle } = useTitleCatalog();
  const [stats, setStats] = useState<DashboardStats>(EMPTY_STATS);
  const [wssStatus, setWssStatus] = useState<WssStatus>({
    total_raw_events: 0,
    analyzed_only_count: 0,
    duplicate_ignored: 0,
    unique_processed: 0,
    latest_sequence_number: 0,
    running: false,
    connected: false,
    wss_url: DEFAULT_WSS_URL,
    last_error: null,
  });
  const [wssUrlInput, setWssUrlInput] = useState(DEFAULT_WSS_URL);
  const [wssLoading, setWssLoading] = useState(false);
  const [wssFeedback, setWssFeedback] = useState<string | null>(null);
  const [messages, setMessages] = useState<MessageItem[]>([]);
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [filterText, setFilterText] = useState('');
  const [actionFilter, setActionFilter] = useState<'all' | ActionType>('all');
  const [platformFilter, setPlatformFilter] = useState<'all' | 'youtube' | 'facebook' | 'tiktok'>('all');
  const [sentimentFilter, setSentimentFilter] = useState<'all' | 'positive' | 'neutral' | 'negative'>('all');
  const [filmFilter, setFilmFilter] = useState('');
  const [episodeFilter, setEpisodeFilter] = useState('');
  const [timelineMode, setTimelineMode] = useState<'hour' | 'day'>('hour');
  const lastOverviewFetchRef = useRef<number>(0);

  const buildDateQs = () => {
    const params = new URLSearchParams();
    if (dateRange) {
      const start = new Date(dateRange.from.getFullYear(), dateRange.from.getMonth(), dateRange.from.getDate());
      const end = new Date(dateRange.to.getFullYear(), dateRange.to.getMonth(), dateRange.to.getDate(), 23, 59, 59, 999);
      params.set('start_date', start.toISOString());
      params.set('end_date', end.toISOString());
    }
    return params;
  };

  const buildFilterQs = (includeBucket = true) => {
    const params = buildDateQs();
    if (platformFilter !== 'all') params.set('platform', platformFilter);
    if (sentimentFilter !== 'all') params.set('sentiment', sentimentFilter);
    if (actionFilter !== 'all') params.set('action', actionFilter);
    if (filmFilter.trim()) params.set('film', filmFilter.trim());
    if (episodeFilter.trim()) params.set('episode', episodeFilter.trim());
    if (filterText.trim()) params.set('q', filterText.trim());
    if (includeBucket) params.set('bucket', timelineMode);
    return params;
  };

  const fetchOverview = async () => {
    try {
      const qs = buildFilterQs(true).toString();
      const res = await fetch(`${API_BASE_URL}/api/analytics/overview?${qs}`);
      if (res.ok) {
        setOverview(await res.json());
        lastOverviewFetchRef.current = Date.now();
      }
    } catch {
      // ignore transient overview errors
    }
  };

  const refreshWssStatus = async () => {
    try {
      const wssRes = await fetch(`${API_BASE_URL}/api/wss/status`);
      if (wssRes.ok) setWssStatus(await wssRes.json());
    } catch {
      // ignore transient poll failures
    }
  };

  useEffect(() => {
    const fetchInitialData = async () => {
      try {
        const params = buildDateQs();
        const qs = params.toString() ? `?${params.toString()}` : '';
        const msgQs = params.toString() ? `?limit=200&${params.toString()}` : '?limit=200';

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
        if (wssRes.ok) {
          const w: WssStatus = await wssRes.json();
          setWssStatus(w);
          if (w.wss_url) setWssUrlInput(w.wss_url);
        }
      } catch (err) {
        console.error('Failed to fetch live monitor data:', err);
      }
    };
    fetchInitialData();
    const timer = window.setInterval(refreshWssStatus, 2500);
    return () => window.clearInterval(timer);
  }, [dateRange]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void fetchOverview();
    }, 300);
    return () => window.clearTimeout(timer);
  }, [dateRange, platformFilter, sentimentFilter, actionFilter, filmFilter, episodeFilter, filterText, timelineMode]);

  useEffect(() => {
    if (!lastMessage) return;

    if (lastMessage.type === 'new_event' && lastMessage.data) {
      const evt: MessageItem = lastMessage.data;
      let isDuplicate = false;
      setMessages((prev) => {
        isDuplicate = prev.some((item) => item.message_id === evt.message_id);
        const merged = [evt, ...prev.filter((item) => item.message_id !== evt.message_id)];
        return merged.slice(0, 200);
      });
      if (Date.now() - lastOverviewFetchRef.current >= 5000) {
        void fetchOverview();
      }
      if (!isDuplicate) {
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
      }
    } else if (lastMessage.type === 'escalation_resolved') {
      setStats((prev) => {
        const next = { ...prev, pending_escalations: Math.max(0, prev.pending_escalations - 1) };
        onStatsChange?.(next);
        return next;
      });
    } else if (lastMessage.type === 'wss_status' && lastMessage.data) {
      setWssStatus(lastMessage.data);
    }
  }, [lastMessage]);

  const handleConnectWss = async (e: FormEvent) => {
    e.preventDefault();
    const cleaned = wssUrlInput.trim();
    if (!cleaned.startsWith('ws://') && !cleaned.startsWith('wss://')) {
      setWssFeedback('Địa chỉ WebSocket phải bắt đầu bằng ws:// hoặc wss://');
      return;
    }
    setWssLoading(true);
    setWssFeedback(null);
    try {
      const res = await fetch(`${API_BASE_URL}/api/wss/connect`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ wss_url: cleaned }),
      });
      const data = await res.json();
      if (!res.ok) {
        setWssFeedback(data.detail || 'Không thể kết nối luồng WebSocket');
      } else {
        setWssStatus(data);
        setWssFeedback(null);
        toast.success('Đã cập nhật kết nối WebSocket Track 2');
      }
    } catch {
      setWssFeedback('Lỗi kết nối tới máy chủ Backend');
    } finally {
      setWssLoading(false);
    }
  };

  const handleDisconnectWss = async () => {
    setWssLoading(true);
    setWssFeedback(null);
    try {
      const res = await fetch(`${API_BASE_URL}/api/wss/disconnect`, { method: 'POST' });
      if (res.ok) {
        setWssStatus(await res.json());
        toast.info('Đã ngắt kết nối luồng WebSocket');
      }
    } catch {
      setWssFeedback('Không thể ngắt kết nối luồng WebSocket');
    } finally {
      setWssLoading(false);
    }
  };

  const total = Math.max(stats.total_messages, 1);
  const replyPct = Math.round((stats.reply_count / total) * 100);
  const ignorePct = Math.round((stats.ignore_count / total) * 100);
  const escalatePct = Math.round((stats.escalate_count / total) * 100);

  const epFilterMatch = episodeFilter.trim().match(/\d{1,3}/);
  const filteredBase = messages.filter((m) => {
    if (platformFilter !== 'all' && !(m.channel || '').toLowerCase().includes(platformFilter)) return false;
    if (sentimentFilter !== 'all' && (m.sentiment || 'neutral').toLowerCase() !== sentimentFilter) return false;
    if (filmFilter.trim()) {
      const f = filmFilter.trim().toLowerCase();
      const fid = (m.metadata?.film_id || '').toLowerCase();
      const fTitle = resolveFilmTitle(m.metadata?.film_id).toLowerCase();
      if (!fid.includes(f) && !fTitle.includes(f)) return false;
    }
    if (episodeFilter.trim()) {
      if (!epFilterMatch) return false;
      const rawMsg = m.raw_text || m.text || '';
      const msgEp = rawMsg.match(/(?:\btập|\btap|\bep\.?)\s*(\d{1,3})\b/i);
      if (!msgEp || Number(msgEp[1]) !== Number(epFilterMatch[0])) return false;
    }
    if (actionFilter !== 'all' && m.action !== actionFilter) return false;
    if (filterText) {
      const q = filterText.toLowerCase();
      return (
        (m.raw_text || m.text || '').toLowerCase().includes(q) ||
        formatPlatformName(m.channel).toLowerCase().includes(q) ||
        formatTopic(m.intent).toLowerCase().includes(q) ||
        (m.metadata?.film_id || '').toLowerCase().includes(q) ||
        resolveFilmTitle(m.metadata?.film_id).toLowerCase().includes(q)
      );
    }
    return true;
  });

  const topicCounts = overview
    ? Object.entries(overview.by_topic).reduce<Record<string, number>>((acc, [rawTopic, cnt]) => {
        const label = formatTopic(rawTopic);
        acc[label] = (acc[label] || 0) + cnt;
        return acc;
      }, {})
    : filteredBase.reduce<Record<string, number>>((acc, m) => {
        const key = formatTopic(m.intent);
        acc[key] = (acc[key] || 0) + 1;
        return acc;
      }, {});
  const totalTopicCount = Math.max(
    Object.values(topicCounts).reduce((sum, v) => sum + v, 0),
    1,
  );
  const topicData = Object.entries(topicCounts)
    .map(([topic, count]) => ({
      topic,
      count,
      pct: Math.round((count / totalTopicCount) * 1000) / 10,
    }))
    .sort((a, b) => b.count - a.count)
    .slice(0, 6);
  const maxTopicCount = Math.max(topicData[0]?.count || 1, 1);

  const platformCounts = overview
    ? Object.entries(overview.by_platform).reduce<Record<string, number>>((acc, [rawPlat, cnt]) => {
        const label = formatPlatformName(rawPlat);
        acc[label] = (acc[label] || 0) + cnt;
        return acc;
      }, {})
    : filteredBase.reduce<Record<string, number>>((acc, m) => {
        const label = formatPlatformName(m.channel);
        acc[label] = (acc[label] || 0) + 1;
        return acc;
      }, {});
  const totalPlatformCount = Math.max(
    Object.values(platformCounts).reduce((sum, v) => sum + v, 0),
    1,
  );
  const PLATFORM_COLORS: Record<string, string> = {
    YouTube: '#ef4444',
    Facebook: '#2563eb',
    TikTok: '#18181b',
    'Mạng xã hội': '#a1a1aa',
  };
  const platformData = Object.entries(platformCounts)
    .map(([name, value]) => ({
      name,
      value,
      pct: Math.round((value / totalPlatformCount) * 1000) / 10,
      color: PLATFORM_COLORS[name] || '#a1a1aa',
    }))
    .sort((a, b) => b.value - a.value);

  const timelineData = overview
    ? overview.timeline
    : Object.values(
        filteredBase.reduce<Record<string, { bucket: string; total: number; replied: number }>>(
          (acc, m) => {
            const ts = String(m.metadata?.created_at || m.created_at || m.timestamp || '');
            const bucket =
              timelineMode === 'day'
                ? ts.length >= 10
                  ? ts.slice(5, 10)
                  : 'Hôm nay'
                : ts.length >= 13
                  ? ts.slice(5, 13).replace('T', ' ') + 'h'
                  : 'Hiện tại';
            if (!acc[bucket]) acc[bucket] = { bucket, total: 0, replied: 0 };
            acc[bucket].total += 1;
            if (m.action === 'reply') acc[bucket].replied += 1;
            return acc;
          },
          {},
        ),
      )
        .reverse()
        .slice(-24);

  const overviewTotal = overview ? overview.total : filteredBase.length;
  const confBuckets = overview?.response.confidence_buckets ?? { high: 0, medium: 0, low: 0 };
  const confTotal = Math.max(confBuckets.high + confBuckets.medium + confBuckets.low, 1);
  const avgConfidencePct = overview ? Math.round(overview.response.avg_confidence * 1000) / 10 : 0;
  const handoffRatePct = overview ? overview.response.handoff_rate : escalatePct;

  const filteredMessages = filteredBase.slice(0, 15);

  const trackState = wssStatus.track_status;
  const isConnectedLive = Boolean(wssStatus.connected || (trackState && ['receiving', 'waiting'].includes(trackState.status)));
  const isRunningLive = Boolean(wssStatus.running || (trackState && ['connecting', 'open', 'waiting', 'receiving', 'retrying'].includes(trackState.status)));

  return (
    <div className="space-y-5">
      {/* WSS Production Connection & Status Bar */}
      <Card className="border-border shadow-sm">
        <CardContent className="p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2.5 text-xs">
              {wssLoading ? (
                <Loader2 size={15} className="animate-spin text-blue-500" />
              ) : (
                <Radio
                  size={15}
                  className={
                    isConnectedLive
                      ? 'text-emerald-500 animate-pulse'
                      : isRunningLive
                        ? 'text-amber-500 animate-pulse'
                        : 'text-muted-foreground'
                  }
                />
              )}
              <span className="font-semibold">
                {wssLoading
                  ? 'Luồng WebSocket thực tế: Đang kết nối...'
                  : isConnectedLive
                    ? 'Luồng WebSocket thực tế: Đang kết nối'
                    : isRunningLive
                      ? 'Luồng WebSocket thực tế: Đang kết nối lại...'
                      : 'Luồng WebSocket thực tế: Chưa kết nối'}
              </span>
              {isConnectedLive && !wssLoading && (
                <span className="inline-flex items-center gap-1.5 rounded-md border border-emerald-500/25 bg-emerald-500/10 px-2 py-0.5 text-[11px] font-medium text-emerald-600 dark:text-emerald-400 tabular-nums">
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-ping" />
                  Đang nhận luồng ({wssStatus.events_received_session ?? 0} bản tin phiên này)
                </span>
              )}
              {trackState?.transport?.mode === 'kafka' && (
                <span className="px-2 py-0.5 rounded-md bg-muted font-mono text-[11px] text-foreground">
                  Kafka · {trackState.transport.topic} · {trackState.transport.processed ?? 0} đã xử lý
                  {(trackState.transport.pending_publish ?? 0) > 0
                    ? ` · ${trackState.transport.pending_publish} chờ gửi`
                    : ''}
                </span>
              )}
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

          <form onSubmit={handleConnectWss} className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
            <Input
              value={wssUrlInput}
              onChange={(e) => setWssUrlInput(e.target.value)}
              placeholder="wss://hackathon.devcare.io.vn/api/v1/ws/tracks/..."
              className="h-9 text-xs font-mono flex-1"
            />
            <div className="flex items-center gap-2 shrink-0">
              <Button type="submit" size="sm" disabled={wssLoading} className="h-9 gap-1.5">
                {wssLoading ? <Loader2 size={14} className="animate-spin" /> : <PlugZap size={14} />}
                {wssLoading
                  ? 'Đang kết nối...'
                  : isRunningLive
                    ? 'Cập nhật & Kết nối lại'
                    : 'Kết nối luồng'}
              </Button>
              {isRunningLive && (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={wssLoading}
                  onClick={handleDisconnectWss}
                  className="h-9 gap-1.5"
                >
                  {wssLoading ? <Loader2 size={14} className="animate-spin" /> : <Plug size={14} />}
                  {wssLoading ? 'Đang ngắt...' : 'Ngắt kết nối'}
                </Button>
              )}
            </div>
          </form>

          {(wssFeedback || wssStatus.last_error) && (
            <p className="text-xs text-rose-600 dark:text-rose-400">
              {wssFeedback || `Lỗi luồng WebSocket: ${wssStatus.last_error}`}
            </p>
          )}
        </CardContent>
      </Card>

      {/* 4 LumaPlay KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <StatCard
          label="Tổng tương tác"
          value={stats.total_messages.toLocaleString('vi-VN')}
          delta={`+${replyPct}% ▲`}
          tone="positive"
          subtext={`Phản hồi TB ${stats.avg_latency_ms}ms`}
        />
        <StatCard
          label="Tự động trả lời (≥80%)"
          value={stats.reply_count.toLocaleString('vi-VN')}
          delta={`+${replyPct}% ▲`}
          tone="positive"
          subtext="trên tổng tương tác"
        />
        <StatCard
          label="Tin rác đã bỏ qua"
          value={stats.ignore_count.toLocaleString('vi-VN')}
          delta={`${ignorePct}%`}
          tone="neutral"
          subtext="đã lọc tự động"
        />
        <StatCard
          label="Chuyển người hỗ trợ"
          value={stats.escalate_count.toLocaleString('vi-VN')}
          delta={`${stats.pending_escalations > 0 ? `${stats.pending_escalations} chờ ▼` : '0 chờ ▲'}`}
          tone={stats.pending_escalations > 0 ? 'negative' : 'positive'}
          subtext={`${escalatePct}% tổng tương tác`}
        />
      </div>

      {/* Multi-Criteria Filter Bar (Module 01) */}
      <div className="flex flex-wrap items-center justify-between gap-3 p-3 rounded-xl border border-border bg-card">
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={platformFilter}
            onChange={(e) => setPlatformFilter(e.target.value as 'all' | 'youtube' | 'facebook' | 'tiktok')}
            className="h-8 rounded-md border border-input bg-background px-2.5 text-xs"
          >
            <option value="all">Tất cả nền tảng</option>
            <option value="youtube">YouTube</option>
            <option value="facebook">Facebook</option>
            <option value="tiktok">TikTok</option>
          </select>

          <select
            value={sentimentFilter}
            onChange={(e) => setSentimentFilter(e.target.value as 'all' | 'positive' | 'neutral' | 'negative')}
            className="h-8 rounded-md border border-input bg-background px-2.5 text-xs"
          >
            <option value="all">Tất cả cảm xúc</option>
            <option value="positive">Tích cực</option>
            <option value="neutral">Trung tính</option>
            <option value="negative">Tiêu cực</option>
          </select>

          <Input
            value={filmFilter}
            onChange={(e) => setFilmFilter(e.target.value)}
            placeholder="Lọc theo phim (tên hoặc mã)..."
            className="h-8 w-48 text-xs"
          />

          <Input
            value={episodeFilter}
            onChange={(e) => setEpisodeFilter(e.target.value)}
            placeholder="Lọc theo tập (vd: 3)..."
            className="h-8 w-40 text-xs"
          />
        </div>

        <div className="flex items-center gap-3 text-xs text-muted-foreground font-mono">
          <span>Thời gian phản hồi TB: {stats.avg_latency_ms}ms</span>
          <span>Khớp toàn DB: {overviewTotal.toLocaleString('vi-VN')} lượt</span>
        </div>
      </div>

      {/* Time-Series Chart (AI Analytics Tall Capsule Style) */}
      <Card className="border-border shadow-none rounded-xl">
        <CardHeader className="pb-4 flex flex-wrap flex-row items-center justify-between gap-3">
          <div>
            <CardTitle className="text-base font-semibold">Lưu lượng tương tác theo thời gian</CardTitle>
            <CardDescription className="text-xs mt-0.5">
              Tổng số bình luận tiếp nhận so với lượt AI tự động trả lời
            </CardDescription>
          </div>
          <div className="flex flex-wrap items-center gap-4 text-xs text-muted-foreground">
            <span className="flex items-center gap-1.5">
              <span className="w-2 h-2 rounded-full bg-zinc-300 dark:bg-zinc-600" /> Tổng tương tác
            </span>
            <span className="flex items-center gap-1.5">
              <span className="w-2 h-2 rounded-full bg-zinc-800 dark:bg-zinc-200" /> Tự trả lời
            </span>
            <div className="inline-flex rounded-lg border border-border bg-muted/40 p-0.5 text-[11px]">
              <button
                type="button"
                onClick={() => setTimelineMode('hour')}
                className={`px-2.5 py-1 rounded-md font-medium transition-colors ${
                  timelineMode === 'hour'
                    ? 'bg-background text-foreground shadow-xs'
                    : 'text-muted-foreground hover:text-foreground'
                }`}
              >
                Theo giờ
              </button>
              <button
                type="button"
                onClick={() => setTimelineMode('day')}
                className={`px-2.5 py-1 rounded-md font-medium transition-colors ${
                  timelineMode === 'day'
                    ? 'bg-background text-foreground shadow-xs'
                    : 'text-muted-foreground hover:text-foreground'
                }`}
              >
                Theo ngày
              </button>
            </div>
          </div>
        </CardHeader>
        <CardContent>
          {timelineData.length === 0 ? (
            <div className="h-[340px] flex items-center justify-center text-xs text-muted-foreground">
              Chưa có dữ liệu theo mốc thời gian
            </div>
          ) : (
            <ResponsiveContainer width="100%" height={340}>
              <BarChart
                data={timelineData}
                margin={{ top: 10, right: 12, left: -16, bottom: 4 }}
                barGap={4}
                barCategoryGap="24%"
              >
                <CartesianGrid vertical={false} stroke="var(--border)" strokeOpacity={0.55} />
                <XAxis
                  dataKey="bucket"
                  tick={{ fontSize: 11, fill: 'var(--muted-foreground)' }}
                  axisLine={false}
                  tickLine={false}
                  dy={6}
                />
                <YAxis
                  tick={{ fontSize: 11, fill: 'var(--muted-foreground)' }}
                  axisLine={false}
                  tickLine={false}
                  allowDecimals={false}
                />
                <RechartsTooltip
                  cursor={false}
                  content={
                    <ChartTooltip
                      extraRow={(items) => {
                        const totalVal = Number(items.find((i) => i.dataKey === 'total')?.value || 0);
                        const repliedVal = Number(items.find((i) => i.dataKey === 'replied')?.value || 0);
                        const pct = totalVal > 0 ? Math.round((repliedVal / totalVal) * 100) : 0;
                        return { label: 'Tỷ lệ tự trả lời', value: `${pct}%` };
                      }}
                    />
                  }
                />
                <Bar
                  dataKey="total"
                  name="Tổng tương tác"
                  fill="#d4d4d8"
                  radius={[999, 999, 0, 0]}
                  barSize={7}
                />
                <Bar
                  dataKey="replied"
                  name="Tự trả lời"
                  fill="#27272a"
                  radius={[999, 999, 0, 0]}
                  barSize={7}
                />
              </BarChart>
            </ResponsiveContainer>
          )}
        </CardContent>
      </Card>

      {/* 2-Column Charts: Topic Pill Bars + Platform Donut */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <Card className="border-border shadow-sm flex flex-col">
          <CardHeader className="pb-3">
            <CardTitle className="text-base font-semibold">Phân bổ theo chủ đề</CardTitle>
            <CardDescription className="text-xs">
              Tỷ trọng các nhóm câu hỏi khán giả gửi về
            </CardDescription>
          </CardHeader>
          <CardContent className="flex-1">
            {topicData.length === 0 ? (
              <div className="h-[220px] flex items-center justify-center text-xs text-muted-foreground">
                Chưa có dữ liệu chủ đề
              </div>
            ) : (
              <div className="space-y-2.5">
                {topicData.map((item) => {
                  const barWidth = Math.max(12, Math.round((item.count / maxTopicCount) * 100));
                  return (
                    <div
                      key={item.topic}
                      className="relative h-9 rounded-lg bg-muted/35 overflow-hidden flex items-center justify-between px-3.5 text-sm"
                    >
                      <div
                        className="absolute inset-y-0 left-0 rounded-lg bg-muted/90 dark:bg-muted transition-all duration-300"
                        style={{ width: `${barWidth}%` }}
                      />
                      <span className="relative z-10 font-medium text-foreground truncate pr-3">
                        {item.topic}
                      </span>
                      <div className="relative z-10 flex items-center gap-3 font-mono text-xs shrink-0">
                        <span className="font-semibold text-foreground">{item.count}</span>
                        <span className="text-muted-foreground w-12 text-right">{item.pct}%</span>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </CardContent>
        </Card>

        <Card className="border-border shadow-sm flex flex-col">
          <CardHeader className="pb-2">
            <CardTitle className="text-base font-semibold">Tỷ lệ nền tảng</CardTitle>
            <CardDescription className="text-xs">
              Phân bổ tương tác giữa YouTube, Facebook và TikTok
            </CardDescription>
          </CardHeader>
          <CardContent className="flex-1 flex flex-col justify-between gap-4">
            {platformData.length === 0 ? (
              <div className="h-[220px] flex items-center justify-center text-xs text-muted-foreground">
                Chưa có dữ liệu nền tảng
              </div>
            ) : (
              <>
                <div className="relative h-[180px] w-full flex items-center justify-center">
                  <ResponsiveContainer width="100%" height={180}>
                    <PieChart>
                      <Pie
                        data={platformData}
                        dataKey="value"
                        nameKey="name"
                        cx="50%"
                        cy="50%"
                        innerRadius={56}
                        outerRadius={76}
                        paddingAngle={4}
                        cornerRadius={6}
                        stroke="none"
                      >
                        {platformData.map((entry) => (
                          <Cell key={entry.name} fill={entry.color} />
                        ))}
                      </Pie>
                      <RechartsTooltip content={<ChartTooltip />} />
                    </PieChart>
                  </ResponsiveContainer>
                  <div className="absolute inset-0 flex flex-col items-center justify-center pointer-events-none">
                    <span className="text-[11px] text-muted-foreground">Tương tác</span>
                    <span className="text-xl font-bold font-mono">{overviewTotal.toLocaleString('vi-VN')}</span>
                  </div>
                </div>

                <div className="space-y-2 pt-1">
                  {platformData.map((item) => (
                    <div key={item.name} className="flex items-center justify-between text-sm">
                      <div className="flex items-center gap-2.5">
                        <span
                          className="w-2.5 h-2.5 rounded-full shrink-0"
                          style={{ backgroundColor: item.color }}
                        />
                        <span className="text-foreground font-medium">{item.name}</span>
                      </div>
                      <div className="flex items-center gap-4 font-mono text-xs">
                        <span className="font-semibold text-foreground">{item.value}</span>
                        <span className="text-muted-foreground w-12 text-right">{item.pct}%</span>
                      </div>
                    </div>
                  ))}
                </div>
              </>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Response Confidence & Film/Episode Breakdown (Module 01) */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <Card className="border-border shadow-sm">
          <CardHeader className="pb-3">
            <CardTitle className="text-base font-semibold">Độ tin cậy &amp; Tỷ lệ cần hỗ trợ</CardTitle>
            <CardDescription className="text-xs">
              Thống kê phân tầng độ tin cậy và tỷ lệ chuyển nhân viên trên toàn bộ {overviewTotal.toLocaleString('vi-VN')} bản ghi khớp bộ lọc
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid grid-cols-3 gap-3">
              <div className="p-2.5 rounded-lg border border-border bg-muted/20">
                <p className="text-[11px] text-muted-foreground">Độ tin cậy TB</p>
                <p className="text-lg font-bold font-mono mt-0.5">{avgConfidencePct}%</p>
              </div>
              <div className="p-2.5 rounded-lg border border-border bg-muted/20">
                <p className="text-[11px] text-muted-foreground">Tỷ lệ cần hỗ trợ</p>
                <p className="text-lg font-bold font-mono mt-0.5 text-amber-600 dark:text-amber-400">
                  {handoffRatePct}%
                </p>
              </div>
              <div className="p-2.5 rounded-lg border border-border bg-muted/20">
                <p className="text-[11px] text-muted-foreground">Tự trả lời</p>
                <p className="text-lg font-bold font-mono mt-0.5 text-emerald-600 dark:text-emerald-400">
                  {(overview?.response.reply ?? stats.reply_count).toLocaleString('vi-VN')}
                </p>
              </div>
            </div>

            <div className="space-y-2.5 text-xs">
              {[
                { label: 'Cao (≥ 80%)', count: confBuckets.high, bar: 'bg-emerald-500' },
                { label: 'Trung bình (50% – 79%)', count: confBuckets.medium, bar: 'bg-amber-500' },
                { label: 'Thấp (< 50%)', count: confBuckets.low, bar: 'bg-rose-500' },
              ].map((b) => {
                const pct = Math.round((b.count / confTotal) * 1000) / 10;
                return (
                  <div key={b.label} className="space-y-1">
                    <div className="flex justify-between">
                      <span className="font-medium text-foreground">{b.label}</span>
                      <span className="font-mono text-muted-foreground">
                        <strong className="text-foreground">{b.count.toLocaleString('vi-VN')}</strong> ({pct}%)
                      </span>
                    </div>
                    <div className="h-2 rounded-full bg-muted overflow-hidden">
                      <div className={`h-full rounded-full ${b.bar}`} style={{ width: `${pct}%` }} />
                    </div>
                  </div>
                );
              })}
            </div>
          </CardContent>
        </Card>

        <Card className="border-border shadow-sm">
          <CardHeader className="pb-3">
            <CardTitle className="text-base font-semibold">Phân bổ theo Phim &amp; Tập</CardTitle>
            <CardDescription className="text-xs">
              Top phim và số tập được khán giả hỏi nhiều nhất trong bộ lọc hiện tại
            </CardDescription>
          </CardHeader>
          <CardContent className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
            <div className="space-y-2">
              <p className="font-semibold text-muted-foreground">Top Phim</p>
              {(overview?.by_film || []).length === 0 ? (
                <p className="text-muted-foreground py-4">Chưa có dữ liệu phim.</p>
              ) : (
                (overview?.by_film || []).slice(0, 6).map((f) => (
                  <div key={f.film_id} className="flex items-center justify-between gap-2 rounded-md bg-muted/30 px-2.5 py-1.5">
                    <span className="truncate font-medium text-foreground">{resolveFilmTitle(f.film_id) || f.title}</span>
                    <span className="font-mono font-semibold shrink-0">{f.total}</span>
                  </div>
                ))
              )}
            </div>
            <div className="space-y-2">
              <p className="font-semibold text-muted-foreground">Top Tập phim</p>
              {(overview?.by_episode || []).length === 0 ? (
                <p className="text-muted-foreground py-4">Chưa có bình luận nhắc số tập.</p>
              ) : (
                (overview?.by_episode || []).slice(0, 6).map((ep) => (
                  <div
                    key={`${ep.film_id}-${ep.episode}`}
                    className="flex items-center justify-between gap-2 rounded-md bg-muted/30 px-2.5 py-1.5"
                  >
                    <span className="truncate font-medium text-foreground">
                      {ep.film_id !== 'CHUNG' ? resolveFilmTitle(ep.film_id) || ep.title : ep.title} ·{' '}
                      <span className="font-mono text-blue-600 dark:text-blue-400">Tập {ep.episode}</span>
                    </span>
                    <span className="font-mono font-semibold shrink-0">{ep.total}</span>
                  </div>
                ))
              )}
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Live Events Table */}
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
                label="Xuất báo cáo"
                serverUrl={(fmt) =>
                  `${API_BASE_URL}/api/reports/export?format=${fmt}&report=messages&${buildFilterQs(false).toString()}`
                }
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
                          {m.metadata?.film_id ? ` • ${resolveFilmTitle(m.metadata.film_id)}` : ''}
                        </p>
                      </TableCell>
                      <TableCell className="text-[11px] text-blue-600 dark:text-blue-400">
                        <div>
                          {m.rag_sources.length > 0
                            ? m.rag_sources.map((src) => resolveSourceTitle(src)).join(', ')
                            : '—'}
                        </div>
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
  );
}
