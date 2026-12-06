import { useEffect, useState } from 'react';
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
import { Film, Heart, MessageCircleHeart, RefreshCw, Sparkles, TrendingUp } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { formatPlatformName } from '@/lib/formatters';
import { API_BASE_URL, type WSMessage } from '../types';
import PlatformLogo from './PlatformLogo';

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

interface TrendsResponse {
  summary: TrendsSummary;
  timeline: TimelinePoint[];
  top_films: TopFilmItem[];
  positive_highlights: PositiveHighlight[];
}

interface TrendsAnalyticsProps {
  lastMessage: WSMessage | null;
}

const TARGET_POSITIVE_RATE = 70;

export default function TrendsAnalytics({ lastMessage }: TrendsAnalyticsProps) {
  const [data, setData] = useState<TrendsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);

  const fetchTrends = async (manual = false) => {
    if (manual) setRefreshing(true);
    try {
      const res = await fetch(`${API_BASE_URL}/api/analytics/trends`);
      if (res.ok) {
        setData(await res.json());
      }
    } catch {
      // ignore transient network errors
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  };

  useEffect(() => {
    fetchTrends();
  }, []);

  useEffect(() => {
    if (lastMessage?.type === 'new_event') {
      fetchTrends();
    }
  }, [lastMessage]);

  const renderSegmentedBar = (pct: number, colorClass: string) => {
    const clamped = Math.max(0, Math.min(100, pct));
    const filled = Math.round((clamped / 100) * 24);
    return (
      <div className="flex gap-1 mt-3">
        {Array.from({ length: 24 }).map((_, idx) => (
          <span
            key={idx}
            className={`h-2.5 flex-1 rounded-full ${idx < filled ? colorClass : 'bg-muted'}`}
          />
        ))}
      </div>
    );
  };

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

  const totalAnalyzed = Math.max(summary.total_analyzed, 1);
  const filmMentionShare = Math.round((summary.total_film_mentions / totalAnalyzed) * 100);
  const positiveShare = Math.round((summary.positive_count / totalAnalyzed) * 100);
  const topFilmShare = summary.top_film
    ? Math.round((summary.top_film.total / Math.max(summary.total_film_mentions, 1)) * 100)
    : 0;

  const sentimentDonutData = [
    { name: 'Tích cực', value: summary.positive_count, color: '#10b981' },
    { name: 'Trung tính', value: summary.neutral_count, color: '#71717a' },
    { name: 'Tiêu cực', value: summary.negative_count, color: '#f43f5e' },
  ];

  const maxFilmPositive = Math.max(...topFilms.map((f) => f.positive), 1);

  return (
    <div className="space-y-5">
      {/* Header action bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-muted-foreground">
          Phân tích xu hướng bình luận tích cực, mức độ yêu thích từng bộ phim và điểm chuẩn cảm xúc toàn kênh.
        </p>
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

      {/* 4 Segmented-Dot KPI Cards (AI Analytics style) */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <Card className="shadow-none">
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-xs text-muted-foreground">
              <span>Lượt thảo luận phim</span>
              <Film size={14} className="text-blue-500" />
            </div>
            <div className="mt-1.5 flex items-baseline gap-2">
              <span className="text-2xl font-bold tracking-tight tabular-nums">
                {summary.total_film_mentions.toLocaleString('vi-VN')}
              </span>
              <span className="text-xs text-muted-foreground">
                / {summary.total_analyzed.toLocaleString('vi-VN')} tin ({filmMentionShare}%)
              </span>
            </div>
            {renderSegmentedBar(filmMentionShare, 'bg-blue-500')}
          </CardContent>
        </Card>

        <Card className="shadow-none">
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-xs text-muted-foreground">
              <span>Bình luận tích cực</span>
              <Heart size={14} className="text-emerald-500" />
            </div>
            <div className="mt-1.5 flex items-baseline gap-2">
              <span className="text-2xl font-bold tracking-tight tabular-nums">
                {summary.positive_count.toLocaleString('vi-VN')}
              </span>
              <span className="text-xs text-emerald-600 dark:text-emerald-400 font-medium">
                {positiveShare}% tổng phản hồi
              </span>
            </div>
            {renderSegmentedBar(positiveShare, 'bg-emerald-500')}
          </CardContent>
        </Card>

        <Card className="shadow-none">
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-xs text-muted-foreground">
              <span>Phim dẫn đầu xu hướng</span>
              <Sparkles size={14} className="text-amber-500" />
            </div>
            <div className="mt-1.5 flex items-baseline gap-2 min-w-0">
              <span className="text-lg font-bold tracking-tight truncate">
                {summary.top_film ? summary.top_film.title : 'Chưa có dữ liệu'}
              </span>
              {summary.top_film && (
                <span className="text-xs text-muted-foreground shrink-0">
                  {summary.top_film.genre}
                </span>
              )}
            </div>
            {renderSegmentedBar(topFilmShare, 'bg-amber-500')}
          </CardContent>
        </Card>

        <Card className="shadow-none">
          <CardContent className="p-4">
            <div className="flex items-center justify-between text-xs text-muted-foreground">
              <span>Tỷ lệ hài lòng chung</span>
              <TrendingUp size={14} className="text-violet-500" />
            </div>
            <div className="mt-1.5 flex items-baseline gap-2">
              <span className="text-2xl font-bold tracking-tight tabular-nums">
                {summary.positive_rate}%
              </span>
              <span className="text-xs text-muted-foreground">
                Mục tiêu {TARGET_POSITIVE_RATE}%
              </span>
            </div>
            {renderSegmentedBar(summary.positive_rate, 'bg-violet-500')}
          </CardContent>
        </Card>
      </div>

      {/* Middle Row: Smooth Line Chart for Positive Comment Trends */}
      <Card className="shadow-none">
        <CardHeader className="pb-2 flex flex-row items-center justify-between space-y-0">
          <div>
            <CardTitle className="text-base">Xu hướng bình luận tích cực theo thời gian</CardTitle>
            <CardDescription className="text-xs mt-0.5">
              So sánh lượng bình luận tích cực với tổng lượt tương tác và ngưỡng mục tiêu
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
                  />
                  <YAxis
                    tick={{ fontSize: 11, fill: 'var(--muted-foreground)' }}
                    axisLine={false}
                    tickLine={false}
                    allowDecimals={false}
                  />
                  <RechartsTooltip
                    contentStyle={{
                      backgroundColor: 'var(--card)',
                      borderColor: 'var(--border)',
                      borderRadius: '8px',
                      fontSize: '12px',
                    }}
                    formatter={(val, name) => [
                      val ?? 0,
                      name === 'positive' ? 'Bình luận tích cực' : 'Tổng tương tác',
                    ]}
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
                    contentStyle={{
                      backgroundColor: 'var(--card)',
                      borderColor: 'var(--border)',
                      borderRadius: '8px',
                      fontSize: '12px',
                    }}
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
              Xếp hạng theo số lượt bình luận tích cực cao nhất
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
                          {film.genre} · {film.total} lượt thảo luận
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

      {/* Highlighted Positive Viewer Comments */}
      <Card className="shadow-none">
        <CardHeader className="pb-3">
          <div className="flex items-center gap-2">
            <MessageCircleHeart size={16} className="text-emerald-500" />
            <CardTitle className="text-base">Bình luận tích cực nổi bật từ khán giả</CardTitle>
          </div>
          <CardDescription className="text-xs">
            Các phản hồi khen ngợi mới nhất được ghi nhận từ YouTube và Facebook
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
