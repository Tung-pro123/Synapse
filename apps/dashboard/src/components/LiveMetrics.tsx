import { apiFetch } from '../lib/api';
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
import { Loader2, Plug, PlugZap, Radio } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { formatPlatformName, formatTopic } from '@/lib/formatters';
import { useTitleCatalog } from '@/lib/catalog';
import {
  API_BASE_URL,
  type AnalyticsOverview,
  type DashboardStats,
  type MessageItem,
  type TrackStatus,
  type WSMessage,
} from '../types';
import type { DateRange } from './DateRangePicker';
import AudienceStream from './AudienceStream';
import ChartTooltip from './ChartTooltip';
import StatCard from './StatCard';
import WordCloudChart from './WordCloudChart';

const VN_OFFSET_MS = 7 * 60 * 60 * 1000;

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

function bucketKey(date: Date, grain: 'hour' | 'day'): string {
  const shifted = new Date(date.getTime() + VN_OFFSET_MS);
  const y = shifted.getUTCFullYear();
  const m = String(shifted.getUTCMonth() + 1).padStart(2, '0');
  const d = String(shifted.getUTCDate()).padStart(2, '0');
  if (grain === 'hour') {
    const h = String(shifted.getUTCHours()).padStart(2, '0');
    return `${y}-${m}-${d} ${h}h`;
  }
  return `${y}-${m}-${d}`;
}

function upsertMessages(prev: MessageItem[], incoming: MessageItem[], front: boolean): MessageItem[] {
  const map = new Map(prev.map((item) => [item.message_id, item]));
  const order = prev.map((item) => item.message_id);
  for (const item of incoming) {
    if (!item.message_id) continue;
    const existing = map.get(item.message_id);
    if (existing) {
      map.set(item.message_id, { ...existing, ...item });
      continue;
    }
    map.set(item.message_id, item);
    if (front) order.unshift(item.message_id);
    else order.push(item.message_id);
  }
  return order.slice(0, 500).map((id) => map.get(id)!);
}

