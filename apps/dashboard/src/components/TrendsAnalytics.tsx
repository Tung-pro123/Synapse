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
import { Download, MessageCircleHeart, RefreshCw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog';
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
  pending_comments?: number;
  failed_comments?: number;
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
  film_title?: string;
  source?: string;
  text: string;
  status: string;
  routing: string;
  intents: string[];
  opinions: { aspect: string; sentiment: string; evidence: string; start?: number; end?: number }[];
  has_film_praise?: boolean;
  has_overall_praise?: boolean;
  has_playback_issue?: boolean;
  confidence: number;
  latency_ms?: number;
  human_verified: boolean;
  reviewed_by?: string | null;
  updated_at: string;
  content_version: number;
  public_reply_trace?: {
    reason: string;
    model: string;
    sources: string[];
    content_version: number;
    updated_at: string;
  } | null;
}

type ReviewDraft = {
  item: AbsaReviewQueueItem;
  status: 'labeled' | 'uncertain';
  intents: string[];
  opinions: AbsaReviewQueueItem['opinions'];
};

const INTENT_LABELS: Record<string, string> = {
  opinion: 'Nhận xét',
  question: 'Câu hỏi',
  schedule_question: 'Hỏi lịch chiếu',
  other: 'Khác',
};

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

interface PlaybackAlert {
  alert_id: number;
  title: string;
  status: 'active' | 'cleared';
  seen_at: string | null;
  viewer_count: number;
  evidence: { message_id: string; event_time: string; excerpt: string }[];
}

