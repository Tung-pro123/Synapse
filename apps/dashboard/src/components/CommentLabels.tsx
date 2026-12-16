import { useEffect, useState } from 'react';
import { Search } from 'lucide-react';
import { apiFetch } from '@/lib/api';
import { formatVnDateTime } from '@/lib/formatters';
import { API_BASE_URL } from '../types';

const PAGE_SIZE = 60;
const REFRESH_MS = 2000;

const STATUS = {
  pending: { label: 'Đang chờ phân tích', color: 'bg-sky-500/10 text-sky-700 dark:text-sky-300' },
  labeled: { label: 'Đã gán nhãn', color: 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-300' },
  uncertain: { label: 'Chưa đủ căn cứ', color: 'bg-amber-500/10 text-amber-800 dark:text-amber-300' },
  failed: { label: 'Lỗi phân tích', color: 'bg-rose-500/10 text-rose-700 dark:text-rose-300' },
};

const INTENT: Record<string, string> = {
  opinion: 'Nhận xét', question: 'Câu hỏi', schedule_question: 'Hỏi lịch chiếu', other: 'Khác',
};
const ASPECT: Record<string, string> = {
  overall: 'Tổng thể phim', plot: 'Cốt truyện', acting: 'Diễn xuất', director: 'Đạo diễn',
  music: 'Âm nhạc', visual: 'Hình ảnh', playback: 'Trải nghiệm phát',
};
const SENTIMENT: Record<string, { label: string; color: string }> = {
  positive: { label: 'Tích cực', color: 'text-emerald-700 dark:text-emerald-300' },
  negative: { label: 'Tiêu cực', color: 'text-rose-700 dark:text-rose-300' },
  neutral: { label: 'Trung tính', color: 'text-muted-foreground' },
};
const ROUTING: Record<string, string> = {
  local_visobert: 'ViSoBERT cục bộ',
  fallback_deterministic: 'Luật dự phòng',
  local_after_llm_fallback: 'Model cục bộ sau khi tầng bổ sung không khả dụng',
  escalated_selective: 'Đã chuyển tầng AI bổ sung',
  escalated_routellm: 'Đã chuyển tầng AI bổ sung',
  human_corrected: 'Đã được người vận hành duyệt',
};

type Status = keyof typeof STATUS;
type Comment = {
  message_id: string;
  text: string;
  film_id: string | null;
  film_title: string;
  source: string;
  status: Status;
  created_at: string;
  updated_at: string;
  content_version: number;
  analysis_version: string;
  routing: string;
  intents: string[];
  opinions: { aspect: string; sentiment: string; evidence: string }[];
  human_verified: boolean;
};

function sourceName(source: string) {
  return source === 'film_community' ? 'Bình luận trang phim' : source;
}

export default function CommentLabels() {
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState<Status | ''>('');
  const [snapshot, setSnapshot] = useState<{ query: string; items: Comment[]; at: string } | null>(null);
  const [failedQuery, setFailedQuery] = useState<string | null>(null);
  const params = new URLSearchParams({ limit: String(PAGE_SIZE), newest_first: 'true' });
  if (search.trim()) params.set('q', search.trim());
  if (status) params.set('status', status);
  const query = params.toString();
  const shown = snapshot?.query === query ? snapshot : null;
  const failed = failedQuery === query;

  useEffect(() => {
    const controller = new AbortController();
    let timer: number;
    async function refresh() {
      try {
        if (!document.hidden) {
          const response = await apiFetch(`${API_BASE_URL}/api/analytics/absa/comments?${query}`, {
            cache: 'no-store', signal: controller.signal,
          });
          if (!response.ok) throw new Error();
          const data: { items: Comment[] } = await response.json();
          if (controller.signal.aborted) return;
          setSnapshot({ query, items: data.items, at: new Date().toISOString() });
          setFailedQuery(null);
        }
      } catch {
        if (!controller.signal.aborted) setFailedQuery(query);
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(refresh, REFRESH_MS);
      }
    }
    timer = window.setTimeout(refresh, 250);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [query]);

  return (
    <section className="overflow-hidden rounded-xl border border-border bg-card">
      <div className="flex flex-wrap items-end gap-3 border-b border-border p-4">
        <label className="min-w-[15rem] flex-1 text-sm font-medium">
          Tìm bình luận
          <span className="relative mt-1 block">
            <Search size={16} aria-hidden="true" className="absolute left-3 top-2.5 text-muted-foreground" />
            <input value={search} onChange={(event) => setSearch(event.target.value)}
              placeholder="Nội dung, tên phim hoặc mã phim"
              className="h-9 w-full rounded-md border border-input bg-background pl-9 pr-3 text-sm" />
          </span>
        </label>
        <label className="text-sm font-medium">
          Trạng thái
          <select aria-label="Trạng thái" value={status} onChange={(event) => setStatus(event.target.value as Status | '')}
            className="mt-1 block h-9 rounded-md border border-input bg-background px-3 text-sm">
            <option value="">Tất cả</option>
            {Object.entries(STATUS).map(([value, info]) => <option key={value} value={value}>{info.label}</option>)}
          </select>
        </label>
        <p className="text-xs text-muted-foreground sm:ml-auto sm:self-center">
          {shown ? `${shown.items.length} bình luận${shown.items.length === PAGE_SIZE ? ' gần nhất' : ''} · Cập nhật ${formatVnDateTime(shown.at)}` : 'Tự cập nhật khi mở màn hình'}
        </p>
      </div>
      {failed && <p role="alert" className="border-b border-border px-4 py-3 text-sm text-rose-700 dark:text-rose-300">
        Chưa tải được bình luận. Hệ thống sẽ tự thử lại.
      </p>}
      {!shown && !failed && <p role="status" className="p-6 text-sm text-muted-foreground">Đang tải bình luận…</p>}
      {shown?.items.length === 0 && <p className="p-6 text-sm text-muted-foreground">Chưa có bình luận phù hợp.</p>}
      {!!shown?.items.length && (
        <div>
          <div className="hidden grid-cols-2 gap-6 border-b border-border bg-muted/40 px-4 py-2 text-xs font-medium text-muted-foreground md:grid">
            <span>Bình luận mới nhất</span><span>Kết quả phân tích</span>
          </div>
          <ol className="divide-y divide-border">
            {shown.items.map((item) => {
              const badge = STATUS[item.status];
              const finalized = item.status === 'labeled' || item.status === 'uncertain';
              return (
                <li key={item.message_id} data-comment-id={item.message_id} className="grid gap-3 px-4 py-4 md:grid-cols-2 md:gap-6">
                  <div className="min-w-0">
                    <p className="text-xs text-muted-foreground">
                      <span className="font-medium text-foreground">{item.film_title || item.film_id || 'Chưa xác định phim'}</span>
                      {' · '}{sourceName(item.source)}{' · '}{formatVnDateTime(item.created_at)}
                    </p>
                    <p className="mt-1.5 whitespace-pre-wrap break-words text-sm leading-relaxed">{item.text}</p>
                    <p className="mt-1 break-all font-mono text-[11px] text-muted-foreground">{item.message_id}</p>
                  </div>
                  <div className="min-w-0 space-y-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className={`rounded px-2 py-1 text-xs font-medium ${badge.color}`}>{badge.label}</span>
                      {item.human_verified && <span className="rounded bg-muted px-2 py-1 text-xs">Đã duyệt tay</span>}
                      {finalized && item.intents.map((intent) => (
                        <span key={intent} className="rounded border border-border px-2 py-1 text-xs">{INTENT[intent] ?? intent}</span>
                      ))}
                    </div>
                    {item.status === 'labeled' && (item.opinions.length ? (
                      <ul className="space-y-1.5">
                        {item.opinions.map((opinion, index) => (
                          <li key={index} className="rounded-md bg-muted/55 px-2.5 py-1.5 text-xs leading-relaxed">
                            <span className="font-medium">{ASPECT[opinion.aspect] ?? opinion.aspect}</span>
                            <span className={`ml-2 ${SENTIMENT[opinion.sentiment]?.color ?? ''}`}>
                              {SENTIMENT[opinion.sentiment]?.label ?? opinion.sentiment}
                            </span>
                            {opinion.evidence && <p className="mt-0.5 break-words text-muted-foreground">“{opinion.evidence}”</p>}
                          </li>
                        ))}
                      </ul>
                    ) : <p className="text-xs text-muted-foreground">Không có nhãn cảm xúc theo khía cạnh.</p>)}
                    {finalized && <p className="break-words text-[11px] text-muted-foreground">
                      {ROUTING[item.routing] ?? item.routing} · {item.analysis_version}
                      {' · '}Phiên bản {item.content_version} · {formatVnDateTime(item.updated_at)}
                    </p>}
                  </div>
                </li>
              );
            })}
          </ol>
        </div>
      )}
    </section>
  );
}