interface LiveMetricsProps {
  inbox: WSMessage[];
  dateRange?: DateRange | null;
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

export default function LiveMetrics({ inbox, dateRange, onNavigateTab, onStatsChange }: LiveMetricsProps) {
  const { resolveFilmTitle } = useTitleCatalog();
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
  const [platformFilter, setPlatformFilter] = useState<'all' | 'youtube' | 'facebook' | 'tiktok'>('all');
  const [sentimentFilter, setSentimentFilter] = useState<'all' | 'positive' | 'neutral' | 'negative'>('all');
  const [filmFilter, setFilmFilter] = useState('');
  const [episodeFilter, setEpisodeFilter] = useState('');
  const [statsLoaded, setStatsLoaded] = useState(false);
  const lastOverviewFetchRef = useRef<number>(0);
  const seenSocket = useRef(0);
  const seenIds = useRef(new Set<string>());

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

  const buildFilterQs = (_includeBucket = true) => {
    const params = buildDateQs();
    if (platformFilter !== 'all') params.set('platform', platformFilter);
    if (sentimentFilter !== 'all') params.set('sentiment', sentimentFilter);
    if (filmFilter.trim()) params.set('film', filmFilter.trim());
    if (episodeFilter.trim()) params.set('episode', episodeFilter.trim());
    return params;
  };

  const fetchOverview = async () => {
    try {
      const qs = buildFilterQs(true).toString();
      const res = await apiFetch(`${API_BASE_URL}/api/analytics/overview?${qs}`);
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
      const wssRes = await apiFetch(`${API_BASE_URL}/api/wss/status`);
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

        const [statsRes, wssRes] = await Promise.all([
          apiFetch(`${API_BASE_URL}/api/stats${qs}`),
          apiFetch(`${API_BASE_URL}/api/wss/status`),
        ]);
        if (statsRes.ok) {
          setStats(await statsRes.json());
          setStatsLoaded(true);
        }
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
    let tick = 0;
    const fetchStats = async () => {
      try {
        const params = buildDateQs();
        const qs = params.toString() ? `?${params.toString()}` : '';
        const statsRes = await apiFetch(`${API_BASE_URL}/api/stats${qs}`);
        if (statsRes.ok) {
          setStats(await statsRes.json());
          setStatsLoaded(true);
        }
      } catch (err) {
        console.error('Failed to refresh stats:', err);
      }
    };
    const timer = window.setInterval(() => {
      void refreshWssStatus();
      tick += 1;
      if (tick % 2 === 0) {
        void fetchStats();
      }
    }, 2500);
    return () => window.clearInterval(timer);
  }, [dateRange]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void fetchOverview();
    }, 300);
    return () => window.clearTimeout(timer);
  }, [dateRange, platformFilter, sentimentFilter, filmFilter, episodeFilter]);

  useEffect(() => {
    if (statsLoaded) onStatsChange?.(stats);
  }, [stats, statsLoaded]);

  useEffect(() => {
    if (inbox.length < seenSocket.current) seenSocket.current = 0;
    const fresh = inbox.slice(seenSocket.current);
    seenSocket.current = inbox.length;
    if (!fresh.length) return;

    const events: MessageItem[] = [];
    let latestStatus: WssStatus | null = null;
    let resolved = false;
    for (const message of fresh) {
      if (message.type === 'new_event' && message.data && !Array.isArray(message.data)) {
        const evt = message.data as MessageItem;
        if (evt.message_id) events.push(evt);
      } else if (message.type === 'wss_status' && message.data) {
        latestStatus = message.data as WssStatus;
      } else if (message.type === 'escalation_resolved') {
        resolved = true;
      }
    }

    const additions = events.filter((evt) => !seenIds.current.has(evt.message_id));
    for (const evt of events) seenIds.current.add(evt.message_id);
    const inWindow = additions.filter((evt) => inSelectedWindow(evt, dateRange));
    if (inWindow.length) {
      setMessages((prev) => upsertMessages(prev, inWindow, true));
      setOverview((prev) => {
        if (!prev) return prev;
        const grain = prev.timeline_grain === 'hour' ? 'hour' : 'day';
        const timeline = prev.timeline.map((point) => ({ ...point }));
        for (const evt of inWindow) {
          const when = eventDate(evt);
          const key = when ? bucketKey(when, grain) : 'Không rõ';
          let slot = timeline.find((point) => point.bucket === key);
          if (!slot) {
            slot = { bucket: key, total: 0, replied: 0, escalated: 0 };
            timeline.push(slot);
            timeline.sort((a, b) => a.bucket.localeCompare(b.bucket));
          }
          slot.total += 1;
          if (evt.action === 'reply') slot.replied += 1;
          if (evt.action === 'escalate') slot.escalated += 1;
        }
        return { ...prev, timeline, total: prev.total + inWindow.length };
      });
      if (Date.now() - lastOverviewFetchRef.current >= 1500) {
        void fetchOverview();
      }
    }
    if (inWindow.length) {
      setStats((prev) => {
        const total = prev.total_messages + inWindow.length;
        const high =
          (prev.high_confidence_replies ?? 0) +
          inWindow.filter((evt) => evt.action === 'reply' && (evt.confidence ?? 0) >= 0.8).length;
        const previous = prev.previous_total;
        const change =
          previous != null && previous > 0 ? Math.round(((total - previous) / previous) * 100) : prev.total_change_pct ?? null;
        return {
          ...prev,
          total_messages: total,
          reply_count: prev.reply_count + inWindow.filter((evt) => evt.action === 'reply').length,
          high_confidence_replies: high,
          ignore_count: prev.ignore_count + inWindow.filter((evt) => evt.action === 'ignore').length,
          escalate_count: prev.escalate_count + inWindow.filter((evt) => evt.action === 'escalate').length,
          guardrail_blocked: prev.guardrail_blocked + inWindow.filter((evt) => !evt.guardrail_passed).length,
          pending_escalations:
            prev.pending_escalations + inWindow.filter((evt) => evt.action === 'escalate').length,
          total_change_pct: change,
        };
      });
    }
    if (latestStatus) setWssStatus(latestStatus);
    if (resolved) {
      setStats((prev) => ({ ...prev, pending_escalations: Math.max(0, prev.pending_escalations - 1) }));
    }
  }, [inbox, dateRange]);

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
      const res = await apiFetch(`${API_BASE_URL}/api/wss/connect`, {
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
      const res = await apiFetch(`${API_BASE_URL}/api/wss/disconnect`, { method: 'POST' });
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
  const highReplies = stats.high_confidence_replies ?? 0;
  const highShare = Math.round((highReplies / total) * 100);
  const ignorePct = Math.round((stats.ignore_count / total) * 100);
  const escalatePct = Math.round((stats.escalate_count / total) * 100);
  const changePct = stats.total_change_pct;
  const changeLabel =
    changePct == null
      ? undefined
      : `${changePct > 0 ? '+' : ''}${changePct}%${changePct > 0 ? ' ▲' : changePct < 0 ? ' ▼' : ''}`;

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

  const timelineGrain: 'hour' | 'day' = overview?.timeline_grain === 'hour' ? 'hour' : 'day';
  const timelineData = overview
    ? overview.timeline
    : Object.values(
        filteredBase.reduce<Record<string, { bucket: string; total: number; replied: number; escalated: number }>>(
          (acc, m) => {
            const when = eventDate(m);
            const key = when ? bucketKey(when, timelineGrain) : 'Không rõ';
            if (!acc[key]) acc[key] = { bucket: key, total: 0, replied: 0, escalated: 0 };
            acc[key].total += 1;
            if (m.action === 'reply') acc[key].replied += 1;
            if (m.action === 'escalate') acc[key].escalated += 1;
            return acc;
          },
          {},
        ),
      ).sort((a, b) => a.bucket.localeCompare(b.bucket));

  const overviewTotal = overview ? overview.total : filteredBase.length;
  const confBuckets = overview?.response.confidence_buckets ?? { high: 0, medium: 0, low: 0 };
  const confTotal = Math.max(confBuckets.high + confBuckets.medium + confBuckets.low, 1);
  const avgConfidencePct = overview ? Math.round(overview.response.avg_confidence * 1000) / 10 : 0;
  const handoffRatePct = overview ? overview.response.handoff_rate : escalatePct;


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
          delta={changeLabel}
          tone={changePct == null || changePct === 0 ? 'neutral' : changePct > 0 ? 'positive' : 'negative'}
          subtext={`Phản hồi TB ${stats.avg_latency_ms}ms`}
        />
        <StatCard
          label="Tự động trả lời (≥80%)"
          value={highReplies.toLocaleString('vi-VN')}
          delta={`${highShare}%`}
          tone="neutral"
          subtext="phần trăm tổng tương tác trong kỳ"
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
          delta={`${stats.pending_escalations.toLocaleString('vi-VN')} chờ`}
          tone={stats.pending_escalations > 0 ? 'negative' : 'neutral'}
          subtext={`${escalatePct}% trong kỳ · số lớn là phiếu trong kỳ, badge là phiếu còn chờ`}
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
              {overview?.timeline_grain === 'hour'
                ? 'Nhóm theo giờ vì kỳ đang chọn không quá 48 giờ. Bình luận mới trong kỳ cộng vào cột mới nhất.'
                : 'Nhóm theo ngày vì kỳ đang chọn dài hơn 48 giờ. Bình luận mới trong kỳ cộng vào cột mới nhất.'}
            </CardDescription>
          </div>
          <div className="flex flex-wrap items-center gap-4 text-xs text-muted-foreground">
            <span className="flex items-center gap-1.5">
              <span className="w-2 h-2 rounded-full bg-zinc-300 dark:bg-zinc-600" /> Tổng tương tác
            </span>
            <span className="flex items-center gap-1.5">
              <span className="w-2 h-2 rounded-full bg-zinc-800 dark:bg-zinc-200" /> Tự trả lời
            </span>
            <span className="font-medium text-foreground">{overview?.timeline_label || 'Theo ngày'}</span>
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
                  minTickGap={28}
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

      <WordCloudChart dateRange={dateRange} inbox={inbox} />

      <AudienceStream
        inbox={inbox}
        dateRange={dateRange}
        onNavigateTab={onNavigateTab}
        platformFilter={platformFilter}
        sentimentFilter={sentimentFilter}
        filmFilter={filmFilter}
        episodeFilter={episodeFilter}
      />
    </div>
  );
}
