import { apiFetch } from '../lib/api';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  CartesianGrid,
  Cell,
  Line,
  LineChart,
  Pie,
  PieChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip as RechartsTooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { Check, Download, MessageCircleHeart, RefreshCw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { formatPlatformName, formatTopic, formatVnDateTime } from '@/lib/formatters';
import { API_BASE_URL, type WSMessage } from '../types';
import type { DateRange } from './DateRangePicker';
import ChartTooltip from './ChartTooltip';
import ExportMenu from './ExportMenu';
import PlatformLogo from './PlatformLogo';
import StatCard from './StatCard';

interface TrendsSummary {
  total_analyzed: number;
  total_film_mentions: number;
  positive_count: number;
  neutral_count: number;
  negative_count: number;
  positive_rate: number;
  top_film: TopFilmItem | null;
}

interface TimelinePoint {
  bucket: string;
  positive: number;
  neutral: number;
  negative: number;
  total: number;
}

interface TopFilmItem {
  film_id: string;
  title: string;
  genre: string;
  total: number;
  demo?: number;
  positive: number;
  neutral: number;
  negative: number;
  positive_rate: number;
  benchmark_diff: number;
}

interface PositiveHighlight {
  message_id: string;
  film_id: string;
  film_title: string;
  platform: string;
  text: string;
  created_at: string;
}

interface FilmMove {
  film_id: string;
  title: string;
  genre: string;
  earlier: number;
  recent: number;
  delta: number;
}

interface TopicCount {
  topic: string;
  count: number;
  source: string;
}

interface TrendsEvaluation {
  window_start: string;
  window_end: string;
  split_at: string;
  sources: string[];
  counts: {
    messages_analyzed: number;
    film_mentions: number;
    kb_films: number;
    kb_episodes: number;
    kb_schedule_history: number;
    kb_knowledge: number;
  };
}

interface AbsaAspectStat {
  positive: number;
  negative: number;
  neutral: number;
}

interface AbsaEvidenceItem {
  message_id?: string;
  film_id?: string;
  aspect: string;
  sentiment: string;
  evidence: string;
}

interface AbsaSummary {
  analysis_version?: string;
  denominator_public_comments: number;
  film_praise_comments: number;
  overall_praise_comments: number;
  playback_issue_comments: number;
  uncertain_comments: number;
  aspect_counts: Record<string, AbsaAspectStat>;
  intent_counts: Record<string, number>;
  evidence_highlights?: AbsaEvidenceItem[];
}

interface AbsaReviewQueueItem {
  message_id: string;
  film_id?: string | null;
  text: string;
  status: string;
  routing: string;
  intents: string[];
  opinions: { aspect: string; sentiment: string; evidence: string; start?: number; end?: number }[];
  confidence: number;
  human_verified: boolean;
}

interface TrendsResponse {
  tmdb_films?: {film_id: string; total: number; positive: number; negative: number; neutral: number; mixed: number; unknown: number}[];
  absa_summary?: AbsaSummary;
  summary: TrendsSummary;
  evaluation?: TrendsEvaluation;
  timeline: TimelinePoint[];
  top_films: TopFilmItem[];
  rising?: FilmMove[];
  falling?: FilmMove[];
  topics?: TopicCount[];
  positive_highlights: PositiveHighlight[];
  latest_track_event?: {
    message_id: string;
    film_id: string;
    film_title: string;
    channel: string;
    sentiment: 'positive' | 'neutral' | 'negative';
    received_at: string;
    duplicate: boolean;
    film_total: number | null;
    film_positive: number | null;
  } | null;
}

interface TrendsAnalyticsProps {
  inbox: WSMessage[];
  dateRange?: DateRange | null;
}

const TARGET_POSITIVE_RATE = 70;
const SENTIMENT_LABEL = { positive: 'Tích cực', neutral: 'Trung tính', negative: 'Tiêu cực' };
const ABSA_ASPECT_LABELS: { key: string; label: string }[] = [
  { key: 'overall', label: 'Tổng thể phim' },
  { key: 'plot', label: 'Cốt truyện' },
  { key: 'acting', label: 'Diễn xuất' },
  { key: 'director', label: 'Đạo diễn' },
  { key: 'music', label: 'Âm nhạc' },
  { key: 'visual', label: 'Hình ảnh' },
  { key: 'playback', label: 'Trải nghiệm phát' },
];
const REFRESH_INTERVAL_MS = 2000;

export default function TrendsAnalytics({ inbox, dateRange }: TrendsAnalyticsProps) {
  const [data, setData] = useState<TrendsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  const [reviewQueue, setReviewQueue] = useState<AbsaReviewQueueItem[]>([]);
  const [queueStats, setQueueStats] = useState<Record<string, number>>({});
  const [savingAbsaId, setSavingAbsaId] = useState<string | null>(null);
  const requestRef = useRef<AbortController | null>(null);

  const fetchTrends = useCallback(async (manual = false) => {
    if (requestRef.current) return;
    const controller = new AbortController();
    requestRef.current = controller;
    if (manual) setRefreshing(true);
    try {
      const params = new URLSearchParams();
      if (dateRange) {
        const start = new Date(dateRange.from.getFullYear(), dateRange.from.getMonth(), dateRange.from.getDate());
        const end = new Date(dateRange.to.getFullYear(), dateRange.to.getMonth(), dateRange.to.getDate(), 23, 59, 59, 999);
        params.set('start_date', start.toISOString());
        params.set('end_date', end.toISOString());
      }
      const qs = params.toString();
      const [trendsRes, rqRes] = await Promise.allSettled([
        apiFetch(`${API_BASE_URL}/api/analytics/trends${qs ? `?${qs}` : ''}`, { signal: controller.signal, cache: 'no-store' }),
        apiFetch(`${API_BASE_URL}/api/analytics/absa/review-queue?limit=6`, { signal: controller.signal, cache: 'no-store' }),
      ]);
      if (trendsRes.status !== 'fulfilled' || !trendsRes.value.ok) {
        throw new Error('Trends fetch failed');
      }
      const update: TrendsResponse = await trendsRes.value.json();
      if (controller.signal.aborted) return;
      setData(update);
      setLoadFailed(false);
      if (rqRes.status === 'fulfilled' && rqRes.value.ok) {
        const rqData = await rqRes.value.json();
        if (!controller.signal.aborted) {
          setReviewQueue(Array.isArray(rqData.items) ? rqData.items : []);
          setQueueStats(rqData.queue_stats ?? {});
        }
      }
    } catch {
      if (!controller.signal.aborted) setLoadFailed(true);
    } finally {
      if (requestRef.current === controller) {
        requestRef.current = null;
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, [dateRange]);

  const submitAbsaVerify = useCallback(async (
    item: AbsaReviewQueueItem,
    override?: { status: 'labeled' | 'uncertain'; intents: string[]; opinions: { aspect: string; sentiment: string; evidence: string }[] }
  ) => {
    setSavingAbsaId(item.message_id);
    try {
      const payload = override ?? {
        status: (item.status === 'uncertain' ? 'uncertain' : 'labeled') as 'labeled' | 'uncertain',
        intents: item.status === 'uncertain' ? [] : (item.intents.length ? item.intents : ['other']),
        opinions: item.status === 'uncertain' ? [] : item.opinions,
      };
      const res = await apiFetch(`${API_BASE_URL}/api/analytics/absa/${encodeURIComponent(item.message_id)}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (res.ok) {
        await fetchTrends(false);
      }
    } finally {
      setSavingAbsaId(null);
    }
  }, [fetchTrends]);

  const downloadActiveLearning = useCallback(async () => {
    const res = await apiFetch(`${API_BASE_URL}/api/analytics/absa/active-learning`, { cache: 'no-store' });
    if (!res.ok) return;
    const payload = await res.json();
    const lines = (payload.records ?? []).map((r: unknown) => JSON.stringify(r)).join('\n');
    const blob = new Blob([lines ? `${lines}\n` : ''], { type: 'application/x-ndjson;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'active-learning-absa.jsonl';
    a.click();
    URL.revokeObjectURL(url);
  }, []);

  useEffect(() => {
    void fetchTrends();
    const interval = window.setInterval(() => {
      if (!document.hidden) void fetchTrends();
    }, REFRESH_INTERVAL_MS);
    return () => {
      window.clearInterval(interval);
      requestRef.current?.abort();
      requestRef.current = null;
    };
  }, [fetchTrends]);

  useEffect(() => {
    if (inbox.at(-1)?.type !== 'new_event') return;
    const timer = window.setTimeout(() => void fetchTrends(), 250);
    return () => window.clearTimeout(timer);
  }, [fetchTrends, inbox]);

  const topics = useMemo(() => {
    const merged = new Map<string, number>();
    for (const topic of data?.topics ?? []) {
      const label = formatTopic(topic.topic);
      merged.set(label, (merged.get(label) || 0) + topic.count);
    }
    return [...merged.entries()]
      .map(([topic, count]) => ({ topic, count, source: 'ai_results.intent' }))
      .sort((a, b) => b.count - a.count || a.topic.localeCompare(b.topic, 'vi'));
  }, [data]);

  if (loading && !data) {
    return (
      <div className="py-16 text-center text-sm text-muted-foreground">
        Đang tổng hợp xu hướng phim và cảm xúc khán giả...
      </div>
    );
  }

  const summary = data?.summary ?? {
    total_analyzed: 0,
    total_film_mentions: 0,
    positive_count: 0,
    neutral_count: 0,
    negative_count: 0,
    positive_rate: 0,
    top_film: null,
  };
  const timeline = data?.timeline ?? [];
  const topFilms = data?.top_films ?? [];
  const highlights = data?.positive_highlights ?? [];
  const rising = data?.rising ?? [];
  const falling = data?.falling ?? [];
  const evaluation = data?.evaluation;
  const latest = data?.latest_track_event;

  const totalAnalyzed = Math.max(summary.total_analyzed, 1);
  const filmMentionShare = Math.round((summary.total_film_mentions / totalAnalyzed) * 100);
  const positiveShare = Math.round((summary.positive_count / totalAnalyzed) * 100);
  const topFilmShare = summary.top_film
    ? Math.round((summary.top_film.total / Math.max(summary.total_film_mentions, 1)) * 100)
    : 0;
  const targetDiff = Number((summary.positive_rate - TARGET_POSITIVE_RATE).toFixed(1));

  const sentimentDonutData = [
    { name: 'Tích cực', value: summary.positive_count, color: '#10b981' },
    { name: 'Trung tính', value: summary.neutral_count, color: '#71717a' },
    { name: 'Tiêu cực', value: summary.negative_count, color: '#f43f5e' },
  ];

  const maxFilmPositive = Math.max(...topFilms.map((f) => f.positive), 1);

  return (
    <div className="space-y-5">
      {/* Header action bar */}
      {!!data?.tmdb_films?.length && (
        <Card>
          <CardHeader><CardTitle>Đánh giá phim từ TMDB</CardTitle></CardHeader>
          <CardContent className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead><tr>{['Mã phim', 'Review', 'Tích cực', 'Tiêu cực', 'Trung tính', 'Trái chiều', 'Chưa rõ'].map(label => <th key={label}>{label}</th>)}</tr></thead>
              <tbody>{data.tmdb_films.map(film => <tr key={film.film_id}>
                <td>{film.film_id}</td><td>{film.total}</td><td>{film.positive}</td><td>{film.negative}</td>
                <td>{film.neutral}</td><td>{film.mixed}</td><td>{film.unknown}</td>
              </tr>)}</tbody>
            </table>
          </CardContent>
        </Card>
      )}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-muted-foreground">
          Khối lượng thảo luận, phim tăng/giảm, chủ đề và cảm xúc — tính trên toàn bộ bình luận đã lưu, không dùng chuỗi mẫu.
        </p>
        <div className="flex items-center gap-2">
          <ExportMenu
            filenamePrefix="lumaplay-trends"
            serverUrl={(fmt) => `${API_BASE_URL}/api/reports/export?format=${fmt}&report=trends`}
            label="Xuất báo cáo"
          />
          <Button
            size="sm"
            variant="outline"
            className="h-8 gap-1.5 text-xs"
            onClick={() => fetchTrends(true)}
            disabled={refreshing}
          >
            <RefreshCw size={13} className={refreshing ? 'animate-spin' : ''} />
            Làm mới xu hướng
          </Button>
        </div>
      </div>

      {loadFailed ? (
        <p role="status" className="text-xs text-amber-700 dark:text-amber-300">
          Tạm thời chưa đồng bộ được xu hướng phim. Dashboard đang kết nối lại.
        </p>
      ) : latest && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-border bg-card px-3 py-2 text-xs">
          <span className="font-semibold text-foreground">Event mới nhất từ BTC</span>
          <span>{latest.film_title || 'Bình luận chung'}</span>
          {latest.film_id && <span className="font-mono text-muted-foreground">{latest.film_id}</span>}
          <span>{SENTIMENT_LABEL[latest.sentiment]}</span>
          <span className="text-muted-foreground">{formatVnDateTime(latest.received_at)}</span>
          {latest.duplicate && <span className="text-amber-700 dark:text-amber-300">Phát lại · đã tính trước đó</span>}
          {latest.film_total !== null && (
            <span className="text-muted-foreground">{latest.film_total} bình luận · {latest.film_positive} tích cực</span>
          )}
        </div>
      )}

      {/* 4 KPI Cards (Clean StatCard Style) */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <StatCard
          label="Lượt thảo luận phim"
          value={summary.total_film_mentions.toLocaleString('vi-VN')}
          delta={`+${filmMentionShare}% ▲`}
          tone="positive"
          subtext={`trên ${summary.total_analyzed.toLocaleString('vi-VN')} bình luận`}
        />
        <StatCard
          label="Bình luận tích cực"
          value={summary.positive_count.toLocaleString('vi-VN')}
          delta={`+${positiveShare}% ▲`}
          tone="positive"
          subtext="tỷ lệ phản hồi tích cực"
        />
        <StatCard
          label="Phim dẫn đầu xu hướng"
          value={summary.top_film ? summary.top_film.title : 'Chưa có dữ liệu'}
          delta={summary.top_film ? `+${topFilmShare}% ▲` : undefined}
          tone="positive"
          subtext={
            summary.top_film
              ? `${summary.top_film.genre} · ${summary.top_film.positive} tích cực`
              : 'Chờ dữ liệu phim'
          }
        />
        <StatCard
          label="Tỷ lệ hài lòng chung"
          value={`${summary.positive_rate}%`}
          delta={`${targetDiff >= 0 ? `+${targetDiff}% ▲` : `${targetDiff}% ▼`}`}
          tone={targetDiff >= 0 ? 'positive' : 'negative'}
          subtext={`so với mục tiêu ${TARGET_POSITIVE_RATE}%`}
        />
      </div>

      <Card className="shadow-none">
        <CardHeader className="pb-2">
          <CardTitle className="text-base">Phạm vi đánh giá</CardTitle>
          <CardDescription className="text-xs">
            {evaluation?.window_start
              ? `Cửa sổ bình luận ${evaluation.window_start.slice(0, 16).replace('T', ' ')} → ${evaluation.window_end.slice(0, 16).replace('T', ' ')}. Mốc tăng/giảm: ${evaluation.split_at.slice(0, 16).replace('T', ' ')}.`
              : 'Chưa có bình luận trong messages để xác định cửa sổ thời gian.'}
          </CardDescription>
        </CardHeader>
        <CardContent className="text-xs text-muted-foreground space-y-2">
          <p>
            Nguồn:{' '}
            {(evaluation?.sources ?? ['messages', 'ai_results', 'kb_films']).join(', ')}
          </p>
          <div className="flex flex-wrap gap-2">
            {[
              ['Bình luận', evaluation?.counts.messages_analyzed ?? summary.total_analyzed],
              ['Lượt nhắc phim', evaluation?.counts.film_mentions ?? summary.total_film_mentions],
              ['Films', evaluation?.counts.kb_films ?? 0],
              ['Episodes', evaluation?.counts.kb_episodes ?? 0],
              ['Schedule_History', evaluation?.counts.kb_schedule_history ?? 0],
              ['Knowledge', evaluation?.counts.kb_knowledge ?? 0],
            ].map(([label, count]) => (
              <span key={String(label)} className="rounded-md border border-border px-2 py-1 tabular-nums">
                {label}: <strong className="text-foreground">{Number(count).toLocaleString('vi-VN')}</strong>
              </span>
            ))}
          </div>
        </CardContent>
      </Card>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        <Card className="shadow-none">
          <CardHeader className="pb-2">
            <CardTitle className="text-base">Phim đang tăng</CardTitle>
            <CardDescription className="text-xs">
              Lượt nhắc film_id ở nửa sau cửa sổ trừ nửa trước
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-2">
            {rising.length === 0 ? (
              <p className="text-xs text-muted-foreground py-6 text-center">
                Không có phim nào tăng lượt nhắc trong nửa sau cửa sổ.
              </p>
            ) : (
              rising.map((film) => (
                <div key={film.film_id} className="flex items-center justify-between gap-2 text-xs">
                  <div className="min-w-0">
                    <p className="font-medium truncate">{film.title}</p>
                    <p className="text-[11px] text-muted-foreground">
                      {film.earlier} → {film.recent} lượt nhắc
                    </p>
                  </div>
                  <span className="shrink-0 font-semibold tabular-nums text-emerald-600 dark:text-emerald-400">
                    +{film.delta}
                  </span>
                </div>
              ))
            )}
          </CardContent>
        </Card>
        <Card className="shadow-none">
          <CardHeader className="pb-2">
            <CardTitle className="text-base">Phim đang giảm</CardTitle>
            <CardDescription className="text-xs">
              Cùng cách chia cửa sổ, chỉ lấy delta âm
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-2">
            {falling.length === 0 ? (
              <p className="text-xs text-muted-foreground py-6 text-center">
                Không có phim nào giảm lượt nhắc trong nửa sau cửa sổ.
              </p>
            ) : (
              falling.map((film) => (
                <div key={film.film_id} className="flex items-center justify-between gap-2 text-xs">
                  <div className="min-w-0">
                    <p className="font-medium truncate">{film.title}</p>
                    <p className="text-[11px] text-muted-foreground">
                      {film.earlier} → {film.recent} lượt nhắc
                    </p>
                  </div>
                  <span className="shrink-0 font-semibold tabular-nums text-rose-600 dark:text-rose-400">
                    {film.delta}
                  </span>
                </div>
              ))
            )}
          </CardContent>
        </Card>
        <Card className="shadow-none">
          <CardHeader className="pb-2">
            <CardTitle className="text-base">Chủ đề bình luận</CardTitle>
            <CardDescription className="text-xs">Đếm intent trên ai_results, không suy diễn thêm</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2">
            {topics.length === 0 ? (
              <p className="text-xs text-muted-foreground py-6 text-center">
                Chưa có intent trên bình luận đã phân tích.
              </p>
            ) : (
              topics.map((topic) => (
                <div key={topic.topic} className="flex items-center justify-between gap-2 text-xs">
                  <span className="truncate">{formatTopic(topic.topic)}</span>
                  <span className="shrink-0 tabular-nums text-muted-foreground">
                    <strong className="text-foreground">{topic.count}</strong>
                  </span>
                </div>
              ))
            )}
          </CardContent>
        </Card>
      </div>

      {/* Middle Row: Smooth Line Chart for Positive Comment Trends */}
      <Card className="shadow-none">
        <CardHeader className="pb-2 flex flex-row items-center justify-between space-y-0">
          <div>
            <CardTitle className="text-base">Xu hướng bình luận tích cực theo thời gian</CardTitle>
            <CardDescription className="text-xs mt-0.5">
              Mỗi mốc là một ngày trong toàn bộ cửa sổ messages × ai_results
            </CardDescription>
          </div>
          <div className="flex items-center gap-4 text-xs text-muted-foreground">
            <span className="inline-flex items-center gap-1.5">
              <span className="w-2.5 h-2.5 rounded-full bg-emerald-500" />
              Tích cực
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="w-2.5 h-2.5 rounded-full bg-zinc-400" />
              Tổng bình luận
            </span>
          </div>
        </CardHeader>
        <CardContent className="pt-2">
          {timeline.length === 0 ? (
            <div className="h-[240px] flex items-center justify-center text-sm text-muted-foreground">
              Chưa có đủ mốc thời gian để vẽ đường xu hướng.
            </div>
          ) : (
            <div className="h-[260px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={timeline} margin={{ top: 12, right: 16, left: -12, bottom: 4 }}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border)" />
                  <XAxis
                    dataKey="bucket"
                    tick={{ fontSize: 11, fill: 'var(--muted-foreground)' }}
                    axisLine={false}
                    tickLine={false}
                    interval={timeline.length > 14 ? Math.ceil(timeline.length / 8) : 0}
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
                        labelMap={{
                          positive: 'Bình luận tích cực',
                          total: 'Tổng tương tác',
                        }}
                        extraRow={(items) => {
                          const totalVal = Number(items.find((i) => i.dataKey === 'total')?.value || 0);
                          const posVal = Number(items.find((i) => i.dataKey === 'positive')?.value || 0);
                          const pct = totalVal > 0 ? Math.round((posVal / totalVal) * 100) : 0;
                          return { label: 'Tỷ lệ tích cực', value: `${pct}%` };
                        }}
                      />
                    }
                  />
                  <ReferenceLine
                    y={Math.max(
                      1,
                      Math.round(
                        (timeline.reduce((acc, item) => acc + item.total, 0) / Math.max(timeline.length, 1)) *
                          (TARGET_POSITIVE_RATE / 100),
                      ),
                    )}
                    stroke="#f43f5e"
                    strokeDasharray="4 4"
                  />
                  <Line
                    type="monotone"
                    dataKey="total"
                    stroke="#a1a1aa"
                    strokeWidth={2}
                    dot={false}
                    activeDot={{ r: 4 }}
                  />
                  <Line
                    type="monotone"
                    dataKey="positive"
                    stroke="#10b981"
                    strokeWidth={2.5}
                    dot={{ r: 3, fill: '#10b981', strokeWidth: 0 }}
                    activeDot={{ r: 5 }}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Bottom 3-Column Grid (AI Analytics bottom row) */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        {/* Column 1: Sentiment Donut */}
        <Card className="shadow-none">
          <CardHeader className="pb-2">
            <CardTitle className="text-base">Tỷ lệ cảm xúc khán giả</CardTitle>
            <CardDescription className="text-xs">
              Cơ cấu phản hồi tích cực, trung tính và tiêu cực
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="relative h-[190px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie
                    data={sentimentDonutData}
                    dataKey="value"
                    nameKey="name"
                    cx="50%"
                    cy="50%"
                    innerRadius={54}
                    outerRadius={78}
                    paddingAngle={3}
                    strokeWidth={0}
                  >
                    {sentimentDonutData.map((entry) => (
                      <Cell key={entry.name} fill={entry.color} />
                    ))}
                  </Pie>
                  <RechartsTooltip
                    content={<ChartTooltip />}
                  />
                </PieChart>
              </ResponsiveContainer>
              <div className="absolute inset-0 flex flex-col items-center justify-center pointer-events-none">
                <span className="text-xl font-bold tabular-nums">
                  {summary.total_analyzed.toLocaleString('vi-VN')}
                </span>
                <span className="text-[11px] text-muted-foreground">Bình luận</span>
              </div>
            </div>

            <div className="mt-3 space-y-2 border-t border-border pt-3">
              {sentimentDonutData.map((item) => {
                const pct = Math.round((item.value / totalAnalyzed) * 1000) / 10;
                return (
                  <div key={item.name} className="flex items-center justify-between text-xs">
                    <span className="flex items-center gap-2 text-foreground font-medium">
                      <span
                        className="w-2.5 h-2.5 rounded-full shrink-0"
                        style={{ backgroundColor: item.color }}
                      />
                      {item.name}
                    </span>
                    <span className="tabular-nums text-muted-foreground">
                      <strong className="text-foreground font-semibold">{item.value}</strong> ({pct}%)
                    </span>
                  </div>
                );
              })}
            </div>
          </CardContent>
        </Card>

        {/* Column 2: Top Favorite Films (Rounded Pill Progress Bars) */}
        <Card className="shadow-none">
          <CardHeader className="pb-2">
            <CardTitle className="text-base">Top phim được yêu thích</CardTitle>
            <CardDescription className="text-xs">
              Xếp hạng theo số bình luận tích cực
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-2.5 pt-1">
            {topFilms.length === 0 ? (
              <p className="text-xs text-muted-foreground py-8 text-center">
                Chưa có bình luận gắn mã phim.
              </p>
            ) : (
              topFilms.map((film) => {
                const widthPct = Math.max(12, Math.round((film.positive / maxFilmPositive) * 100));
                return (
                  <div
                    key={film.film_id}
                    className="relative overflow-hidden rounded-lg bg-muted/40 px-3 py-2"
                  >
                    <div
                      className="absolute inset-y-0 left-0 bg-emerald-500/15 dark:bg-emerald-500/20 rounded-lg transition-all"
                      style={{ width: `${widthPct}%` }}
                    />
                    <div className="relative flex items-center justify-between gap-2 text-xs">
                      <div className="min-w-0">
                        <p className="font-medium text-foreground truncate">{film.title}</p>
                        <p className="text-[11px] text-muted-foreground truncate">
                          {film.genre} · {film.total} bình luận
                          {film.demo ? ` · ${film.demo} giả lập` : ''}
                        </p>
                      </div>
                      <div className="text-right shrink-0 tabular-nums">
                        <p className="font-semibold text-foreground">{film.positive} tích cực</p>
                        <p className="text-[11px] text-emerald-600 dark:text-emerald-400">
                          {film.positive_rate}% hài lòng
                        </p>
                      </div>
                    </div>
                  </div>
                );
              })
            )}
          </CardContent>
        </Card>

        {/* Column 3: Benchmark Comparison */}
        <Card className="shadow-none">
          <CardHeader className="pb-2">
            <CardTitle className="text-base">So sánh với mức trung bình</CardTitle>
            <CardDescription className="text-xs">
              Tỷ lệ tích cực từng phim so với chuẩn toàn kênh ({summary.positive_rate}%)
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4 pt-1">
            {topFilms.length === 0 ? (
              <p className="text-xs text-muted-foreground py-8 text-center">
                Chưa đủ dữ liệu so sánh benchmark.
              </p>
            ) : (
              topFilms.slice(0, 5).map((film) => {
                const diffSign = film.benchmark_diff >= 0 ? '+' : '';
                const isAbove = film.benchmark_diff >= 0;
                return (
                  <div key={film.film_id} className="space-y-1.5">
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="font-medium text-foreground truncate">{film.title}</span>
                      <span
                        className={`shrink-0 font-medium tabular-nums ${
                          isAbove
                            ? 'text-emerald-600 dark:text-emerald-400'
                            : 'text-rose-600 dark:text-rose-400'
                        }`}
                      >
                        {diffSign}
                        {film.benchmark_diff}% so với TB
                      </span>
                    </div>
                    <div className="relative h-2 w-full rounded-full bg-muted overflow-visible">
                      <div
                        className={`h-full rounded-full ${
                          isAbove ? 'bg-zinc-900 dark:bg-zinc-100' : 'bg-zinc-500'
                        }`}
                        style={{ width: `${Math.min(100, Math.max(4, film.positive_rate))}%` }}
                      />
                      <span
                        className="absolute -top-1 bottom-[-4px] w-0.5 bg-amber-500"
                        style={{ left: `${Math.min(98, Math.max(2, summary.positive_rate))}%` }}
                        title={`Mức trung bình toàn kênh: ${summary.positive_rate}%`}
                      />
                    </div>
                    <div className="flex items-center justify-between text-[11px] text-muted-foreground tabular-nums">
                      <span>Phim: {film.positive_rate}%</span>
                      <span>TB kênh: {summary.positive_rate}%</span>
                    </div>
                  </div>
                );
              })
            )}
          </CardContent>
        </Card>
      </div>

      {/* ABSA Aspect & Playback Breakdown (when public comments analyzed) */}
      {data?.absa_summary && data.absa_summary.denominator_public_comments > 0 && (
        <Card className="shadow-none">
          <CardHeader className="pb-2">
            <CardTitle className="text-base">Phân tích khía cạnh &amp; Trải nghiệm phát (ABSA v2)</CardTitle>
            <CardDescription className="text-xs">
              Mẫu số: {data.absa_summary.denominator_public_comments.toLocaleString('vi-VN')} bình luận công khai (loại trừ chat hỗ trợ riêng và phản hồi nhân viên)
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
              <div className="rounded-lg border border-border bg-muted/30 p-3">
                <p className="text-muted-foreground">Bình luận khen nội dung phim</p>
                <p className="text-lg font-bold tabular-nums text-emerald-600 dark:text-emerald-400">
                  {data.absa_summary.film_praise_comments}
                  <span className="text-xs font-normal text-muted-foreground"> / {data.absa_summary.denominator_public_comments}</span>
                </p>
              </div>
              <div className="rounded-lg border border-border bg-muted/30 p-3">
                <p className="text-muted-foreground">Khen phim nói chung (overall)</p>
                <p className="text-lg font-bold tabular-nums text-foreground">
                  {data.absa_summary.overall_praise_comments}
                </p>
              </div>
              <div className="rounded-lg border border-border bg-muted/30 p-3">
                <p className="text-muted-foreground">Phản ánh lỗi phát (playback)</p>
                <p className="text-lg font-bold tabular-nums text-rose-600 dark:text-rose-400">
                  {data.absa_summary.playback_issue_comments}
                </p>
              </div>
              <div className="rounded-lg border border-border bg-muted/30 p-3">
                <p className="text-muted-foreground">Chưa đủ căn cứ (uncertain)</p>
                <p className="text-lg font-bold tabular-nums text-muted-foreground">
                  {data.absa_summary.uncertain_comments}
                </p>
              </div>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
              {ABSA_ASPECT_LABELS.map(({ key, label }) => {
                const counts = data.absa_summary?.aspect_counts?.[key] ?? { positive: 0, negative: 0, neutral: 0 };
                return (
                  <div key={key} className="flex items-center justify-between rounded-md border border-border px-3 py-1.5 text-xs">
                    <span className="font-medium text-foreground">{label}</span>
                    <span className="tabular-nums space-x-2">
                      <span className="text-emerald-600 dark:text-emerald-400">+{counts.positive}</span>
                      <span className="text-zinc-500">·{counts.neutral}</span>
                      <span className="text-rose-600 dark:text-rose-400">-{counts.negative}</span>
                    </span>
                  </div>
                );
              })}
            </div>
            {!!data.absa_summary.evidence_highlights?.length && (
              <div className="flex flex-wrap gap-2 text-[11px]">
                {data.absa_summary.evidence_highlights.slice(0, 4).map((ev, idx) => (
                  <span key={`${ev.message_id ?? idx}-${ev.aspect}`} className="rounded-md border border-border bg-card px-2 py-1 text-muted-foreground">
                    <strong className="text-foreground">{ABSA_ASPECT_LABELS.find((a) => a.key === ev.aspect)?.label ?? ev.aspect}</strong>
                    {' '}({ev.sentiment === 'positive' ? 'khen' : ev.sentiment === 'negative' ? 'chê' : 'trung tính'}): “{ev.evidence}”
                  </span>
                ))}
              </div>
            )}
            <div className="border-t border-border pt-3 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="text-muted-foreground">
                  <strong className="text-foreground">Active Learning &amp; Hàng đợi ABSA</strong>
                  {' · '}Đang chờ duyệt: {reviewQueue.length}
                  {' · '}Hàng đợi job: {queueStats.queued ?? 0} chờ / {queueStats.done ?? 0} xong
                </div>
                <Button variant="outline" size="sm" className="h-7 text-xs gap-1.5" onClick={() => void downloadActiveLearning()}>
                  <Download size={12} /> Xuất Active Learning (.jsonl)
                </Button>
              </div>
              {reviewQueue.length > 0 && (
                <div className="space-y-2">
                  {reviewQueue.slice(0, 4).map((item) => (
                    <div key={item.message_id} className="rounded-md border border-border bg-muted/20 p-2.5 flex flex-col gap-1.5 text-xs">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium text-foreground line-clamp-2">“{item.text}”</span>
                        <span className="shrink-0 rounded bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                          {item.routing} · {(item.confidence * 100).toFixed(0)}%
                        </span>
                      </div>
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-[11px] text-muted-foreground">
                          {item.opinions.length
                            ? item.opinions.map((o) => `${o.aspect}:${o.sentiment}`).join(', ')
                            : `intent: ${item.intents.join(', ') || item.status}`}
                        </span>
                        <div className="flex flex-wrap gap-1.5">
                          <Button
                            variant="outline"
                            size="sm"
                            className="h-6 px-2 text-[11px] gap-1"
                            disabled={savingAbsaId === item.message_id}
                            onClick={() => void submitAbsaVerify(item)}
                          >
                            <Check size={11} /> Xác nhận nhãn
                          </Button>
                          <Button
                            variant="outline"
                            size="sm"
                            className="h-6 px-2 text-[11px]"
                            disabled={savingAbsaId === item.message_id}
                            onClick={() => void submitAbsaVerify(item, {
                              status: 'labeled',
                              intents: ['opinion'],
                              opinions: [{ aspect: 'playback', sentiment: 'negative', evidence: item.text }],
                            })}
                          >
                            Lỗi phát (-)
                          </Button>
                          <Button
                            variant="outline"
                            size="sm"
                            className="h-6 px-2 text-[11px]"
                            disabled={savingAbsaId === item.message_id}
                            onClick={() => void submitAbsaVerify(item, {
                              status: 'labeled',
                              intents: ['opinion'],
                              opinions: [{ aspect: 'overall', sentiment: 'positive', evidence: item.text }],
                            })}
                          >
                            Khen phim (+)
                          </Button>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </CardContent>
        </Card>
      )}

      {/* Highlighted Positive Viewer Comments */}
      <Card className="shadow-none">
        <CardHeader className="pb-3">
          <div className="flex items-center gap-2">
            <MessageCircleHeart size={16} className="text-emerald-500" />
            <CardTitle className="text-base">Bình luận tích cực nổi bật từ khán giả</CardTitle>
          </div>
          <CardDescription className="text-xs">
            Các phản hồi khen ngợi mới nhất được ghi nhận từ YouTube, Facebook và TikTok
          </CardDescription>
        </CardHeader>
        <CardContent>
          {highlights.length === 0 ? (
            <p className="text-xs text-muted-foreground py-6 text-center">
              Chưa ghi nhận bình luận tích cực nổi bật nào.
            </p>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {highlights.map((item) => (
                <div
                  key={item.message_id}
                  className="rounded-lg border border-border bg-card p-3.5 space-y-2"
                >
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <div className="flex items-center gap-2 min-w-0">
                      <PlatformLogo channel={item.platform} size="sm" />
                      <span className="font-medium text-foreground truncate">
                        {item.film_title}
                      </span>
                      <span className="text-[11px] text-muted-foreground shrink-0">
                        · {formatPlatformName(item.platform)}
                      </span>
                    </div>
                    <span className="text-[11px] text-muted-foreground tabular-nums shrink-0">
                      {item.created_at ? item.created_at.slice(0, 16).replace('T', ' ') : ''}
                    </span>
                  </div>
                  <p className="text-xs text-foreground/90 leading-relaxed line-clamp-2">
                    “{item.text}”
                  </p>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