export default function TrendsAnalytics({ inbox, dateRange }: TrendsAnalyticsProps) {
  const [data, setData] = useState<TrendsResponse | null>(null);
  const [playbackAlerts, setPlaybackAlerts] = useState<PlaybackAlert[]>([]);
  const [alertError, setAlertError] = useState('');
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  const [reviewQueue, setReviewQueue] = useState<AbsaReviewQueueItem[]>([]);
  const [absaComments, setAbsaComments] = useState<AbsaReviewQueueItem[]>([]);
  const [absaFilter, setAbsaFilter] = useState<'all' | 'praise' | 'playback' | 'gemini' | 'uncertain'>('all');
  const [absaSearch, setAbsaSearch] = useState('');
  const [queueStats, setQueueStats] = useState<Record<string, number>>({});
  const [savingAbsaId, setSavingAbsaId] = useState<string | null>(null);
  const [reviewDraft, setReviewDraft] = useState<ReviewDraft | null>(null);
  const [reviewError, setReviewError] = useState('');
  const [queueCount, setQueueCount] = useState(0);
  const [queuePage, setQueuePage] = useState(0);
  const evidenceText = useRef<HTMLTextAreaElement>(null);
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
      const reviewParams = new URLSearchParams(params);
      reviewParams.set('limit', '4');
      reviewParams.set('offset', String(queuePage * 4));
      const commentParams = new URLSearchParams(params);
      commentParams.set('limit', '40');
      const [trendsRes, rqRes, commentsRes, alertsRes] = await Promise.allSettled([
        apiFetch(`${API_BASE_URL}/api/analytics/trends${qs ? `?${qs}` : ''}`, { signal: controller.signal, cache: 'no-store' }),
        apiFetch(`${API_BASE_URL}/api/analytics/absa/review-queue?${reviewParams.toString()}`, { signal: controller.signal, cache: 'no-store' }),
        apiFetch(`${API_BASE_URL}/api/analytics/absa/comments?${commentParams}`, { signal: controller.signal, cache: 'no-store' }),
        apiFetch(`${API_BASE_URL}/api/analytics/playback-alerts`, { signal: controller.signal, cache: 'no-store' }),
      ]);
      if (alertsRes.status === 'fulfilled' && alertsRes.value.ok && !controller.signal.aborted) {
        const alerts = await alertsRes.value.json();
        setPlaybackAlerts(alerts.items ?? []);
      }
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
          const count = Number(rqData.count) || 0;
          setQueueCount(count);
          if (queuePage * 4 >= count && queuePage > 0) setQueuePage(Math.max(0, Math.ceil(count / 4) - 1));
        }
      }
      if (commentsRes.status === 'fulfilled' && commentsRes.value.ok) {
        const cmData = await commentsRes.value.json();
        if (!controller.signal.aborted) {
          setAbsaComments(Array.isArray(cmData.items) ? cmData.items : []);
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
  }, [dateRange, queuePage]);

  function openReview(item: AbsaReviewQueueItem) {
    setReviewError('');
    setReviewDraft({
      item,
      status: item.status === 'uncertain' ? 'uncertain' : 'labeled',
      intents: [...item.intents],
      opinions: item.opinions.map((opinion) => ({ ...opinion })),
    });
  }

  async function submitAbsaVerify(draft: ReviewDraft) {
    const { item, status, intents, opinions } = draft;
    setSavingAbsaId(item.message_id);
    setReviewError('');
    try {
      const payload = {
        content_version: item.content_version,
        label_updated_at: item.updated_at,
        status,
        intents: status === 'uncertain' ? [] : intents,
        opinions: status === 'uncertain' ? [] : opinions,
      };
      const res = await apiFetch(`${API_BASE_URL}/api/analytics/absa/${encodeURIComponent(item.message_id)}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const error = await res.json().catch(() => null);
        setReviewError(res.status === 409
          ? 'Bình luận hoặc nhãn đã thay đổi. Bản nháp vẫn còn. Hãy mở bản mới nhất trước khi lưu lại.'
          : typeof error?.detail === 'string' ? error.detail : 'Không lưu được nhãn.');
        return;
      }
      setReviewDraft(null);
      await fetchTrends(false);
    } catch {
      setReviewError('Không kết nối được. Bản nháp vẫn còn.');
    } finally {
      setSavingAbsaId(null);
    }
  }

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
      <div className="flex flex-wrap items-center justify-end gap-2">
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
          Làm mới
        </Button>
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
          <CardTitle className="text-base">Phạm vi dữ liệu</CardTitle>
          {evaluation?.window_start && (
            <CardDescription className="text-xs">
              {evaluation.window_start.slice(0, 16).replace('T', ' ')} → {evaluation.window_end.slice(0, 16).replace('T', ' ')}
            </CardDescription>
          )}
        </CardHeader>
        <CardContent className="text-xs text-muted-foreground">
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
          </CardHeader>
          <CardContent className="space-y-2">
            {rising.length === 0 ? (
              <p className="text-xs text-muted-foreground py-6 text-center">
                Chưa có dữ liệu.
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
          </CardHeader>
          <CardContent className="space-y-2">
            {falling.length === 0 ? (
              <p className="text-xs text-muted-foreground py-6 text-center">
                Chưa có dữ liệu.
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
          </CardHeader>
          <CardContent className="space-y-2">
            {topics.length === 0 ? (
              <p className="text-xs text-muted-foreground py-6 text-center">
                Chưa có dữ liệu.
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
          <CardTitle className="text-base">Xu hướng bình luận tích cực</CardTitle>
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
            <CardTitle className="text-base">Tỷ lệ cảm xúc</CardTitle>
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
              TB kênh: {summary.positive_rate}%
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

      {playbackAlerts.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>Phản ánh lỗi phát cần kiểm tra</CardTitle>
            <CardDescription>Tín hiệu từ bình luận công khai, cần xác minh bằng dữ liệu trình phát.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {playbackAlerts.map((alert) => (
              <div key={alert.alert_id} className="rounded-lg border p-3 text-sm">
                <p className="font-medium">{alert.title} · {alert.viewer_count} người phản ánh</p>
                <p>{alert.status === 'cleared' ? 'Đã kết thúc cửa sổ theo dõi'
                  : alert.seen_at ? 'Đã xem' : 'Chờ kiểm tra'}</p>
                {alert.evidence.map((item) => (
                  <p key={item.message_id} className="text-muted-foreground">
                    {new Date(item.event_time).toLocaleTimeString('vi-VN')} · {item.excerpt || item.message_id}
                  </p>
                ))}
                {alert.status === 'active' && !alert.seen_at && (
                  <Button size="sm" variant="outline" onClick={async () => {
                    setAlertError('');
                    try {
                      const response = await apiFetch(`${API_BASE_URL}/api/analytics/playback-alerts/${alert.alert_id}/seen`,
                        { method: 'POST' });
                      if (!response.ok) throw new Error();
                      await fetchTrends();
                    } catch {
                      setAlertError('Chưa lưu được trạng thái đã xem.');
                    }
                  }}>Đánh dấu đã xem</Button>
                )}
              </div>
            ))}
            {alertError && <p role="alert">{alertError}</p>}
          </CardContent>
        </Card>
      )}

      {/* ABSA Aspect & Playback Breakdown (when public comments analyzed) */}
      {data?.absa_summary && (data.absa_summary.denominator_public_comments
        + (data.absa_summary.pending_comments ?? 0) + (data.absa_summary.failed_comments ?? 0)) > 0 && (
        <Card className="shadow-none">
          <CardHeader className="pb-2">
            <CardTitle className="text-base">Phân tích cảm xúc (ABSA)</CardTitle>
            <CardDescription className="text-xs">
              {data.absa_summary.denominator_public_comments.toLocaleString('vi-VN')} bình luận đã phân tích
              {!!data.absa_summary.pending_comments && ` · ${data.absa_summary.pending_comments} đang chờ`}
              {!!data.absa_summary.failed_comments && ` · ${data.absa_summary.failed_comments} chưa phân tích được`}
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
            <div className="border-t border-border pt-3 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-xs">
                  <strong className="text-foreground">Nhãn của tối đa 40 bình luận gần nhất</strong>
                  <span className="text-muted-foreground"> ({absaComments.length})</span>
                </div>
                <input
                  type="text"
                  value={absaSearch}
                  onChange={(e) => setAbsaSearch(e.target.value)}
                  placeholder="Lọc theo nội dung hoặc tên phim..."
                  className="h-7 w-56 rounded-md border border-border bg-background px-2.5 text-xs text-foreground placeholder:text-muted-foreground"
                />
              </div>

              <div className="flex flex-wrap gap-1.5 text-[11px]">
                {(
                  [
                    { id: 'all', label: `Tất cả (${absaComments.length})` },
                    { id: 'praise', label: `Khen phim (${absaComments.filter((c) => c.has_film_praise).length})` },
                    { id: 'playback', label: `Lỗi phát (${absaComments.filter((c) => c.has_playback_issue).length})` },
                    { id: 'gemini', label: `Chuyển Gemini (${absaComments.filter((c) => c.routing.includes('escalated')).length})` },
                    { id: 'uncertain', label: `Chưa đủ căn cứ (${absaComments.filter((c) => c.status === 'uncertain').length})` },
                  ] as const
                ).map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setAbsaFilter(tab.id)}
                    className={`rounded-md border px-2.5 py-1 font-medium transition ${
                      absaFilter === tab.id
                        ? 'border-foreground bg-foreground text-background'
                        : 'border-border bg-muted/30 text-muted-foreground hover:text-foreground'
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>

              <div className="max-h-96 overflow-y-auto space-y-2 pr-1">
                {absaComments
                  .filter((item) => {
                    if (absaFilter === 'praise' && !item.has_film_praise) return false;
                    if (absaFilter === 'playback' && !item.has_playback_issue) return false;
                    if (absaFilter === 'gemini' && !item.routing.includes('escalated')) return false;
                    if (absaFilter === 'uncertain' && item.status !== 'uncertain') return false;
                    if (absaSearch.trim()) {
                      const q = absaSearch.trim().toLowerCase();
                      return (
                        item.text.toLowerCase().includes(q) ||
                        (item.film_title || item.film_id || '').toLowerCase().includes(q)
                      );
                    }
                    return true;
                  })
                  .slice(0, 20)
                  .map((item) => (
                    <div
                      key={`insp-${item.message_id}`}
                      data-comment-id={item.message_id}
                      className="rounded-lg border border-border bg-card p-3 text-xs space-y-2"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="space-y-0.5 min-w-0">
                          <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                            <span className="font-semibold text-foreground">
                              {item.film_title || item.film_id || 'Phim'}
                            </span>
                            {item.source && <span>· {item.source}</span>}
                            {item.human_verified && (
                              <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 font-semibold text-emerald-700 dark:text-emerald-300">
                                Đã duyệt tay
                              </span>
                            )}
                          </div>
                          <p className="font-medium text-foreground break-words">“{item.text}”</p>
                        </div>
                        <span className="shrink-0 rounded bg-muted px-2 py-0.5 font-mono text-[10px] text-muted-foreground">
                          {item.routing} · {item.human_verified
                            ? 'Đã duyệt'
                            : item.routing.startsWith('escalated_')
                              ? 'Nhãn từ mô hình hỗ trợ'
                              : `${(item.confidence * 100).toFixed(0)}% điểm local`}
                          {typeof item.latency_ms === 'number' && item.latency_ms > 0 ? ` · ${item.latency_ms}ms` : ''}
                        </span>
                      </div>

                      <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                        <span className="text-muted-foreground font-medium">Ý định:</span>
                        {item.intents.length > 0 ? (
                          item.intents.map((intent) => (
                            <span
                              key={intent}
                              className="rounded border border-border bg-muted/50 px-1.5 py-0.5 font-medium text-foreground"
                            >
                              {INTENT_LABELS[intent] || intent}
                            </span>
                          ))
                        ) : (
                          <span className="rounded border border-amber-500/30 bg-amber-500/10 px-1.5 py-0.5 text-amber-700 dark:text-amber-300">
                            {item.status === 'uncertain' ? 'Chưa đủ căn cứ (uncertain)' : 'Không có'}
                          </span>
                        )}

                        <span className="ml-1 text-muted-foreground">|</span>
                        {item.has_film_praise ? (
                          <span className="rounded bg-emerald-600/15 px-1.5 py-0.5 font-semibold text-emerald-700 dark:text-emerald-300">
                            +1 Khen phim
                          </span>
                        ) : (
                          <span className="rounded bg-muted px-1.5 py-0.5 text-muted-foreground">
                            0 Khen phim
                          </span>
                        )}
                        {item.has_playback_issue && (
                          <span className="rounded bg-rose-600/15 px-1.5 py-0.5 font-semibold text-rose-700 dark:text-rose-300">
                            +1 Lỗi phát
                          </span>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap gap-1.5 text-[11px]">
                          {item.opinions.length > 0 ? (
                            item.opinions.map((op, idx) => {
                              const aspLabel =
                                ABSA_ASPECT_LABELS.find((a) => a.key === op.aspect)?.label ?? op.aspect;
                              const tone =
                                op.sentiment === 'positive'
                                  ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-800 dark:text-emerald-200'
                                  : op.sentiment === 'negative'
                                    ? 'border-rose-500/40 bg-rose-500/10 text-rose-800 dark:text-rose-200'
                                    : 'border-border bg-muted/40 text-muted-foreground';
                              return (
                                <span key={`${op.aspect}-${idx}`} className={`rounded border px-2 py-0.5 ${tone}`}>
                                  <strong>{aspLabel}</strong> ·{' '}
                                  {op.sentiment === 'positive'
                                    ? 'tích cực'
                                    : op.sentiment === 'negative'
                                      ? 'tiêu cực'
                                      : 'trung tính'}
                                  {op.evidence ? ` · “${op.evidence}”` : ''}
                                </span>
                              );
                            })
                          ) : (
                            <span className="text-[11px] text-muted-foreground italic">
                              Không có nhãn khía cạnh
                            </span>
                          )}
                        </div>

                        {item.public_reply_trace?.content_version === item.content_version && (
                          <details className="text-xs text-muted-foreground">
                            <summary>Dấu vết phản hồi</summary>
                            <p>{item.public_reply_trace.reason} · {item.public_reply_trace.model}</p>
                            <p>{item.public_reply_trace.sources.join(', ') || 'Chưa có nguồn'} · {item.public_reply_trace.updated_at}</p>
                          </details>
                        )}
                        {['labeled', 'uncertain'].includes(item.status) && (
                          <Button variant="outline" size="sm" onClick={() => openReview(item)}>Duyệt nhãn</Button>
                        )}
                      </div>
                    </div>
                  ))}
              </div>
            </div>

            <div className="border-t border-border pt-3 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="text-muted-foreground">
                  <strong className="text-foreground">Active Learning &amp; Hàng đợi ABSA</strong>
                  {' · '}Đang chờ duyệt: {queueCount}
                  {' · '}Hàng đợi job: {queueStats.queued ?? 0} chờ / {queueStats.done ?? 0} xong
                </div>
                <Button variant="outline" size="sm" className="h-7 text-xs gap-1.5" onClick={() => void downloadActiveLearning()}>
                  <Download size={12} /> Xuất Active Learning (.jsonl)
                </Button>
              </div>
              {queueCount > 4 && (
                <div className="flex items-center gap-2">
                  <Button size="sm" variant="outline" disabled={queuePage === 0} onClick={() => setQueuePage(queuePage - 1)}>Trang trước</Button>
                  <span>{queuePage + 1} / {Math.ceil(queueCount / 4)}</span>
                  <Button size="sm" variant="outline" disabled={(queuePage + 1) * 4 >= queueCount} onClick={() => setQueuePage(queuePage + 1)}>Trang sau</Button>
                </div>
              )}
              {reviewQueue.length > 0 && (
                <div className="space-y-2">
                  {reviewQueue.map((item) => (
                    <div key={item.message_id} className="rounded-md border border-border bg-muted/20 p-2.5 flex flex-col gap-1.5 text-xs">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium text-foreground line-clamp-2">“{item.text}”</span>
                        <span className="shrink-0 rounded bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                          {item.routing} · {item.human_verified
                            ? 'Đã duyệt'
                            : item.routing.startsWith('escalated_')
                              ? 'Nhãn từ mô hình hỗ trợ'
                              : `${(item.confidence * 100).toFixed(0)}% điểm local`}
                        </span>
                      </div>
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-[11px] text-muted-foreground">
                          {item.opinions.length
                            ? item.opinions.map((o) => `${o.aspect}:${o.sentiment}`).join(', ')
                            : `intent: ${item.intents.join(', ') || item.status}`}
                        </span>
                        <div className="flex flex-wrap gap-1.5">
                          <Button variant="outline" size="sm" onClick={() => openReview(item)}>Duyệt nhãn</Button>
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
            <CardTitle className="text-base">Bình luận tích cực nổi bật</CardTitle>
          </div>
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
      <Dialog open={!!reviewDraft} onOpenChange={(open) => { if (!open && !savingAbsaId) setReviewDraft(null); }}>
        <DialogContent className="max-h-[85vh] overflow-auto sm:max-w-lg">
          <DialogTitle>Duyệt nhãn bình luận</DialogTitle>
          {reviewDraft && (
            <form className="grid gap-3" onSubmit={(event) => { event.preventDefault(); void submitAbsaVerify(reviewDraft); }}>
              <textarea ref={evidenceText} aria-label="Bình luận gốc" readOnly value={reviewDraft.item.text} rows={3} className="w-full rounded border p-2" />
              <label>
                <input type="checkbox" checked={reviewDraft.status === 'uncertain'} onChange={(e) => setReviewDraft({ ...reviewDraft, status: e.target.checked ? 'uncertain' : 'labeled' })} /> Chưa đủ ngữ cảnh
              </label>
              {reviewDraft.status === 'labeled' && (
                <>
                  <fieldset className="flex flex-wrap gap-3">
                    <legend>Ý định</legend>
                    {Object.entries(INTENT_LABELS).map(([id, label]) => (
                      <label key={id}><input type="checkbox" checked={reviewDraft.intents.includes(id)} onChange={(e) => {
                        const intents = e.target.checked ? [...reviewDraft.intents, id] : reviewDraft.intents.filter((intent) => intent !== id);
                        setReviewDraft({ ...reviewDraft, intents });
                      }} /> {label}</label>
                    ))}
                  </fieldset>
                  {reviewDraft.opinions.map((opinion, index) => {
                    const update = (change: Partial<typeof opinion>) =>
                      setReviewDraft({ ...reviewDraft, opinions: reviewDraft.opinions.map((op, i) => i === index ? { ...op, ...change } : op) });
                    return (
                      <fieldset key={index} className="grid gap-2 rounded border p-2">
                        <legend>Ý kiến {index + 1}</legend>
                        <select aria-label="Khía cạnh" value={opinion.aspect} onChange={(e) => update({ aspect: e.target.value })}>
                          {ABSA_ASPECT_LABELS.map(({ key, label }) => <option key={key} value={key}>{label}</option>)}
                        </select>
                        <select aria-label="Cảm xúc" value={opinion.sentiment} onChange={(e) => update({ sentiment: e.target.value })}>
                          {Object.entries(SENTIMENT_LABEL).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                        </select>
                        <input aria-label="Đoạn bằng chứng" value={opinion.evidence} required onChange={(e) => update({ evidence: e.target.value, start: undefined, end: undefined })} />
                        <div className="flex gap-2">
                          <Button type="button" size="sm" variant="outline" onClick={() => {
                            const input = evidenceText.current;
                            if (!input || input.selectionStart === input.selectionEnd) return;
                            update({
                              evidence: input.value.slice(input.selectionStart, input.selectionEnd),
                              start: Array.from(input.value.slice(0, input.selectionStart)).length,
                              end: Array.from(input.value.slice(0, input.selectionEnd)).length,
                            });
                          }}>Dùng đoạn được chọn</Button>
                          <Button type="button" size="sm" variant="outline" onClick={() => setReviewDraft({ ...reviewDraft, opinions: reviewDraft.opinions.filter((_, i) => i !== index) })}>Xóa ý kiến</Button>
                        </div>
                      </fieldset>
                    );
                  })}
                  <Button type="button" variant="outline" onClick={() => setReviewDraft({
                    ...reviewDraft,
                    intents: [...new Set([...reviewDraft.intents.filter((intent) => intent !== 'other'), 'opinion'])],
                    opinions: [...reviewDraft.opinions, { aspect: 'overall', sentiment: 'positive', evidence: '' }],
                  })}>Thêm ý kiến</Button>
                </>
              )}
              {reviewError && <p role="alert" className="text-red-600">{reviewError}</p>}
              <Button type="submit" disabled={!!savingAbsaId}>{savingAbsaId ? 'Đang lưu…' : 'Lưu nhãn đang xem'}</Button>
            </form>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}
